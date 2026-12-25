"""Every export says of an occurrence what Issues says of its issue type.

Two things: how sure Axcess is, and how to fix it. Issues decides both
(``issues.IssueType``) and the exports only show them. They used to have rules
of their own, so a ticket could say "Not sure" of what Issues calls "Mostly
sure", and no ticket said how to fix anything.
"""

from __future__ import annotations

import csv
import io
import json
import sqlite3
from dataclasses import replace

import pytest
from support.rich_scan import dom_finding, seed_rich_scan

from audit.db import repo
from audit.exports.collector import ExportA11yFinding, ExportScan, collect_scan
from audit.exports.csv_export import CSV_COLUMNS, render_csv
from audit.exports.jira_export import render_jira_csv
from audit.exports.json_export import render_json
from audit.exports.markdown_report import render_markdown
from audit.labels import REVIEW_LANE_LABELS
from audit.mcp_server import list_report_issues
from audit.web import issues

# A check, its rule, the rule's WCAG criterion and the outcome: one for each way
# Issues comes to a group.
_BUTTON_NAME = ("axe", "button-name", "4.1.2", "failed")
_BUTTON_NAME_UNDECIDED = ("axe", "button-name", "4.1.2", "cant_tell")
_REFLOW = ("responsive", "responsive-reflow-overflow", "1.4.10", "failed")
_TITLE = ("markup", "markup-title-repeats-text", None, "failed")
_TRAP = ("keyboard", "keyboard-trap-stuck", "2.1.2", "failed")
_LINK_PURPOSE = ("semantic", "semantic:2.4.4", "2.4.4", "failed")
_KINDS = (
    _BUTTON_NAME,
    _BUTTON_NAME_UNDECIDED,
    ("axe", "a-rule-with-no-steps", None, "failed"),
    ("alfa", "sia-r14", "2.5.3", "failed"),
    ("alfa", "sia-r14", "2.5.3", "cant_tell"),
    ("forms", "form-error-identification", "3.3.1", "failed"),
    ("forms", "form-error-identification-unclear", "3.3.1", "failed"),
    ("markup", "markup-placeholder-only", "3.3.2", "failed"),
    ("markup", "markup-styled-as-heading", "1.3.1", "failed"),
    _TITLE,
    _TRAP,
    ("keyboard", "keyboard-trap-iframe", "2.1.2", "failed"),
    _REFLOW,
    ("responsive", "responsive-text-clipped", "1.4.4", "failed"),
    ("focus", "focus-order-positive-tabindex", "2.4.3", "failed"),
    ("focus", "focus-not-obscured", "2.4.11", "failed"),
    ("visual", "visual-motion-no-pause", "2.2.2", "failed"),
    ("visual", "visual-motion-no-pause-unclear", "2.2.2", "failed"),
    ("visual", "visual-meaningful-sequence", "1.3.2", "failed"),
    _LINK_PURPOSE,
    ("protected_image", "protected-image-of-text", "1.4.5", "failed"),
)
_Kind = tuple[str, str, str | None, str]
# The words that tell a measurement from an older test, which measured nothing.
_MEASURED_WORDS = {
    "keyboard-trap-stuck": "4 Tab attempts and 4 Shift+Tab attempts remained on the element.",
    "visual-motion-no-pause": "Runtime playback measurement: currentTime advanced 0.34 seconds",
}


def _page(conn: sqlite3.Connection, scan_id: int, address: str) -> int:
    return repo.upsert_page(
        conn,
        scan_id=scan_id,
        url_normalized=address,
        status_code=200,
        title="A page",
        render_mode="js",
        html_hash="0" * 64,
    )


def _occurrence(
    conn: sqlite3.Connection,
    scan_id: int,
    page_id: int,
    kind: _Kind,
    target: str = "main",
    *,
    summary: str = "Observed on the page.",
    status: str = "new",
    code: str | None = None,
) -> None:
    pipeline, rule_id, criterion, engine_outcome = kind
    dom_finding(
        conn,
        scan_id=scan_id,
        page_id=page_id,
        rule_id=rule_id,
        help_text="What the rule asks for",
        target=f"{target} {engine_outcome}",
        impact="serious",
        wcag_sc=criterion,
        wcag_level="A" if criterion else None,
        pipeline=pipeline,
        engine_outcome=engine_outcome,
        failure_summary=summary,
        html_snippet=code,
        status=status,
    )


def _one(
    conn: sqlite3.Connection, kind: _Kind, *, status: str = "new", code: str | None = None
) -> tuple[ExportScan, ExportA11yFinding]:
    """A report with this one occurrence, as the exports read it."""
    cur = conn.execute(
        "INSERT INTO scans (seed_url, status, page_count, finding_count, config_json) "
        "VALUES ('https://example.org/', 'completed', 1, 0, '{}')"
    )
    scan_id = int(cur.lastrowid or 0)
    page_id = _page(conn, scan_id, "https://example.org/")
    _occurrence(conn, scan_id, page_id, kind, status=status, code=code)
    scan = collect_scan(conn, scan_id)
    (finding,) = scan.a11y_findings
    return scan, finding


def _ticket(scan: ExportScan) -> str:
    (row,) = csv.DictReader(io.StringIO(render_jira_csv(scan), newline=""))
    return row["Description"]


def test_each_occurrence_has_its_issue_types_group_and_steps(tmp_db: sqlite3.Connection) -> None:
    """In every kind of result, images included, with Issues' own rows as the answer.

    Three occurrences each, and only the last holds the words that show a
    measurement: the exports must not decide from the first one they meet.
    """
    scan_id = seed_rich_scan(tmp_db)
    page_id = _page(tmp_db, scan_id, "https://example.org/every-kind")
    for kind in _KINDS:
        for summary in ("Seen.", "Seen again.", _MEASURED_WORDS.get(kind[1], "And again.")):
            _occurrence(tmp_db, scan_id, page_id, kind, summary, summary=summary)

    said = {}
    for row in issues.list_issues(tmp_db, scan_id):
        steps = () if row.review_lane == "informational" else issues.what_to_fix(row)
        for finding_id in (*row.finding_ids, *row.repeat_finding_ids):
            said[row.pipeline == "image", finding_id] = (row.review_lane, steps)
    scan = collect_scan(tmp_db, scan_id)
    given = {
        (is_image, finding.id): (finding.review_lane, finding.how_to_fix)
        for is_image, findings in ((True, scan.findings), (False, scan.a11y_findings))
        for finding in findings
    }

    assert given == said
    # The comparison means something only if every group is there, with steps
    # and without.
    assert {lane for lane, _steps in said.values()} == set(REVIEW_LANE_LABELS)
    assert ("likely_barrier", ()) in said.values()
    assert {is_image for is_image, _finding_id in said} == {True, False}
    measured = {f.rule_id for f in scan.a11y_findings if f.review_lane == "measured"}
    assert set(_MEASURED_WORDS) < measured


@pytest.mark.parametrize(
    ("kind", "says", "heading"),
    [
        (
            _BUTTON_NAME,
            "Mostly sure: look at it on the page, then fix it",
            "How to fix it",
        ),
        (
            _BUTTON_NAME_UNDECIDED,
            "Not sure: a person must decide; not a WCAG failure until then",
            "How to fix it if it is confirmed",
        ),
        (
            _REFLOW,
            "Measured: a person must confirm it on the page; not a WCAG failure until then",
            "How to fix it if it is confirmed",
        ),
        (_TITLE, "For information: not a problem to fix", None),
        # An older test, which measured nothing: a record, not a trap.
        (_TRAP, "For information: not a problem to fix", None),
    ],
)
def test_a_ticket_and_the_markdown_say_how_sure_and_how_to_fix(
    tmp_db: sqlite3.Connection, kind: _Kind, says: str, heading: str | None
) -> None:
    scan, finding = _one(tmp_db, kind)
    ticket, markdown = _ticket(scan), render_markdown(scan)

    assert f"\n**Outcome:** {says}\n" in ticket
    assert f"\n- **Outcome:** {says}\n" in markdown
    # The table of every occurrence.
    assert f" | {says} | " in markdown
    if heading is None:
        assert finding.how_to_fix == ()
        assert "How to fix it" not in ticket + markdown
    else:
        assert finding.how_to_fix
        assert f"\n**{heading}:**" in ticket
        assert f"\n- **{heading}:**" in markdown


def test_the_steps_are_a_list_and_code_is_shown_as_code(
    tmp_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bare tag in the text would vanish where Markdown is drawn as a page."""
    steps = ("Give the <button> a name.", "Name what it does.")
    monkeypatch.setattr(issues, "what_to_fix", lambda _row: steps)
    scan, finding = _one(tmp_db, _BUTTON_NAME)
    # The empty line ends the list, so the link is not part of the last step.
    assert _ticket(scan).endswith(
        "\n**How to fix it:**\n1. Give the `<button>` a name.\n2. Name what it does.\n"
        f"\nReview locally: {finding.ui_url}"
    )
    assert (
        "\n- **How to fix it:**\n  1. Give the `<button>` a name.\n  2. Name what it does.\n"
        "- **Status:** new\n"
    ) in render_markdown(scan)

    # One step needs no number.
    monkeypatch.setattr(issues, "what_to_fix", lambda _row: steps[:1])
    scan, _finding = _one(tmp_db, _BUTTON_NAME)
    assert "\n**How to fix it:** Give the `<button>` a name.\n" in _ticket(scan)
    assert "\n- **How to fix it:** Give the `<button>` a name.\n" in render_markdown(scan)


@pytest.mark.parametrize(
    ("status", "says", "has_steps"),
    [
        ("in_progress", "Confirmed as a problem; fix planned", True),
        ("remediated", "Confirmed as a problem; marked fixed", False),
        ("accepted_risk", "Confirmed as a problem; risk accepted", False),
        ("false_positive", "Checked, not a problem", False),
    ],
)
def test_what_a_person_decided_wins_over_the_group(
    tmp_db: sqlite3.Connection, status: str, says: str, has_steps: bool
) -> None:
    scan, _finding = _one(tmp_db, _LINK_PURPOSE, status=status)
    markdown = render_markdown(scan)
    assert f"\n- **Outcome:** {says}\n" in markdown
    assert "Not sure: " not in markdown
    assert ("How to fix it" in markdown) == has_steps
    # Someone has confirmed it, so the heading no longer says "if".
    assert "if it is confirmed" not in markdown
    if has_steps:
        ticket = _ticket(scan)
        assert f"\n**Outcome:** {says}\n" in ticket
        assert "\n**How to fix it:**" in ticket
    else:
        # These get no ticket at all, as before.
        assert not list(csv.DictReader(io.StringIO(render_jira_csv(scan), newline="")))


def test_the_steps_never_make_a_ticket_too_long_for_jira(tmp_db: sqlite3.Connection) -> None:
    """Jira Cloud takes 32,767 characters; 32,000 leaves room for a redacted copy."""

    def ticket(code_length: int) -> str:
        return _ticket(_one(tmp_db, _BUTTON_NAME, code="x" * code_length)[0])

    room = 32_000 - len(ticket(1)) + 1
    assert len(ticket(room)) == 32_000
    assert "How to fix it" in ticket(room)

    longer = ticket(room + 1)
    assert "How to fix it" not in longer
    assert "\n```\n**Rule docs:** " in longer
    assert "\n\nReview locally: http://" in longer


def test_an_image_in_very_many_places_still_has_a_ticket_jira_takes(
    tmp_db: sqlite3.Connection,
) -> None:
    """The ticket lists the places that fit, and says how many more there are."""
    scan = collect_scan(tmp_db, seed_rich_scan(tmp_db))
    image = next(finding for finding in scan.findings if finding.occurrences)

    def ticket(places: int) -> str:
        placed = replace(image, occurrences=image.occurrences[:1] * places)
        csv_text = render_jira_csv(replace(scan, findings=[placed]))
        return next(csv.DictReader(io.StringIO(csv_text, newline="")))["Description"]

    one_place = len(ticket(2)) - len(ticket(1))
    fit = 1 + (32_000 - len(ticket(1))) // one_place
    everything = ticket(fit).split("**Occurrences:**\n")[1].split("\n")
    assert len(everything) == fit + 2  # and an empty line, and the link
    assert "more that do not fit" not in ticket(fit)

    for places in (fit + 1, 10 * fit):
        text = ticket(places)
        assert 32_000 - 2 * one_place < len(text) <= 32_000
        *listed, rest, empty, link = text.split("**Occurrences:**\n")[1].split("\n")
        assert set(listed) == {everything[0]}
        assert rest.startswith(f"  - and {places - len(listed):,} more that do not fit in a Jira")
        assert (empty, link) == ("", f"Review locally: {image.ui_url}")


def test_an_images_alt_text_is_judged_as_issues_judges_it(tmp_db: sqlite3.Connection) -> None:
    """A drawing (inline SVG) has no OCR text, so the exports compared its alt text
    with nothing and called it adequate, whatever it said, until 2026-12-24."""
    scan_id = seed_rich_scan(tmp_db)
    # The group's name ends with it: "logo_adequate".
    judged = {
        finding_id: row.issue_key.rsplit("_", 1)[-1]
        for row in issues.list_issues(tmp_db, scan_id)
        if row.pipeline == "image"
        for finding_id in row.finding_ids
    }
    findings = collect_scan(tmp_db, scan_id).findings
    assert any(finding.has_svg_text for finding in findings)
    assert {finding.id: finding.alt_adequacy for finding in findings} == judged


def test_an_images_ticket_says_how_sure_and_keeps_its_own_fix(tmp_db: sqlite3.Connection) -> None:
    """An image has its own suggested fix, so a second set of steps would only repeat it."""
    scan = collect_scan(tmp_db, seed_rich_scan(tmp_db))
    tickets = [
        row["Description"]
        for row in csv.DictReader(io.StringIO(render_jira_csv(scan), newline=""))
        if "images-of-text" in row["Labels"].split()
    ]
    assert tickets
    not_sure = "Not sure: a person must decide; not a WCAG failure until then"
    assert any(ticket.startswith(f"**Outcome:** {not_sure}\n") for ticket in tickets)
    assert all(ticket.startswith("**Outcome:** ") for ticket in tickets)
    assert not any("How to fix it" in ticket for ticket in tickets)


def test_the_csv_ends_with_both_and_the_json_has_both(tmp_db: sqlite3.Connection) -> None:
    scan = collect_scan(tmp_db, seed_rich_scan(tmp_db))
    # At the end, so that no saved spreadsheet's column numbers move.
    assert CSV_COLUMNS[-3:] == ("click_path", "how_sure", "how_to_fix")
    wanted = {str(f.id): f for f in scan.a11y_findings}
    rows = [r for r in csv.DictReader(io.StringIO(render_csv(scan), newline="")) if r["rule_id"]]
    assert len(rows) == len(wanted)
    for row in rows:
        finding = wanted[row["finding_id"]]
        assert row["how_sure"] == REVIEW_LANE_LABELS[finding.review_lane]
        assert all(step in row["how_to_fix"] for step in finding.how_to_fix)
        assert bool(row["how_to_fix"]) == bool(finding.how_to_fix)

    payload = json.loads(render_json(scan))
    for name, findings in (("findings", scan.findings), ("a11y_findings", scan.a11y_findings)):
        assert [(f["review_lane"], tuple(f["how_to_fix"])) for f in payload[name]] == [
            (f.review_lane, f.how_to_fix) for f in findings
        ]


def test_an_agent_reads_the_group_of_an_issue_type(tmp_db: sqlite3.Connection) -> None:
    scan, _finding = _one(tmp_db, _REFLOW)
    (row,) = list_report_issues(tmp_db, scan_id=scan.id)
    assert row["review_lane"] == "measured"
