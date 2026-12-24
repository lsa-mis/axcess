"""Public reports grouped by site, for the Reports list.

A site is a normalized seed scope, the same key that decides which earlier
report a scan is compared with, so the list and "compare to previous" never
disagree about whether two reports cover the same site. A report whose
address had wildcards is the site its pattern names
(``comparison.report_site``), so ``*.mheducation.com`` is a row of its own.

Each group names two scans that can differ: the most recent scan of any
status, and the most recent *report*: a completed scan, or any scan that
ended with saved pages, however it ended (``page_count`` stays 0 until a
scan ends). Issue and occurrence counts use the
canonical issue projection, so they match the totals the Issues page shows
for that report.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterable
from typing import Any, Literal

from pydantic import BaseModel

from audit.web import issues


class ScanSummaryModel(BaseModel):
    """The ``ScanSummary`` shape ``GET /api/scans`` returns per row."""

    id: int
    #: Where the scan started. For an address with wildcards, one site of
    #: many: name the report by ``address``, and group it by ``site_url``.
    seed_url: str
    #: The address as it was typed: ``https://*.mheducation.com/`` for an
    #: address with wildcards, the start address for every other report.
    address: str
    #: The site the report is of (``comparison.report_site``): the key the
    #: list groups by and Compare reports pairs by.
    site_url: str
    status: str
    page_count: int
    dom_state_count: int
    finding_count: int
    #: The rule checks that checked at least one page ("axe", "alfa"), or
    #: ``None`` when the scan row did not carry the counters.
    rule_checks: list[Literal["axe", "alfa"]] | None = None
    started_at: str | None
    finished_at: str | None
    #: Not finished: Axcess closed mid-scan with addresses still waiting,
    #: so Continue scan can carry it on (``audit.web.continuing``).
    can_continue: bool = False
    #: Running, and waiting for its site to answer again after the
    #: connection was lost (``audit.crawler.connection``).
    waiting_for_connection: bool = False
    #: Running, and waiting for a person to pass a bot check in the scan's
    #: window (``audit.crawler.bot_check_pause``).
    waiting_for_bot_check: bool = False
    #: The start address had a ``user:password@``, which Axcess does not
    #: keep, so Continue scan asks for it again (``audit.web.continuing``).
    start_address_sign_in: bool = False
    #: What a person signs in to before Continue scan can carry an unfinished
    #: report on: the site, Google, or the start address. None when nothing.
    continue_sign_in: Literal["site", "google", "address"] | None = None


class SiteGroup(BaseModel):
    """Every public report of one site, newest first."""

    site_url: str
    scan_count: int
    report_count: int
    most_recent: ScanSummaryModel
    most_recent_report: ScanSummaryModel | None
    # Unified issue groups in ``most_recent_report``; null when there is none.
    most_recent_report_issue_count: int | None
    # Occurrences across those issues, the Issues page's "all evidence"
    # total; null when the site has no report yet.
    most_recent_report_occurrence_count: int | None
    # The same two counts for the levels the Issues page shows when it opens
    # (``audit.labels.DEFAULT_REVIEW_LANES``, every level since 2026-11-13).
    most_recent_report_shown_issue_count: int | None
    most_recent_report_shown_occurrence_count: int | None
    scans: list[ScanSummaryModel]


class ReportCounts(BaseModel):
    """The two issue counts of one report, as the Issues page counts them.

    Field names are the data's: ``issue_count`` is unified issue groups (the
    interface's "issue types") and ``occurrence_count`` is every place
    they appear (the interface's "occurrences").
    """

    issue_count: int
    occurrence_count: int
    # What the Issues page shows when it opens: the levels in
    # ``audit.labels.DEFAULT_REVIEW_LANES``, every level since 2026-11-13, so
    # these equal the totals above; kept so the field names stay stable.
    shown_issue_count: int
    shown_occurrence_count: int


def report_counts(conn: sqlite3.Connection, scan_id: int) -> ReportCounts:
    """Counts for one report, from the same cache as the site list."""
    issue_count, occurrence_count, shown_issues, shown_occurrences = _issue_count(conn, scan_id)
    return ReportCounts(
        issue_count=issue_count,
        occurrence_count=occurrence_count,
        shown_issue_count=shown_issues,
        shown_occurrence_count=shown_occurrences,
    )


def group_scans(conn: sqlite3.Connection, summaries: Iterable[dict[str, Any]]) -> list[SiteGroup]:
    """Group scan summaries by site, most recently scanned site first.

    "Most recent" is by report id, which increases with creation and never
    ties, so a scan without a start time still has a defined place.
    """
    by_site: dict[str, list[dict[str, Any]]] = {}
    for summary in sorted(summaries, key=lambda s: int(s["id"]), reverse=True):
        by_site.setdefault(str(summary["site_url"]), []).append(summary)

    groups: list[SiteGroup] = []
    for site_url, scans in by_site.items():
        reports = [scan for scan in scans if scan["status"] == "completed" or scan["page_count"]]
        latest_report = reports[0] if reports else None
        counts = _issue_count(conn, int(latest_report["id"])) if latest_report else None
        groups.append(
            SiteGroup(
                site_url=site_url,
                scan_count=len(scans),
                report_count=len(reports),
                most_recent=ScanSummaryModel(**scans[0]),
                most_recent_report=(ScanSummaryModel(**latest_report) if latest_report else None),
                most_recent_report_issue_count=counts[0] if counts else None,
                most_recent_report_occurrence_count=counts[1] if counts else None,
                most_recent_report_shown_issue_count=counts[2] if counts else None,
                most_recent_report_shown_occurrence_count=counts[3] if counts else None,
                scans=[ScanSummaryModel(**scan) for scan in scans],
            )
        )
    return groups


# Issue counts of reports, by database file and report id, with the
# evidence they were counted from. Reports polls every few seconds while a scan runs, and
# building the full issue list for every site on every poll grew with the
# number of sites times their evidence. An ended report's count changes
# only if its evidence does (rewriting its image findings changes it), so the
# cheap fingerprint below decides when to count again.
_issue_counts: dict[tuple[str, int], tuple[tuple[int, ...], tuple[int, int, int, int]]] = {}
_issue_counts_lock = threading.Lock()


def _evidence_fingerprint(conn: sqlite3.Connection, scan_id: int) -> tuple[int, ...]:
    """How many evidence rows the report has, and its newest row ids."""
    row = conn.execute(
        "SELECT "
        "(SELECT COUNT(*) FROM page_a11y_findings WHERE scan_id = ?), "
        "(SELECT COALESCE(MAX(id), 0) FROM page_a11y_findings WHERE scan_id = ?), "
        "(SELECT COUNT(*) FROM findings WHERE scan_id = ?), "
        "(SELECT COALESCE(MAX(id), 0) FROM findings WHERE scan_id = ?)",
        (scan_id, scan_id, scan_id, scan_id),
    ).fetchone()
    return tuple(int(value) for value in row)


def _issue_count(conn: sqlite3.Connection, scan_id: int) -> tuple[int, int, int, int]:
    """Issues and occurrences in a report, as the Issues page counts them.

    All of them first, then those the Issues page shows when it opens.
    """
    # The file as well as the id: report ids start at 1 in every database.
    key = (str(conn.execute("PRAGMA database_list").fetchone()[2]), scan_id)
    fingerprint = _evidence_fingerprint(conn, scan_id)
    with _issue_counts_lock:
        cached = _issue_counts.get(key)
    if cached is not None and cached[0] == fingerprint:
        return cached[1]
    rows = issues.list_issues(conn, scan_id)
    shown = issues.default_view_counts(rows)
    counts = (
        len(rows),
        sum(row.occurrence_count for row in rows),
        shown["issue_types"],
        shown["occurrences"],
    )
    with _issue_counts_lock:
        _issue_counts[key] = (fingerprint, counts)
    return counts
