"""Every scan ends with one ``crawl.ended`` log line that says why.

A scan that saved 6 of 18 pages could not be explained afterwards
(2026-12-03): a Stop, quitting the app and a closed browser all left the row
"interrupted" with no reason, and the log ended on a ``crawl.unvisited``
count.
"""

from __future__ import annotations

import sqlite3

import pytest
from structlog.testing import capture_logs

from audit.crawler.orchestrator import CrawlSummary, _crawl_end_reason, _log_crawl_ended

SEED = "https://site.example.test/"


def _summary(status: str, pages: int) -> CrawlSummary:
    summary = CrawlSummary(scan_id=1, seed_url=SEED)
    summary.status = status
    summary.pages_fetched = pages
    return summary


@pytest.mark.parametrize(
    ("status", "pages", "max_pages", "cancelled", "browser_closed", "reason"),
    [
        ("interrupted", 6, 30, True, False, "cancelled"),
        # A Stop that lands as the browser goes is still a Stop.
        ("interrupted", 6, 30, True, True, "cancelled"),
        ("interrupted", 6, 30, False, True, "browser_closed"),
        ("completed", 30, 30, False, False, "page_limit"),
        ("completed", 6, 30, False, False, "no_more_pages"),
        ("completed", 6, None, False, False, "no_more_pages"),
        ("failed", 0, 30, False, False, "failed"),
    ],
)
def test_the_reason_names_how_the_crawl_stopped(
    status: str,
    pages: int,
    max_pages: int | None,
    cancelled: bool,
    browser_closed: bool,
    reason: str,
) -> None:
    assert (
        _crawl_end_reason(
            _summary(status, pages),
            max_pages=max_pages,
            cancelled=cancelled,
            browser_closed=browser_closed,
        )
        == reason
    )


def test_the_line_carries_the_scans_coverage(tmp_db: sqlite3.Connection) -> None:
    scan_id = int(
        tmp_db.execute(
            "INSERT INTO scans (seed_url, status, config_json, page_count, pages_found) "
            "VALUES (?, 'interrupted', '{}', 6, 18)",
            (SEED,),
        ).lastrowid
        or 0
    )
    summary = _summary("interrupted", 6)
    summary.errors = 2

    with capture_logs() as logs:
        _log_crawl_ended(
            tmp_db, scan_id, summary, max_pages=30, cancelled=True, browser_closed=False
        )

    assert logs == [
        {
            "event": "crawl.ended",
            "log_level": "info",
            "scan_id": scan_id,
            "status": "interrupted",
            "reason": "cancelled",
            "pages_visited": 6,
            "pages_found": 18,
            "max_pages": 30,
            "errors": 2,
        }
    ]


def test_a_database_error_never_stops_the_line(tmp_db: sqlite3.Connection) -> None:
    tmp_db.close()

    with capture_logs() as logs:
        _log_crawl_ended(
            tmp_db,
            1,
            _summary("completed", 30),
            max_pages=30,
            cancelled=False,
            browser_closed=False,
        )

    assert logs[0]["reason"] == "page_limit"
    assert logs[0]["pages_visited"] is None
