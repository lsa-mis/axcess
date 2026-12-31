"""Reports grouped by site: the scan each headline number comes from."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

import pytest
from support.rich_scan import seed_rich_scan

from audit import browser_checks
from audit.analyzer.markup import base as markup_base
from audit.db import repo
from audit.db.reports import end_scan
from audit.labels import REVIEW_LANES
from audit.web import issues, sites
from audit.web.comparison import compare_reports, report_site, site_history
from audit.web.sites import group_scans


def _summary(
    scan_id: int, seed_url: str, status: str, pages: int = 1, *, host_pattern: str | None = None
) -> dict[str, Any]:
    config = json.dumps({"host_pattern": host_pattern} if host_pattern else {})
    return {
        "id": scan_id,
        "seed_url": seed_url,
        "address": seed_url,
        "site_url": report_site({"seed_url": seed_url, "config_json": config}),
        "status": status,
        "page_count": pages,
        "dom_state_count": 0,
        "finding_count": 0,
        "started_at": None,
        "finished_at": None,
    }


def test_groups_by_normalized_scope_most_recent_site_first(tmp_db: sqlite3.Connection) -> None:
    groups = group_scans(
        tmp_db,
        [
            _summary(1, "https://a.example/", "completed"),
            _summary(2, "https://b.example/docs", "completed"),
            # Same scope as #2: the seed form adds the directory slash.
            _summary(3, "https://b.example/docs/", "completed"),
            _summary(4, "https://a.example/", "interrupted"),
        ],
    )
    assert [g.site_url for g in groups] == ["https://a.example/", "https://b.example/docs/"]
    assert [s.id for s in groups[0].scans] == [4, 1]
    assert [s.id for s in groups[1].scans] == [3, 2]
    # A stopped scan that saved pages is a report like a completed one.
    assert (groups[0].scan_count, groups[0].report_count) == (2, 2)


def test_an_address_with_wildcards_is_a_site_of_its_own(tmp_db: sqlite3.Connection) -> None:
    """``*.a.example`` is its own row, named by its pattern, apart from a scan
    of a.example alone, whichever site the pattern's scans started at."""
    groups = group_scans(
        tmp_db,
        [
            _summary(1, "https://a.example/", "completed"),
            _summary(2, "https://a.example/", "completed", host_pattern="*.a.example"),
            _summary(3, "https://www.a.example/", "completed", host_pattern="*.a.example"),
        ],
    )
    assert [g.site_url for g in groups] == ["https://*.a.example/", "https://a.example/"]
    assert [s.id for s in groups[0].scans] == [3, 2]
    assert [s.id for s in groups[1].scans] == [1]


def test_a_summary_names_a_wildcard_report_by_its_pattern() -> None:
    """The address as typed for naming it; where it started for Scan again."""
    from audit.web.server import _scan_row_to_summary

    row = {
        "id": 37,
        "seed_url": "https://mheducation.com/",
        "status": "completed",
        "config_json": json.dumps({"host_pattern": "*.mheducation.com"}),
    }
    summary = _scan_row_to_summary(row)
    assert summary["seed_url"] == "https://mheducation.com/"
    assert summary["address"] == "https://*.mheducation.com/"
    assert summary["site_url"] == "https://*.mheducation.com/"
    plain = _scan_row_to_summary({**row, "seed_url": "https://a.example/docs", "config_json": "{}"})
    assert plain["address"] == "https://a.example/docs"
    assert plain["site_url"] == "https://a.example/docs/"


def test_headline_scan_is_most_recent_report_not_most_recent(
    tmp_db: sqlite3.Connection,
) -> None:
    [group] = group_scans(
        tmp_db,
        [
            _summary(1, "https://a.example/", "completed", pages=40),
            _summary(2, "https://a.example/", "interrupted", pages=3),
            # A running scan's stored page_count stays 0 until it ends.
            _summary(3, "https://a.example/", "running", pages=0),
        ],
    )
    assert group.most_recent.id == 3
    # The stopped scan is the latest report: how it ended does not set it aside.
    assert group.most_recent_report is not None
    assert group.most_recent_report.id == 2
    assert group.most_recent_report.page_count == 3
    # No findings were stored for the seeded scan, so zero issue groups.
    assert group.most_recent_report_issue_count == 0
    assert group.most_recent_report_occurrence_count == 0


def test_site_whose_scans_saved_no_page_has_no_headline(tmp_db: sqlite3.Connection) -> None:
    [group] = group_scans(
        tmp_db,
        [
            _summary(1, "https://a.example/", "failed", pages=0),
            _summary(2, "https://a.example/", "interrupted", pages=0),
        ],
    )
    assert group.report_count == 0
    assert group.most_recent_report is None
    assert group.most_recent_report_issue_count is None
    assert group.most_recent_report_occurrence_count is None


def test_empty_input(tmp_db: sqlite3.Connection) -> None:
    assert group_scans(tmp_db, []) == []


def test_a_malformed_seed_is_a_site_of_its_own(tmp_db: sqlite3.Connection) -> None:
    """One unparseable older seed must not take the whole list down."""
    groups = group_scans(
        tmp_db,
        [
            _summary(1, "https://a.example/", "completed"),
            _summary(2, "http://[broken/", "completed"),
        ],
    )
    assert [g.site_url for g in groups] == ["http://[broken/", "https://a.example/"]


@pytest.fixture
def counted(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The reports whose images were counted, in order, with no count kept yet."""
    calls: list[int] = []
    real = issues._image_issue_rows

    def counting(
        conn: sqlite3.Connection, scan_id: int, rules: dict[str, Any], **options: bool
    ) -> list[issues.IssueRow]:
        calls.append(scan_id)
        return real(conn, scan_id, rules, **options)

    monkeypatch.setattr(issues, "_image_issue_rows", counting)
    monkeypatch.setattr(issues, "_counted_reports", {})
    return calls


def _of_the_list(conn: sqlite3.Connection, scan_id: int) -> list[issues.IssueCount]:
    return sorted(
        issues.IssueCount(row.pipeline, row.issue_key, row.review_lane, row.occurrence_count)
        for row in issues.list_issues(conn, scan_id)
    )


def test_a_completed_reports_issue_count_is_reused_until_its_evidence_changes(
    tmp_db: sqlite3.Connection, counted: list[int]
) -> None:
    scan_id = seed_rich_scan(tmp_db)
    summaries = [_summary(scan_id, "https://a.example/", "completed")]

    [first] = group_scans(tmp_db, summaries)
    [again] = group_scans(tmp_db, summaries)
    assert counted == [scan_id]
    assert again.most_recent_report_issue_count == first.most_recent_report_issue_count
    assert again.most_recent_report_occurrence_count == first.most_recent_report_occurrence_count

    # A status is not evidence: no count depends on it.
    tmp_db.execute("UPDATE page_a11y_findings SET status = 'remediated'")
    tmp_db.execute("UPDATE findings SET status = 'remediated'")
    group_scans(tmp_db, summaries)
    assert counted == [scan_id]

    tmp_db.execute(
        "DELETE FROM findings WHERE id = (SELECT MAX(id) FROM findings WHERE scan_id = ?)",
        (scan_id,),
    )
    group_scans(tmp_db, summaries)
    assert counted == [scan_id, scan_id]


def test_a_sites_trend_and_the_reports_list_share_one_count(
    tmp_db: sqlite3.Connection, counted: list[int]
) -> None:
    older, newer = seed_rich_scan(tmp_db), seed_rich_scan(tmp_db)
    # One Alfa rule with two outcomes: two issue types, but one group to compare.
    tmp_db.execute("UPDATE page_a11y_findings SET rule_id = 'sia-r2' WHERE pipeline = 'alfa'")
    listed = [sites.report_counts(tmp_db, scan_id) for scan_id in (older, newer)]
    trend = site_history(tmp_db, newer).scans
    assert counted == [older, newer]

    assert [point.groups for point in trend] == [report.issue_count - 1 for report in listed]
    comparison = compare_reports(tmp_db, newer, compare_to=older)
    assert [(point.groups, point.occurrences) for point in trend] == [
        (totals.groups, totals.occurrences)
        for totals in (comparison.before_totals, comparison.after_totals)
    ]

    tmp_db.execute("DELETE FROM scans WHERE id = ?", (newer,))
    assert [point.id for point in site_history(tmp_db, older).scans] == [older]


def test_an_image_a_later_scan_classifies_again_is_counted_again(
    tmp_db: sqlite3.Connection,
) -> None:
    """Axcess keeps what it knows of an image once, for every report that has it."""
    scan_id = seed_rich_scan(tmp_db)
    before = issues.issue_counts(tmp_db, scan_id)
    for image_id, models in tmp_db.execute(
        "SELECT image_id, model_versions_json FROM analyses"
    ).fetchall():
        repo.upsert_analysis(
            tmp_db,
            image_id=image_id,
            vlm_classification="logo",
            model_versions=json.loads(models),
        )
    after = issues.issue_counts(tmp_db, scan_id)
    assert sorted(after) != sorted(before)
    assert sorted(after) == _of_the_list(tmp_db, scan_id)


def test_an_image_in_one_more_place_is_counted_there_too(tmp_db: sqlite3.Connection) -> None:
    """A report that is continued can meet an image again, and learn nothing new of it."""
    scan_id = seed_rich_scan(tmp_db)
    before = issues.issue_counts(tmp_db, scan_id)
    tmp_db.execute(
        "INSERT INTO page_images (page_id, image_id, position) "
        "SELECT pi.page_id, pi.image_id, 99 FROM page_images pi "
        "JOIN findings f ON f.image_id = pi.image_id WHERE f.scan_id = ? LIMIT 1",
        (scan_id,),
    )
    after = issues.issue_counts(tmp_db, scan_id)
    assert sum(count.occurrence_count for count in after) == (
        sum(count.occurrence_count for count in before) + 1
    )
    assert sorted(after) == _of_the_list(tmp_db, scan_id)


def test_a_report_still_being_saved_is_counted_again(tmp_db: sqlite3.Connection) -> None:
    scan_id = seed_rich_scan(tmp_db)
    tmp_db.execute(
        "UPDATE scans SET status = 'running', finished_at = NULL WHERE id = ?", (scan_id,)
    )
    issues.issue_counts(tmp_db, scan_id)

    pages = [row[0] for row in tmp_db.execute("SELECT id FROM pages WHERE scan_id = ?", (scan_id,))]
    for page_id in pages:
        _shared_element(tmp_db, scan_id, page_id, markup="<nav>")
    added = issues.IssueCount("axe", "axe:shared", "likely_barrier", 1)
    assert added in issues.issue_counts(tmp_db, scan_id)

    # Seen again, and no longer the same on each page. The rows keep their ids,
    # so the end of the scan is what says that they changed.
    for page_id in pages:
        _shared_element(tmp_db, scan_id, page_id, markup=f"<nav id={page_id}>")
    end_scan(tmp_db, scan_id, "completed")
    counts = issues.issue_counts(tmp_db, scan_id)
    assert added._replace(occurrence_count=len(pages)) in counts
    assert sorted(counts) == _of_the_list(tmp_db, scan_id)


def _shared_element(conn: sqlite3.Connection, scan_id: int, page_id: int, *, markup: str) -> None:
    repo.upsert_axe_violation(
        conn,
        page_id=page_id,
        scan_id=scan_id,
        rule_id="shared",
        wcag_sc=None,
        wcag_scs=None,
        wcag_level=None,
        impact="minor",
        help="",
        help_url="",
        target_selector="nav",
        failure_summary="",
        html_snippet=markup,
        target_hash="the same start of the markup",
    )


def test_the_report_counted_longest_ago_is_dropped_first(
    tmp_db: sqlite3.Connection, counted: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(issues, "_MAX_COUNTED_REPORTS", 2)
    first, second, third = (seed_rich_scan(tmp_db) for _ in range(3))
    for scan_id in (first, second, third, second, third, first):
        issues.issue_counts(tmp_db, scan_id)
    assert counted == [first, second, third, first]
    assert len(issues._counted_reports) == 2


def test_counts_match_the_issues_page_totals(tmp_db: sqlite3.Connection) -> None:
    """Issues are kinds of problem; occurrences are every place they appear."""
    scan_id = seed_rich_scan(tmp_db)
    [group] = group_scans(tmp_db, [_summary(scan_id, "https://a.example/", "completed")])
    rows = issues.list_issues(tmp_db, scan_id)
    assert group.most_recent_report_issue_count == len(rows)
    assert group.most_recent_report_occurrence_count == sum(r.occurrence_count for r in rows)
    assert group.most_recent_report_occurrence_count > group.most_recent_report_issue_count


@pytest.mark.parametrize("summary", ["", "Shift+Tab attempts", "Runtime playback measurement:"])
def test_every_check_is_counted_as_the_issue_list_counts_it(
    tmp_db: sqlite3.Connection, summary: str
) -> None:
    """A count reads less than the list does, so it is held to the list for each kind of row.

    The summary tells the older records of the keyboard and motion checks apart.
    """
    scan_id = seed_rich_scan(tmp_db)
    rules = {
        ("axe", "image-alt"),
        ("alfa", "sia-r2"),
        ("semantic", "semantic:2.4.6"),
        ("keyboard", "keyboard-trap-iframe"),
        ("focus", "focus-not-obscured"),
        ("visual", "visual-meaningful-sequence"),
        ("protected_image", "protected-image-of-text"),
        ("forms", "form-error-identification"),
        ("forms", "form-error-not-described"),
        ("markup", "a rule this version does not know"),
        *(("markup", rule_id) for rule_id in markup_base.RULES),
        # Each says how sure Axcess is of it, or when it is an older record.
        *((key, rule) for key in browser_checks.KEYS for rule in browser_checks.words(key).rules),
    }
    pages = [row[0] for row in tmp_db.execute("SELECT id FROM pages WHERE scan_id = ?", (scan_id,))]
    tmp_db.executemany(
        "INSERT INTO page_a11y_findings (scan_id, page_id, pipeline, rule_id, engine_outcome, "
        "target_selector, html_snippet, target_hash, failure_summary, help) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '')",
        [
            (scan_id, page_id, *rule, outcome, *target, f"{outcome} {target}", summary)
            for rule in rules
            for outcome in ("failed", "cant_tell")
            # An element the pages share, and a result about each page itself.
            for target in (("#menu", "<nav>"), ("html", "<html>"))
            for page_id in pages
        ],
    )
    counts = issues.issue_counts(tmp_db, scan_id)
    assert {count.review_lane for count in counts} == set(REVIEW_LANES)
    assert sorted(counts) == _of_the_list(tmp_db, scan_id)


def test_report_counts_reads_only_the_report_asked_for(tmp_db: sqlite3.Connection) -> None:
    """One report's counts never include another report's evidence."""
    first = seed_rich_scan(tmp_db)
    second = seed_rich_scan(tmp_db)
    rows = issues.list_issues(tmp_db, first)
    counts = sites.report_counts(tmp_db, first)
    assert counts.issue_count == len(rows)
    assert counts.occurrence_count == sum(r.occurrence_count for r in rows)
    # Deleting the second report's evidence leaves the first one's counts.
    tmp_db.execute("DELETE FROM findings WHERE scan_id = ?", (second,))
    tmp_db.execute("DELETE FROM page_a11y_findings WHERE scan_id = ?", (second,))
    assert sites.report_counts(tmp_db, first) == counts
    assert sites.report_counts(tmp_db, second).occurrence_count == 0


@pytest.mark.parametrize(
    ("axe_pages", "alfa_pages", "expected"),
    [(3, 0, ["axe"]), (0, 2, ["alfa"]), (3, 2, ["axe", "alfa"]), (0, 0, [])],
)
def test_a_scan_lists_the_rule_checks_that_checked_a_page(
    axe_pages: int, alfa_pages: int, expected: list[str]
) -> None:
    from audit.web.server import _scan_row_to_summary

    row = {
        "id": 1,
        "seed_url": "https://a.example/",
        "status": "completed",
        "axe_pages_scanned": axe_pages,
        "alfa_pages_scanned": alfa_pages,
    }
    assert _scan_row_to_summary(row)["rule_checks"] == expected


def test_a_scan_without_the_counters_does_not_claim_no_rule_check_ran() -> None:
    from audit.web.server import _scan_row_to_summary

    row = {"id": 1, "seed_url": "https://a.example/", "status": "completed"}
    assert _scan_row_to_summary(row)["rule_checks"] is None


def test_the_list_comes_without_waiting_for_its_counts(
    tmp_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Reports list shows its rows first: a large report takes seconds to count."""
    scan_id = seed_rich_scan(tmp_db)
    monkeypatch.setattr(sites, "report_counts", lambda *_: pytest.fail("counted"))
    summaries = [_summary(scan_id, "https://a.example/", "completed")]
    [group] = group_scans(tmp_db, summaries, counts=False)
    assert group.most_recent_report is not None
    assert group.most_recent_report_occurrence_count is None
