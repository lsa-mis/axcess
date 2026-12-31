"""One issue type, read without the rest of its report.

The page inspector shows one issue and one page. It used to build the whole
issue list for each, 2.5 s a time in a report with 145,258 occurrences. Now it
reads one rule's occurrences, and must show what the whole list would.
"""

from __future__ import annotations

import contextlib
import sqlite3
from dataclasses import asdict

import pytest
from support.rich_scan import dom_finding, seed_rich_scan

from audit.labels import CHECK_TYPES
from audit.suggest import context
from audit.web import a11y_queries, issues

#: What the rich scan has none of, so that every kind of issue is here.
_OTHER_KINDS = (
    ("axe", "color-contrast", "cant_tell", "axe could not decide."),
    ("keyboard", "keyboard-trap-iframe", "failed", "Recorded by an older check."),
    ("visual", "visual-motion-no-pause", "failed", "Recorded by an older check."),
    ("visual", "visual-motion-no-pause-unclear", "failed", "A button only a mouse can press."),
    ("visual", "visual-autoplay-audio-no-control", "failed", "Sound played."),
    ("responsive", "responsive-reflow-overflow", "failed", "Too wide."),
    ("focus", "focus-not-obscured", "failed", "Covered."),
    ("forms", "form-error-identification", "failed", "No error text."),
    ("markup", "markup-label-for-missing", "failed", "No such field."),
    ("markup", "markup-title-repeats-text", "failed", "The same words."),
    ("protected_image", "protected-image-text", "failed", "Text in an image."),
)

#: The issues that are only a record, with nothing to fix.
_RECORDS = {
    "keyboard:keyboard-trap-iframe",
    "visual:visual-motion-no-pause",
    "markup:markup-title-repeats-text",
    "image:logo_adequate",
}


@pytest.fixture
def report(tmp_db: sqlite3.Connection) -> int:
    """A report with every kind of issue."""
    scan_id = seed_rich_scan(tmp_db)
    page_id = int(tmp_db.execute("SELECT MIN(id) FROM pages").fetchone()[0])
    for pipeline, rule_id, outcome, summary in _OTHER_KINDS:
        dom_finding(
            tmp_db,
            scan_id=scan_id,
            page_id=page_id,
            pipeline=pipeline,
            rule_id=rule_id,
            engine_outcome=outcome,
            failure_summary=summary,
            help_text=f"Fixture: {rule_id}",
            target=f"#{rule_id}",
            impact="minor",
        )
    return scan_id


def test_an_issue_read_alone_is_the_one_in_the_list(
    tmp_db: sqlite3.Connection, report: int
) -> None:
    rows = issues.list_issues(tmp_db, report)
    assert {row.pipeline for row in rows} == set(CHECK_TYPES)
    for row in rows:
        alone = issues.get_issue_detail(tmp_db, report, row.issue_key)
        assert alone == issues.detail_for_row(tmp_db, report, rows, row.issue_key)
        assert alone is not None
        assert alone.row == row


def test_an_issue_is_read_from_its_own_occurrences(tmp_db: sqlite3.Connection, report: int) -> None:
    ran: list[str] = []
    tmp_db.set_trace_callback(ran.append)
    issues.get_issue_detail(tmp_db, report, "axe:link-name")
    tmp_db.set_trace_callback(None)
    # Any other read of the occurrences is of one, by its id.
    reads = [sql for sql in ran if "FROM page_a11y_findings" in sql and "WHERE id = " not in sql]
    assert reads
    assert all("rule_id = 'link-name'" in sql for sql in reads)


def test_a_fix_is_offered_where_one_can_be_asked_for(
    tmp_db: sqlite3.Connection, report: int
) -> None:
    """Not for a record: ``suggestable``, ``locate`` and the issue list agree."""
    rows = issues.list_issues(tmp_db, report)
    assert {row.issue_key for row in rows if row.review_lane == "informational"} == _RECORDS
    on_pages = [row for row in rows if row.pipeline != "image"]
    images = [row.issue_key for row in rows if row.pipeline == "image"]
    offered, offered_images = context.suggestable(
        tmp_db,
        report,
        rules=[issues._rule_of_key(row.issue_key) for row in on_pages],
        image_issue_keys=[*images, None],
    )
    assert offered == [row.issue_key not in _RECORDS for row in on_pages]
    assert offered_images == [*(key not in _RECORDS for key in images), False]
    for row in on_pages:
        refused = (
            pytest.raises(context.NothingToFixError)
            if row.issue_key in _RECORDS
            else contextlib.nullcontext()
        )
        with refused:
            context.locate(
                tmp_db, scan_id=report, occurrence_kind="a11y", occurrence_id=row.finding_ids[0]
            )


@pytest.mark.parametrize("open_first", [False, True])
def test_each_element_read_once_gives_the_same_list(
    tmp_db: sqlite3.Connection, report: int, monkeypatch: pytest.MonkeyPatch, open_first: bool
) -> None:
    """The list reads repeats as numbers only (migration 0059), and must say the same."""
    once = issues.list_issues(tmp_db, report, open_locations_first=open_first)
    monkeypatch.setattr(
        issues,
        "_issue_groups",
        lambda conn, scan_id, rule: a11y_queries.grouped_by_rule(conn, scan_id, rule=rule),
    )
    assert issues.list_issues(tmp_db, report, open_locations_first=open_first) == once
    assert any(row.pipeline in issues._by_element() for row in once)


def test_the_screens_row_is_the_whole_row_without_its_numbers(
    tmp_db: sqlite3.Connection, report: int
) -> None:
    """``/issues?numbers=false`` leaves out two fields, and changes no other."""
    for row in issues.list_issues(tmp_db, report):
        whole = asdict(row)
        assert whole.pop("finding_ids") == row.finding_ids
        assert whole.pop("repeat_finding_ids") == row.repeat_finding_ids
        assert issues.without_numbers(row) == whole
