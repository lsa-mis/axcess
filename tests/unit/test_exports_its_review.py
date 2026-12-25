"""The U-M ITS technical review: the team's own template, filled in from one scan."""

from __future__ import annotations

import io
import json
import sqlite3
from datetime import datetime
from importlib import resources
from typing import Any

import pytest
import yaml
from openpyxl import load_workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.workbook.workbook import Workbook
from support.rich_scan import dom_finding, seed_rich_reviews, seed_rich_scan
from support.xlsx_fingerprint import fingerprint_diff, fingerprint_xlsx
from test_audit_report import _scan_with_real_findings  # tests/unit on sys.path

from audit.analyzer.focus import base as focus_base
from audit.analyzer.forms import base as forms_base
from audit.analyzer.keyboard import base as keyboard_base
from audit.analyzer.responsive import base as responsive_base
from audit.analyzer.visual import base as visual_base
from audit.db import repo
from audit.exports.collector import collect_scan
from audit.exports.its_review import (
    _criterion_list_formula,
    _impact_formula,
    _info_formula,
    _issue_type,
    _severity_by_issue_type,
    render_its_review,
)
from audit.exports.lsa_report import render_lsa_report
from audit.labels import LSA_SHEET_COVER
from audit.occurrence_reviews import Decision, save_review
from audit.web import issues

_HEADERS = {
    "A": "number",
    "B": "test",
    "C": "notes",
    "D": "category",
    "E": "criterion",
    "F": "info",
    "G": "severity",
    "H": "impact",
    "I": "affects",
    "J": "vendor_ready",
    "K": "verified",
}
_SEVERITIES = {"5  Blocker", "4  Critical", "3  Major", "1  Best practice", None}


def _template() -> Workbook:
    source = resources.files("audit.exports").joinpath("templates", "its_technical_review.xlsx")
    return load_workbook(io.BytesIO(source.read_bytes()))


def _render(conn: sqlite3.Connection, scan_id: int) -> Workbook:
    out = render_its_review(collect_scan(conn, scan_id), conn=conn)
    return load_workbook(io.BytesIO(out))


def _issue_rows(wb: Workbook) -> list[dict[str, Any]]:
    ws = wb["Findings Issues"]
    rows = []
    # Every exported row has Issue notes; Severity may be left empty.
    for r in range(2, ws.max_row + 1):
        if ws[f"C{r}"].value is None:
            continue
        row = {key: ws[f"{col}{r}"].value for col, key in _HEADERS.items()}
        row["info_link"] = ws[f"F{r}"].hyperlink.target if ws[f"F{r}"].hyperlink else None
        rows.append(row)
    return rows


def _all_text(wb: Workbook) -> str:
    return "\n".join(
        str(cell.value)
        for ws in wb.worksheets
        for row in ws.iter_rows()
        for cell in row
        if cell.value is not None
    )


def _rich(conn: sqlite3.Connection) -> int:
    """The rich scan with a person's reviews (see ``seed_rich_reviews``)."""
    scan_id = seed_rich_scan(conn)
    seed_rich_reviews(conn, scan_id)
    return scan_id


def _review(
    conn: sqlite3.Connection,
    scan_id: int,
    finding_ids: list[int],
    *,
    decision: Decision | None = "report",
    notes: str = "",
) -> None:
    page_id = conn.execute(
        "SELECT page_id FROM page_a11y_findings WHERE id = ?", (finding_ids[0],)
    ).fetchone()[0]
    save_review(
        conn,
        scan_id=scan_id,
        page_id=int(page_id),
        a11y_finding_ids=finding_ids,
        page_image_ids=[],
        decision=decision,
        notes=notes,
    )


def _finding_id(conn: sqlite3.Connection, scan_id: int, target: str) -> int:
    return int(
        conn.execute(
            "SELECT id FROM page_a11y_findings WHERE scan_id = ? AND target_selector = ? "
            "ORDER BY id DESC LIMIT 1",
            (scan_id, target),
        ).fetchone()[0]
    )


def _title(conn: sqlite3.Connection, scan_id: int, issue_key: str) -> str:
    (row,) = [r for r in issues.list_issues(conn, scan_id) if r.issue_key == issue_key]
    return row.title


def _tests(wb: Workbook) -> list[tuple[str, str, str | None]]:
    """Test Plan rows: (Test, URL or location, its link)."""
    plan = wb["Test Plan"]
    return [
        (
            str(plan[f"A{r}"].value),
            str(plan[f"B{r}"].value),
            plan[f"B{r}"].hyperlink.target if plan[f"B{r}"].hyperlink else None,
        )
        for r in range(5, plan.max_row + 1)
        if plan[f"A{r}"].value
    ]


def test_keeps_the_templates_sheets_and_reference_tables(tmp_db: sqlite3.Connection) -> None:
    scan_id = seed_rich_scan(tmp_db)
    wb = _render(tmp_db, scan_id)
    template = _template()

    # The template's sheets, in order, then the drop-down lists' and auto-fill's tables.
    assert wb.sheetnames == [
        *template.sheetnames,
        "Info links",
        "Criterion lists",
        "Verified choices",
    ]
    for name in ("Reference", "Reference Impact"):
        got = [[c.value for c in row] for row in wb[name].iter_rows()]
        want = [[c.value for c in row] for row in template[name].iter_rows()]
        assert got == want, f"{name} must stay exactly as the ITS team wrote it"
    # The dropdowns still read the template's named lists.
    for name in ("Severity", "GenericTestList", "TextAlternatives"):
        assert name in wb.defined_names


def test_lists_only_the_elements_a_person_reported(tmp_db: sqlite3.Connection) -> None:
    """Confirmed ones only: repeats, those not checked yet and "not a problem" are left out."""
    scan_id = _rich(tmp_db)
    wb = _render(tmp_db, scan_id)
    rows = _issue_rows(wb)
    contrast_title = _title(tmp_db, scan_id, "axe:color-contrast")

    # Four reported elements: two contrast, one link, one image.
    assert sorted(r["notes"] for r in rows) == sorted(
        [
            "Muted grey text on white fails contrast.",
            contrast_title,  # reported without notes: what the problem is
            "The first menu link has no name.",
            "The banner's words are not in its alt text.",
        ]
    )
    assert [r["number"] for r in rows] == [1, 2, 3, 4]
    text = _all_text(wb)
    assert "Same muted text as the home page." not in text  # a repeat
    assert "nav > a:nth-child(2)" not in text  # not checked yet
    assert "Hint text for a turned off field." not in text  # not a problem


def test_nothing_that_is_not_a_problem_is_in_the_file(tmp_db: sqlite3.Connection) -> None:
    """The developer's rule, 2026-12-23: the file is the one for a report without them."""
    scan_id = _rich(tmp_db)
    # A confirmed problem that a person then takes back, and a whole issue type.
    targets = ("nav > a:nth-child(1)", "#menu-trap")
    for target in targets:
        _review(
            tmp_db,
            scan_id,
            [_finding_id(tmp_db, scan_id, target)],
            decision="not_a_problem",
            notes="It is fine.",
        )
    answered = render_its_review(collect_scan(tmp_db, scan_id), conn=tmp_db)
    book = load_workbook(io.BytesIO(answered))
    assert len(_issue_rows(book)) == 3
    assert "It is fine." not in _all_text(book)

    for target in (*targets, "label.hint"):
        tmp_db.execute(
            "DELETE FROM page_a11y_findings WHERE scan_id = ? AND target_selector = ?",
            (scan_id, target),
        )
    never_found = render_its_review(collect_scan(tmp_db, scan_id), conn=tmp_db)
    diff = fingerprint_diff(
        fingerprint_xlsx(never_found),
        fingerprint_xlsx(answered),
        labels=("never found", "not a problem"),
    )
    assert not diff, "\n".join(diff)


def _lookups(wb: Workbook) -> tuple[int, int]:
    """The last rows of the Info links and Reference Impact tables the formulas read."""
    return wb["Info links"].max_row, wb["Reference Impact"].max_row


def test_an_issue_row_uses_the_templates_own_words(tmp_db: sqlite3.Connection) -> None:
    """A written row's Info, Impact and Most affects are the auto-fill formulas.

    openpyxl cannot calculate, so this checks each formula and the table row
    it looks up; the formulas themselves were checked in LibreOffice.
    """
    scan_id = _rich(tmp_db)
    wb = _render(tmp_db, scan_id)
    links, impact_rows = _lookups(wb)
    impact = {
        a: (b, c)
        for a, b, c in _template()["Reference Impact"].iter_rows(max_col=3, values_only=True)
    }

    # The template's own spelling, with an en dash.
    criterion = "1.4.3 \u2013 Contrast (Minimum)"
    ws = wb["Findings Issues"]
    contrast = [r for r in range(2, ws.max_row + 1) if ws[f"E{r}"].value == criterion]
    assert len(contrast) == 2
    for r in contrast:
        row = {key: ws[f"{col}{r}"].value for col, key in _HEADERS.items()}
        assert row["test"] == "Home"
        assert row["category"] == "Contrast"
        assert row["severity"] == "3  Major"  # rules/its_severity.yaml
        assert row["info"] == _info_formula(r, links)
        assert row["impact"] == _impact_formula(r, 3, impact_rows)
        assert row["affects"] == _impact_formula(r, 2, impact_rows)
        assert ws[f"F{r}"].hyperlink is None  # the formula is the link
        assert row["vendor_ready"] is False
        assert row["verified"] == "Not tested by UM A11y team"
    # What those formulas find: the criterion, spelled exactly, in Reference
    # Impact, and its number in Info links with W3C's page.
    assert impact[criterion][0] and impact[criterion][1]
    info_links = dict(wb["Info links"].iter_rows(min_row=4, max_col=2, values_only=True))
    assert info_links["1.4.3"] == (
        "https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html"
    )


def test_every_row_fills_in_from_its_criterion(tmp_db: sqlite3.Connection) -> None:
    """The auto-fill the team's Google Sheets script does, as formulas and a dropdown.

    Every row to the last one written gets the Info, Impact and Most affects
    formulas, and a Criterion dropdown that reads its own row of Criterion
    lists, which lists the row's Category. A fixed range, because Google
    Sheets shows a dropdown whose list is a formula as empty.
    """
    scan_id = _rich(tmp_db)
    wb = _render(tmp_db, scan_id)
    ws = wb["Findings Issues"]
    links, impact_rows = _lookups(wb)

    for r in range(6, 50):  # blank rows, after the four written ones
        assert ws[f"E{r}"].value is None
        assert ws[f"F{r}"].value == _info_formula(r, links)
        assert ws[f"H{r}"].value == _impact_formula(r, 3, impact_rows)
        assert ws[f"I{r}"].value == _impact_formula(r, 2, impact_rows)
        # Info looks like a link on every row, as the template's row 2 does.
        # Compared as text: openpyxl's style proxies never compare equal with ==.
        assert repr(ws[f"F{r}"].font) == repr(ws["F2"].font)

    criterion_lists = {
        str(v.sqref): v
        for v in ws.data_validations.dataValidation
        if any(cells.min_col == 5 for cells in v.sqref.ranges)
    }
    # One per row; the template's frozen E2 list is replaced.
    assert sorted(criterion_lists) == sorted(f"E{r}" for r in range(2, 50))
    for r in (2, 49):
        dropdown = criterion_lists[f"E{r}"]
        assert dropdown.type == "list"
        assert dropdown.formula1 == f"'Criterion lists'!$B${r}:$M${r}"
        # A criterion Reference does not list (a WCAG 2.2 one) can still be typed.
        assert not dropdown.showErrorMessage

    lists = wb["Criterion lists"]
    assert [lists.cell(row=7, column=c).value for c in (1, 2, 13)] == [
        7,
        _criterion_list_formula(7, 1),
        _criterion_list_formula(7, 12),
    ]
    assert lists["B49"].value == _criterion_list_formula(49, 1)
    assert _criterion_list_formula(7, 3) == (
        "=IFERROR(INDEX(Reference!$B$5:$K$16,3,"
        'MATCH(\'Findings Issues\'!$D7,Reference!$B$4:$K$4,0))&"","")'
    )
    assert _info_formula(7, 58) == (
        '=IFERROR(HYPERLINK(VLOOKUP(LEFT($E7,FIND(" ",$E7&" ")-1),'
        '\'Info links\'!$A$4:$B$58,2,FALSE),LEFT($E7,FIND(" ",$E7&" ")-1)&" Info"),"")'
    )
    assert _impact_formula(7, 3, 51) == (
        '=IF($E7="","",IFERROR(VLOOKUP($E7,\'Reference Impact\'!$A$1:$C$51,3,FALSE)&"",""))'
    )

    # The categories the dropdown reads are the Category dropdown's own list,
    # and each one's criteria fit in rows 5-16, the 12 the lists hold, with no
    # gap, so a list has no blank choice between criteria.
    reference = wb["Reference"]
    for col in range(2, 12):
        filled = [reference.cell(row=r, column=col).value for r in range(5, 17)]
        count = sum(1 for value in filled if value)
        assert count and all(filled[:count]) and not any(filled[count:])


def test_rows_the_lookups_cannot_fill_keep_the_exports_text(
    tmp_db: sqlite3.Connection,
) -> None:
    """No criterion, or one Reference Impact does not list: plain values, as before."""
    scan_id = seed_rich_scan(tmp_db)
    page_id = tmp_db.execute(
        "SELECT id FROM pages WHERE scan_id = ? ORDER BY id LIMIT 1", (scan_id,)
    ).fetchone()[0]
    for target, sc, level in (("#best-practice", None, None), ("#wcag22", "2.4.11", "AA")):
        dom_finding(
            tmp_db,
            scan_id=scan_id,
            page_id=page_id,
            rule_id=f"rule{target}",
            help_text=f"Rule {target}",
            target=target,
            impact="moderate",
            wcag_sc=sc,
            wcag_level=level,
        )
        _review(tmp_db, scan_id, [_finding_id(tmp_db, scan_id, target)], notes=target)
    wb = _render(tmp_db, scan_id)
    ws = wb["Findings Issues"]
    by_notes = {ws[f"C{r}"].value: r for r in range(2, 50) if ws[f"C{r}"].value}

    best = by_notes["#best-practice"]
    assert ws[f"E{best}"].value == "No WCAG criterion (best practice)"
    assert ws[f"F{best}"].value == "Rule info"
    assert ws[f"F{best}"].hyperlink is not None
    new = by_notes["#wcag22"]
    # Info links covers WCAG 2.2, so Info is still the formula.
    assert ws[f"F{new}"].data_type == "f"
    for r in (best, new):
        for col in "HI":
            assert ws[f"{col}{r}"].data_type != "f", f"{col}{r}"


def _set_wcag_version(conn: sqlite3.Connection, scan_id: int, version: str) -> None:
    conn.execute(
        "UPDATE scans SET config_json = json_set(config_json, '$.wcag_version', ?) WHERE id = ?",
        (version, scan_id),
    )


@pytest.mark.parametrize(
    ("version", "note"),
    [("2.2", ""), ("2.1", "\n\nBest practice: WCAG 2.1 does not require 2.4.11")],
)
def test_a_criterion_new_in_wcag_22_is_no_failure_of_wcag_21(
    tmp_db: sqlite3.Connection, version: str, note: str
) -> None:
    """The row says Critical for both versions, so for 2.1 its notes say why."""
    scan_id = seed_rich_scan(tmp_db)
    _set_wcag_version(tmp_db, scan_id, version)
    page_id = tmp_db.execute("SELECT MIN(id) FROM pages").fetchone()[0]
    for target, notes in (("#under-the-bar", "The top bar covers it."), ("#under-the-chat", "")):
        dom_finding(
            tmp_db,
            scan_id=scan_id,
            page_id=page_id,
            rule_id="focus-not-obscured",
            help_text="Focused control is hidden",
            target=target,
            impact="serious",
            wcag_sc="2.4.11",
            wcag_level="AA",
            pipeline="focus",
        )
        _review(tmp_db, scan_id, [_finding_id(tmp_db, scan_id, target)], notes=notes)
    rows = _issue_rows(_render(tmp_db, scan_id))
    assert {(r["criterion"], r["severity"]) for r in rows} == {
        ("2.4.11 \u2013 Focus Not Obscured (Minimum)", "4  Critical")
    }
    # A paragraph of its own, after the person's notes or, without any, the issue's name.
    title = _title(tmp_db, scan_id, "focus:focus-not-obscured")
    assert sorted(r["notes"] for r in rows) == sorted(
        [f"The top bar covers it.{note}", f"{title}{note}"]
    )


def test_other_notes_are_the_same_for_both_wcag_versions(tmp_db: sqlite3.Connection) -> None:
    """With no such problem confirmed, a WCAG 2.1 report's notes are only the person's."""
    scan_id = _rich(tmp_db)
    notes = [r["notes"] for r in _issue_rows(_render(tmp_db, scan_id))]
    _set_wcag_version(tmp_db, scan_id, "2.1")
    assert [r["notes"] for r in _issue_rows(_render(tmp_db, scan_id))] == notes


def test_one_row_per_element(tmp_db: sqlite3.Connection) -> None:
    """Several occurrences on one element, reviewed together, are one row."""
    scan_id = seed_rich_scan(tmp_db)
    first = _finding_id(tmp_db, scan_id, "p > span.muted")
    # The same element recorded twice (same locator and markup, its own
    # element hash), which the inspector outlines once and reviews together.
    tmp_db.execute(
        "INSERT INTO page_a11y_findings (page_id, scan_id, pipeline, rule_id, wcag_sc, "
        "wcag_level, impact, help, target_selector, failure_summary, html_snippet, "
        "target_hash) SELECT page_id, scan_id, pipeline, rule_id, wcag_sc, wcag_level, "
        "impact, help, target_selector, failure_summary, html_snippet, 'second-record' "
        "FROM page_a11y_findings WHERE id = ?",
        (first,),
    )
    second = _finding_id(tmp_db, scan_id, "p > span.muted")
    assert second != first
    _review(tmp_db, scan_id, [first, second], notes="Low contrast.")

    rows = _issue_rows(_render(tmp_db, scan_id))
    assert [r["notes"] for r in rows] == ["Low contrast."]


def test_test_plan_lists_where_reported_elements_are(tmp_db: sqlite3.Connection) -> None:
    """Pages and page states with reported elements: the clicks first, the URL under."""
    scan_id = seed_rich_scan(tmp_db)
    finding = _finding_id(tmp_db, scan_id, ".details p")
    page_id = tmp_db.execute(
        "SELECT page_id FROM page_a11y_findings WHERE id = ?", (finding,)
    ).fetchone()[0]
    tmp_db.execute(
        "INSERT INTO page_dom_states (page_id, scan_id, state_key, revealed_by, path_labels, "
        "dom) VALUES (?, ?, 'click:more', 'Show more', '[\"Account\", \"Show more\"]', ?)",
        (page_id, scan_id, b"x"),
    )
    tmp_db.execute(
        "UPDATE page_a11y_findings SET revealed_state_key = 'click:more' WHERE id = ?", (finding,)
    )
    _review(tmp_db, scan_id, [finding], notes="Grey text in the opened panel.")
    _review(tmp_db, scan_id, [_finding_id(tmp_db, scan_id, "footer small")], notes="Footer.")

    wb = _render(tmp_db, scan_id)
    assert _tests(wb) == [
        ("Home", "https://example.org/", "https://example.org/"),
        (
            "About us, after clicking “Account” → “Show more”",
            "After clicking “Account” → “Show more”\nhttps://example.org/about",
            "https://example.org/about",
        ),
    ]
    plan = wb["Test Plan"]
    # Only reported places, and the Description column is the team's to write.
    assert all(plan[f"C{r}"].value is None for r in range(5, plan.max_row + 1))
    # Filled rows grow to fit their text; the template held each to one line.
    assert [plan.row_dimensions[r].height for r in (5, 6, 7)] == [None, None, 17.25]
    # ...and wrap: the template leaves A6 unwrapped.
    assert plan["A5"].alignment.wrap_text and plan["A6"].alignment.wrap_text
    rows = {r["notes"]: r["test"] for r in _issue_rows(wb)}
    assert rows == {
        "Grey text in the opened panel.": "About us, after clicking “Account” → “Show more”",
        "Footer.": "Home",
    }
    assert wb.defined_names["GenericTestList"].attr_text == "'Test Plan'!$A$5:$A$138"


def test_severity_comes_from_the_issue_type(tmp_db: sqlite3.Connection) -> None:
    """The team's levels: hard to see is Major; no name to tell what it is is Critical."""
    scan_id = _rich(tmp_db)
    rows = _issue_rows(_render(tmp_db, scan_id))

    assert rows and {r["severity"] for r in rows} <= _SEVERITIES
    severity = {r["notes"]: r["severity"] for r in rows}
    # axe rates both "serious"; the issue type decides.
    assert severity["Muted grey text on white fails contrast."] == "3  Major"
    assert severity["The first menu link has no name."] == "4  Critical"
    assert severity["The banner's words are not in its alt text."] == "4  Critical"


def test_severity_is_left_empty_when_the_list_does_not_say(tmp_db: sqlite3.Connection) -> None:
    """No guess from the impact rating: an unlisted type is the person's to choose."""
    scan_id = seed_rich_scan(tmp_db)
    # Level AAA and not on the list; axe rates it "serious".
    _review(tmp_db, scan_id, [_finding_id(tmp_db, scan_id, "p.subtle")], notes="AAA contrast.")
    _review(tmp_db, scan_id, [_finding_id(tmp_db, scan_id, "footer small")], notes="AA contrast.")

    severity = {r["notes"]: r["severity"] for r in _issue_rows(_render(tmp_db, scan_id))}
    assert severity == {"AAA contrast.": None, "AA contrast.": "3  Major"}


def test_severity_list_names_real_issue_types_once() -> None:
    """Every key in rules/its_severity.yaml is an issue type Axcess reports, in one level."""
    text = resources.files("audit").joinpath("rules", "its_severity.yaml").read_text()
    levels = yaml.safe_load(text)
    assert set(levels) == {"blocker", "critical", "major"}
    keys = [key for level in levels.values() for key in level]
    assert len(keys) == len(set(keys)), "an issue type is listed under two levels"

    catalogue = yaml.safe_load(
        resources.files("audit").joinpath("rules", "audit_report.yaml").read_text()
    )
    sections = {
        "axe": "axe_rules",
        "alfa": "alfa_rules",
        "markup": "markup_rules",
        "image": "image_findings",
        "semantic": "semantic_criteria",
    }
    browser_checks = {
        "keyboard": vars(keyboard_base),
        "forms": vars(forms_base),
        "focus": vars(focus_base),
        "responsive": vars(responsive_base),
        "visual": vars(visual_base),
    }
    for key in keys:
        check, rule = key.split(":", 1)
        if check in sections:
            assert rule in {str(k) for k in catalogue[sections[check]]}, key
        else:
            rules = {v for n, v in browser_checks[check].items() if n.startswith("RULE_")}
            assert rule in rules, key


@pytest.mark.parametrize(
    ("issue_key", "expected"),
    [
        ("alfa:sia-r14:failed", "4  Critical"),
        ("alfa:sia-r14:cant_tell", "4  Critical"),
        ("axe:color-contrast:cant_tell", "3  Major"),
        ("keyboard:keyboard-trap-stuck", "5  Blocker"),
        ("visual:visual-autoplay-audio-no-control-unclear", "5  Blocker"),
        ("semantic:2.4.4", "4  Critical"),
        ("axe:page-has-heading-one", "4  Critical"),  # best practice, listed
        ("axe:region", "4  Critical"),  # best practice, listed
        ("alfa:sia-r77:failed", "4  Critical"),  # tables
        ("axe:html-has-lang", "4  Critical"),  # language
        ("axe:link-in-text-block", "4  Critical"),
        ("alfa:sia-r69:failed", "3  Major"),  # contrast, the only Major type
        # Anything that changes what a screen reader says is Critical.
        ("axe:list", "4  Critical"),
        ("alfa:sia-r68:failed", "4  Critical"),
        ("markup:markup-styled-as-heading", "4  Critical"),
        ("image:essential_partial", "4  Critical"),
        ("image:decorative_missing", "4  Critical"),
    ],
)
def test_a_rules_outcome_does_not_change_its_severity(issue_key: str, expected: str) -> None:
    """A person confirmed each row, so "can't tell" gets the failure's level."""
    assert _severity_by_issue_type()[_issue_type(issue_key)] == expected


@pytest.mark.parametrize(
    "issue_key",
    [
        "axe:target-size",
        "visual:visual-motion-no-pause",
        "visual:visual-motion-no-pause-unclear",
        "axe:avoid-inline-spacing",
        "responsive:responsive-reflow-overflow",
    ],
)
def test_types_the_developer_left_empty_are_in_no_list(issue_key: str) -> None:
    """Seeing, pressing and motion: a person's call."""
    assert issue_key not in _severity_by_issue_type()


def test_scan_text_never_becomes_a_formula(tmp_db: sqlite3.Connection) -> None:
    scan_id = seed_rich_scan(tmp_db)
    hostile = '=HYPERLINK("https://attacker.example","Open")'
    page = repo.upsert_page(
        tmp_db,
        scan_id=scan_id,
        url_normalized="https://example.org/hostile",
        status_code=200,
        title=hostile,
        render_mode="js",
        html_hash="8" * 64,
    )
    dom_finding(
        tmp_db,
        scan_id=scan_id,
        page_id=page,
        rule_id="hostile-rule",
        help_text="Hostile page",
        target="=1+1",
        impact="minor",
        wcag_sc="1.3.1",
        wcag_level="A",
    )
    _review(tmp_db, scan_id, [_finding_id(tmp_db, scan_id, "=1+1")], notes="=2+2")
    wb = _render(tmp_db, scan_id)

    cells = [
        cell
        for ws in (wb["Test Plan"], wb["Findings Issues"])
        for row in ws.iter_rows()
        for cell in row
        if isinstance(cell.value, str) and cell.value.startswith("=")
    ]
    # The page title, as the Test and in the Test Plan, and the notes: text.
    text = [cell for cell in cells if cell.data_type != "f"]
    assert {c.value for c in text} == {hostile, "=2+2"}
    assert all(cell.data_type == "s" for cell in text)
    # The only formulas are the auto-fill's own, which hold no scan text.
    links, impact_rows = _lookups(wb)
    for cell in cells:
        if cell.data_type == "f":
            assert cell.parent.title == "Findings Issues"
            assert cell.value in {
                _info_formula(cell.row, links),
                _impact_formula(cell.row, 3, impact_rows),
                _impact_formula(cell.row, 2, impact_rows),
            }, cell.coordinate


@pytest.mark.parametrize("character", ["\x01", "\ufffe", "\uffff"])
def test_a_character_excel_cannot_hold_does_not_stop_the_file(
    tmp_db: sqlite3.Connection, character: str
) -> None:
    """One, in a page's title or address, made the whole download fail.

    openpyxl's own list has the control characters only, not U+FFFE and
    U+FFFF, which XML cannot hold either (found 2026-12-21).
    """
    scan_id = _rich(tmp_db)
    tmp_db.execute(
        "UPDATE pages SET title = 'Ho' || ? || 'me', url_normalized = url_normalized || ? "
        "WHERE scan_id = ? AND url_normalized = 'https://example.org/'",
        (character, character, scan_id),
    )
    encoded = {"\x01": "%01", "\ufffe": "%EF%BF%BE", "\uffff": "%EF%BF%BF"}[character]
    # Dropped from the text; kept in the link, or it would open another page.
    assert ("Home", "https://example.org/", f"https://example.org/{encoded}") in _tests(
        _render(tmp_db, scan_id)
    )


def _style(cell: Any) -> tuple[Any, ...]:
    return (
        repr(cell.font),
        repr(cell.fill),
        repr(cell.border),
        repr(cell.alignment),
        repr(cell.protection),
        cell.number_format,
    )


def test_template_structure_is_kept(tmp_db: sqlite3.Connection) -> None:
    """Formulas, lists, names and styles stay as supplied, except the auto-fill.

    The auto-fill replaces Findings Issues' Criterion dropdown and gives the
    Info cells F2's link font (see ``test_every_row_fills_in_from_its_criterion``),
    Test Plan's tutorial links move to row 2 (see
    ``test_test_plan_note_keeps_its_formatting_and_both_tutorial_links``),
    and Coversheet's Testing tools are no longer a link, nor look like one (see
    ``test_coversheet_says_only_what_the_scan_knows``).

    The baseline is the template after one openpyxl load and save, so the
    comparison sees what this exporter changed, not openpyxl's own rewrite.
    That rewrite only normalizes defaults (``shrinkToFit=0`` is dropped) and
    leaves out parts that are empty in the template: six blank drawings and
    an empty list of people.
    """
    scan_id = _rich(tmp_db)
    wb = _render(tmp_db, scan_id)
    buf = io.BytesIO()
    _template().save(buf)
    template = load_workbook(io.BytesIO(buf.getvalue()))

    assert {n: d.attr_text for n, d in wb.defined_names.items()} == {
        n: d.attr_text for n, d in template.defined_names.items()
    }
    for name in template.sheetnames:
        got, want = wb[name], template[name]
        # Criterion gets one list per row; Verified reads its choices from cells.
        kept = [
            (str(v.sqref), v.type, "verified" if str(v.sqref) == "K2:K49" else v.formula1)
            for v in want.data_validations.dataValidation
            if not (name == "Findings Issues" and str(v.sqref) == "E2")
        ]
        assert [
            (
                str(v.sqref),
                v.type,
                "verified"
                if v.formula1 == "'Verified choices'!$A$2:$A$4" and str(v.sqref) == "K2:K49"
                else v.formula1,
            )
            for v in got.data_validations.dataValidation
            if not (name == "Findings Issues" and str(v.sqref).startswith("E"))
        ] == kept, name
        added = {"A2:B2"} if name == "Test Plan" else set()
        assert {str(r) for r in got.merged_cells.ranges} == {
            str(r) for r in want.merged_cells.ranges
        } | added, name
        assert {k: v.width for k, v in got.column_dimensions.items()} == {
            k: v.width for k, v in want.column_dimensions.items()
        }, name
        assert got.freeze_panes == want.freeze_panes, name
        for row in want.iter_rows():
            for cell in row:
                mine = got[cell.coordinate]
                if name == "Findings Issues" and cell.column_letter == "F" and cell.row > 1:
                    assert _style(mine)[1:] == _style(cell)[1:], f"{name}!{cell.coordinate}"
                    continue
                if name == "Coversheet" and cell.coordinate == "B19":  # only its font differs
                    assert _style(mine)[1:] == _style(cell)[1:], f"{name}!{cell.coordinate}"
                    continue
                if name == "Test Plan" and cell.coordinate in {"A2", "B2", "C2", "A3"}:
                    continue  # the tutorial links, and the note no longer styled as one
                assert _style(mine) == _style(cell), f"{name}!{cell.coordinate} style"
                if cell.data_type == "f":
                    assert mine.value == cell.value, f"{name}!{cell.coordinate} formula"
    # The template's example value is kept, too.
    assert wb["Coversheet"]["B5"].value == template["Coversheet"]["B5"].value


def test_test_plan_note_keeps_its_formatting_and_both_tutorial_links(
    tmp_db: sqlite3.Connection,
) -> None:
    """The template's bold words survive, and each tutorial gets its own link.

    An .xlsx cell holds one link, so Google's download linked the whole note
    to the sections tutorial and dropped the functions one.
    """
    scan_id = seed_rich_scan(tmp_db)
    out = render_its_review(collect_scan(tmp_db, scan_id), conn=tmp_db)
    plan = load_workbook(io.BytesIO(out), rich_text=True)["Test Plan"]

    intro = plan["B1"].value
    assert isinstance(intro, CellRichText)
    bold = [p.text for p in intro if isinstance(p, TextBlock) and p.font.b]
    assert bold == ["Sections testing ", "Functions testing"]

    note = plan["A3"].value
    assert isinstance(note, CellRichText)
    assert plan["A3"].hyperlink is None
    runs = {p.text: p.font for p in note if isinstance(p, TextBlock)}
    assert runs["Sections testing:"].b and runs["Functions testing:"].b
    for phrase in (
        "See tutorial above on how to choose sections",
        "See tutorial above on how to choose functions",
    ):
        # Still bold, no longer styled as a link: the links are in row 2,
        # which the phrase now says.
        assert runs[phrase].b and not runs[phrase].u, phrase
    assert plan.row_dimensions[3].height == 150
    # Google Sheets gives the cell's font to text that sets none of its own.
    assert not plan["A3"].font.u
    assert plan["A3"].font.color.rgb == "FF000000"

    assert "A2:B2" in {str(r) for r in plan.merged_cells.ranges}
    links = {
        plan[c].value: (plan[c].hyperlink.target if plan[c].hyperlink else None)
        for c in ("A2", "C2")
    }
    assert links == {
        "See tutorial on how to choose sections": (
            "https://www.mivideo.it.umich.edu/media/t/1_qy9qpl37?st=128&ed=251"
        ),
        "See tutorial on how to choose functions": (
            "https://www.mivideo.it.umich.edu/media/t/1_qy9qpl37?st=255&ed=311"
        ),
    }
    for c in ("A2", "C2"):
        assert plan[c].font.u == "single" and plan[c].font.b


def test_verified_status_is_coloured_by_choice(tmp_db: sqlite3.Connection) -> None:
    """Grey, red and green, as the team's sheet shows them, each at 7:1 or more."""
    scan_id = _rich(tmp_db)
    wb = _render(tmp_db, scan_id)
    ws = wb["Findings Issues"]
    choices = ws.data_validations.dataValidation
    (verified,) = [v for v in choices if str(v.sqref) == "K2:K49"]

    rules = {
        rule.formula[0]: (rule.dxf.font.color.rgb, rule.dxf.fill.fgColor.rgb)
        for cf in ws.conditional_formatting
        if str(cf.sqref) == "K2:K49"
        for rule in cf.rules
    }
    assert rules == {
        '"Not tested by UM A11y team"': ("FF3C4043", "FFE8EAED"),
        '"Not fixed, tested by UM A11y team"': ("FF8A0101", "FFFFCFC9"),
        '"Fixed, tested by UM A11y team"': ("FF0A5234", "FFD4EDBC"),
    }
    # Every choice has a colour, spelled exactly. The dropdown reads the
    # choices from cells: the template's inline list split each at its comma.
    choices_listed = [rule.strip('"') for rule in rules]
    assert verified.formula1 == "'Verified choices'!$A$2:$A$4"
    assert [c.value for c in wb["Verified choices"]["A"][1:]] == choices_listed

    def luminance(rgb: str) -> float:
        channels = [int(rgb[i : i + 2], 16) / 255 for i in (2, 4, 6)]
        linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    for text, background in rules.values():
        light, dark = sorted((luminance(text), luminance(background)), reverse=True)
        assert (light + 0.05) / (dark + 0.05) >= 7


def test_summary_when_nothing_is_reported_yet(tmp_db: sqlite3.Connection) -> None:
    scan_id = seed_rich_scan(tmp_db)
    wb = _render(tmp_db, scan_id)

    assert _issue_rows(wb) == []
    assert _tests(wb) == []
    narrative = str(wb["Summary"]["A4"].value)
    assert "No problem has been confirmed yet" in narrative
    assert "choose “Yes, confirm it” for each element" in narrative


def test_summary_says_when_its_counts_miss_rows(tmp_db: sqlite3.Connection) -> None:
    scan_id = seed_rich_scan(tmp_db)
    page_id = tmp_db.execute(
        "SELECT id FROM pages WHERE scan_id = ? ORDER BY id LIMIT 1", (scan_id,)
    ).fetchone()[0]
    for n in range(50):
        dom_finding(
            tmp_db,
            scan_id=scan_id,
            page_id=page_id,
            rule_id="many-elements",
            help_text="Many elements",
            target=f"#el-{n}",
            impact="moderate",
            wcag_sc="1.3.1",
            wcag_level="A",
        )
        _review(tmp_db, scan_id, [_finding_id(tmp_db, scan_id, f"#el-{n}")], notes=f"Element {n}.")
    wb = _render(tmp_db, scan_id)
    narrative = str(wb["Summary"]["A4"].value)

    # Every reported element is still listed, past the template's last row,
    # and the auto-fill reaches the last one.
    assert len(_issue_rows(wb)) == 50
    ws = wb["Findings Issues"]
    assert ws["F51"].data_type == "f"
    assert any(str(v.sqref) == "E51" for v in ws.data_validations.dataValidation)
    assert wb["Criterion lists"]["B51"].value is not None
    assert "confirmed 50 elements with 1 problem" in narrative
    assert "The counts below include the first 48 rows only." in narrative
    assert "2 more rows are listed" in narrative
    assert "Blocker when some people cannot use something at all" in narrative


def test_coversheet_says_only_what_the_scan_knows(tmp_db: sqlite3.Connection) -> None:
    scan_id = seed_rich_scan(tmp_db)
    cover = _render(tmp_db, scan_id)["Coversheet"]

    assert cover["B3"].value == datetime(2026, 4, 22)
    # Tester(s) is the team's to fill, even when the evaluation names a reviewer.
    assert cover["B4"].value == _template()["Coversheet"]["B4"].value
    assert cover["B8"].value == "example.org"
    assert cover["B17"].value == "https://example.org/"
    assert cover["B17"].hyperlink.target == "https://example.org/"
    # A sign-in scan is not recorded as one, so Login info is the team's to fill.
    assert cover["B18"].value == _template()["Coversheet"]["B18"].value
    assert "Rule check (axe)" in cover["B19"].value
    # The form's own link on this cell opens axe DevTools, which Axcess does not use.
    assert _template()["Coversheet"]["B19"].hyperlink is not None
    assert cover["B19"].hyperlink is None
    assert not cover["B19"].font.u
    assert cover["B19"].font.color.rgb == "FF000000"


# One saved page each. A page with no title, whose code the scan did not keep,
# differs from a file only in its address.
_OPENED = {"render_mode": "js", "status_code": 200, "title": "Opened"}
_READ = {"render_mode": "static", "status_code": 200, "title": "Read"}
_READ_NO_TITLE = {**_READ, "title": None}
_FILE = {**_READ_NO_TITLE, "url_normalized": "https://example.org/photo.jpg"}
_NOT_LOADED = {"render_mode": "static", "status_code": None, "title": None}
# A sign-in scan has no other way to open a page, so it saves 'js' here too.
_NOT_LOADED_SIGNED_IN = {**_NOT_LOADED, "render_mode": "js"}


@pytest.mark.parametrize(
    ("js_eager", "alfa_pages", "pages", "how"),
    [
        pytest.param(True, 0, [_OPENED, _OPENED], ", in a Chromium browser", id="normal"),
        pytest.param(False, 0, [_READ, _READ], ", without a browser", id="fast"),
        pytest.param(
            False,
            0,
            [_READ, _OPENED, _READ],
            ", in a Chromium browser on 1 of 3 pages",
            id="fast, and one page needed scripts",
        ),
        pytest.param(
            True,
            0,
            [_OPENED, _OPENED, _READ_NO_TITLE],
            ", in a Chromium browser on 2 of 3 pages",
            id="normal, and the browser failed on one page",
        ),
        pytest.param(
            True,
            0,
            [_OPENED, _FILE, _NOT_LOADED],
            ", in a Chromium browser",
            id="normal, with a linked file and a page that did not load",
        ),
        pytest.param(True, 0, [_NOT_LOADED], "", id="no page was read"),
        pytest.param(
            True,
            0,
            [_OPENED, _NOT_LOADED_SIGNED_IN],
            ", in a Chromium browser",
            id="sign-in, and one page did not load",
        ),
        pytest.param(
            True, 0, [_NOT_LOADED_SIGNED_IN], "", id="sign-in, and its only page did not load"
        ),
        # Reports from before June 2026 do not have the setting.
        pytest.param(None, 0, [_READ], ", without a browser", id="setting not stored"),
        # Until 2026-12-07 Alfa opened such pages in a browser of its own.
        pytest.param(
            False, 2, [_READ, _READ], ", in a Chromium browser", id="fast, and Alfa opened both"
        ),
        pytest.param(
            False,
            2,
            [_READ, _READ, _READ],
            ", in a Chromium browser on 2 of 3 pages",
            id="fast, and Alfa opened two of three",
        ),
    ],
)
def test_both_excel_files_say_how_the_pages_were_opened(
    tmp_db: sqlite3.Connection,
    js_eager: bool | None,
    alfa_pages: int,
    pages: list[dict[str, Any]],
    how: str,
) -> None:
    """The pages decide, not the scan's setting, and the two files agree."""
    seed_rich_scan(tmp_db)  # another report, whose pages must not count
    config = {} if js_eager is None else {"js_eager": js_eager}
    scan_id = tmp_db.execute(
        "INSERT INTO scans (seed_url, status, page_count, config_json, alfa_pages_scanned) "
        "VALUES ('https://example.org/', 'completed', ?, ?, ?)",
        (len(pages), json.dumps(config), alfa_pages),
    ).lastrowid
    assert scan_id is not None
    for number, page in enumerate(pages):
        address = {"url_normalized": f"https://example.org/{number}"}
        repo.upsert_page(tmp_db, scan_id=scan_id, html_hash=None, **{**address, **page})
    its = _render(tmp_db, scan_id)["Coversheet"]["B19"].value
    report = render_lsa_report(collect_scan(tmp_db, scan_id), conn=tmp_db)
    lsa = load_workbook(io.BytesIO(report))[LSA_SHEET_COVER]["B15"].value
    assert its.startswith(f"Axcess automated scan, WCAG 2.2 Level AA{how}.")
    assert lsa.startswith(f"Axcess scan, WCAG 2.2 AA{how.replace('in a ', '')}\n\n")


def test_coversheet_keeps_the_prompts_a_person_must_answer(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan_with_real_findings(tmp_db)
    cover = _render(tmp_db, scan_id)["Coversheet"]
    template = _template()["Coversheet"]

    for cell in ("B4", "B9", "B10", "B11", "B12", "B13"):
        assert cover[cell].value == template[cell].value


def test_never_reads_another_scan(tmp_db: sqlite3.Connection) -> None:
    scan_a = _rich(tmp_db)
    scan_b = _rich(tmp_db)
    page = repo.upsert_page(
        tmp_db,
        scan_id=scan_b,
        url_normalized="https://example.org/only-in-b",
        status_code=200,
        title="Only in scan B",
        render_mode="js",
        html_hash="7" * 64,
    )
    dom_finding(
        tmp_db,
        scan_id=scan_b,
        page_id=page,
        rule_id="only-in-b",
        help_text="Only in scan B",
        target="#b",
        impact="critical",
        wcag_sc="1.3.1",
        wcag_level="A",
    )
    _review(tmp_db, scan_b, [_finding_id(tmp_db, scan_b, "#b")], notes="Scan B's own note.")
    wb = _render(tmp_db, scan_a)

    text = _all_text(wb)
    assert "Only in scan B" not in text
    assert "Scan B's own note." not in text
    assert len(_issue_rows(wb)) == 4


def test_renders_when_reviews_cannot_be_read(tmp_db: sqlite3.Connection) -> None:
    """A database without the review table yet still exports, with no rows."""
    scan_id = _rich(tmp_db)
    tmp_db.execute("DROP TABLE occurrence_reviews")
    wb = _render(tmp_db, scan_id)
    assert _issue_rows(wb) == []
