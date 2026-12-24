"""The U-M ITS Accessibility Team's "Technical Review" workbook, filled in.

The University of Michigan ITS Accessibility Team records each evaluation in
one spreadsheet template (``templates/its_technical_review.xlsx``, kept
byte-for-byte as the team supplied it). This module opens that template and
fills it from one completed scan, so the team receives its own format rather
than a second workbook to transcribe.

The template file is kept byte-for-byte, and the export keeps its formulas,
dropdowns, named ranges, styles, example values and reference tables, even
where they have known faults. This is the developer's requirement; the ITS
team did not ask for it. The one exception is the auto-fill on Findings
Issues (below), which the developer asked for. Two consequences follow, and
the tests pin both:

* The Summary formulas count rows 2-49 only, so they miss any row past the
  48th. Their ``DIVIDE()`` is a Google Sheets function, so Excel shows
  ``#NAME?`` for the percentages.
* Rows past the template's own (Findings Issues row 49, Test Plan row 138)
  are written without the template's dropdowns or styling. Every reported
  element is still listed rather than dropped.

Auto-fill on Findings Issues. In the team's Google Sheet an Apps Script
fills in a row: choosing a Category narrows the Criterion dropdown to that
category's criteria, and choosing a Criterion fills in Info, Impact and
"Most affects". A script is stored with the Google file, not in an .xlsx,
so the downloaded template lost it: its only Criterion dropdown is on row 2,
frozen on the Text Alternatives list. The export puts the behaviour back
with spreadsheet features that are part of the file, on every row from 2
to the last one written:

* Criterion: a dropdown on each row listing the criteria of the row's
  Category. It reads a fixed range, that row of an added last sheet,
  **Criterion lists**, whose formulas (``INDEX`` and ``MATCH``) copy the
  Category's column from Reference (row 4 names the categories, the
  criteria sit below). It replaces the frozen row-2 one. Typed values are
  still accepted, as before, for criteria Reference does not list. A
  dropdown whose list is itself a formula was tried first: Google Sheets
  showed it empty, because a Sheets dropdown takes only a range.
* Info: a link to W3C's Understanding page for the criterion, looked up by
  its number in an added last sheet, **Info links** (one row per criterion
  in the coverage matrix).
* Impact and "Most affects": looked up from Reference Impact by the exact
  Criterion text.

Exported rows use the same formulas where the lookup gives the answer the
export would write, so changing a row's Criterion updates the row. Where it
cannot (a criterion Reference Impact does not list, or no criterion), the
export writes its own text as plain values, as before. openpyxl cannot
calculate, so formulas are saved without a result; Excel, LibreOffice and
Google Sheets calculate them on opening, but a file preview may show those
cells empty, as it already does for the Summary counts.

Only what a person confirmed is listed. In the page inspector, the auditor
answers "Is this a real problem?" for each flagged element: yes, yes but a
repeat, or no (``audit.occurrence_reviews``). The workbook lists the first
kind only: the barriers the team hands to the vendor, each element once.
Repeats, and elements nobody has answered for, are left out, and the Summary
says so. Elements that are not a problem are left out, and nothing in the
workbook mentions them (the developer's rule, 2026-12-23).

What each sheet receives:

* **Coversheet**: the scan date, the site's host as the IT name, its start
  URL, the tools the scan used, and, when an expert evaluation records it,
  the purpose as Background. Tester(s) is left for the team, as the team
  asked: Axcess has no user accounts to name a tester from. Fields only a
  person knows (U-M contact, vendor contact, VPAT, description, login info)
  keep the template's own prompt so they read as unfilled, not as blank
  facts, and IT provenance and IT type keep the template's values.
* **Test Plan**: each place a reported element is: a page, or a page state
  reached by clicking (the click chain the inspector shows), one row each,
  with its Test name, and its URL with the clicks to reach it. The
  Description column is left for the team. Column A feeds the Test dropdown
  on Findings Issues through the template's ``GenericTestList`` name.
* **Summary**: a short factual narrative in the Narrative Summary cell.
* **Findings Issues**: one row per reported element, as the ITS team asked:
  the team tracks, fixes and verifies each barrier on its own row. Issue
  notes are the notes the auditor saved in Axcess, as written; a reported
  element saved without notes gets the issue's plain-language title, so no
  row is blank. When the scan checked WCAG 2.1 and the criterion is new in
  WCAG 2.2, a second paragraph says that WCAG 2.1 does not require it.
  An element carrying several occurrences of one issue (the
  inspector saves one review for all of them) is one row. An issue's rows
  sit together, in the app's priority order, and each row's Test is the
  page or page state it is in. Category, Criterion, Impact and "Most
  affects" use the template's own Reference and Reference Impact wording
  wherever the criterion is listed there, so the team's dropdowns and
  Summary counts match.
* **Reference**, **Reference Impact**: unchanged.
* **Info links**: added after them, read by the Info column's formula.
* **Criterion lists**: added after Info links, read by the Criterion dropdowns.
* **Verified choices**: added last, the Verified by a11y team dropdown's
  three choices. The template listed them inline, split at their commas.

Severity comes from the issue type, by the team's own definitions of
Blocker, Critical and Major (some people cannot use it; some cannot tell
what it is; people can, with difficulty), listed in
``rules/its_severity.yaml``. A best-practice rule (no WCAG criterion) is
Best practice. Any other issue type not listed there is left empty for a
person to choose, rather than guessed from the automated impact rating.
The Summary narrative asks a person to confirm each one.

Every value written from the scan (page titles, URLs, element locators) is
stored as text, never as a formula: a page titled ``=HYPERLINK(...)`` must
not become a live formula in the team's spreadsheet.
"""

from __future__ import annotations

import io
import json
import re
import sqlite3
from collections.abc import Iterable
from copy import copy
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from importlib import resources
from typing import Any
from urllib.parse import quote, urlsplit

import yaml
from openpyxl import load_workbook
from openpyxl.cell.cell import Cell
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.workbook.workbook import Workbook
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.worksheet import Worksheet

from audit import coverage_matrix, evaluation
from audit.exports.audit_report import plain_text
from audit.exports.collector import ExportScan
from audit.exports.dates import long_date
from audit.labels import CHECK_LABEL
from audit.logging import get_logger
from audit.web import issues, pages_queries

log = get_logger(__name__)

_TEMPLATE_PACKAGE = "audit.exports"
_TEMPLATE_PATH = ("templates", "its_technical_review.xlsx")

# The template's sheet names, as the ITS team wrote them.
_COVER = "Coversheet"
_PLAN = "Test Plan"
_SUMMARY = "Summary"
_FINDINGS = "Findings Issues"
_REFERENCE = "Reference"
_IMPACT = "Reference Impact"
# Added by the export, after the template's sheets: the Info column's links.
_INFO_LINKS = "Info links"
_FIRST_LINK_ROW = 4

# Reference: row 4 names each category in B4:K4, and each category's
# criteria sit below it, from row 5, with no gaps. Row 16 is the last row
# they may use; the Severity table starts at row 18.
_CATEGORY_ROW = 4
_FIRST_CRITERION_ROW = 5
_LAST_CRITERION_ROW = 16
_CRITERIA_PER_CATEGORY = _LAST_CRITERION_ROW - _FIRST_CRITERION_ROW + 1
# Added by the export, last: each Findings Issues row's Criterion choices.
_CRITERION_LISTS = "Criterion lists"
_VERIFIED_CHOICES = "Verified choices"

# Findings Issues: the template ships 48 numbered blank rows (2-49), and its
# Summary formulas and dropdowns cover only those. The export keeps at least
# that many, so the team can still add issues by hand.
_FIRST_ISSUE_ROW = 2
_TEMPLATE_LAST_ISSUE_ROW = 49
# Test Plan: rows 5-138 carry the template's styles and its named range.
# Rows past either are written without the template's dropdowns or styles,
# because the template is kept unchanged (see the module docstring).
_FIRST_PLAN_ROW = 5
_TEMPLATE_LAST_PLAN_ROW = 138

# Test Plan's note (A3) links two tutorials. In the team's Google Sheet each
# "See tutorial" phrase is its own link, but an .xlsx cell holds one link,
# so Google's download kept only the first, on the whole note. The export
# gives each its own cell in the empty row above the note (the developer's
# choice, December 2026), with the note's own words for them.
_TUTORIALS = (
    (
        "A2",
        "A2:B2",
        "See tutorial on how to choose sections",
        "https://www.mivideo.it.umich.edu/media/t/1_qy9qpl37?st=128&ed=251",
    ),
    (
        "C2",
        None,
        "See tutorial on how to choose functions",
        "https://www.mivideo.it.umich.edu/media/t/1_qy9qpl37?st=255&ed=311",
    ),
)
# The template's link colour (its tutorial phrases, and Findings Issues F2).
_LINK_COLOR = "FF1155CC"
# Excel and LibreOffice do not size a merged cell's row to its text, so the
# note (A3:C3) is given a height in points. Sized for Google Sheets, which the
# team uses, with the template's font (Nunito): the note's text takes about
# 133, so 150 leaves about one line below it. At 210 the developer found the
# space under the note too big (December 2026). An app without Nunito uses a
# wider font and may cut off the note's last lines: LibreOffice with a
# fallback font needed about 200.
_PLAN_NOTE_HEIGHT = 150.0
# Text colour of a cell once it is no longer a link: black, as in the
# team's Google Sheet.
_TEXT_COLOR = "FF000000"


# The template's severity scale, exactly as Reference!A19:A23 spells it
# (two spaces after the digit). The Summary counts match on this text.
_SEV_BLOCKER = "5  Blocker"
_SEV_CRITICAL = "4  Critical"
_SEV_MAJOR = "3  Major"
_SEV_BEST_PRACTICE = "1  Best practice"

# The template's starting value for Verified by a11y team (column K).
_NOT_TESTED_BY_TEAM = "Not tested by UM A11y team"
_NOT_FIXED_BY_TEAM = "Not fixed, tested by UM A11y team"
_FIXED_BY_TEAM = "Fixed, tested by UM A11y team"
# Each Verified by a11y team choice's colours: (text, background). The
# backgrounds are the chip colours in the team's Google Sheet (grey, light
# red, light green). The red and green text is darker than Google's (B10202,
# 11734B, which reach 5.2:1 and 4.7:1) so every choice reaches 7:1 (WCAG 2.2
# SC 1.4.6 Contrast (Enhanced), Level AAA, which this repo meets): 8.7:1,
# 7.2:1 and 7.3:1. The words name the status, so colour is never the only
# sign of it (SC 1.4.1 Use of Color, Level A).
_VERIFIED_COLORS = {
    _NOT_TESTED_BY_TEAM: ("3C4043", "E8EAED"),
    _NOT_FIXED_BY_TEAM: ("8A0101", "FFCFC9"),
    _FIXED_BY_TEAM: ("0A5234", "D4EDBC"),
}

# Criteria the ITS Reference sheet does not list (it predates WCAG 2.2 and
# covers A/AA only), placed in the category of the listed criterion they
# sit beside, so the Category dropdown and the Summary counts still apply.
_EXTRA_CATEGORY = {
    # WCAG 2.2 A/AA additions.
    "2.4.11": "Keyboard and other Input",
    "2.5.7": "Keyboard and other Input",
    "2.5.8": "Keyboard and other Input",
    "3.2.6": "Navigation and Consistency",
    "3.3.7": "Instructions",
    "3.3.8": "Instructions",
    # AAA, for scans checked at Level AAA.
    "1.2.6": "Text Alternatives",
    "1.2.7": "Text Alternatives",
    "1.2.8": "Text Alternatives",
    "1.2.9": "Text Alternatives",
    "1.3.6": "Semantics and Structure",
    "1.4.6": "Contrast",
    "1.4.7": "Media Control",
    "1.4.8": "Adaptability",
    "1.4.9": "Text Alternatives",
    "2.1.3": "Keyboard and other Input",
    "2.2.3": "User Controls",
    "2.2.4": "User Controls",
    "2.2.5": "User Controls",
    "2.2.6": "User Controls",
    "2.3.2": "Media Control",
    "2.3.3": "Media Control",
    "2.4.8": "Navigation and Consistency",
    "2.4.9": "Semantics and Structure",
    "2.4.10": "Semantics and Structure",
    "2.4.12": "Keyboard and other Input",
    "2.4.13": "Keyboard and other Input",
    "2.5.5": "Keyboard and other Input",
    "2.5.6": "Keyboard and other Input",
    "3.1.3": "Language",
    "3.1.4": "Language",
    "3.1.5": "Language",
    "3.1.6": "Language",
    "3.2.5": "User Controls",
    "3.3.5": "Instructions",
    "3.3.6": "Instructions",
    "3.3.9": "Instructions",
}

# The user groups in the template's own words (Reference Impact column B),
# for criteria that sheet does not list.
_ABILITY_GROUPS = {
    "vision": "Blind, Low vision",
    "hearing": "Deaf, Hard of hearing",
    "motor": "Mobility disability",
    "cognition": "Neurodivergent",
}

# Each check by its interface name, from the one table (``audit.labels``).
_CHECK_LABEL = CHECK_LABEL

# The template writes each criterion as "<number> <en dash> <name>".
_EN_DASH = "\u2013"
_SC_PREFIX = re.compile(r"^\s*(\d+\.\d+\.\d+)")
_UNDERSTANDING_URL = "https://www.w3.org/WAI/WCAG22/Understanding/{slug}.html"


@dataclass(frozen=True)
class _Reference:
    """What the template's own reference sheets say about each criterion."""

    #: SC number -> the criterion as the template writes it ("1.4.3", an en dash,
    #: "Contrast (Minimum)").
    criterion: dict[str, str]
    #: SC number -> the template's category for it.
    category: dict[str, str]
    #: SC number -> the template's "Most affects people who are/have" text.
    affects: dict[str, str]
    #: SC number -> the template's Impact sentence.
    impact: dict[str, str]


@dataclass(frozen=True)
class _Place:
    """Where a reported element is: a page, or a page state reached by clicking."""

    page_id: int
    url: str
    title: str | None
    #: The page state's key; None for the page as it loaded.
    state_key: str | None
    #: The controls clicked to reach it, "“Menu” → “Help”"; None at page load.
    click_chain: str | None


@dataclass(frozen=True)
class _Row:
    """One Findings Issues row: one element a person reported."""

    issue: issues.IssueRow
    place: _Place
    notes: str


def _sc_of(text: Any) -> str | None:
    match = _SC_PREFIX.match(str(text or ""))
    return match.group(1) if match else None


#: The characters an .xlsx file cannot hold, because XML cannot
#: (https://www.w3.org/TR/xml/#charsets): control characters, half of a
#: surrogate pair, U+FFFE and U+FFFF. openpyxl's own list has the control
#: characters only. A page can have any of them in its text or its address
#: ("&#xFFFE;"), and one was enough to make saving the file, and so the whole
#: download, fail.
_NOT_IN_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _clean(value: str) -> str:
    """Drop the characters a worksheet cannot hold."""
    return _NOT_IN_XML.sub("", value)


def _link_address(url: str) -> str:
    """``url`` with those characters percent-encoded, as a browser sends them.

    Dropping one, as in text, would link to another page.
    """
    return _NOT_IN_XML.sub(lambda found: quote(found[0], errors="replace"), url)


def _put_text(ws: Worksheet, coordinate: str, value: str | None) -> None:
    """Write ``value`` as plain text, never as a formula.

    openpyxl turns any string that starts with ``=`` into a formula. Scan
    text (a page title, a URL, an element locator) comes from the crawled
    site, so it is forced back to text.
    """
    cell = ws[coordinate]
    cell.value = _clean(value) if value is not None else None
    if cell.data_type == "f":
        cell.data_type = "s"


def _put_link(ws: Worksheet, coordinate: str, text: str, url: str) -> None:
    """Write ``text`` linked to ``url``, in the cell's own template style."""
    _put_text(ws, coordinate, text)
    ws[coordinate].hyperlink = _link_address(url)


def _remove_link(cell: Cell) -> None:
    """Take the template's link off a cell, and its look: blue and underlined."""
    cell.hyperlink = None
    font = copy(cell.font)
    font.u = None
    font.color = _TEXT_COLOR
    cell.font = font


def _scan_date(scan: ExportScan) -> datetime | None:
    raw = scan.finished_at or scan.started_at
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return datetime(parsed.year, parsed.month, parsed.day)


def _human_date(when: datetime | None) -> str:
    return long_date(when) if when else "an unknown date"


def _plural(count: int, one: str, many: str) -> str:
    return f"{count:,} {one if count == 1 else many}"


def _read_reference(wb: Workbook) -> _Reference:
    """Index the template's Reference and Reference Impact sheets by SC number."""
    criterion: dict[str, str] = {}
    category: dict[str, str] = {}
    ref = wb[_REFERENCE]
    # Row 4 names each category (B4:K4); the criteria sit below it.
    for col in range(2, 12):
        name = ref.cell(row=_CATEGORY_ROW, column=col).value
        if not name:
            continue
        for row in range(_FIRST_CRITERION_ROW, _LAST_CRITERION_ROW + 1):
            text = ref.cell(row=row, column=col).value
            sc = _sc_of(text)
            if sc:
                criterion[sc] = str(text).strip()
                category[sc] = str(name).strip()
    affects: dict[str, str] = {}
    impact: dict[str, str] = {}
    for text, who, why in wb[_IMPACT].iter_rows(min_col=1, max_col=3, values_only=True):
        sc = _sc_of(text)
        if not sc:
            continue
        criterion.setdefault(sc, str(text).strip())
        if who:
            affects[sc] = str(who).strip()
        if why:
            impact[sc] = str(why).strip()
    return _Reference(criterion=criterion, category=category, affects=affects, impact=impact)


@dataclass(frozen=True)
class ReferenceCell:
    """One cell of the template's Reference sheet that holds text."""

    coordinate: str
    text: str
    #: The page the cell links to (W3C's quick reference for a criterion), or None.
    link: str | None


@dataclass(frozen=True)
class ReferenceSheet:
    """The template's Reference sheet as data, for a form that uses the same lists."""

    #: Every cell that holds text, row by row.
    cells: tuple[ReferenceCell, ...]
    #: The merged ranges, such as "A5:A16".
    merged: tuple[str, ...]
    #: The same sheet indexed by criterion number.
    index: _Reference


@cache
def reference_sheet() -> ReferenceSheet:
    """The template's Reference sheet: each cell with text, its link, and the merges.

    The College of LSA's audit report form (``audit.exports.lsa_report``) has
    a Reference sheet with the same lists: compared cell by cell in December
    2026, the same text in the same cells and the same 50 links. That export
    writes its sheet from here, so the categories, criteria and severity
    levels are kept in one file and the two forms cannot drift apart. Read
    once: the template does not change while Axcess runs. Nothing here writes
    to the template or changes what :func:`render_its_review` returns.
    """
    source = resources.files(_TEMPLATE_PACKAGE).joinpath(*_TEMPLATE_PATH)
    wb = load_workbook(io.BytesIO(source.read_bytes()))
    ws = wb[_REFERENCE]
    cells = tuple(
        ReferenceCell(
            coordinate=cell.coordinate,
            text=str(cell.value),
            link=(cell.hyperlink.target or None) if cell.hyperlink is not None else None,
        )
        for row in ws.iter_rows()
        for cell in row
        # A cell holding only a space (K19 in the template) says nothing.
        if cell.value is not None and str(cell.value).strip()
    )
    return ReferenceSheet(
        cells=cells,
        merged=tuple(sorted(str(merged) for merged in ws.merged_cells.ranges)),
        index=_read_reference(wb),
    )


def _short_name(name: str, limit: int = 40) -> str:
    """A control's name cut at a word near ``limit``, as the inspector cuts it."""
    text = " ".join(name.split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    space = cut.rfind(" ")
    return (cut[:space] if space > limit / 2 else cut).rstrip(" ·,.;:\u2013-") + "…"


def _click_chain(path_labels: str | None, revealed_by: str | None) -> str:
    """The controls clicked to reach a page state, as the inspector says it."""
    try:
        labels = json.loads(path_labels or "[]")
    except json.JSONDecodeError:
        labels = []
    names = [str(label) for label in labels if label] or [str(revealed_by or "")]
    return " → ".join(f"“{_short_name(name)}”" for name in names)


def _reported_reviews(
    conn: sqlite3.Connection, scan_id: int
) -> list[tuple[int | None, int | None, str]]:
    """``(a11y_finding_id, page_image_id, notes)`` of every occurrence a person reported.

    A database whose review table is missing or out of date (migrations not
    yet applied) has no reviews to list, and the workbook still renders.
    """
    try:
        rows = conn.execute(
            "SELECT a11y_finding_id, page_image_id, notes FROM occurrence_reviews "
            "WHERE scan_id = ? AND decision = 'report' ORDER BY id",
            (scan_id,),
        ).fetchall()
    except sqlite3.OperationalError as exc:
        log.warning("its_review.reviews_unreadable", error=str(exc))
        return []
    return [(r[0], r[1], str(r[2] or "")) for r in rows]


def _in_batches(ids: list[int], size: int = 500) -> list[list[int]]:
    return [ids[start : start + size] for start in range(0, len(ids), size)]


def _collect_rows(conn: sqlite3.Connection, scan_id: int) -> list[_Row]:
    """One row per element a person reported, in the app's priority order.

    Occurrences are grouped into elements the way the inspector outlines
    them: one issue, one page state, one element locator and markup (or one
    image placed on the page). The inspector saves one review for every
    occurrence on an element, so the group shares its notes.
    """
    reviews = _reported_reviews(conn, scan_id)
    if not reviews:
        return []
    issue_rows = issues.list_issues(conn, scan_id)
    order = {row.issue_key: index for index, row in enumerate(issue_rows)}
    # Which issue each occurrence belongs to. A repeat (the same element on a
    # later page, reported once by the Issues table) is still reviewable in
    # the inspector, so it counts for its issue too.
    by_a11y: dict[int, issues.IssueRow] = {}
    by_image_finding: dict[int, issues.IssueRow] = {}
    for row in issue_rows:
        target = by_image_finding if row.pipeline == "image" else by_a11y
        for finding_id in (*row.finding_ids, *row.repeat_finding_ids):
            target[int(finding_id)] = row

    pages = {
        int(r[0]): (str(r[1]), r[2])
        for r in conn.execute(
            "SELECT id, url_normalized, title FROM pages WHERE scan_id = ?", (scan_id,)
        )
    }
    states: dict[tuple[int, str], str] = {}
    try:
        for r in conn.execute(
            "SELECT page_id, state_key, path_labels, revealed_by FROM page_dom_states "
            "WHERE scan_id = ?",
            (scan_id,),
        ):
            states[(int(r[0]), str(r[1]))] = _click_chain(r[2], r[3])
    except sqlite3.OperationalError:
        pass  # A report from before page states were saved.

    def place(page_id: int, state_key: str | None) -> _Place | None:
        if page_id not in pages:
            return None
        url, title = pages[page_id]
        chain = states.get((page_id, state_key)) if state_key else None
        return _Place(page_id, url, title, state_key if chain else None, chain)

    notes_by_a11y = {int(a): notes for a, _, notes in reviews if a is not None}
    notes_by_image = {int(i): notes for _, i, notes in reviews if i is not None}
    # element key -> (issue, place, notes, sort key)
    elements: dict[tuple[Any, ...], tuple[issues.IssueRow, _Place, str, tuple[Any, ...]]] = {}

    for batch in _in_batches(sorted(notes_by_a11y)):
        marks = ",".join("?" for _ in batch)
        for r in conn.execute(
            f"SELECT id, page_id, revealed_state_key, target_selector, html_snippet "  # noqa: S608
            f"FROM page_a11y_findings WHERE scan_id = ? AND id IN ({marks})",
            (scan_id, *batch),
        ):
            a11y_issue = by_a11y.get(int(r[0]))
            a11y_place = place(int(r[1]), r[2])
            if a11y_issue is None or a11y_place is None:
                continue
            snippet = " ".join(str(r[4] or "").split())
            selector = str(r[3] or "")
            a11y_key: tuple[Any, ...] = (
                a11y_issue.issue_key,
                a11y_place.page_id,
                a11y_place.state_key or "",
                selector,
                snippet,
            )
            notes = notes_by_a11y[int(r[0])]
            # One element, several occurrences: keep the notes if any has them.
            if a11y_key in elements and (elements[a11y_key][2] or not notes):
                continue
            # In the order the scan recorded them, which follows the page.
            sort = (
                order[a11y_issue.issue_key],
                a11y_place.page_id,
                a11y_place.state_key or "",
                int(r[0]),
            )
            elements[a11y_key] = (a11y_issue, a11y_place, notes, sort)

    for batch in _in_batches(sorted(notes_by_image)):
        marks = ",".join("?" for _ in batch)
        for r in conn.execute(
            f"SELECT pi.id, pi.page_id, f.id FROM page_images pi "  # noqa: S608
            f"JOIN findings f ON f.image_id = pi.image_id AND f.scan_id = ? "
            f"WHERE pi.id IN ({marks})",
            (scan_id, *batch),
        ):
            image_issue = by_image_finding.get(int(r[2]))
            image_place = place(int(r[1]), None)
            if image_issue is None or image_place is None:
                continue
            image_key: tuple[Any, ...] = (
                image_issue.issue_key,
                image_place.page_id,
                "",
                "image",
                int(r[0]),
            )
            sort = (order[image_issue.issue_key], image_place.page_id, "", int(r[0]))
            elements[image_key] = (image_issue, image_place, notes_by_image[int(r[0])], sort)

    ordered = sorted(elements.values(), key=lambda item: item[3])
    return [_Row(issue=row, place=where, notes=notes) for row, where, notes, _ in ordered]


def _test_names(places: list[_Place]) -> dict[tuple[int, str | None], str]:
    """A unique Test name per place: the page's title, then the clicks to the state."""
    taken: set[str] = set()
    names: dict[tuple[int, str | None], str] = {}
    for where in places:
        path = urlsplit(where.url).path or "/"
        base = " ".join(str(where.title or "").split()) or path
        if where.click_chain:
            base = f"{base}, after clicking {where.click_chain}"
        name = base
        if name in taken:
            name = f"{base} ({path})"
        suffix = 2
        while name in taken:
            name = f"{base} ({path}) {suffix}"
            suffix += 1
        taken.add(name)
        names[(where.page_id, where.state_key)] = name
    return names


def _criterion_text(row: issues.IssueRow, ref: _Reference) -> str:
    if not row.wcag_sc:
        return "No WCAG criterion (best practice)"
    if row.wcag_sc in ref.criterion:
        return ref.criterion[row.wcag_sc]
    if row.wcag_name:
        return f"{row.wcag_sc} {_EN_DASH} {row.wcag_name}"
    return row.wcag_sc


def _understanding_links() -> dict[str, str]:
    """SC number -> W3C's Understanding page for it, for every criterion in the matrix.

    W3C names each Understanding page after the criterion's official name, so
    the link is built only from the coverage matrix's official names (the
    template spells some differently: "Pre-recorded" for "Prerecorded").
    """
    return {
        c.sc: _UNDERSTANDING_URL.format(slug=re.sub(r"[^a-z0-9]+", "-", c.name.lower()).strip("-"))
        for c in coverage_matrix.load_matrix()
    }


def _rule_link(row: issues.IssueRow) -> tuple[str, str] | None:
    """The Info column for a row the Info links sheet cannot serve: the rule's page."""
    return ("Rule info", row.help_url) if row.help_url else None


_SEVERITY_FILE = ("rules", "its_severity.yaml")
_SEVERITY_LEVELS = {"blocker": _SEV_BLOCKER, "critical": _SEV_CRITICAL, "major": _SEV_MAJOR}


@cache
def _severity_by_issue_type() -> dict[str, str]:
    """``rules/its_severity.yaml``: issue key -> the template's severity text."""
    source = resources.files("audit").joinpath(*_SEVERITY_FILE)
    data = yaml.safe_load(source.read_text(encoding="utf-8"))
    return {key: _SEVERITY_LEVELS[level] for level, keys in data.items() for key in keys}


def _issue_type(issue_key: str) -> str:
    """The issue key without its outcome: ``alfa:sia-r14:cant_tell`` -> ``alfa:sia-r14``.

    A person confirmed every exported row, so a rule's "can't tell" result
    gets the same severity as its failure.
    """
    if issue_key.startswith("alfa:"):
        return ":".join(issue_key.split(":")[:2])
    return issue_key.removesuffix(issues.AXE_CANT_TELL_SUFFIX)


def _severity(row: issues.IssueRow) -> str | None:
    """The row's level from rules/its_severity.yaml; empty when the list does not say.

    A best-practice rule (no WCAG criterion) is "1  Best practice". Any
    other issue type not on the list is left empty for a person to choose:
    the developer asked that the export not guess (December 2026), so the
    automated impact rating no longer stands in for a level.
    """
    listed = _severity_by_issue_type().get(_issue_type(row.issue_key))
    if listed:
        return listed
    if row.conformance == "BP" or not row.wcag_sc:
        return _SEV_BEST_PRACTICE
    return None


def _how_opened(conn: sqlite3.Connection, scan: ExportScan, *, browser: str) -> str:
    """How the scan opened its pages: ``browser``, on how many, or without one.

    This file and the LSA audit report both say it, each with its own words
    for ``browser``.

    It counts pages, because the scan's settings do not tell. A fast scan
    still opens the pages that need scripts, and a normal scan keeps the page
    code of a page its browser could not open: in one report, 681 of 1,081
    pages. "Chromium browser" alone would claim browser checks those pages
    never had (AGENTS.md, Interface language rule 5). The numbers are the
    ones "What was checked" gives for "Opened in a browser". Rejected: only
    the number not opened, which hides how much of the scan that is.

    A linked file, such as a PDF, and a page that did not load are not pages
    read without a browser. When no page was read at all, there is nothing to
    say.
    """
    opened = pages_queries.opened_in_browser(conn, scan.id)
    read = opened + pages_queries.read_without_browser(conn, scan.id)
    if not read:
        return ""
    # Until 2026-12-07, Alfa opened the pages that a scan read without a
    # browser in a Chromium of its own, and only its page count shows it. That
    # count has the pages the scan's browser opened too, so the two are not
    # added. If Alfa failed on one of those, this says too few, never too many.
    opened = max(opened, scan.alfa_pages_scanned)
    if not opened:
        return "without a browser"
    if opened >= read:
        return browser
    (visited,) = conn.execute("SELECT COUNT(*) FROM pages WHERE scan_id = ?", (scan.id,)).fetchone()
    return f"{browser} on {opened:,} of {visited:,} pages"


def _scan_tools_text(conn: sqlite3.Connection, scan: ExportScan, pipelines: Iterable[str]) -> str:
    """What scanned the site, in a sentence or two: the scan, then its checks.

    ``pipelines`` are the checks behind the issue types the caller lists. A
    rule check (axe or Alfa) is named whenever it checked a page, since the
    scan records that; any other check is named only when it is in
    ``pipelines``, because nothing else in a scan says it ran. Each check has
    its interface name (``_CHECK_LABEL``), rule checks first.
    """
    checks: list[str] = []
    if scan.axe_pages_scanned:
        checks.append(_CHECK_LABEL["axe"])
    if scan.alfa_pages_scanned:
        checks.append(_CHECK_LABEL["alfa"])
    for pipeline in pipelines:
        label = _CHECK_LABEL.get(pipeline)
        if label and label not in checks:
            checks.append(label)
    scanned = (
        f"Axcess automated scan, WCAG {scan.wcag_version} Level {scan.axe_level}",
        _how_opened(conn, scan, browser="in a Chromium browser"),
    )
    tools = ", ".join(filter(None, scanned)) + "."
    if checks:
        tools += " Checks with results: " + ", ".join(checks) + "."
    return tools


def _fill_coversheet(
    ws: Worksheet,
    conn: sqlite3.Connection,
    scan: ExportScan,
    scan_day: datetime | None,
    evaluation_record: dict[str, Any],
    rows: list[_Row],
) -> None:
    if scan_day is not None:
        ws["B3"].value = scan_day
    _put_text(ws, "B8", urlsplit(scan.seed_url).hostname or scan.seed_url)
    purpose = str(evaluation_record.get("purpose") or "").strip()
    if evaluation_record.get("exists") and purpose:
        _put_text(ws, "B13", purpose)
    _put_link(ws, "B17", scan.seed_url, scan.seed_url)
    # Login info (B18) is left for the team. A sign-in scan is an ordinary
    # report with no record that it signed in, so the scan cannot say.

    tools = _scan_tools_text(conn, scan, (item.issue.pipeline for item in rows))
    tools += "\nAdd the screen readers, browsers and tools the team used for manual testing."
    _put_text(ws, "B19", tools)
    # The form suggests tools here, and links the cell to one of them: axe
    # DevTools. Axcess does not use it, so its own sentence must not open it.
    _remove_link(ws["B19"])


def _places(rows: list[_Row]) -> list[_Place]:
    """Each place a reported element is, once, in page order, page load first."""
    seen: dict[tuple[int, str | None], _Place] = {}
    for item in rows:
        seen.setdefault((item.place.page_id, item.place.state_key), item.place)
    return sorted(seen.values(), key=lambda where: (where.page_id, where.state_key or ""))


def _fix_test_plan_note(ws: Worksheet) -> None:
    """Give each tutorial its own link cell, and let the note show in full.

    The note keeps its words and bold headings, as in the team's Google
    Sheet. Its two "See tutorial" phrases stay bold but lose the link
    styling (blue, underlined): they cannot be links here, and words styled
    as links that do nothing when clicked would mislead (W3C COGA, "Making
    Content Usable", objective 3, paraphrased: make controls clear and
    recognizable, https://www.w3.org/TR/coga-usable/). The developer chose
    this over matching the Google Sheet's look exactly (December 2026). The
    cell's own link (to the sections tutorial only) is removed, so clicking
    the note opens nothing; the real links are directly above it, so each
    phrase says so ("See tutorial above on how to choose sections"), at the
    developer's request. The phrase still names its tutorial, which the
    link above says in the same words, so it does not rely on position
    alone (WCAG 2.2 SC 1.3.3 Sensory Characteristics, Level A).
    """
    note = ws["A3"]
    # With the link goes the cell's own font (blue, underlined). Google
    # Sheets gives it to every part of the note that does not set its own
    # colour and underline, so the whole note looked like a link; Excel and
    # LibreOffice ignore it there.
    _remove_link(note)
    if isinstance(note.value, CellRichText):
        parts: list[str | TextBlock] = []
        for part in note.value:
            if isinstance(part, TextBlock) and part.font.u:
                font = copy(part.font)
                font.u = None
                font.color = None
                text = part.text.replace("See tutorial on", "See tutorial above on")
                part = TextBlock(font, text)
            parts.append(part)
        note.value = CellRichText(parts)
    ws.row_dimensions[3].height = _PLAN_NOTE_HEIGHT

    ws.row_dimensions[2].height = None
    for coordinate, merged, text, url in _TUTORIALS:
        if merged:
            ws.merge_cells(merged)
        cell = ws[coordinate]
        cell.value = text
        cell.hyperlink = url
        cell.font = Font(name=cell.font.name, bold=True, underline="single", color=_LINK_COLOR)
        cell.alignment = Alignment(wrap_text=True, vertical="top")


def _fill_test_plan(
    ws: Worksheet,
    places: list[_Place],
    names: dict[tuple[int, str | None], str],
) -> None:
    """One row per place: its Test name, and its URL with the clicks to reach it.

    For a page state, "URL or location" says the clicks first and the URL
    under them, the way the team writes a location reached by clicking. The
    cell links to the page. The Description column is left for the team.
    """
    for row in range(_FIRST_PLAN_ROW, _TEMPLATE_LAST_PLAN_ROW + 1):
        for col in "ABCD":
            ws[f"{col}{row}"].value = None
    for offset, where in enumerate(places):
        row = _FIRST_PLAN_ROW + offset
        _put_text(ws, f"A{row}", names[(where.page_id, where.state_key)])
        text = (
            f"After clicking {where.click_chain}\n{where.url}" if where.click_chain else where.url
        )
        _put_link(ws, f"B{row}", text, where.url)
        # The template fixes every Test Plan row at one line (17.25 points),
        # so a long page name or a click path was cut off. With no height
        # set, the app sizes the row to its wrapped text, as Findings Issues
        # rows already are. Empty rows keep the template's height.
        ws.row_dimensions[row].height = None
        # Two of the template's Test cells (A6 among them) are not set to wrap,
        # unlike the rest of the column, so a long page name ran off the cell.
        name_cell = ws[f"A{row}"]
        alignment = copy(name_cell.alignment)
        alignment.wrap_text = True
        name_cell.alignment = alignment


def _fill_info_links(wb: Workbook, links: dict[str, str]) -> int:
    """Add the Info links sheet after the template's own; return its last row.

    It is laid out like the template's Reference sheets (a title, a line
    asking people not to edit it, a header row) and borrows their styles,
    so it reads as one more reference table rather than something foreign.
    """
    ref = wb[_REFERENCE]
    ws = wb.create_sheet(_INFO_LINKS)
    ws["A1"].value = _INFO_LINKS
    ws["A1"].font = copy(ref["A1"].font)
    ws[
        "A2"
    ].value = "The Info column on Findings Issues gets its links from this list. Do not edit it."
    for coordinate, text in (("A3", "Criterion number"), ("B3", "W3C page about it")):
        ws[coordinate].value = text
        ws[coordinate].font = copy(ref["A4"].font)
        ws[coordinate].fill = copy(ref["A4"].fill)
    row = _FIRST_LINK_ROW - 1
    for row, (sc, url) in enumerate(links.items(), start=_FIRST_LINK_ROW):
        ws[f"A{row}"].value = sc
        ws[f"B{row}"].value = url
    ws.column_dimensions["A"].width = 18
    ws.column_dimensions["B"].width = 80
    return row


def _criterion_list_formula(r: int, k: int) -> str:
    """The ``k``-th criterion under Findings Issues row ``r``'s Category, else "".

    ``MATCH`` finds the Category's column in Reference row 4 and ``INDEX``
    takes the ``k``-th cell below it. ``&""`` turns an empty cell into ""
    (Excel would show 0), and ``IFERROR`` gives "" when the row has no
    Category or one Reference does not name.
    """
    criteria = f"{_REFERENCE}!$B${_FIRST_CRITERION_ROW}:$K${_LAST_CRITERION_ROW}"
    categories = f"{_REFERENCE}!$B${_CATEGORY_ROW}:$K${_CATEGORY_ROW}"
    pick = f"MATCH('{_FINDINGS}'!$D{r},{categories},0)"
    return f'=IFERROR(INDEX({criteria},{k},{pick})&"","")'


def _fill_criterion_lists(wb: Workbook, last: int) -> None:
    """Add the Criterion lists sheet: one row per Findings Issues row, same row number.

    Each row holds the criteria of that row's Category, as formulas, and
    the row's Criterion dropdown reads that fixed range. A dropdown whose
    list is itself a formula (``OFFSET``) works in Excel but shows an empty
    list in Google Sheets, which the team uses: Sheets only takes a range
    as a dropdown's list. A range of formulas works in both.
    """
    ref = wb[_REFERENCE]
    ws = wb.create_sheet(_CRITERION_LISTS)
    for coordinate, text in (
        ("A1", "Findings Issues row"),
        (
            "B1",
            "Criteria in that row's Category. The Criterion drop-down list on "
            "Findings Issues reads them from here. Do not edit.",
        ),
    ):
        ws[coordinate].value = text
        ws[coordinate].font = copy(ref["A4"].font)
        ws[coordinate].fill = copy(ref["A4"].fill)
    for r in range(_FIRST_ISSUE_ROW, last + 1):
        ws[f"A{r}"].value = r
        for k in range(1, _CRITERIA_PER_CATEGORY + 1):
            ws.cell(row=r, column=1 + k).value = _criterion_list_formula(r, k)
    ws.column_dimensions["A"].width = 18


def _set_criterion_dropdowns(ws: Worksheet, last: int) -> None:
    """Replace the template's frozen row-2 Criterion dropdown with one per row.

    Each row's list is its own row of the Criterion lists sheet, a fixed
    range, so each row needs its own dropdown. No error message, as in the
    template: a criterion Reference does not list (a WCAG 2.2 one) can still
    be typed.
    """
    ws.data_validations.dataValidation = [
        v
        for v in ws.data_validations.dataValidation
        if not all(r.min_col == r.max_col == 5 for r in v.sqref.ranges)
    ]
    end = get_column_letter(1 + _CRITERIA_PER_CATEGORY)
    for r in range(_FIRST_ISSUE_ROW, last + 1):
        ws.add_data_validation(
            DataValidation(
                type="list",
                formula1=f"'{_CRITERION_LISTS}'!$B${r}:${end}${r}",
                allow_blank=True,
                sqref=f"E{r}",
            )
        )


def _color_verified_status(ws: Worksheet, last: int) -> None:
    """Colour each Verified by a11y team cell by its choice, as the team's sheet does.

    The Google Sheet shows these choices as coloured, rounded chips. An
    .xlsx cannot hold chips or a dropdown choice's colour, so conditional
    formatting colours the whole cell instead, which Excel, LibreOffice and
    Google Sheets all show. In Google Sheets a person can still turn the
    rounded chips on (the dropdown rule's Display style, "Chip").
    """
    for value, (text, background) in _VERIFIED_COLORS.items():
        ws.conditional_formatting.add(
            f"K{_FIRST_ISSUE_ROW}:K{last}",
            CellIsRule(
                operator="equal",
                formula=[f'"{value}"'],
                # "FF": opaque. openpyxl would write "00", which an app may
                # read as transparent.
                font=Font(color=f"FF{text}"),
                fill=PatternFill(
                    fill_type="solid", start_color=f"FF{background}", end_color=f"FF{background}"
                ),
            ),
        )


def _fill_verified_choices(wb: Workbook) -> None:
    """Add the Verified choices sheet and point the Verified by a11y team dropdown at it.

    The template's dropdown lists its choices inline, separated by commas:
    ``"Not tested by UM A11y team,Not fixed, tested by UM A11y team,..."``.
    Excel and Google Sheets split an inline list at every comma, so two of
    the three choices broke in half: the list offered "Not fixed" and
    "Fixed", which match no colour rule and are not the team's words. A
    range keeps each choice whole. The dropdown keeps the template's cells
    (K2:K49) and its other settings; only its list changes.
    """
    ref = wb[_REFERENCE]
    ws = wb.create_sheet(_VERIFIED_CHOICES)
    ws["A1"].value = (
        "Choices for Verified by a11y team. That drop-down list on Findings Issues "
        "reads them from here. Do not edit."
    )
    ws["A1"].font = copy(ref["A4"].font)
    ws["A1"].fill = copy(ref["A4"].fill)
    for r, value in enumerate(_VERIFIED_COLORS, start=2):
        ws[f"A{r}"].value = value
    ws.column_dimensions["A"].width = 40
    last = 1 + len(_VERIFIED_COLORS)
    for validation in wb[_FINDINGS].data_validations.dataValidation:
        if all(r.min_col == r.max_col == 11 for r in validation.sqref.ranges):
            validation.formula1 = f"'{_VERIFIED_CHOICES}'!$A$2:$A${last}"


def _info_formula(r: int, last_link_row: int) -> str:
    """Info: "<number> Info", linked to the criterion's page in Info links."""
    number = f'LEFT($E{r},FIND(" ",$E{r}&" ")-1)'
    table = f"'{_INFO_LINKS}'!$A${_FIRST_LINK_ROW}:$B${last_link_row}"
    return f'=IFERROR(HYPERLINK(VLOOKUP({number},{table},2,FALSE),{number}&" Info"),"")'


def _impact_formula(r: int, column: int, last_impact_row: int) -> str:
    """Reference Impact's text for the row's Criterion: column 2 Most affects, 3 Impact.

    ``&""`` keeps an empty reference cell from showing as 0 in Excel.
    """
    table = f"'{_IMPACT}'!$A$1:$C${last_impact_row}"
    return f'=IF($E{r}="","",IFERROR(VLOOKUP($E{r},{table},{column},FALSE)&"",""))'


def _last_issue_row(rows: list[_Row]) -> int:
    """The last Findings Issues row: the template's own, or further for more rows."""
    return max(_TEMPLATE_LAST_ISSUE_ROW, _FIRST_ISSUE_ROW + len(rows) - 1)


def _fill_findings(
    ws: Worksheet,
    rows: list[_Row],
    ref: _Reference,
    names: dict[tuple[int, str | None], str],
    *,
    links: dict[str, str],
    last_link_row: int,
    impact_keys: set[str],
    last_impact_row: int,
) -> None:
    """Write one row per reported element, starting at row 2, with the auto-fill.

    Every row gets the Info, Impact and "Most affects" formulas, so a row
    fills in when a person picks its Criterion. A written row keeps them
    wherever they give what the export would write, so changing its
    Criterion updates it. Where they cannot (a criterion missing from Info
    links or Reference Impact, or none), the export's own text is written.
    """
    last = _last_issue_row(rows)
    # Info is a link on every row, so it looks like one on every row; the
    # template styles only F2 as a link.
    link_font = copy(ws[f"F{_FIRST_ISSUE_ROW}"].font)
    for row_number in range(_FIRST_ISSUE_ROW, last + 1):
        for col in "BCDEFGHI":
            ws[f"{col}{row_number}"].value = None
            ws[f"{col}{row_number}"].hyperlink = None
        ws[f"A{row_number}"].value = row_number - _FIRST_ISSUE_ROW + 1
        ws[f"F{row_number}"].value = _info_formula(row_number, last_link_row)
        ws[f"F{row_number}"].font = copy(link_font)
        ws[f"H{row_number}"].value = _impact_formula(row_number, 3, last_impact_row)
        ws[f"I{row_number}"].value = _impact_formula(row_number, 2, last_impact_row)
        ws[f"J{row_number}"].value = False
        ws[f"K{row_number}"].value = _NOT_TESTED_BY_TEAM
    _set_criterion_dropdowns(ws, last)
    _color_verified_status(ws, last)

    for r, item in enumerate(rows, start=_FIRST_ISSUE_ROW):
        row = item.issue
        sc = row.wcag_sc or ""
        _put_text(ws, f"B{r}", names[(item.place.page_id, item.place.state_key)])
        # The auditor's own notes, as saved; with none, what the problem is.
        # The LSA audit report's words for a criterion that WCAG 2.1 does not
        # have follow them, in a paragraph of their own, so nobody takes them
        # for the auditor's. Rejected: the Severity or Criterion cell. The
        # Summary's counts and the row's formulas look for their exact text.
        notes = item.notes.strip() or plain_text(row.title)
        _put_text(ws, f"C{r}", "\n\n".join(filter(None, (notes, issues.wcag21_short_note(row)))))
        _put_text(ws, f"D{r}", ref.category.get(sc) or _EXTRA_CATEGORY.get(sc))
        criterion = _criterion_text(row, ref)
        _put_text(ws, f"E{r}", criterion)
        if not (row.wcag_sc and row.wcag_sc in links):
            rule = _rule_link(row)
            if rule:
                _put_link(ws, f"F{r}", *rule)
            else:
                _put_text(ws, f"F{r}", None)
        ws[f"G{r}"].value = _severity(row)
        if criterion not in impact_keys:
            why = plain_text(row.why_matters) if row.why_matters else None
            _put_text(ws, f"H{r}", why)
            who = ", ".join(
                _ABILITY_GROUPS[a] for a in row.abilities_affected if a in _ABILITY_GROUPS
            )
            _put_text(ws, f"I{r}", who or None)


def _fill_summary(
    ws: Worksheet,
    scan: ExportScan,
    rows: list[_Row],
    scan_date: str,
) -> None:
    """Write the Narrative Summary cell. The template's formulas are left as they are."""
    scanned = (
        f"Axcess scanned {_plural(scan.page_count, 'page', 'pages')} of {scan.seed_url} "
        f"on {scan_date}. "
    )
    if not rows:
        _put_text(
            ws,
            "A4",
            scanned + "No problem has been confirmed yet, so Findings Issues is empty. "
            "In Axcess, open an issue type's pages in the inspector, and choose “Yes, "
            "confirm it” for each element that is a real problem.",
        )
        return
    issue_count = len({item.issue.issue_key for item in rows})
    template_rows = _TEMPLATE_LAST_ISSUE_ROW - _FIRST_ISSUE_ROW + 1
    beyond = len(rows) - template_rows
    # The template's counts stop at its last row; say so rather than let a
    # reader trust a total that leaves rows out.
    counted = (
        f"\nThe counts below include the first {template_rows} rows only. "
        f"{_plural(beyond, 'more row is', 'more rows are')} listed on Findings Issues "
        f"after row {_TEMPLATE_LAST_ISSUE_ROW}."
        if beyond > 0
        else ""
    )
    _put_text(
        ws,
        "A4",
        scanned + "A person checked its results and confirmed "
        f"{_plural(len(rows), 'element', 'elements')} with "
        f"{_plural(issue_count, 'problem', 'problems')}. Findings Issues has one row for "
        "each, with the person's issue notes. Results not checked yet, and repeats of a "
        "confirmed problem, are left out. Automated checks find only some "
        "accessibility problems, so test by hand as well.\n"
        "Severity comes from the kind of problem: Blocker when some people cannot use "
        "something at all, Critical when some people cannot tell what it is or what it "
        "means, Major when people can still use it, with difficulty. Where Axcess cannot "
        "tell which, Severity is left empty for you to choose. Confirm each severity "
        "before you share this report." + counted,
    )


def render_its_review(scan: ExportScan, *, conn: sqlite3.Connection) -> bytes:
    """Fill the U-M ITS Technical Review template from ``scan``; return .xlsx bytes.

    ``conn`` is required: the rows are the elements a person reported in the
    page inspector, matched to the issues of the same ``issues.list_issues()``
    projection the app's Issues table shows.
    """
    source = resources.files(_TEMPLATE_PACKAGE).joinpath(*_TEMPLATE_PATH)
    # rich_text keeps the template's formatted words (the bold headings and
    # tutorial links in Test Plan's notes); without it openpyxl saves them plain.
    wb = load_workbook(io.BytesIO(source.read_bytes()), rich_text=True)
    ref = _read_reference(wb)

    scan_day = _scan_date(scan)
    scan_date = _human_date(scan_day)
    rows = _collect_rows(conn, scan.id)
    places = _places(rows)
    names = _test_names(places)

    evaluated = evaluation.get_evaluation(conn, scan.id)
    _fill_coversheet(wb[_COVER], conn, scan, scan_day, evaluated, rows)
    _fix_test_plan_note(wb[_PLAN])
    _fill_test_plan(wb[_PLAN], places, names)
    links = _understanding_links()
    last_link_row = _fill_info_links(wb, links)
    impact = wb[_IMPACT]
    # The criteria the Impact and "Most affects" formulas can fill: listed
    # with both texts, spelled exactly as the Criterion cell will hold them.
    impact_keys = {
        str(text)
        for text, who, why in impact.iter_rows(min_col=1, max_col=3, values_only=True)
        if text and who and why
    }
    _fill_findings(
        wb[_FINDINGS],
        rows,
        ref,
        names,
        links=links,
        last_link_row=last_link_row,
        impact_keys=impact_keys,
        last_impact_row=impact.max_row,
    )
    _fill_criterion_lists(wb, _last_issue_row(rows))
    _fill_verified_choices(wb)
    _fill_summary(wb[_SUMMARY], scan, rows, scan_date)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
