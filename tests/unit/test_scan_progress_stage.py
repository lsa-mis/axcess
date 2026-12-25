"""A running scan's stage: a scan at its page limit is preparing its report.

The crawler stops taking pages at the limit and leaves the other pages it
found waiting in the queue (report 78: 5 visited, 71 still waiting), so
"nothing waiting" alone never marked such a scan as preparing its report,
and its progress bar could not reach 100%.
"""

from __future__ import annotations

import sqlite3

from audit.crawler import live_progress
from audit.db import queue
from audit.web.server import _scan_progress, _scan_row_to_summary


def _scan_with_jobs(conn: sqlite3.Connection, *, completed: int, pending: int) -> int:
    scan_id = conn.execute(
        "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'running', '{}')",
        ("https://site.test/",),
    ).lastrowid
    assert scan_id is not None
    for n in range(completed + pending):
        queue.enqueue(conn, "fetch", {"url": f"https://site.test/{n}", "scan_id": scan_id})
    conn.execute(
        "UPDATE jobs SET state = 'completed' WHERE id IN "
        "(SELECT id FROM jobs WHERE json_extract(payload_json, '$.scan_id') = ? "
        "ORDER BY id LIMIT ?)",
        (scan_id, completed),
    )
    return int(scan_id)


def test_a_scan_at_its_page_limit_is_preparing_its_report(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan_with_jobs(tmp_db, completed=5, pending=71)

    progress = _scan_progress(tmp_db, scan_id, page_limit=5, pages_saved=5)

    assert progress["stage"] == "preparing_report"
    assert progress["eta"]["state"] == "finalizing"


def test_a_scan_below_its_page_limit_is_still_scanning(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan_with_jobs(tmp_db, completed=3, pending=71)

    assert _scan_progress(tmp_db, scan_id, page_limit=5, pages_saved=3)["stage"] == "scanning"
    # Without a limit, waiting pages keep it scanning, as before.
    assert _scan_progress(tmp_db, scan_id, pages_saved=5)["stage"] == "scanning"


def test_a_scan_waiting_for_its_connection_says_so(tmp_db: sqlite3.Connection) -> None:
    """While the site does not answer, the stage, estimate and connection say so.

    The scan is held by ``audit.crawler.connection``, which records the wait
    in ``live_progress``; nothing about it is in the database.
    """
    scan_id = _scan_with_jobs(tmp_db, completed=3, pending=40)
    live_progress.connection_lost(scan_id, host="bus.umich.edu", check_every_seconds=10.0)
    try:
        progress = _scan_progress(tmp_db, scan_id)
        badge = _scan_row_to_summary(
            {"id": scan_id, "seed_url": "https://bus.umich.edu/", "status": "running"}
        )["waiting_for_connection"]
        live_progress.connection_back(scan_id)
        after = _scan_progress(tmp_db, scan_id)
    finally:
        live_progress.forget(scan_id)

    assert progress["stage"] == "waiting_for_connection"
    assert progress["eta"]["state"] == "waiting"
    assert progress["connection"]["host"] == "bus.umich.edu"
    assert progress["connection"]["check_every_seconds"] == 10
    assert progress["connection"]["since"]
    assert badge is True
    # Back: scanning again, and the wait is no longer reported.
    assert after["stage"] == "scanning"
    assert after["connection"] is None


def test_a_scan_waiting_at_a_bot_check_says_so(tmp_db: sqlite3.Connection) -> None:
    """The page that met it, whose check it is, and the badge (2026-12-22)."""
    scan_id = _scan_with_jobs(tmp_db, completed=3, pending=40)
    row = {"id": scan_id, "seed_url": "https://site.test/", "status": "running"}
    live_progress.bot_check_waiting(scan_id, url="https://site.test/4", service="cloudflare")
    try:
        progress = _scan_progress(tmp_db, scan_id)
        badge = _scan_row_to_summary(row)
        stopped = _scan_row_to_summary({**row, "status": "interrupted"})
        live_progress.bot_check_over(scan_id)
        after = _scan_progress(tmp_db, scan_id)
    finally:
        live_progress.forget(scan_id)

    assert progress["stage"] == "waiting_for_bot_check"
    assert progress["eta"]["state"] == "waiting"
    assert progress["bot_check"]["url"] == "https://site.test/4"
    assert progress["bot_check"]["service"] == "cloudflare"
    assert progress["bot_check"]["since"]
    assert badge["waiting_for_bot_check"] is True
    assert badge["waiting_for_connection"] is False
    assert stopped["waiting_for_bot_check"] is False
    assert after["stage"] == "scanning"
    assert after["bot_check"] is None


def test_only_a_running_scan_can_be_waiting_for_its_connection(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id = _scan_with_jobs(tmp_db, completed=3, pending=0)
    live_progress.connection_lost(scan_id, host="bus.umich.edu", check_every_seconds=10.0)
    try:
        summary = _scan_row_to_summary(
            {"id": scan_id, "seed_url": "https://bus.umich.edu/", "status": "interrupted"}
        )
    finally:
        live_progress.forget(scan_id)

    assert summary["waiting_for_connection"] is False


def test_a_scan_reading_sitemaps_after_its_page_limit_says_so(tmp_db: sqlite3.Connection) -> None:
    """Past the page limit the crawl may still read sitemaps (2026-12-19).

    "Preparing your report" was not true then. The crawl records the
    reading in ``live_progress``; when it is done, the stage is the report's.
    """
    scan_id = _scan_with_jobs(tmp_db, completed=5, pending=71)
    live_progress.reading_sitemaps(scan_id, reading=True)
    try:
        reading = _scan_progress(tmp_db, scan_id, page_limit=5, pages_saved=5)
        live_progress.reading_sitemaps(scan_id, reading=False)
        done = _scan_progress(tmp_db, scan_id, page_limit=5, pages_saved=5)
    finally:
        live_progress.forget(scan_id)

    assert reading["stage"] == "reading_sitemaps"
    assert reading["eta"]["state"] == "sitemaps"
    assert done["stage"] == "preparing_report"


def test_a_scan_reading_sitemaps_while_pages_load_is_scanning(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan_with_jobs(tmp_db, completed=3, pending=71)
    live_progress.reading_sitemaps(scan_id, reading=True)
    try:
        progress = _scan_progress(tmp_db, scan_id, page_limit=50, pages_saved=3)
    finally:
        live_progress.forget(scan_id)
    assert progress["stage"] == "scanning"
