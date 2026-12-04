"""Every path ends a scan the same way (``audit.db.reports.end_scan``).

The sign-in scan's finish wrote its status and finish time but not its page
count or pages found, which a stopped or failed scan that saved pages needs
to be a report. Each path had its own UPDATE; now they share one.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from audit.db import repo
from audit.db.reports import end_scan
from audit.db.schema import connect
from audit.web import server as srv


def _scan_with_pages(conn: sqlite3.Connection, pages: int) -> int:
    scan_id = int(
        conn.execute(
            "INSERT INTO scans (seed_url, status, config_json) "
            "VALUES ('https://x.test/', 'running', '{}')"
        ).lastrowid
        or 0
    )
    for n in range(pages):
        repo.upsert_page(
            conn,
            scan_id=scan_id,
            url_normalized=f"https://x.test/{n}",
            status_code=200,
            title=str(n),
            render_mode="js",
            html_hash="0" * 64,
        )
    conn.commit()
    return scan_id


def test_end_scan_writes_status_reason_and_page_count(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan_with_pages(tmp_db, 3)
    end_scan(tmp_db, scan_id, "failed", reason="It stopped.", errors=2)
    row = tmp_db.execute(
        "SELECT status, failure_reason, page_count, error_count, finished_at "
        "FROM scans WHERE id = ?",
        (scan_id,),
    ).fetchone()
    assert tuple(row)[:4] == ("failed", "It stopped.", 3, 2)
    assert row["finished_at"] is not None


def test_keep_finished_at_keeps_the_first_finish_time(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan_with_pages(tmp_db, 1)
    tmp_db.execute("UPDATE scans SET finished_at = '2026-01-01 00:00:00' WHERE id = ?", (scan_id,))
    end_scan(tmp_db, scan_id, "interrupted", keep_finished_at=True)
    (finished,) = tmp_db.execute(
        "SELECT finished_at FROM scans WHERE id = ?", (scan_id,)
    ).fetchone()
    assert str(finished).startswith("2026-01-01 00:00:00")


def test_a_sign_in_scan_that_fails_keeps_its_page_count(tmp_path: Path, migrate_db: object) -> None:
    db_path = tmp_path / "audit.db"
    conn = connect(db_path)
    migrate_db(conn)  # type: ignore[operator]
    scan_id = _scan_with_pages(conn, 2)
    conn.close()

    srv._finish_local_login_scan(db_path, scan_id, "failed", "The sign-in did not carry.")

    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT status, failure_reason, page_count FROM scans WHERE id = ?", (scan_id,)
        ).fetchone()
    finally:
        conn.close()
    assert tuple(row) == ("failed", "The sign-in did not carry.", 2)
