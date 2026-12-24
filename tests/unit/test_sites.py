"""Reports grouped by site: the scan each headline number comes from."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

import pytest
from support.rich_scan import seed_rich_scan

from audit.web import sites
from audit.web.comparison import report_site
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


def test_a_completed_reports_issue_count_is_reused_until_its_evidence_changes(
    tmp_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []
    real = sites.issues.list_issues

    def counting(conn: sqlite3.Connection, scan_id: int) -> list[Any]:
        calls.append(scan_id)
        return real(conn, scan_id)

    monkeypatch.setattr(sites.issues, "list_issues", counting)
    monkeypatch.setattr(sites, "_issue_counts", {})
    scan_id = seed_rich_scan(tmp_db)
    summaries = [_summary(scan_id, "https://a.example/", "completed")]

    [first] = group_scans(tmp_db, summaries)
    [again] = group_scans(tmp_db, summaries)
    assert calls == [scan_id]
    assert again.most_recent_report_issue_count == first.most_recent_report_issue_count
    assert again.most_recent_report_occurrence_count == first.most_recent_report_occurrence_count

    # Changed evidence (``audit synthesize`` can rewrite a completed report's
    # image findings) is counted again.
    tmp_db.execute(
        "DELETE FROM findings WHERE id = (SELECT MAX(id) FROM findings WHERE scan_id = ?)",
        (scan_id,),
    )
    group_scans(tmp_db, summaries)
    assert calls == [scan_id, scan_id]


def test_counts_match_the_issues_page_totals(tmp_db: sqlite3.Connection) -> None:
    """Issues are kinds of problem; occurrences are every place they appear."""
    scan_id = seed_rich_scan(tmp_db)
    [group] = group_scans(tmp_db, [_summary(scan_id, "https://a.example/", "completed")])
    rows = sites.issues.list_issues(tmp_db, scan_id)
    assert group.most_recent_report_issue_count == len(rows)
    assert group.most_recent_report_occurrence_count == sum(r.occurrence_count for r in rows)
    assert group.most_recent_report_occurrence_count > group.most_recent_report_issue_count


def test_report_counts_reads_only_the_report_asked_for(tmp_db: sqlite3.Connection) -> None:
    """One report's counts never include another report's evidence."""
    first = seed_rich_scan(tmp_db)
    second = seed_rich_scan(tmp_db)
    rows = sites.issues.list_issues(tmp_db, first)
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
