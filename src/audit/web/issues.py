"""Unified Issues view, one row per "issue", across both pipelines.

This is the entry point that mirrors Siteimprove's Issues table. Until
this module landed, image-of-text findings and axe-core WCAG findings
lived in their own grouped views (``/findings/grouped`` and
``/a11y/by-rule``). The right operator workflow is *one* sortable,
filterable table that says "here is every issue your site has, in
priority order", not two parallel tables in two URL prefixes.

The unifying abstraction is :class:`IssueRow`. An issue is a *kind* of
problem (one axe ``rule_id``, or one ``(classification, alt_adequacy)``
pair), many findings collapse into one row. Each row carries the data
the table needs to render: title, conformance level, success criterion,
responsibility (owner), abilities affected, occurrence count, page
count, priority score, status summary, and the deep-link to the
existing per-issue detail page (we don't rebuild the detail layer; the
unified view is a façade over the existing URLs).

What this module deliberately does NOT do:

* It does not compute findings, both ``image_findings_queries`` and
  ``a11y_queries`` already do. We compose them.
* It does not invent a "Points you can gain" score. We surface the
  raw priority/severity weight we already compute and label it
  honestly as "Priority". Faking a Siteimprove-style proprietary
  score would be misleading.
* It does not deduplicate across pipelines. An image's missing alt
  shows up in *both* axe (``image-alt``) and the image-of-text
  pipeline (different cuts of the same defect, with different
  context). Keeping them separate is honest about the dual coverage.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from functools import lru_cache
from importlib import resources
from itertools import groupby
from operator import itemgetter
from threading import Lock
from typing import Any, Literal, NamedTuple

import yaml

from audit.analyzer.alfa_evidence import humanize_target
from audit.analyzer.forms import base as forms_base
from audit.analyzer.markup import base as markup_base
from audit.analyzer.visual import base as visual_base
from audit.labels import DEFAULT_REVIEW_LANES, FINDING_TYPES, PAGE_CHECK_TYPES, FindingType
from audit.logging import get_logger
from audit.occurrence_reviews import OccurrenceReview, reviews_for_scan
from audit.wcag_version import WcagVersion, stored_wcag_version
from audit.web import a11y_queries, image_findings_queries
from audit.web.a11y_queries import AXE_CANT_TELL_SUFFIX
from audit.web.screen_reader_checks import ScreenReaderCheck, check_for

log = get_logger(__name__)

# Conformance label shown in the table's badge column.
#   A   = WCAG Level A (legal floor in most jurisdictions)
#   AA  = WCAG Level AA (the practical industry bar)
#   AAA = WCAG Level AAA (aspirational)
#   BP  = best-practice (axe-coined, no SC mapping)
ConformanceLabel = str  # one of: "A" | "AA" | "AAA" | "BP"

# Owner / responsibility taxonomy (unchanged from audit_report.yaml).
ResponsibilityLabel = str

# Abilities, what user populations this issue blocks.
AbilityLabel = str  # vision | cognition | motor | hearing

# A result is not automatically an "issue" just because a detector emitted
# it.  This three-lane model is the product's quality boundary: deterministic
# rule failures may enter the remediation worklist, ambiguous/AI-assisted
# observations must be confirmed by an expert, and non-problems stay visible
# only as informational evidence.  Keeping the lane on every row prevents UI,
# MCP, and export renderers from silently turning review leads into WCAG
# failures.
#
# ``measured`` sits between the two (2026-11-10): a browser check that
# measured the page with no model.  It is shown by default beside the rule
# checks, but it is still not a finding a report may state without a person:
# exports and export readiness treat it exactly as ``expert_review``.
ReviewLane = Literal["likely_barrier", "measured", "expert_review", "informational"]
EvidenceConfidence = Literal["high", "medium", "low"]


# The only rules that may be ``measured``.  The level is given per rule, not
# per check: ``visual`` holds both measured playback and a vision model's
# reading-order judgment, and only the first belongs here.  A rule that is
# not listed stays ``expert_review``, so a new or model-assisted rule can
# never be shown by default by accident (tests/unit/test_issue_sureness.py).
#
# Taken back out on 2026-11-12, after a live check of a real report found
# both results false: ``focus-not-obscured`` (the probe focuses with scrolling
# turned off, so the answer depends on where an earlier check left the page)
# and ``responsive-text-clipped`` (it flagged a visually hidden status line,
# 1 px on purpose).  ``responsive-text-spacing-clipped`` followed on
# 2026-11-13: it uses the same cut-off-text detector, so it shared that flaw.
# The detector was fixed on 2026-11-12 to skip text hidden on purpose, but the
# fix has not been checked on a real site.  All three stay ``expert_review``
# until the probes are shown to be right; putting them back is a decision,
# not a cleanup.
_MEASURED_RULES: frozenset[tuple[str, str]] = frozenset(
    {
        ("keyboard", "keyboard-trap-stuck"),
        ("responsive", "responsive-reflow-overflow"),
        ("focus", "focus-order-positive-tabindex"),
        # Not their "unclear" twins: there, a person must press a button first.
        ("visual", visual_base.RULE_MOTION_NO_PAUSE),
        ("visual", visual_base.RULE_AUTOPLAY_AUDIO_NO_CONTROL),
    }
)


def _alfa_criterion_name(help_text: Any) -> str | None:
    """Extract Alfa's criterion title from its stored WCAG help label."""
    text = str(help_text or "").strip()
    match = re.match(r"^WCAG\s+[\d.]+\s*:\s*(.+)$", text, flags=re.IGNORECASE)
    return match.group(1).strip() if match and match.group(1).strip() else None


def _alfa_diagnostics(findings: list[dict[str, Any]], *, limit: int = 2) -> list[str]:
    """Return concise, unique Alfa diagnostics already stored as summaries."""
    diagnostics: list[str] = []
    prefix = "The test target fails the following requirements:"
    for finding in findings:
        raw = " ".join(str(finding.get("failure_summary") or "").split())
        if raw.startswith(prefix):
            raw = raw[len(prefix) :].strip()
        raw = re.sub(r"^[-•]\s*", "", raw).strip()
        raw = re.sub(r"\s+[-•]\s+", "; ", raw)
        if raw and raw not in diagnostics:
            diagnostics.append(raw)
        if len(diagnostics) >= limit:
            break
    return diagnostics


# Effort tier → Difficulty label, in the Siteimprove vocabulary.
# Beginner is "any editor can do this in <15 min"; Expert is structural.
_EFFORT_TO_DIFFICULTY = {
    "under_15m": "Beginner",
    "under_2h": "Intermediate",
    "multi_sprint": "Advanced",
}

_RULES_FILE = "audit_report.yaml"
_RULES_PACKAGE = "audit.rules"


@dataclass(frozen=True)
class IssuePage:
    """One page affected by an issue, page-detail-table-ready.

    The detail view's "Pages with this issue" table needs:
    page id (for the in-app link), page URL (for the external link),
    page title (for the visible label), occurrence count, and a
    per-page status summary so the operator can see at a glance which
    pages are still untriaged.
    """

    page_id: int
    page_url: str
    page_title: str | None
    occurrence_count: int
    status_summary: dict[str, int]
    # Blob content hashes of the per-finding element screenshots captured
    # at scan time (empty when none were captured). The Excel export reads
    # these to embed visual evidence next to each issue.
    screenshot_hashes: tuple[str, ...] = ()
    # Beside each of ``screenshot_hashes``, in the same order, the picture
    # from before the problem showed, or None: only the form error check has
    # one (its form before the submit press; the after picture is the
    # screenshot). Same length as ``screenshot_hashes``.
    before_screenshot_hashes: tuple[str | None, ...] = ()
    # The screenshots were taken with keyboard focus on the element (Focus
    # Visible, in a scan that takes them so: alfa_states.screenshot_focused),
    # so the report says so beside them.
    screenshots_focused: bool = False
    # How many of ``occurrence_count`` a person has checked in the page
    # inspector: they answered "Is this a real problem?", with any answer
    # (``audit.occurrence_reviews``). Counted over the same
    # occurrences as ``occurrence_count``, so "3 of 19 checked" adds up.
    checked_count: int = 0


@dataclass(frozen=True)
class IssueDetail:
    """Everything the per-issue detail page needs in one trip.

    The detail page is the "page 2" the user pointed at in the
    Siteimprove screenshots: stat tiles at the top, a description card
    middle, and a sortable "Pages with this issue" table at the
    bottom. All three layers come from this single struct so the
    template / component doesn't have to fan out to multiple queries.
    """

    row: IssueRow
    pages: list[IssuePage]
    # YAML-sourced longform copy. All optional: an issue without a
    # template card degrades to "see source-data sample below" without
    # crashing.
    description: str | None
    why_matters: str | None
    fix_steps: list[str]
    verify_manual: str | None
    verify_automated: str | None
    acceptance: str | None
    help_url: str | None  # axe rule docs deep-link (None for image issues)
    # Numbered screen reader steps for each computer (Mac, Windows), when the
    # card names a shared check (rules/screen_reader_checks.yaml). They go
    # with verify_manual, which says what you should find.
    screen_reader_check: ScreenReaderCheck | None = None


@dataclass(frozen=True)
class WcagRef:
    """One more WCAG success criterion an issue type maps to.

    ``name`` is the criterion's title where Axcess knows it (the Level A and
    AA criteria in ``wcag_coverage.yaml``), else None.
    """

    sc: str
    name: str | None


def _also_wcag(wcag_scs: Any, primary: str | None) -> tuple[WcagRef, ...]:
    """The criteria after the primary one, from the stored CSV of all of them.

    One axe rule can fail more than one criterion: ``link-name`` maps to
    2.4.4 Link Purpose and 4.1.2 Name, Role, Value. The table and the issue
    page name every one; ``wcag_sc`` stays the primary for sorting, filters
    and exports.
    """
    if not primary or not wcag_scs:
        return ()
    from audit import coverage_matrix

    out: list[WcagRef] = []
    for sc in str(wcag_scs).split(","):
        sc = sc.strip()
        if not sc or sc == primary or any(ref.sc == sc for ref in out):
            continue
        criterion = coverage_matrix.by_sc(sc)
        out.append(WcagRef(sc=sc, name=criterion.name if criterion else None))
    return tuple(out)


@dataclass(frozen=True)
class IssueLocation:
    """One bounded, scan-scoped location sample for the unified table."""

    page_id: int
    page_url: str
    page_title: str | None
    target: str
    context: str | None
    evidence_url: str
    # The control that had to be operated before this markup existed. None
    # means it was present when the page loaded. Without it a reader cannot
    # reproduce the finding: the URL alone does not show a defect that only
    # appears once a menu is opened.
    revealed_by: str | None = None
    # Blob hash of the scan-time screenshot with the detected location
    # marked, when one was captured. Lets the Issues view expand the visual
    # evidence inline instead of deep-linking to the page-evidence route.
    screenshot_hash: str | None = None
    # The captured outerHTML of the flagged element, the "exact element
    # location" an inspector shows. Rendered as escaped source, never
    # executed, so it is evidence of what the markup was at scan time.
    html_snippet: str | None = None
    # For an image issue type: the image file's address as the crawler saved
    # it (canonical, so it can differ from the page's own ``src`` text). An
    # image location's ``target`` is a description ("Image occurrence 2"),
    # not an element locator, so this is what lets someone search the
    # site's code for the image. None for DOM rule locations.
    image_url: str | None = None


@dataclass(frozen=True)
class IssueRow:
    """One row in the unified Issues table.

    The schema deliberately mirrors what an operator would scan visually:
    What is wrong → How serious (Conformance) → Where it belongs (SC) →
    Who fixes it (Responsibility) → Who it blocks (Abilities) →
    How widespread (Occurrences, Pages) → How urgent (Priority) →
    What's been done (Status / Tasks).

    The trailing four fields (description, why_matters, fix_steps,
    acceptance) ride along with each row so the Issues list can
    surface the *what/why/how* inline, the operator triages without
    round-tripping through the detail page. They're optional because
    rules not in ``rules/audit_report.yaml`` produce rows with empty
    longform content; the row still renders.
    """

    pipeline: str  # "axe" | "image" | "semantic"
    issue_key: str  # e.g. `axe:<rule_id>`, `alfa:<rule_id>:<outcome>`, or `image:...`
    title: str
    conformance: ConformanceLabel
    wcag_sc: str | None
    wcag_name: str | None
    responsibility: ResponsibilityLabel
    abilities_affected: tuple[AbilityLabel, ...]
    difficulty: str  # Beginner | Intermediate | Advanced | Unknown
    occurrence_count: int
    page_count: int
    priority: float  # Same scale across both pipelines
    impact: str | None  # critical/serious/moderate/minor (or None)
    status_summary: dict[str, int]  # bucket → count, including "new"
    detail_url: str  # Where clicking the row title goes
    finding_ids: tuple[int, ...]  # Backing finding ids (for bulk-status, exports)
    review_lane: ReviewLane
    evidence_confidence: EvidenceConfidence
    evidence_summary: str
    # Occurrences that came from a deterministic failed outcome. This is
    # intentionally separate from occurrence_count, which also includes
    # Alfa cantTell and other review-only evidence.
    high_confidence_occurrence_count: int
    # Inline expansion content. Pulled from rules/audit_report.yaml so
    # the list view can answer "what/why/how" without a second request.
    description: str | None = None
    why_matters: str | None = None
    fix_steps: tuple[str, ...] = ()
    acceptance: str | None = None
    help_url: str | None = None
    # First three unique locations only. The row's occurrence_count remains
    # the authoritative total; the issue detail retains the full evidence.
    locations: tuple[IssueLocation, ...] = ()
    # The same element (equal rule, target, and markup) found again on later
    # pages, typically a shared header, menu, or dialog. The row reports each
    # element once, on the first page it was found, so the counts, statuses,
    # locations, and ``finding_ids`` above exclude these repeats. Their ids
    # and the extra pages they reached are kept here; the stored findings are
    # unchanged.
    repeat_finding_ids: tuple[int, ...] = ()
    repeat_page_count: int = 0
    # Which families of checks produced this group's evidence, in the table's
    # order (see ``audit.labels.FINDING_TYPES``). A DOM rule group can be
    # both "wcag" and "click_through": some of its occurrences were in the
    # page as it loaded, others appeared only after Click-Through operated a
    # control. The group is not split, so its key, statuses, and cross-scan
    # comparison stay what they were; ``click_through_occurrence_count`` says
    # how many of ``occurrence_count`` are the second kind.
    finding_types: tuple[FindingType, ...] = ("wcag",)
    click_through_occurrence_count: int = 0
    # Every other criterion the rule maps to, after ``wcag_sc``.
    also_wcag: tuple[WcagRef, ...] = ()


def list_issues(
    conn: sqlite3.Connection,
    scan_id: int,
    *,
    conformance: list[str] | None = None,
    responsibility: list[str] | None = None,
    abilities: list[str] | None = None,
    status: str | None = None,
    search: str | None = None,
    review_lane: str | Sequence[str] | None = None,
    finding_type: str | Sequence[str] | None = None,
    sort: str = "priority_desc",
    open_locations_first: bool = False,
    rule: tuple[str, str] | None = None,
    numbers: bool = True,
) -> list[IssueRow]:
    """Build the unified issues list with optional filters.

    Filter semantics:
      * ``conformance``, list like ``["A", "AA"]``. Empty/None = all.
      * ``responsibility``, list of owner labels. Empty/None = all.
      * ``abilities``, list of ability labels. An issue passes if it
        affects ANY of the requested abilities (OR semantics, matching
        the operator intent of "show me everything affecting Vision").
      * ``status``, single status string; an issue is included if at
        least one of its findings is in that status. Empty/None = all.
      * ``search``, case-insensitive substring match against the title, or
        the number or name of the WCAG criterion the row shows.
      * ``review_lane``, one lane or a list of lanes; an issue passes if
        it is in any of them. Empty/None = all.
      * ``finding_type``, one or a list of ``audit.labels.FINDING_TYPES``;
        an issue passes if any of its evidence is of any of those types, so
        a mixed WCAG and Click-Through group appears under both.

    Sort options:
      * ``priority_desc`` (default), barriers first, then needs-review,
        then informational; highest impact x spread first within a lane
      * ``priority_asc``
      * ``conformance``, A first, then AA, then AAA, then BP
      * ``occurrences_desc`` / ``pages_desc``

    Filters applied AFTER the query (the underlying grouping queries
    are scan-wide already; filtering in Python keeps the row-building
    logic in one place).

    ``open_locations_first`` changes only which three places each row's
    ``locations`` sample shows: places whose occurrence is still open (New,
    Reviewing, In progress) come before closed ones. The fix brief asks for
    it, so a coding agent is never shown only places that are already fixed.
    The Issues view keeps the default, the first places found.

    ``rule``, a pipeline and its rule id, builds that rule's rows only, from
    its own occurrences. What shows one issue type asks for this: a report can
    have over 100,000 occurrences, and reading them all takes seconds.
    ``image`` gives every image row, whatever the id: they are read together,
    and there are few.

    ``numbers=False`` is for a screen, which shows none of the occurrences'
    numbers: ``finding_ids`` and ``repeat_finding_ids`` may be empty, and the
    rows of ``_BY_ELEMENT`` come from the tables of migration 0060.
    """
    rules = _load_rules()

    rows: list[IssueRow] = []
    rows.extend(
        _axe_issue_rows(
            conn,
            scan_id,
            rules,
            wcag_version=_scan_wcag_version(conn, scan_id),
            open_locations_first=open_locations_first,
            rule=rule,
            groups=None if numbers else _issue_groups(conn, scan_id, rule, numbers=False),
        )
    )
    if rule is None or rule[0] == "image":
        rows.extend(
            _image_issue_rows(conn, scan_id, rules, open_locations_first=open_locations_first)
        )

    return filter_and_sort(
        rows,
        conformance=conformance,
        responsibility=responsibility,
        abilities=abilities,
        status=status,
        search=search,
        review_lane=review_lane,
        finding_type=finding_type,
        sort=sort,
    )


def without_numbers(row: IssueRow) -> dict[str, Any]:
    """The row as JSON has it, without the number of each occurrence."""
    # Taken out first: ``asdict`` copies them one by one.
    said = asdict(replace(row, finding_ids=(), repeat_finding_ids=()))
    del said["finding_ids"], said["repeat_finding_ids"]
    return said


def _matches_search(row: IssueRow, needle: str) -> bool:
    """Whether ``needle`` (lower case) is in the row's title or criterion.

    The criterion's name counts only with its number: a row that shows no
    criterion can still carry a name (an image result that is not a failure),
    and a match on words the reader cannot see would look like a mistake.
    """
    if needle in row.title.lower():
        return True
    return bool(row.wcag_sc) and needle in f"{row.wcag_sc} {row.wcag_name or ''}".lower()


def filter_and_sort(
    rows: list[IssueRow],
    *,
    conformance: list[str] | None = None,
    responsibility: list[str] | None = None,
    abilities: list[str] | None = None,
    status: str | None = None,
    search: str | None = None,
    review_lane: str | Sequence[str] | None = None,
    finding_type: str | Sequence[str] | None = None,
    sort: str = "priority_desc",
) -> list[IssueRow]:
    """Apply the Issues filters and sort to an already-built row list.

    Filter semantics are documented on :func:`list_issues`; this is the same
    pass, split out so a caller that needs both the filtered rows and
    scan-wide facet counts can build the projection once and filter twice,
    rather than running the scan-wide grouping queries for each.

    The Issues page has every row and filters them itself by the same rules
    (``filterRows`` in ``routes/Issues.tsx``), so change the two together;
    ``tests/ui/test_issue_filter_menu.py`` compares them.

    Pure: ``rows`` is not mutated, and each step returns a new list.
    """
    if conformance:
        wanted = {c.upper() for c in conformance}
        rows = [r for r in rows if r.conformance in wanted]
    if responsibility:
        wanted_r = {r.lower() for r in responsibility}
        rows = [r for r in rows if r.responsibility.lower() in wanted_r]
    if abilities:
        wanted_a = {a.lower() for a in abilities}
        rows = [r for r in rows if any(a.lower() in wanted_a for a in r.abilities_affected)]
    if status:
        rows = [r for r in rows if r.status_summary.get(status, 0) > 0]
    if search:
        needle = search.lower()
        rows = [r for r in rows if _matches_search(r, needle)]
    if review_lane:
        lanes = {review_lane} if isinstance(review_lane, str) else set(review_lane)
        rows = [r for r in rows if r.review_lane in lanes]
    if finding_type:
        types = {finding_type} if isinstance(finding_type, str) else set(finding_type)
        rows = [r for r in rows if not types.isdisjoint(r.finding_types)]

    return _sort_rows(rows, sort)


#: The words a "could not decide" title ends with, the same as an Alfa
#: cantTell issue's, so one idea has one phrase in the report.
_CANT_TELL_TITLE_SUFFIX = ", a person must decide"


def axe_rule_id(issue_key: str) -> str:
    """The axe rule id an ``axe:`` issue key names, without its outcome."""
    return issue_key.removeprefix("axe:").removesuffix(AXE_CANT_TELL_SUFFIX)


def _axe_cant_tell_card(card: dict[str, Any], fallback_title: str | None) -> dict[str, Any]:
    """An axe rule's card, reworded for occurrences axe could not decide.

    The card's "what is happening" text says the rule failed ("the contrast
    ... is too low"), which axe did not find. That text is replaced, and a
    first fix step says to check by hand before fixing. The rest of the card
    (criterion, who it affects, why it matters, how to fix) still applies.
    """
    base = str(card.get("title") or fallback_title or "Rule check (axe)")
    title = base if base.endswith(_CANT_TELL_TITLE_SUFFIX) else f"{base}{_CANT_TELL_TITLE_SUFFIX}"
    steps = [str(step) for step in card.get("fix_steps") or []]
    return {
        **card,
        "title": title,
        "what_happening": (
            "The rule check (axe) could not decide whether these elements meet the "
            "rule, so it did not report them as failures. Each occurrence says why, "
            "for example text over a background image whose colors axe cannot measure."
        ),
        "fix_steps": [
            "Check each element on the page by hand. If it meets the rule, record "
            "that it is not a problem. If it does not, fix it as the next steps say.",
            *steps,
        ],
    }


def get_issue_detail(
    conn: sqlite3.Connection,
    scan_id: int,
    issue_key: str,
    *,
    sort: str = "occurrences_desc",
) -> IssueDetail | None:
    """Load the single-issue detail view for ``issue_key``.

    ``issue_key`` shape:
      * ``axe:<rule_id>`` , e.g. ``axe:color-contrast``
      * ``axe:<rule_id>:cant_tell``, what axe could not decide ("needs review")
      * ``alfa:<rule_id>:<outcome>``, explicit ``failed`` / ``cant_tell`` subgroup
      * ``image:<classification>_<adequacy>``, e.g. ``image:essential_missing``

    Returns ``None`` if no matching IssueRow exists for this scan
    (e.g. stale URL after a rescan). Callers should 404 in that case.

    ``sort`` controls the pages-with-issue table order:
      * ``occurrences_desc`` (default), biggest contributors first
      * ``occurrences_asc``
      * ``url``                      , alphabetical by URL
      * ``status``                   , pages with un-triaged findings first

    Builds the rows of the rule that ``issue_key`` names. A caller that
    already holds the scan's issue list -- an export walking every issue, the
    API answering a list and a detail together -- must pass it to
    :func:`detail_for_row` instead, or every occurrence is read twice.
    """
    rows = list_issues(conn, scan_id, rule=_rule_of_key(issue_key))
    return detail_for_row(conn, scan_id, rows, issue_key, sort=sort)


def _rule_of_key(issue_key: str) -> tuple[str, str]:
    """The pipeline and the stored rule id that an issue key names."""
    pipeline, _, rule_id = issue_key.partition(":")
    if pipeline == "axe":
        rule_id = axe_rule_id(issue_key)
    elif pipeline == "alfa":
        rule_id, _outcome = _alfa_rule_and_outcome(issue_key)
    elif pipeline == "semantic":
        # The one pipeline whose stored rule id is the whole key.
        rule_id = issue_key
    return pipeline, rule_id


def detail_for_row(
    conn: sqlite3.Connection,
    scan_id: int,
    rows: list[IssueRow],
    issue_key: str,
    *,
    sort: str = "occurrences_desc",
) -> IssueDetail | None:
    """Build the detail view for ``issue_key`` from an already-built issue list.

    Same result as :func:`get_issue_detail`, without re-running the grouping
    queries. ``rows`` must be the unfiltered list for ``scan_id``, or all the
    rows of the rule that ``issue_key`` names: a filtered list can hide that
    row and turn a valid detail request into a 404.
    """
    row = next((r for r in rows if r.issue_key == issue_key), None)
    if row is None:
        # Compatibility for links emitted before Alfa outcome subgroups were
        # introduced. Resolve the legacy `alfa:<rule>` key only when it is
        # unambiguous. A mixed failed/cantTell rule intentionally has no
        # legacy aggregate detail: recreating it would reintroduce the unsafe
        # confidence and bulk-action boundary this split fixes.
        legacy_rule, legacy_outcome = _alfa_rule_and_outcome(issue_key)
        if issue_key.startswith("alfa:") and legacy_outcome is None:
            candidates = [
                candidate
                for candidate in rows
                if candidate.pipeline == "alfa"
                and _alfa_rule_and_outcome(candidate.issue_key)[0] == legacy_rule
            ]
            if len(candidates) == 1:
                row = candidates[0]
    if row is None:
        return None

    pages = _pages_for_issue(conn, scan_id, row)
    pages = _sort_pages(pages, sort)

    rules = _load_rules()
    meta = rule_meta_for(row, rules)

    # Help URL preference: YAML card → the row itself (the list builder
    # already resolved the per-finding URL, dequeuniversity for axe,
    # the WCAG Understanding pages for the dynamic probes).
    help_url: str | None = meta.get("help_url") or row.help_url

    # The card first; else what the row itself carries (an Alfa rule or an
    # older observation with no card has its own description and steps).
    description = meta.get("what_happening")
    if description and _is_wcag21_best_practice(row):
        description = _with_wcag21_note(description)
    return IssueDetail(
        row=row,
        pages=pages,
        # The row's own description already carries the WCAG 2.1 note.
        description=description or row.description,
        # An Alfa row's own text already joins its card with its outcome note.
        why_matters=(
            row.why_matters
            if row.pipeline == "alfa"
            else meta.get("why_matters") or row.why_matters
        ),
        fix_steps=list(meta.get("fix_steps") or row.fix_steps or []),
        verify_manual=(
            meta.get("verify_manual")
            or (
                "Review the stored Alfa evidence and manually test the mapped "
                "WCAG success criterion."
                if row.pipeline == "alfa"
                else None
            )
        ),
        verify_automated=(
            meta.get("verify_automated")
            or (
                "Run the same Alfa rule in a fresh scan and compare its source-attributed outcomes."
                if row.pipeline == "alfa"
                else None
            )
        ),
        acceptance=meta.get("acceptance") or row.acceptance,
        help_url=help_url,
        screen_reader_check=check_for(meta.get("screen_reader_check")),
    )


def rule_meta_for(row: IssueRow, rules: dict[str, Any]) -> dict[str, Any]:
    """Pick the right YAML block for this issue's pipeline + key.

    The one lookup every surface uses, the issue page and the exports, so an
    issue always resolves to the same card.
    """
    # The yaml-loaded dicts are typed as `Any` at this depth, coerce
    # via `dict(...)` so mypy sees a concrete dict[str, Any] return.
    if row.pipeline == "axe":
        rule_id = axe_rule_id(row.issue_key)
        meta = rules.get("axe_rules", {}).get(rule_id, {})
        card = dict(meta) if isinstance(meta, dict) else {}
        if row.issue_key.endswith(AXE_CANT_TELL_SUFFIX):
            return _axe_cant_tell_card(card, row.title)
        return card
    if row.pipeline == "semantic":
        # `semantic:<sc>` → look up the SC in the semantic_criteria
        # YAML block we added in Phase 9.1.
        sc = row.issue_key.removeprefix("semantic:")
        meta = rules.get("semantic_criteria", {}).get(sc, {})
        return dict(meta) if isinstance(meta, dict) else {}
    if row.pipeline == "markup":
        # One card per page code rule: two of its rules share WCAG 1.3.1 and
        # one has no criterion, so a card keyed by criterion cannot tell them
        # apart.
        return _markup_card(rules, row.issue_key.removeprefix("markup:"))
    if row.pipeline in ("keyboard", "responsive", "focus", "visual", "forms"):
        # Dynamic-probe rows are carded by SC (one YAML card covers
        # several rule_ids, e.g. all three keyboard-trap shapes).
        # Check semantic_criteria first (where 2.1.2 and the responsive
        # SCs live), then axe_rules for any author who keyed there.
        sc = row.wcag_sc or ""
        meta = rules.get("semantic_criteria", {}).get(sc, {}) or rules.get("axe_rules", {}).get(
            sc, {}
        )
        return dict(meta) if isinstance(meta, dict) else {}
    if row.pipeline == "alfa":
        # Alfa's own card, never an axe card with a colliding id.
        rule_id, _outcome = _alfa_rule_and_outcome(row.issue_key)
        return _alfa_guidance(rules, rule_id)
    image_key = row.issue_key.removeprefix("image:")
    meta = rules.get("image_findings", {}).get(image_key, {})
    return dict(meta) if isinstance(meta, dict) else {}


def what_to_fix(row: IssueRow) -> tuple[str, ...]:
    """The fix in one to three short steps, as plain text. () where none is written."""
    return tuple(rule_meta_for(row, _short_texts()).get("fix") or ())


@dataclass(frozen=True)
class IssueType:
    """What Issues says of an issue type, whichever of its occurrences you look at."""

    review_lane: ReviewLane = "expert_review"
    #: :func:`what_to_fix`, or () for a record that is not a problem to fix.
    how_to_fix: tuple[str, ...] = ()


def page_check_types(
    conn: sqlite3.Connection, scan_id: int, findings: Iterable[sqlite3.Row]
) -> dict[tuple[str, str, str], IssueType]:
    """The issue type of these occurrences, by pipeline, rule id and engine outcome.

    For the exports, which write every occurrence and must say of it what
    Issues says. That follows from the rule, so each row is built from one
    occurrence: a report can have over 100,000. Only the keyboard and visual
    checks give all theirs, which are few: the words of any one can show that
    the page was measured.
    """
    groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    for finding in findings:
        key = (finding["pipeline"], finding["rule_id"], finding["engine_outcome"])
        if key not in groups:
            groups[key] = {**finding, "outcome_group": key[2], "findings": [dict(finding)]}
        elif key[0] in ("keyboard", "visual"):
            groups[key]["findings"].append(dict(finding))
    rows = _axe_issue_rows(
        conn,
        scan_id,
        _load_rules(),
        wcag_version=_scan_wcag_version(conn, scan_id),
        groups=groups.values(),
    )
    return {key: _issue_type(row) for key, row in zip(groups, rows, strict=True)}


def image_types(conn: sqlite3.Connection, scan_id: int) -> dict[int, IssueType]:
    """The issue type of each image the image text check found, by finding id."""
    types: dict[int, IssueType] = {}
    for row in _image_issue_rows(conn, scan_id, _load_rules()):
        types.update(dict.fromkeys(row.finding_ids, _issue_type(row)))
    return types


def _issue_type(row: IssueRow) -> IssueType:
    steps = () if row.review_lane == "informational" else what_to_fix(row)
    return IssueType(row.review_lane, steps)


def _markup_card(rules: dict[str, Any], rule_id: str) -> dict[str, Any]:
    """A page code rule's card from ``markup_rules``, or {} for an unknown rule."""
    card = rules.get("markup_rules", {}).get(rule_id, {})
    return dict(card) if isinstance(card, dict) else {}


# Card fields an Alfa issue does not take: it keeps its own title and the
# criterion Alfa reported, so a card can only add guidance, never re-file it.
_ALFA_OWN_FIELDS = frozenset({"title", "wcag_sc", "wcag_name", "wcag_level", "help_url"})


def _alfa_guidance(rules: dict[str, Any], rule_id: str) -> dict[str, Any]:
    """An Alfa rule's card from ``alfa_rules``, less the fields Alfa itself sets."""
    card = rules.get("alfa_rules", {}).get(rule_id, {})
    if not isinstance(card, dict):
        return {}
    return {key: value for key, value in card.items() if key not in _ALFA_OWN_FIELDS}


def _alfa_rule_and_outcome(issue_key: str) -> tuple[str, str | None]:
    """Parse an Alfa issue key while accepting the pre-subgroup key shape."""

    value = issue_key.removeprefix("alfa:")
    rule_id, separator, outcome = value.rpartition(":")
    if separator and rule_id and outcome in {"failed", "cant_tell"}:
        return rule_id, outcome
    return value, None


def _pages_for_issue(
    conn: sqlite3.Connection,
    scan_id: int,
    row: IssueRow,
) -> list[IssuePage]:
    """One IssuePage per page that contributes a finding to this issue.

    Axe findings are page-rooted in the DB (``page_a11y_findings``); for
    those we group directly on ``page_id``. Image findings live one
    level removed (``findings`` joins to ``images`` joins to
    ``page_images`` joins to ``pages``), so the query is heavier; the
    column shape comes out the same.
    """
    if row.pipeline in PAGE_CHECK_TYPES:
        # Every DOM pipeline lives in page_a11y_findings. The row's
        # ``finding_ids`` already name exactly this issue's evidence: one
        # rule, one Alfa outcome subgroup (a failed row never absorbs
        # cantTell pages), and only the first instance of an element that
        # repeats across pages. Querying those ids keeps this table, the
        # row's counts, and its screenshots describing the same records.
        if not row.finding_ids:
            return []
        # The rule is named, and the "+" keeps SQLite from looking up each id, so
        # that all comes from idx_a11y_issue_list and not from the table.
        rows = conn.execute(
            """
            SELECT page_id, status, screenshot_hash, before_screenshot_hash
              FROM page_a11y_findings
             WHERE scan_id = ? AND pipeline = ? AND rule_id = ?
               AND +id IN (SELECT value FROM json_each(?))
             ORDER BY page_id, +id
            """,
            (scan_id, *_rule_of_key(row.issue_key), json.dumps(list(row.finding_ids))),
        ).fetchall()
    else:
        # image pipeline: list every page that has at least one
        # `page_image` row pointing at an image that has a finding
        # matching the (classification, adequacy) we're after. The
        # `IssueRow.finding_ids` we already collected does the matching
        # for us, query against those ids directly.
        if not row.finding_ids:
            return []
        placeholders = ",".join("?" for _ in row.finding_ids)
        rows = conn.execute(
            f"""
            SELECT p.id AS page_id, f.status, NULL AS screenshot_hash,
                   NULL AS before_screenshot_hash
              FROM findings f
              JOIN images i ON i.id = f.image_id
              JOIN page_images pi ON pi.image_id = i.id
              JOIN pages p ON p.id = pi.page_id
             WHERE f.id IN ({placeholders})
               AND p.scan_id = ?
             ORDER BY p.id
            """,  # noqa: S608, placeholders are int-only
            (*row.finding_ids, scan_id),
        ).fetchall()

    names = _page_names(conn, scan_id)
    checked = _checked_counts(conn, scan_id, row)
    focused = _screenshots_focused(conn, scan_id, row)
    out: list[IssuePage] = []
    for page_id, on_page in groupby(rows, key=itemgetter("page_id")):
        found = list(on_page)
        shots = [f for f in found if f["screenshot_hash"]]
        out.append(
            IssuePage(
                page_id=int(page_id),
                page_url=names[page_id][0],
                page_title=names[page_id][1],
                occurrence_count=len(found),
                status_summary=dict(Counter(f["status"] for f in found)),
                screenshot_hashes=tuple(f["screenshot_hash"] for f in shots),
                before_screenshot_hashes=tuple(f["before_screenshot_hash"] or None for f in shots),
                screenshots_focused=focused and bool(shots),
                checked_count=checked.get(int(page_id), 0),
            )
        )
    return out


def _checked_counts(conn: sqlite3.Connection, scan_id: int, row: IssueRow) -> dict[int, int]:
    """Per page, how many of this issue's occurrences a person has checked.

    The occurrences are the ones ``_pages_for_issue`` counts: the row's
    finding ids for a DOM pipeline, and each placement of the row's images
    on a page for the image pipeline (the unit the inspector reviews). A
    database whose review table is missing or out of date counts none, so
    the pages table still loads.
    """
    if not row.finding_ids:
        return {}
    ids = json.dumps(list(row.finding_ids))
    if row.pipeline == "image":
        sql = """
            SELECT pi.page_id, COUNT(*)
              FROM occurrence_reviews r
              JOIN page_images pi ON pi.id = r.page_image_id
              JOIN findings f ON f.image_id = pi.image_id AND f.scan_id = r.scan_id
             WHERE r.scan_id = ? AND r.decision IS NOT NULL
               AND f.id IN (SELECT value FROM json_each(?))
             GROUP BY pi.page_id
        """
    else:
        sql = """
            SELECT a.page_id, COUNT(*)
              FROM occurrence_reviews r
              JOIN page_a11y_findings a ON a.id = r.a11y_finding_id
             WHERE r.scan_id = ? AND r.decision IS NOT NULL
               AND a.id IN (SELECT value FROM json_each(?))
             GROUP BY a.page_id
        """
    try:
        return {int(page_id): int(n) for page_id, n in conn.execute(sql, (scan_id, ids))}
    except sqlite3.OperationalError as exc:
        log.warning("issues.checked_counts_unreadable", error=str(exc))
        return {}


def _screenshots_focused(conn: sqlite3.Connection, scan_id: int, row: IssueRow) -> bool:
    """Whether this issue's screenshots were taken with focus on the element."""
    from audit.analyzer.alfa_states import screenshot_focused

    if row.pipeline != "alfa":
        return False
    parts = row.issue_key.split(":")
    if len(parts) < 2:
        return False
    found = conn.execute("SELECT config_json FROM scans WHERE id = ?", (scan_id,)).fetchone()
    try:
        config = json.loads(found[0]) if found is not None and found[0] else {}
    except (TypeError, ValueError):
        return False
    return isinstance(config, dict) and screenshot_focused(config, row.pipeline, parts[1])


def _sort_pages(pages: list[IssuePage], sort: str) -> list[IssuePage]:
    if sort == "occurrences_asc":
        return sorted(pages, key=lambda p: p.occurrence_count)
    if sort == "url":
        return sorted(pages, key=lambda p: p.page_url.lower())
    if sort == "status":
        # "Has un-triaged" first, then by occurrence count.
        return sorted(
            pages,
            key=lambda p: (
                -(
                    p.status_summary.get("new", 0)
                    + p.status_summary.get("reviewing", 0)
                    + p.status_summary.get("in_progress", 0)
                ),
                -p.occurrence_count,
            ),
        )
    # Default: occurrences_desc.
    return sorted(pages, key=lambda p: -p.occurrence_count)


def conformance_breakdown(rows: list[IssueRow]) -> dict[str, int]:
    """Counts by conformance label, for the page-header stat tiles."""
    out = {"A": 0, "AA": 0, "AAA": 0, "BP": 0}
    for r in rows:
        out[r.conformance] = out.get(r.conformance, 0) + 1
    return out


def responsibility_breakdown(rows: list[IssueRow]) -> dict[str, int]:
    """Counts by owner, used to render filter chips with totals."""
    out: dict[str, int] = {}
    for r in rows:
        out[r.responsibility] = out.get(r.responsibility, 0) + 1
    return out


def abilities_breakdown(rows: list[IssueRow]) -> dict[str, int]:
    """Counts by abilities affected (each row contributes once per ability)."""
    out: dict[str, int] = {}
    for r in rows:
        for a in r.abilities_affected:
            out[a] = out.get(a, 0) + 1
    return out


def review_lane_breakdown(rows: list[IssueRow]) -> dict[str, int]:
    """Count evidence groups without implying every group is a barrier."""
    out = {"likely_barrier": 0, "measured": 0, "expert_review": 0, "informational": 0}
    for row in rows:
        out[row.review_lane] = out.get(row.review_lane, 0) + 1
    return out


def default_view_counts(rows: Sequence[IssueRow | IssueCount]) -> dict[str, int]:
    """What the Issues page shows when it opens, and what it leaves hidden.

    ``rows`` is the whole report.  Shown are the levels in
    ``audit.labels.DEFAULT_REVIEW_LANES``.  Since 2026-11-13 that is every
    level, so the ``hidden_*`` counts are always 0; they stay in the response
    so the interface can say what a narrower default leaves out.  The numbers
    above the table and on the Reports list come from here, so they count
    what the table shows.
    """
    shown = [row for row in rows if row.review_lane in DEFAULT_REVIEW_LANES]
    return {
        "issue_types": len(shown),
        "occurrences": sum(row.occurrence_count for row in shown),
        "hidden_issue_types": len(rows) - len(shown),
        "hidden_occurrences": sum(row.occurrence_count for row in rows)
        - sum(row.occurrence_count for row in shown),
    }


class IssueCount(NamedTuple):
    """What a count needs of one row of :func:`list_issues`."""

    pipeline: str
    issue_key: str
    review_lane: ReviewLane
    occurrence_count: int


# Each report's counts, by database file (report ids start at 1 in every one)
# and report id, with the evidence they were counted from. The report counted
# longest ago is dropped first. Keep the limit well above the number of sites a
# person has: the Reports list asks for one report of each site, every few
# seconds while a scan runs, and would count them all again each time.
_MAX_COUNTED_REPORTS = 1000
_counted_reports: dict[tuple[str, int], tuple[int, tuple[IssueCount, ...]]] = {}
_counted_reports_lock = Lock()


def issue_counts(conn: sqlite3.Connection, scan_id: int) -> tuple[IssueCount, ...]:
    """The report's issue types and their occurrences.

    Those of its images are kept until what they are made from changes; the
    others come from the tables of migration 0060.

    For the numbers beside a report: the Reports list and a site's history ask
    for many reports at once, and the whole issue list of a large one takes
    seconds. Every such number comes from here, so no two of them can differ.
    """
    key = (str(conn.execute("PRAGMA database_list").fetchone()[2]), scan_id)
    # Asked before the evidence is read: what a running scan adds meanwhile is
    # then counted the next time.
    evidence = _image_version(conn, scan_id)
    with _counted_reports_lock:
        counted = _counted_reports.get(key)
    if counted is not None and counted[0] == evidence:
        return (*_count_page_checks(conn, scan_id), *counted[1])
    # The rules, left out here, give a row its texts, not its count.
    counts = tuple(
        IssueCount(row.pipeline, row.issue_key, row.review_lane, row.occurrence_count)
        for row in _image_issue_rows(conn, scan_id, {})
    )
    with _counted_reports_lock:
        _counted_reports.pop(key, None)
        _counted_reports[key] = (evidence, counts)
        if len(_counted_reports) > _MAX_COUNTED_REPORTS:
            del _counted_reports[next(iter(_counted_reports))]
    return (*_count_page_checks(conn, scan_id), *counts)


def _count_page_checks(conn: sqlite3.Connection, scan_id: int) -> tuple[IssueCount, ...]:
    """Count the page checks' rows of :func:`list_issues` without making them.

    The order differs.
    """
    elements: dict[tuple[str, str, str | None], int] = {}
    recount: set[tuple[str, str]] = set()
    for pipeline, rule_id, outcome, again, found in conn.execute(
        "SELECT i.pipeline, i.rule_id, i.outcome, i.recount, COUNT(e.id) "
        "FROM report_issues i LEFT JOIN report_elements e ON e.issue_id = i.id "
        "WHERE i.scan_id = ? GROUP BY i.id",
        (scan_id,),
    ):
        if again:
            recount.add((pipeline, rule_id))
        elements[(pipeline, rule_id, outcome or None)] = found
    for rule in recount:
        elements = {group: found for group, found in elements.items() if group[:2] != rule}
        for group in a11y_queries.grouped_by_rule(conn, scan_id, rule=rule):
            reported, _ = _first_instances(group["findings"])
            elements[(*rule, group["outcome_group"])] = len(reported)
    # The two checks whose words say how sure Axcess is (_review_lane).
    summaries: dict[tuple[str, str, str | None], set[str | None]] = {}
    for row in conn.execute(
        "SELECT pipeline, rule_id, engine_outcome, failure_summary FROM page_a11y_findings "
        "WHERE scan_id = ? AND pipeline IN ('keyboard', 'visual')",
        (scan_id,),
    ):
        outcome = a11y_queries.outcome_group(row["pipeline"], row["engine_outcome"])
        summaries.setdefault((row["pipeline"], row["rule_id"], outcome), set()).add(
            row["failure_summary"]
        )
    return tuple(
        IssueCount(
            group[0],
            a11y_queries.issue_key(*group),
            _review_lane(*group, summaries.get(group, ())),
            found,
        )
        for group, found in elements.items()
    )


def _image_version(conn: sqlite3.Connection, scan_id: int) -> int:
    """A number that is another one once what the image counts are made from has changed.

    What Axcess knows of an image is kept once for every report that has it, so
    a later scan can move the image to another issue type in this report too. An
    image counts at every place it is shown, so its places count here too. A
    status changes no count, so it is not looked at.
    """
    images = conn.execute(
        "SELECT f.id, i.has_svg_text, a.id, CAST(a.analyzed_at AS TEXT), "
        "a.vlm_classification, a.ocr_text "
        "FROM findings f JOIN images i ON i.id = f.image_id "
        "LEFT JOIN analyses a ON a.image_id = i.id WHERE f.scan_id = ? ORDER BY f.id, a.id",
        (scan_id,),
    )
    places = conn.execute(
        "SELECT COUNT(*), MAX(pi.id) "
        "FROM page_images pi JOIN pages p ON p.id = pi.page_id WHERE p.scan_id = ?",
        (scan_id,),
    ).fetchone()
    return hash((tuple(places), *map(tuple, images)))


def review_counts(conn: sqlite3.Connection, scan_id: int, rows: list[IssueRow]) -> dict[str, int]:
    """What a person has decided about the report's occurrences so far.

    ``rows`` is the whole report. The decision is the answer to the page
    inspector's "Is this a real problem?" (:mod:`audit.occurrence_reviews`).
    ``to_report`` is what the Export panel's files list, so the panel can say
    how many there are before anyone downloads one. ``to_report`` and
    ``repeats`` count every review, those of an element's later pages
    included (``repeat_finding_ids``), as the files do. Two of the same element
    on one page count once (``ScanReviews.doubles``). ``not_checked``
    counts an element once (:func:`elements_not_checked`), and an image at
    each place it is in. Those marked "not a problem" are checked, and have
    no count of their own: the files do not mention them, so neither does
    the panel.
    """
    reviews = reviews_for_scan(conn, scan_id)
    decisions = [
        review.decision
        for review in (*reviews.findings.values(), *reviews.images.values())
        if review.id not in reviews.doubles
    ]
    elements = sum(
        _not_checked(conn, scan_id, row, reviews.findings)
        for row in rows
        if row.pipeline != "image"
    )
    images = sum(row.occurrence_count for row in rows if row.pipeline == "image") - sum(
        review.decision is not None for review in reviews.images.values()
    )
    return {
        "to_report": decisions.count("report"),
        "repeats": decisions.count("repeat"),
        "not_checked": elements + max(0, images),
    }


def _not_checked(
    conn: sqlite3.Connection,
    scan_id: int,
    row: IssueRow,
    reviews: Mapping[int, OccurrenceReview],
) -> int:
    """:func:`elements_not_checked`, also for a row that has no numbers."""
    if row.finding_ids or not row.occurrence_count:
        return elements_not_checked(conn, row, reviews)
    decided = {number: review.decision for number, review in reviews.items() if review.decision}
    firsts = conn.execute(
        "SELECT e.finding_id FROM report_elements e JOIN report_issues i ON i.id = e.issue_id "
        "WHERE e.finding_id IN (SELECT value FROM json_each(?)) "
        "AND i.scan_id = ? AND i.pipeline = ? AND i.rule_id = ? AND i.outcome = ?",
        (json.dumps(list(decided)), scan_id, *_stored_issue(row.issue_key)),
    ).fetchall()
    if any(decided[first] == "not_a_problem" for (first,) in firsts):
        # The next page with each of those elements says whether it is checked.
        rows = list_issues(conn, scan_id, rule=_rule_of_key(row.issue_key))
        whole = next(whole for whole in rows if whole.issue_key == row.issue_key)
        return elements_not_checked(conn, whole, reviews)
    return row.occurrence_count - len(firsts)


def elements_not_checked(
    conn: sqlite3.Connection, row: IssueRow, reviews: Mapping[int, OccurrenceReview]
) -> int:
    """How many of an issue type's elements nobody has checked yet.

    An element counts once, on the first page it was found, as in the table.
    Marked "not a problem" there, it is still to check on the next page it is
    on: the answer is about one page, and the element can look different on
    another.
    """
    decided = {finding_id: review.decision for finding_id, review in reviews.items()}
    not_checked = sum(decided.get(finding_id) is None for finding_id in row.finding_ids)
    rejected = {
        finding_id for finding_id in row.finding_ids if decided.get(finding_id) == "not_a_problem"
    }
    if not rejected or not row.repeat_finding_ids:
        return not_checked
    same_element: dict[tuple[str, str, str] | None, list[int]] = {}
    for found in conn.execute(
        "SELECT id, target_hash, target_selector, html_snippet FROM page_a11y_findings "
        "WHERE id IN (SELECT value FROM json_each(?)) ORDER BY page_id, id",
        (json.dumps([*rejected, *row.repeat_finding_ids]),),
    ):
        finding = {
            "target_hash": found[1],
            "target_selector": found[2],
            "html_snippet": found[3],
        }
        same_element.setdefault(_element_identity(finding), []).append(int(found[0]))
    for first, *later in same_element.values():
        if first in rejected:
            left = [decided.get(other) for other in later if decided.get(other) != "not_a_problem"]
            not_checked += bool(left) and left[0] is None
    return not_checked


def finding_type_breakdown(rows: list[IssueRow]) -> dict[str, int]:
    """Issue groups per finding type, for the Finding type filter.

    A mixed WCAG and Click-Through group counts under both, matching what
    the filter shows, so the counts can add up to more than the row total.
    """
    out: dict[str, int] = dict.fromkeys(FINDING_TYPES, 0)
    for row in rows:
        for finding_type in row.finding_types:
            out[finding_type] = out.get(finding_type, 0) + 1
    return out


def _dom_finding_types(
    pipeline: str, occurrences: int, click_through: int
) -> tuple[FindingType, ...]:
    """Finding types for one DOM-engine group (see ``IssueRow.finding_types``).

    A protected image-of-text lead is image evidence, like the public image
    pipeline, even though it is stored beside the DOM findings.
    """
    if pipeline == "protected_image":
        return ("alt_text",)
    if click_through <= 0:
        return ("wcag",)
    if click_through >= occurrences:
        return ("click_through",)
    return ("wcag", "click_through")


# --------------------------------------------------------------------------
# Per-pipeline row builders.
# --------------------------------------------------------------------------


# SC 2.4.11 Focus Not Obscured (Minimum) is new in WCAG 2.2. The focus probe
# still runs on a WCAG 2.1 scan when its switch is on, but 2.1 does not
# require the criterion, so its findings there are best practice rather than
# a WCAG failure. The stored findings keep their 2.2 level; this projection
# decides the label from the scan's recorded version.
_WCAG22_ONLY_FOCUS_SC = "2.4.11"
_WCAG21_FOCUS_NOTE = (
    "SC 2.4.11 Focus Not Obscured (Minimum) is a WCAG 2.2 criterion. This scan "
    "was audited against WCAG 2.1, which does not require it, so it is reported "
    "as best practice."
)


def _scan_wcag_version(conn: sqlite3.Connection, scan_id: int) -> WcagVersion:
    row = conn.execute("SELECT config_json FROM scans WHERE id = ?", (scan_id,)).fetchone()
    return stored_wcag_version(row["config_json"] if row is not None else None)


def _is_wcag21_best_practice(row: IssueRow) -> bool:
    """True for a 2.4.11 row that a WCAG 2.1 scan relabeled as best practice."""
    return row.wcag_sc == _WCAG22_ONLY_FOCUS_SC and row.conformance == "BP"


def wcag21_note(row: IssueRow) -> str:
    """Why this row is best practice although it names a WCAG criterion, or ""."""
    return _WCAG21_FOCUS_NOTE if _is_wcag21_best_practice(row) else ""


def wcag21_short_note(row: IssueRow) -> str:
    """:func:`wcag21_note` in a few words, for a row of an Excel file, or "".

    The row names the criterion and can say Critical, so without the reason
    it reads as a failure of the version the scan checked.
    """
    if not _is_wcag21_best_practice(row):
        return ""
    return f"Best practice: WCAG 2.1 does not require {row.wcag_sc}"


def _with_wcag21_note(text: str | None) -> str:
    return f"{text} {_WCAG21_FOCUS_NOTE}" if text else _WCAG21_FOCUS_NOTE


def nothing_to_fix(conn: sqlite3.Connection, scan_id: int, pipeline: str, rule_id: str) -> bool:
    """Whether a rule's row in this report is only a record (``informational``).

    The page inspector asks this for every rule on a page, so it must not read
    the occurrences of a rule that has thousands. Three pipelines can have such
    a row: the page code check, whose rules say so themselves, and the keyboard
    and motion checks, for what they recorded before they could measure the
    problem. Those two have few occurrences, so their row is built and asked.
    """
    if pipeline == "markup":
        markup_rule = markup_base.rule_for(rule_id)
        return markup_rule is not None and markup_rule.review_lane == "informational"
    return pipeline in {"keyboard", "visual"} and any(
        row.review_lane == "informational"
        for row in list_issues(conn, scan_id, rule=(pipeline, rule_id))
    )


#: The checks whose groups :func:`_groups_by_element` makes: a row of theirs
#: needs no words of each occurrence. They find nearly all there is to find.
#: shortcut: Alfa's rows are made from every occurrence's evidence, so a report
#: with very many Alfa occurrences is still slow; store its diagnostics then.
_BY_ELEMENT = ("axe", "markup")


def _page_names(conn: sqlite3.Connection, scan_id: int) -> dict[int, tuple[str, str | None]]:
    """Each page's address and title, by page id, in the order of the addresses.

    From idx_pages_names (migration 0059). A join by page id reads the table,
    where each page lies with its saved code.
    """
    return {
        int(row["id"]): (str(row["url_normalized"]), row["title"])
        for row in conn.execute(
            "SELECT id, url_normalized, title FROM pages WHERE scan_id = ? ORDER BY url_normalized",
            (scan_id,),
        )
    }


class _Counted(NamedTuple):
    """What a row says of its occurrences, each element once."""

    occurrences: int
    pages: int
    #: Pages that have only repeats of elements first found on another page.
    repeat_pages: int
    click_through: int
    statuses: dict[str, int]


_COUNT_STATUSES = ", ".join(f"SUM(e.status = '{s}') AS {s}" for s in a11y_queries.STATUSES)
_COUNT_ELEMENTS = f"""
    SELECT i.id, i.pipeline, i.rule_id, i.outcome, i.first_url, i.first_finding_id, i.recount,
           COUNT(*) AS occurrences, SUM(e.revealed) AS click_through,
           {_COUNT_STATUSES}
      FROM report_issues i JOIN report_elements e ON e.issue_id = i.id
     WHERE i.scan_id = ? GROUP BY i.id
"""  # noqa: S608, fixed statuses


def _counted_groups(conn: sqlite3.Connection, scan_id: int) -> list[dict[str, Any]]:
    """The groups of :func:`_groups_by_element` as numbers, from migration 0060's tables."""
    groups: list[tuple[tuple[str, str, str, int], dict[str, Any]]] = []
    recount: set[tuple[str, str]] = set()
    pages = {
        row[0]: (row[1], row[2])
        for row in conn.execute(
            "SELECT p.issue_id, SUM(p.elements > 0), SUM(p.elements = 0) FROM report_issue_pages p "
            "JOIN report_issues i ON i.id = p.issue_id WHERE i.scan_id = ? GROUP BY p.issue_id",
            (scan_id,),
        )
    }
    for issue in conn.execute(_COUNT_ELEMENTS, (scan_id,)).fetchall():
        rule = (issue["pipeline"], issue["rule_id"])
        if rule[0] not in _BY_ELEMENT:
            continue
        if issue["recount"]:
            recount.add(rule)
            continue
        said = conn.execute(
            "SELECT impact, help, help_url, wcag_sc, wcag_scs, wcag_level "
            "FROM page_a11y_findings WHERE id = ?",
            (issue["first_finding_id"],),
        ).fetchone()
        group = {
            **dict(said),
            "pipeline": rule[0],
            "rule_id": rule[1],
            "outcome_group": issue["outcome"] or None,
            "page_count": sum(pages[issue["id"]]),
            "counted": _Counted(
                issue["occurrences"],
                *pages[issue["id"]],
                issue["click_through"],
                {status: issue[status] for status in a11y_queries.STATUSES},
            ),
            "samples": _first_elements(conn, scan_id, issue["id"]),
        }
        groups.append(((*rule, issue["first_url"], issue["first_finding_id"]), group))
    # A rule can have two issue types, and one of them only may need it.
    kept = [
        group
        for _, group in sorted(groups, key=itemgetter(0))
        if (group["pipeline"], group["rule_id"]) not in recount
    ]
    for rule in sorted(recount):
        kept += _groups_by_element(conn, scan_id, rule)
    return sorted(kept, key=itemgetter("pipeline", "rule_id"))


def _first_elements(
    conn: sqlite3.Connection, scan_id: int, issue_id: int
) -> Iterator[dict[str, Any]]:
    """An issue type's elements by page address, read one by one: a row shows three."""
    for row in conn.execute(
        "SELECT f.id, f.page_id, f.target_selector, f.html_snippet, f.revealed_by, "
        "f.failure_summary, f.screenshot_hash, e.page_url, "
        # From idx_pages_names, not from the table, which has the page's saved code.
        "(SELECT title FROM pages WHERE scan_id = ? AND url_normalized = e.page_url) AS page_title "
        "FROM report_elements e CROSS JOIN page_a11y_findings f ON f.id = e.finding_id "
        "WHERE e.issue_id = ? ORDER BY e.page_url, e.finding_id",
        (scan_id, issue_id),
    ):
        yield dict(row)


def _stored_issue(issue_key: str) -> tuple[str, str, str]:
    """The check, rule and outcome that ``report_issues`` has for an issue type."""
    pipeline, rule_id = _rule_of_key(issue_key)
    return pipeline, rule_id, issue_key.removeprefix(f"{pipeline}:{rule_id}").removeprefix(":")


def _groups_by_element(
    conn: sqlite3.Connection, scan_id: int, rule: tuple[str, str] | None
) -> list[dict[str, Any]]:
    """The groups of ``a11y_queries.grouped_by_rule`` for ``_BY_ELEMENT``, each element once.

    A site's header fails on every page: in one report, 869,672 occurrences
    were 56,825 elements, and all of them did not fit in memory. So a group has
    ``reported``, the first occurrence of each element (see
    :func:`_first_instances`), and of its repeats only ``repeat_ids`` and
    ``repeat_pages``. An occurrence has what idx_a11y_issue_list (migration
    0059) holds, and its page's address. Reading one more column would read
    every row of the table.
    """
    # In the order of grouped_by_rule: by address.
    names = _page_names(conn, scan_id)
    pages = list(names)
    place = {page_id: number for number, page_id in enumerate(pages)}
    found = conn.cursor()
    found.row_factory = None
    # In page order, so the first one met of an element is the first page's. One
    # page has a rule and a target only once (the table's UNIQUE).
    found.execute(
        "SELECT pipeline, rule_id, engine_outcome, target_hash, target_selector, "
        "COALESCE(html_snippet, ''), id, page_id, status, revealed_by "
        "FROM page_a11y_findings WHERE scan_id = ? AND "
        + ("pipeline IN (?, ?)" if rule is None else "pipeline = ? AND rule_id = ?")
        + " ORDER BY pipeline, rule_id, page_id",
        (scan_id, *(rule or _BY_ELEMENT)),
    )
    groups: dict[tuple[str, str, str | None], dict[str, Any]] = {}
    seen: dict[tuple[str, ...], bool] = {}
    for pipeline, rule_id, outcome, target_hash, selector, snippet, *rest in found:
        finding_id, page_id, status, revealed_by = rest
        key = (pipeline, rule_id, a11y_queries.outcome_group(pipeline, outcome))
        group = groups.get(key)
        if group is None:
            group = groups[key] = {"reported": [], "repeats": []}
        element = (pipeline, rule_id, outcome, target_hash, selector, snippet)
        if seen.get(element):
            group["repeats"].append((place[page_id], finding_id))
            continue
        finding = {
            "id": finding_id,
            "page_id": page_id,
            "page_url": names[page_id][0],
            "page_title": names[page_id][1],
            "engine_outcome": outcome,
            "status": status,
            "target_hash": target_hash,
            "target_selector": selector,
            "html_snippet": snippet,
            "revealed_by": revealed_by,
        }
        if element not in seen:
            seen[element] = _element_identity(finding) is not None
        group["reported"].append((place[page_id], finding_id, finding))

    out: list[tuple[tuple[str, str, int, int], dict[str, Any]]] = []
    for (pipeline, rule_id, outcome_group), group in groups.items():
        reported, repeats = sorted(group["reported"], key=itemgetter(0, 1)), group["repeats"]
        repeats.sort()
        repeat_pages = {pages[number] for number, _ in repeats}
        # What a group says of its rule is what its first occurrence says.
        first = min([reported[0][:2], *repeats[:1]])
        said = conn.execute(
            "SELECT impact, help, help_url, wcag_sc, wcag_scs, wcag_level "
            "FROM page_a11y_findings WHERE id = ?",
            (first[1],),
        ).fetchone()
        out.append(
            (
                (pipeline, rule_id, *first),
                {
                    **dict(said),
                    "pipeline": pipeline,
                    "rule_id": rule_id,
                    "outcome_group": outcome_group,
                    "status_breakdown": dict.fromkeys(a11y_queries.STATUSES, 0),
                    "page_count": len(repeat_pages | {f["page_id"] for *_, f in reported}),
                    "reported": [finding for *_, finding in reported],
                    "repeat_ids": tuple(finding_id for _, finding_id in repeats),
                    "repeat_pages": repeat_pages,
                },
            )
        )
    return [group for _, group in sorted(out, key=itemgetter(0))]


def _issue_groups(
    conn: sqlite3.Connection,
    scan_id: int,
    rule: tuple[str, str] | None,
    *,
    numbers: bool = True,
) -> list[dict[str, Any]]:
    """Every group of the report, or those of one rule, worst first."""
    groups: list[dict[str, Any]] = []
    if rule is None and not numbers:
        groups += _counted_groups(conn, scan_id)
    elif rule is None or rule[0] in _BY_ELEMENT:
        groups += _groups_by_element(conn, scan_id, rule)
    if rule is None or rule[0] not in _BY_ELEMENT:
        others = [check for check in PAGE_CHECK_TYPES if check not in _BY_ELEMENT]
        groups += a11y_queries.grouped_by_rule(conn, scan_id, rule=rule, pipelines=others)
    return a11y_queries.worst_first(groups)


def _axe_issue_rows(
    conn: sqlite3.Connection,
    scan_id: int,
    rules: dict[str, Any],
    *,
    wcag_version: WcagVersion,
    groups: Iterable[dict[str, Any]] | None = None,
    open_locations_first: bool = False,
    rule: tuple[str, str] | None = None,
) -> list[IssueRow]:
    """One row per ``rule_id`` group from the page_a11y_findings table.

    ``pipeline`` is part of the group identity. This matters for a combined
    axe+Alfa run: similar rules remain separate evidence groups rather than
    becoming an unsupported claim that two engines saw one same result.

    ``groups`` is for a caller that has read the occurrences already. A check
    whose rows depend on the words of its occurrences needs all of them there:
    :func:`page_check_types` names those checks.
    """
    if groups is None:
        groups = _issue_groups(conn, scan_id, rule)
    out: list[IssueRow] = []
    axe_rules_meta = rules.get("axe_rules", {})
    semantic_meta = rules.get("semantic_criteria", {})
    for g in groups:
        raw_rule_id = str(g["rule_id"])
        pipeline = str(g.get("pipeline") or "axe")
        # Of a group from _groups_by_element there are none: its rows need no words.
        finding_rows = list(g.get("findings", []))
        reported: list[dict[str, Any]] = []
        repeat_ids: tuple[int, ...] = ()
        repeat_pages: set[int] = set()
        if "reported" in g:
            reported, repeat_ids, repeat_pages = g["reported"], g["repeat_ids"], g["repeat_pages"]
        elif "counted" not in g:
            reported, repeats = _first_instances(finding_rows)
            repeat_ids = tuple(int(f["id"]) for f in repeats)
            repeat_pages = {int(f["page_id"]) for f in repeats}
        reported_pages = {int(f["page_id"]) for f in reported}
        reported_statuses = dict.fromkeys(g.get("status_breakdown") or {}, 0)
        for finding in reported:
            status = str(finding["status"])
            reported_statuses[status] = reported_statuses.get(status, 0) + 1
        counted = g.get("counted") or _Counted(
            len(reported),
            len(reported_pages),
            len(repeat_pages - reported_pages),
            # ``revealed_by`` names the control Click-Through had to operate;
            # NULL means the element was there when the page loaded.
            sum(1 for f in reported if f.get("revealed_by")),
            reported_statuses,
        )
        samples = g.get("samples", reported)
        outcome_group = g.get("outcome_group")
        issue_key = a11y_queries.issue_key(pipeline, raw_rule_id, outcome_group)
        review_lane = _review_lane(
            pipeline, raw_rule_id, outcome_group, (f.get("failure_summary") for f in finding_rows)
        )
        # The only rows of these two checks that are kept as a record.
        legacy_keyboard_observation = pipeline == "keyboard" and review_lane == "informational"
        legacy_visual_motion_observation = pipeline == "visual" and review_lane == "informational"
        if pipeline == "semantic":
            sc = raw_rule_id.removeprefix("semantic:")
            meta = semantic_meta.get(sc, {})
        elif pipeline == "alfa":
            # Alfa/ACT metadata is source-specific. Never borrow an axe card
            # merely because a third-party rule id happens to collide; an
            # Alfa rule has its own card, for guidance only.
            meta = _alfa_guidance(rules, raw_rule_id)
        elif pipeline == "markup":
            meta = _markup_card(rules, raw_rule_id)
        else:
            meta = axe_rules_meta.get(raw_rule_id, {})
            # A browser check's card is keyed by its criterion. An axe rule
            # with no card of its own borrows nothing: another criterion's
            # card is about a different check (the AI review's 3.3.2 card,
            # say) and would misdescribe the rule check (axe).
            if not meta and pipeline in ("keyboard", "responsive", "focus", "visual", "forms"):
                sc_from_db = g.get("wcag_sc")
                if sc_from_db:
                    meta = axe_rules_meta.get(sc_from_db, {}) or semantic_meta.get(sc_from_db, {})
        if legacy_keyboard_observation or legacy_visual_motion_observation:
            # Earlier probe versions inferred SC 2.1.2 from one-way focus,
            # Escape behavior, or iframe naming. Preserve that immutable scan
            # evidence, but do not present it as an actionable conformance lead.
            meta = {}
        wcag_sc = meta.get("wcag_sc") or g.get("wcag_sc")
        wcag_level = meta.get("wcag_level") or g.get("wcag_level")
        conformance = _conformance_label(wcag_level)
        impact = g.get("impact")
        if legacy_keyboard_observation:
            wcag_sc = None
            wcag_level = None
            conformance = "BP"
            impact = "minor"
        if legacy_visual_motion_observation:
            wcag_sc = None
            wcag_level = None
            conformance = "BP"
            impact = "minor"
        wcag21_best_practice = wcag_version == "2.1" and wcag_sc == _WCAG22_ONLY_FOCUS_SC
        if wcag21_best_practice:
            conformance = "BP"
        alfa_failed = sum(1 for f in reported if (f.get("engine_outcome") or "failed") == "failed")
        alfa_cant_tell = sum(1 for f in reported if f.get("engine_outcome") == "cant_tell")
        alfa_description: str | None = None
        alfa_why_matters: str | None = None
        alfa_fix_steps: tuple[str, ...] = ()
        evidence_confidence: EvidenceConfidence = "medium"
        evidence_summary = "A check found this, but a person must confirm it on the page."
        # A title that wins over the guidance card's, which is chosen by WCAG
        # criterion and so cannot tell two rules of one criterion apart.
        own_title: str | None = None
        high_confidence_occurrences = 0
        if pipeline == "semantic":
            sc = raw_rule_id.removeprefix("semantic:")
            default_title = f"WCAG SC {sc} (LLM-detected)"
            evidence_summary = (
                "The AI review (a language model on this computer) judged this. "
                "Check it on the page before you report it."
            )
        elif pipeline == "protected_image":
            default_title = "Protected image-of-text review lead"
            alfa_description = (
                "The helper app found text in an image on a signed-in page. It read the "
                "image in memory and kept neither the image nor its text, so check the "
                "page yourself to decide whether the words in the image matter."
            )
            alfa_why_matters = (
                "This is a lead from the image text check, not a WCAG decision. Find the "
                "image's text alternative and the WCAG criterion that applies by hand."
            )
            alfa_fix_steps = (
                "Open the signed-in page again in the helper app.",
                "Decide whether the words in the image matter, and what text could say the same.",
                (
                    "If they matter, fix it like any other issue; if not, record that it "
                    "is not a problem."
                ),
            )
            evidence_summary = (
                "The image text check, run on this computer, found text in an image. "
                "Axcess made no WCAG decision about it."
            )
        elif pipeline == "keyboard":
            if legacy_keyboard_observation:
                default_title = "Legacy keyboard observation, not a confirmed trap"
                evidence_confidence = "low"
                evidence_summary = (
                    "An older keyboard check used a test that cannot show a keyboard trap "
                    "(WCAG 2.1.2). It is kept as a record. Do not report it as a barrier "
                    "unless you find the trap by hand."
                )
                alfa_description = (
                    "An older keyboard check recorded this before it learned to press "
                    "both Tab and Shift+Tab. What it saw may be focus moving as usual, a "
                    "dialog, or focus moving inside a frame it could not look into."
                )
                alfa_why_matters = (
                    "Axcess keeps the scan's record as it was, but an older test that could "
                    "not show a trap must not add to the list of things to fix or to a WCAG report."
                )
                alfa_fix_steps = (
                    "Do not fix anything based on this record alone.",
                    (
                        "Test the component by hand with Tab, Shift+Tab, and any exit key "
                        "the page names."
                    ),
                    "Scan again to measure leaving the component in both directions.",
                )
            else:
                default_title = "Keyboard exit blocked in both directions"
                evidence_summary = (
                    "Pressing Tab and pressing Shift+Tab both left focus on the same element. "
                    "Check by hand whether another key, such as Escape, moves focus out."
                )
        elif pipeline == "responsive":
            default_title = f"Responsive failure: {raw_rule_id}"
            evidence_summary = (
                "Found by measuring the page's layout in a browser. Check it by hand at "
                "320 pixels wide, at 200% zoom, and with wider text spacing."
            )
        elif pipeline == "focus":
            default_title = f"Focus not visible: {raw_rule_id}"
            evidence_summary = (
                "Found by moving keyboard focus through the page in a browser. Check it "
                "by hand, including after you open menus and dialogs."
            )
        elif pipeline == "forms":
            default_title = forms_base.TITLE_NOT_DESCRIBED
            evidence_summary = (
                "Found by pressing the form's submit button once, with nothing typed, while "
                "Axcess stopped the form from being sent. Check by hand that each error "
                "names its field in text."
            )
            # How sure (the developer's decision, 2026-11-05;
            # docs/internal/form-error-check.md): a clear failure is Mostly sure,
            # one with an undecided sign Not sure. The old rule, from reports made
            # before the split, keeps Not sure, so an old report reads as it did.
            if raw_rule_id == forms_base.RULE_CLEAR:
                evidence_confidence = "high"
                high_confidence_occurrences = counted.occurrences
                evidence_summary = (
                    "Found by pressing the form's submit button once, with nothing typed. The "
                    "form marked a field in error, or showed a general error message, and no "
                    "text names the field and says what is wrong. Check it on the page."
                )
            elif raw_rule_id == forms_base.RULE_UNCLEAR:
                own_title = forms_base.TITLE_UNCLEAR
                evidence_summary = (
                    "Found by pressing the form's submit button once, with nothing typed. The "
                    "page did something an expert has yet to decide counts as describing the "
                    "error, such as a 'Required' hint turning red or text only screen readers "
                    "get. A person checks it."
                )
        elif pipeline == "markup":
            # How sure, and what the evidence is, come from the rule itself
            # (``audit.analyzer.markup.base.RULES``), so each rule decides its
            # own lane in one place. A rule this version does not know keeps
            # the cautious default: Not sure.
            markup_rule = markup_base.rule_for(raw_rule_id)
            default_title = markup_rule.title if markup_rule else f"Page code: {raw_rule_id}"
            evidence_summary = (
                "The page code check found this by reading the page code (DOM). "
                "Check it on the page."
            )
            if markup_rule is not None:
                evidence_confidence = markup_rule.evidence_confidence
                evidence_summary = markup_rule.evidence_summary
                if review_lane == "likely_barrier":
                    high_confidence_occurrences = counted.occurrences
        elif pipeline == "visual":
            if legacy_visual_motion_observation:
                default_title = "Legacy autoplay markup observation, playback not verified"
                evidence_confidence = "low"
                evidence_summary = (
                    "An older motion check saw code that starts media on its own, but did not "
                    "measure whether it played, or for how long WCAG allows. It is kept as a "
                    "record. Do not report it as a barrier unless you see it play by hand."
                )
                alfa_description = (
                    "An older motion check recorded this before it measured playback. A "
                    "video or sound file that is missing or blocked can carry the autoplay "
                    "setting and never play or move."
                )
                alfa_why_matters = (
                    "The page code alone cannot show a WCAG 1.4.2 or 2.2.2 failure. An older "
                    "record like this must not add to the list of things to fix."
                )
                alfa_fix_steps = (
                    "Do not fix anything based on this record alone.",
                    "Check by hand that the media starts on its own and keeps playing.",
                    "Scan again with Check motion and animation turned on to measure playback.",
                )
            elif raw_rule_id in visual_base.UNCLEAR_TITLES:
                own_title = visual_base.UNCLEAR_TITLES[raw_rule_id]
                evidence_summary = (
                    "It was measured playing. Axcess could not tell whether a control on the "
                    "page stops it, or whether it starts when nobody asks for it. Each "
                    "occurrence says which, and what a person does to find out."
                )
            elif raw_rule_id == visual_base.RULE_AUTOPLAY_AUDIO_NO_CONTROL:
                default_title = "Automatically playing audio may lack a usable control"
                evidence_summary = (
                    "Sound played on its own, and Axcess found no control to pause or stop it. "
                    "Check by hand for a control Axcess could not see."
                )
            elif raw_rule_id == visual_base.RULE_MOTION_NO_PAUSE:
                default_title = "Moving content may lack pause, stop, or hide controls"
                evidence_summary = (
                    "Content was measured moving on its own. A person must check how long it "
                    "moves, what it is for, and whether there is a way to pause it."
                )
            else:
                default_title = f"Visual order: {raw_rule_id}"
                evidence_summary = (
                    "A vision model compared the order on screen with the order in the page "
                    "code (DOM). Check the reading order by hand."
                )
        elif pipeline == "alfa":
            criterion_name = _alfa_criterion_name(g.get("help"))
            diagnostics = _alfa_diagnostics(finding_rows)
            diagnostic_text = "; ".join(diagnostics)
            if outcome_group == "cant_tell":
                default_title = (
                    f"{criterion_name or 'Rule check (Alfa)'}, a person must decide "
                    f"(Alfa {raw_rule_id})"
                )
                evidence_summary = (
                    f"The rule check (Alfa) could not decide on {alfa_cant_tell} "
                    f"occurrence{'' if alfa_cant_tell == 1 else 's'}. That is not a failure. "
                    f"{diagnostic_text or 'Check the element on the page.'}"
                )
            else:
                diagnostic_title = diagnostics[0] if diagnostics else "the rule was not met"
                default_title = (
                    f"{criterion_name or 'Rule check (Alfa)'}, {diagnostic_title} "
                    f"(Alfa {raw_rule_id})"
                )
                evidence_confidence = "high"
                high_confidence_occurrences = alfa_failed
                evidence_summary = (
                    f"The rule check (Alfa) failed {alfa_failed} "
                    f"occurrence{'' if alfa_failed == 1 else 's'}. What it saw: "
                    f"{diagnostic_text or 'the rule was not met.'}"
                )
            outcome_parts: list[str] = []
            if alfa_failed:
                outcome_parts.append(f"{alfa_failed} failed ACT outcome(s)")
            if alfa_cant_tell:
                outcome_parts.append(f"{alfa_cant_tell} cantTell expert-review lead(s)")
            alfa_description = (
                f"Siteimprove Alfa returned {' and '.join(outcome_parts)} for this rule. "
                f"WCAG {g.get('wcag_sc') or 'criterion not mapped'}"
                f"{f' ({criterion_name})' if criterion_name else ''}; Alfa rule {raw_rule_id}. "
                f"Observed diagnostic: {diagnostic_text or 'review the stored target evidence.'}"
            )
            if outcome_group == "cant_tell":
                alfa_why_matters = (
                    "The rule check (Alfa) could not decide, so this is not a failure. Check "
                    "it on the page and record your decision before you call it a barrier."
                )
            else:
                alfa_why_matters = (
                    "A failed rule is strong evidence, but it does not prove the page fails "
                    "WCAG. Check that the rule applies here before you report it."
                )
            review_hint = next(
                (f.get("manual_review_hint") for f in finding_rows if f.get("manual_review_hint")),
                None,
            )
            alfa_fix_steps = (
                "Open the linked page evidence and review the Alfa target and diagnostic.",
                review_hint
                or (
                    "Manually test the applicable WCAG success criterion with the "
                    "relevant assistive technology."
                ),
                (
                    "Apply the correction, then rescan the same scope to verify the "
                    "ACT outcome is resolved."
                ),
            )
        elif outcome_group == "cant_tell":
            # axe's "needs review" (incomplete): axe could not decide, so the
            # row stays Not sure at medium confidence, like an Alfa cantTell,
            # and never shares a key, count or bulk action with a failure.
            meta = _axe_cant_tell_card(meta, g.get("help"))
            default_title = str(meta["title"])
            evidence_summary = (
                f"The rule check (axe) could not decide on {counted.occurrences} "
                f"occurrence{'' if counted.occurrences == 1 else 's'}. That is not a failure. "
                "Check the element on the page."
            )
        else:
            default_title = f"axe rule: {raw_rule_id}"
            evidence_confidence = "high"
            high_confidence_occurrences = counted.occurrences
            evidence_summary = "The rule check (axe) found the page code breaks this rule."
        description = meta.get("what_happening") or alfa_description
        if wcag21_best_practice:
            evidence_summary = _with_wcag21_note(evidence_summary)
            description = _with_wcag21_note(description)
        out.append(
            IssueRow(
                pipeline=pipeline,
                issue_key=issue_key,
                title=own_title
                or meta.get("title")
                or (
                    default_title
                    if pipeline in {"alfa", "protected_image", "visual"}
                    or legacy_keyboard_observation
                    or legacy_visual_motion_observation
                    else None
                )
                or (g.get("help") if pipeline != "semantic" else None)
                or default_title,
                conformance=conformance,
                wcag_sc=wcag_sc,
                wcag_name=meta.get("wcag_name")
                or (_alfa_criterion_name(g.get("help")) if pipeline == "alfa" else None),
                also_wcag=(
                    _also_wcag(g.get("wcag_scs"), wcag_sc)
                    if wcag_sc and wcag_sc == g.get("wcag_sc")
                    else ()
                ),
                responsibility=(meta.get("owner") or "dev"),
                abilities_affected=tuple(meta.get("abilities_affected") or []),
                difficulty=_EFFORT_TO_DIFFICULTY.get(meta.get("effort", ""), "Unknown"),
                occurrence_count=counted.occurrences,
                page_count=counted.pages,
                # Priority measures reach: a shared component that fails on
                # every page is more urgent, not less, for being one element.
                priority=_priority(
                    impact,
                    counted.pages + counted.repeat_pages,
                    counted.occurrences,
                    evidence_confidence,
                ),
                impact=impact,
                status_summary=counted.statuses,
                # Deep-link to the dedicated Issue Detail view (the
                # Siteimprove "page 2" shape, stat tiles, description,
                # pages-with-issue table). The older grouped views
                # (/a11y/by-rule, /findings/grouped) remain reachable
                # for operators who want to scroll multiple issues at
                # once. For semantic findings we use the semantic: key
                # so the detail route can also distinguish them later.
                detail_url=f"/scans/{scan_id}/issues/{issue_key}",
                finding_ids=tuple(int(f["id"]) for f in reported),
                review_lane=review_lane,
                evidence_confidence=evidence_confidence,
                evidence_summary=evidence_summary,
                high_confidence_occurrence_count=high_confidence_occurrences,
                # Inline expansion content. Title's already on the row;
                # the YAML's `what_happening` / `why_matters` / fix steps
                # / `acceptance` ride along so the list view can show
                # what/why/how without a second API call. `help_url`
                # falls back to the axe-supplied URL when the YAML
                # doesn't pin one.
                description=description,
                # An Alfa card says who is affected; the outcome note after it
                # says how far the evidence goes, which the card cannot know.
                why_matters=(
                    f"{meta['why_matters']} {alfa_why_matters}"
                    if pipeline == "alfa" and meta.get("why_matters") and alfa_why_matters
                    else meta.get("why_matters") or alfa_why_matters
                ),
                fix_steps=tuple(meta.get("fix_steps") or alfa_fix_steps),
                acceptance=meta.get("acceptance"),
                help_url=meta.get("help_url") or g.get("help_url") or None,
                locations=_a11y_location_samples(
                    conn,
                    _open_first(samples) if open_locations_first else samples,
                    scan_id=scan_id,
                ),
                repeat_finding_ids=repeat_ids,
                repeat_page_count=counted.repeat_pages,
                finding_types=_dom_finding_types(
                    pipeline, counted.occurrences, counted.click_through
                ),
                click_through_occurrence_count=counted.click_through,
            )
        )
    return out


def _review_lane(
    pipeline: str, rule_id: str, outcome_group: str | None, summaries: Iterable[str | None]
) -> ReviewLane:
    """How sure Axcess is of one of a rule's groups.

    ``summaries`` is what the check wrote of each of its occurrences. The
    keyboard and motion checks' older records are known by it: what they wrote
    before they measured the page is kept as a record.
    """

    def wrote(words: str) -> bool:
        return any(words in (summary or "") for summary in summaries)

    if pipeline in {"axe", "alfa"}:
        return "expert_review" if outcome_group == "cant_tell" else "likely_barrier"
    if pipeline == "markup":
        rule = markup_base.rule_for(rule_id)
        return rule.review_lane if rule is not None else "expert_review"
    if pipeline == "forms" and rule_id == forms_base.RULE_CLEAR:
        return "likely_barrier"
    if pipeline == "keyboard" and (
        rule_id in {"keyboard-trap-modal-no-escape", "keyboard-trap-iframe"}
        or (rule_id == "keyboard-trap-stuck" and not wrote("Shift+Tab attempts"))
    ):
        return "informational"
    if (
        pipeline == "visual"
        and rule_id == visual_base.RULE_MOTION_NO_PAUSE
        and not wrote("Runtime playback measurement:")
    ):
        return "informational"
    # A browser measurement, with no model: shown by default, one level under
    # the rule checks.
    return "measured" if (pipeline, rule_id) in _MEASURED_RULES else "expert_review"


# Targets that name the document rather than an element. A page-level result
# (missing title, no main landmark, horizontal overflow) is a separate defect
# on every page even though its locator and markup read the same everywhere.
_PAGE_LEVEL_SELECTORS = frozenset({"", "html", "body", "head", ":root", "(unknown)"})
_PAGE_LEVEL_ALFA_PATHS = frozenset({"/html[1]", "/html[1]/body[1]", "/html[1]/head[1]"})


def _is_page_level_target(raw_selector: Any) -> bool:
    selector = str(raw_selector or "").strip()
    if selector.lower() in _PAGE_LEVEL_SELECTORS:
        return True
    if not selector.startswith("{"):
        return False
    try:
        target = json.loads(selector)
    except ValueError:
        return False
    if not isinstance(target, dict):
        return False
    path = target.get("path")
    return target.get("type") == "document" or (
        isinstance(path, str) and path in _PAGE_LEVEL_ALFA_PATHS
    )


def _element_identity(finding: dict[str, Any]) -> tuple[str, str, str] | None:
    """The exact stored identity of a finding's element, or None if it must not merge."""
    target_hash = str(finding.get("target_hash") or "")
    selector = finding.get("target_selector")
    if not target_hash or _is_page_level_target(selector):
        return None
    return (target_hash, str(selector or ""), str(finding.get("html_snippet") or ""))


def _first_instances(
    findings: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split one issue group's findings into first instances and repeats.

    A site's shared header, menu, or dialog fails the same rule on every
    page it appears on. The crawler stores each of those rows (they are true
    observations), but reporting them all repeats one defect once per page.

    Two findings are the same element only on an exact match of the stored
    ``target_hash``, selector, and markup. The hash alone is not enough: the
    probes hash only the first 200 characters of markup and Alfa hashes an
    identity string, so two different elements can share one. Across pages
    the finding on the first page crawled, the lowest page id, stands for
    the element and the rest are repeats. Page-level targets and rows
    without a hash never merge.
    """

    first_by_identity: dict[tuple[str, str, str], dict[str, Any]] = {}
    for finding in findings:
        identity = _element_identity(finding)
        if identity is None:
            continue
        current = first_by_identity.get(identity)
        if current is None or (int(finding["page_id"]), int(finding["id"])) < (
            int(current["page_id"]),
            int(current["id"]),
        ):
            first_by_identity[identity] = finding
    first_ids = {int(f["id"]) for f in first_by_identity.values()}
    reported: list[dict[str, Any]] = []
    repeats: list[dict[str, Any]] = []
    for finding in findings:
        identity = _element_identity(finding)
        if identity in first_by_identity and int(finding["id"]) not in first_ids:
            repeats.append(finding)
        else:
            reported.append(finding)
    return reported, repeats


def _image_issue_rows(
    conn: sqlite3.Connection,
    scan_id: int,
    rules: dict[str, Any],
    *,
    open_locations_first: bool = False,
) -> list[IssueRow]:
    """One row per ``(classification, alt_adequacy)`` group."""
    groups = image_findings_queries.grouped_by_remediation(conn, scan_id)
    out: list[IssueRow] = []
    image_meta = rules.get("image_findings", {})
    for g in groups:
        cls = g.get("classification") or "unclassified"
        adequacy = g.get("alt_adequacy") or "unknown"
        key = f"{cls}_{adequacy}"
        issue_key = image_findings_queries.image_issue_key(cls, adequacy)
        meta = image_meta.get(key, {})
        # An unclassified image does not support a criterion-level claim. An
        # apparently adequate alternative is evidence of a checked image, not
        # an accessibility failure. Preserve both as visible evidence without
        # assigning an invented WCAG 1.4.5 failure.
        is_informational = image_findings_queries.alt_text_matches(issue_key)
        is_unclassified = cls == "unclassified"
        wcag_sc = meta.get("wcag_sc") if (not is_informational and not is_unclassified) else None
        wcag_level = meta.get("wcag_level") if wcag_sc else None
        conformance = _conformance_label(wcag_level)
        # Status bucket: the image-finding group already ships
        # status_breakdown; default to empty if missing.
        status_summary = dict(g.get("status_breakdown") or {})
        # Fall back to severity weight if the YAML has no metadata.
        worst_severity = g.get("worst_severity") or "minor"
        findings = list(g.get("findings", []))
        page_ids = {
            int(occurrence["page_id"])
            for finding in findings
            for occurrence in finding.get("occurrences", [])
            if occurrence.get("page_id") is not None
        }
        review_lane: ReviewLane = "informational" if is_informational else "expert_review"
        evidence_confidence: EvidenceConfidence = "low" if is_unclassified else "medium"
        if is_informational:
            evidence_summary = (
                "The alt text says the same as the text in the image. "
                "It is kept as a record, not a problem to fix."
            )
        elif is_unclassified:
            evidence_summary = (
                "Axcess could not tell what this image is for: the vision model did not "
                "sort it. Decide that by hand before you report a barrier."
            )
        else:
            evidence_summary = (
                "Text recognition (OCR) and a vision model found text in this image. Check "
                "what the image is for and whether its alt text says the same."
            )
        out.append(
            IssueRow(
                pipeline="image",
                issue_key=issue_key,
                title=meta.get("title") or _humanize_image_title(cls, adequacy),
                conformance=conformance,
                wcag_sc=wcag_sc,
                wcag_name=meta.get("wcag_name") or "Images of Text",
                responsibility=(meta.get("owner") or "editor"),
                abilities_affected=tuple(meta.get("abilities_affected") or []),
                difficulty=_EFFORT_TO_DIFFICULTY.get(meta.get("effort", ""), "Unknown"),
                occurrence_count=g.get("occurrence_count", g["finding_count"]),
                page_count=len(page_ids),
                priority=_priority(
                    worst_severity,
                    len(page_ids),
                    int(g.get("occurrence_count", g["finding_count"])),
                    evidence_confidence,
                ),
                impact=worst_severity,
                status_summary=status_summary,
                # Deep-link to the dedicated Issue Detail view, same
                # shape the axe rows use (above).
                detail_url=f"/scans/{scan_id}/issues/image:{key}",
                finding_ids=tuple(int(f["id"]) for f in findings),
                review_lane=review_lane,
                evidence_confidence=evidence_confidence,
                evidence_summary=evidence_summary,
                high_confidence_occurrence_count=0,
                description=meta.get("what_happening"),
                why_matters=meta.get("why_matters"),
                fix_steps=tuple(meta.get("fix_steps") or ()),
                acceptance=meta.get("acceptance"),
                help_url=meta.get("help_url"),
                locations=_image_location_samples(
                    _open_first(findings) if open_locations_first else findings,
                    scan_id=scan_id,
                ),
                finding_types=("alt_text",),
            )
        )
    return out


# --------------------------------------------------------------------------
# Helpers.
# --------------------------------------------------------------------------


#: Occurrence statuses that still need work.
_OPEN_STATUSES = frozenset({"new", "reviewing", "in_progress"})


def _open_first(findings: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same findings, open ones first, each half in its original order."""

    return sorted(findings, key=lambda finding: str(finding.get("status")) not in _OPEN_STATUSES)


def _a11y_location_samples(
    conn: sqlite3.Connection, findings: Iterable[dict[str, Any]], *, scan_id: int, limit: int = 3
) -> tuple[IssueLocation, ...]:
    """Return unique page/selector samples, reading what a finding does not have yet."""

    samples: list[IssueLocation] = []
    seen: set[tuple[int, str]] = set()
    for finding in findings:
        page_id = int(finding["page_id"])
        target = _humanize_location_target(finding.get("target_selector"))
        identity = (page_id, str(finding.get("target_selector") or target))
        if identity in seen:
            continue
        seen.add(identity)
        if "failure_summary" not in finding:  # From _groups_by_element.
            more = conn.execute(
                "SELECT failure_summary, screenshot_hash FROM page_a11y_findings WHERE id = ?",
                (finding["id"],),
            ).fetchone()
            finding = finding | dict(more)
        context = " ".join(str(finding.get("failure_summary") or "").split())[:300]
        samples.append(
            IssueLocation(
                page_id=page_id,
                page_url=str(finding["page_url"]),
                page_title=finding.get("page_title"),
                target=target,
                context=context or None,
                evidence_url=f"/scans/{scan_id}/pages/{page_id}#finding-{finding['id']}",
                revealed_by=(str(finding["revealed_by"]) if finding.get("revealed_by") else None),
                screenshot_hash=(
                    str(finding["screenshot_hash"]) if finding.get("screenshot_hash") else None
                ),
                html_snippet=(
                    " ".join(str(finding["html_snippet"]).split())[:2000]
                    if finding.get("html_snippet")
                    else None
                ),
            )
        )
        if len(samples) >= limit:
            break
    return tuple(samples)


def _humanize_location_target(raw_target: Any) -> str:
    """Turn Alfa's structured target hint into a compact element locator."""

    return humanize_target(raw_target)


def _image_location_samples(
    findings: list[dict[str, Any]], *, scan_id: int, limit: int = 3
) -> tuple[IssueLocation, ...]:
    """Return page and image-position samples for OCR/VLM issue groups."""

    samples: list[IssueLocation] = []
    seen: set[tuple[int, int]] = set()
    for finding in findings:
        for occurrence in finding.get("occurrences", []):
            page_id = int(occurrence["page_id"])
            position = int(occurrence.get("position") or 0)
            identity = (page_id, position)
            if identity in seen:
                continue
            seen.add(identity)
            placement = "above the fold" if occurrence.get("above_fold") else "in the page"
            context_parts = []
            if occurrence.get("alt_text"):
                context_parts.append(f'Alt: "{occurrence["alt_text"]}"')
            if occurrence.get("context_snippet"):
                context_parts.append(str(occurrence["context_snippet"]))
            samples.append(
                IssueLocation(
                    page_id=page_id,
                    page_url=str(occurrence["page_url"]),
                    page_title=occurrence.get("page_title"),
                    target=f"Image occurrence {position + 1} ({placement})",
                    context=" · ".join(context_parts)[:300] or None,
                    evidence_url=f"/scans/{scan_id}/pages/{page_id}",
                    image_url=str(occurrence.get("image_url") or "") or None,
                )
            )
            if len(samples) >= limit:
                return tuple(samples)
    return tuple(samples)


def _conformance_label(wcag_level: str | None) -> ConformanceLabel:
    if wcag_level in {"A", "AA", "AAA"}:
        return wcag_level
    return "BP"


_CONFORMANCE_RANK = {"A": 0, "AA": 1, "AAA": 2, "BP": 3}


# Priority starts from the impact rating, so the Priority column agrees with
# the Impact column; reach and occurrence count only adjust it, and how sure
# Axcess is scales it last. The old formula (weight x ln(1 + pages)) rated a
# critical problem on one page Low (2.77) and an unconfirmed serious lead on
# ten pages High (7.19): spread outweighed both the impact rating and the
# evidence. Bands stay High >= 6 and Medium >= 3 (priorityTier in the UI).
_PRIORITY_BASE = {
    "critical": 6.0,  # High on its own, on a single page
    "serious": 4.0,  # Medium; High from about 8 pages
    "moderate": 2.5,  # Low on one page; Medium from 2 pages
    "minor": 1.0,
    # Image-finding severities on the same scale.
    "major": 4.0,
    "info": 1.0,
}
_PRIORITY_REACH_CAP = 3.0  # ln(pages); reached at about 20 pages
_PRIORITY_OCCURRENCE_WEIGHT = 0.25
_PRIORITY_OCCURRENCE_CAP = 1.0
# "Not sure" (medium) can reach Medium but never High: the maximum raw score
# is 6 + 3 + 1 = 10, and 10 x 0.55 = 5.5. "For information" (low) stays Low:
# 10 x 0.25 = 2.5. A lead a person has not confirmed must not outrank a
# confirmed barrier of the same impact.
_PRIORITY_CONFIDENCE_FACTOR = {"high": 1.0, "medium": 0.55, "low": 0.25}


def _priority(
    impact: str | None,
    page_count: int,
    occurrence_count: int = 1,
    confidence: str = "high",
) -> float:
    """Impact first, adjusted by reach and occurrences, scaled by confidence.

    ``base(impact) + min(3, ln(pages)) + min(1, 0.25 x ln(occurrences))``,
    times 1.0 / 0.55 / 0.25 for high / medium / low evidence confidence.
    A rating Axcess does not know (Alfa has none) counts as minor.
    """
    import math

    base = _PRIORITY_BASE.get(impact or "", 1.0)
    reach = min(_PRIORITY_REACH_CAP, math.log(max(1, page_count)))
    occurrences = min(
        _PRIORITY_OCCURRENCE_CAP,
        _PRIORITY_OCCURRENCE_WEIGHT * math.log(max(1, occurrence_count)),
    )
    factor = _PRIORITY_CONFIDENCE_FACTOR.get(confidence, 1.0)
    return round((base + reach + occurrences) * factor, 3)


def _humanize_image_title(classification: str, adequacy: str) -> str:
    """Fallback title for image issues without YAML metadata."""
    cls_human = {
        "essential": "Essential text in image",
        "informational": "Informational image",
        "logo": "Logo image",
        "decorative": "Decorative image",
        "no_meaningful_text": "Image (no meaningful text)",
    }.get(classification, f"Image ({classification})")
    adequacy_human = {
        "missing": "missing alt",
        "inadequate": "inadequate alt",
        "partial": "partial alt",
        "adequate": "adequate alt",
    }.get(adequacy, adequacy)
    return f"{cls_human}, {adequacy_human}"


# Barriers first, then leads that need a person, then informational records:
# the score orders rows within a lane, never across lanes. A high-scoring
# informational row above a real barrier is the priority order contradicting
# the review lane, and the lane is what a reviewer acts on.
_LANE_RANK: dict[str, int] = {
    "likely_barrier": 0,
    "measured": 1,
    "expert_review": 2,
    "informational": 3,
}


def _sort_rows(rows: list[IssueRow], sort: str) -> list[IssueRow]:
    if sort == "priority_asc":
        return sorted(rows, key=lambda r: (_LANE_RANK.get(r.review_lane, 9), r.priority))
    if sort == "conformance":
        return sorted(
            rows,
            key=lambda r: (_CONFORMANCE_RANK.get(r.conformance, 9), -r.priority),
        )
    if sort == "occurrences_desc":
        return sorted(rows, key=lambda r: -r.occurrence_count)
    if sort == "pages_desc":
        return sorted(rows, key=lambda r: -r.page_count)
    # Default: priority_desc, lane-first.
    return sorted(rows, key=lambda r: (_LANE_RANK.get(r.review_lane, 9), -r.priority))


@lru_cache(maxsize=1)
def _load_rules() -> dict[str, Any]:
    """Load audit_report.yaml. Returns ``{}`` on parse error.

    The Issues view degrades cleanly without metadata, every row
    still gets a sensible default title and 'dev' as the owner.

    Cached because the file is authored copy, not scan data: an export that
    renders 200 issues used to re-read it once per issue. Every caller
    therefore shares one dict and must treat it as read-only; the per-row
    lookups in :func:`rule_meta_for` already copy the block they return.

    The first screen that shows issues after a start waits for its ~680 KB of
    YAML: ~200 ms with PyYAML's own reader, ~16 ms with the C one that its
    wheels include.
    """
    try:
        text = (resources.files(_RULES_PACKAGE) / _RULES_FILE).read_text(encoding="utf-8")
        loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
        data = yaml.load(text, Loader=loader) or {}  # noqa: S506, both are safe loaders
        if not isinstance(data, dict):
            return {}
        return data
    except (FileNotFoundError, yaml.YAMLError):
        return {}


@lru_cache(maxsize=1)
def _short_texts() -> dict[str, Any]:
    """Each rule's fix, check and impact in a few words, grouped as the cards are."""
    text = (resources.files(_RULES_PACKAGE) / "lsa_report.yaml").read_text(encoding="utf-8")
    texts: dict[str, Any] = yaml.safe_load(text)
    return texts


# Re-export.
__all__ = [
    "AXE_CANT_TELL_SUFFIX",
    "IssueDetail",
    "IssuePage",
    "IssueRow",
    "IssueType",
    "WcagRef",
    "abilities_breakdown",
    "axe_rule_id",
    "conformance_breakdown",
    "detail_for_row",
    "filter_and_sort",
    "get_issue_detail",
    "image_types",
    "list_issues",
    "page_check_types",
    "responsibility_breakdown",
    "what_to_fix",
]


# Field is unused by callers but referenced internally to ensure the
# dataclass stays "frozen", silences a linter complaint about an
# unused `field` import on platforms where annotations strip it.
_ = field
