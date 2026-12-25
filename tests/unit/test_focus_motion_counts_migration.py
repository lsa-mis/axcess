"""Migration 0058: a scan keeps on how many pages the focus check and the two
parts of the motion check gave a result.

Forward, rollback and forward again; the counts start at zero. The scan's
settings say that it kept them, so a zero in an older report is not a count.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from audit.crawler.orchestrator import CrawlConfig, _ensure_scan, config_json_for_scan

MIGRATION = Path(__file__).parents[2] / "src/audit/db/migrations/0058_focus_motion_counts"
COUNTS = "focus_pages_checked, motion_pages_checked, reading_order_pages_checked"
COLUMNS = set(COUNTS.split(", "))
MARK = "focus_visual_coverage_version"
SEED = "https://x.test/"


def _columns(conn: sqlite3.Connection) -> set[str]:
    return {r[1] for r in conn.execute("PRAGMA table_info(scans)")}


def _scan(conn: sqlite3.Connection, config: dict[str, object]) -> int:
    return int(
        conn.execute(
            "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'interrupted', ?)",
            (SEED, json.dumps(config)),
        ).lastrowid
        or 0
    )


def test_forward_rollback_forward_and_counting(tmp_db: sqlite3.Connection) -> None:
    scan = _scan(tmp_db, {MARK: 1, "seed_url": SEED})
    tmp_db.execute("UPDATE scans SET focus_pages_checked = 2, motion_pages_checked = 1")
    read = f"SELECT {COUNTS} FROM scans WHERE id = ?"  # noqa: S608 - fixed SQL
    assert tuple(tmp_db.execute(read, (scan,)).fetchone()) == (2, 1, 0)

    tmp_db.executescript(MIGRATION.with_suffix(".rollback.sql").read_text())
    assert not COLUMNS & _columns(tmp_db)
    # The mark goes with the counts, or the report would claim the zeros below.
    [stored] = tmp_db.execute("SELECT config_json FROM scans WHERE id = ?", (scan,)).fetchone()
    assert json.loads(stored) == {"seed_url": SEED}
    tmp_db.executescript(MIGRATION.with_suffix(".sql").read_text())
    assert _columns(tmp_db) >= COLUMNS
    assert tuple(tmp_db.execute(read, (scan,)).fetchone()) == (0, 0, 0)


@pytest.mark.parametrize(
    ("stored", "has_pages", "keeps_the_mark"),
    [
        # Made since 0058, then cut off: both runs count, so the total is true.
        ({MARK: 1}, True, True),
        # Begun before 0058: the first pages were never counted.
        ({}, True, False),
        # The row a new scan just made has no page yet.
        ({}, False, True),
    ],
    ids=["counted from the start", "begun before the counts", "no page yet"],
)
@pytest.mark.parametrize("mark", [MARK, "counts_answers_version"])
def test_a_continued_scan_says_whether_its_counts_are_whole(
    tmp_db: sqlite3.Connection,
    mark: str,
    stored: dict[str, object],
    has_pages: bool,
    keeps_the_mark: bool,
) -> None:
    """``counts_answers_version`` says that a page where a check failed was never counted,
    which is not true of a report whose first pages were counted the old way."""
    stored = {mark: 1} if stored else {}
    assert json.loads(config_json_for_scan(CrawlConfig(seed_url=SEED)))[mark] == 1
    scan = _scan(tmp_db, stored)
    if has_pages:
        tmp_db.execute(
            "INSERT INTO pages (scan_id, url_normalized, render_mode) VALUES (?, ?, 'js')",
            (scan, SEED),
        )
    assert _ensure_scan(tmp_db, SEED, CrawlConfig(seed_url=SEED, scan_id=scan)) == scan
    config = json.loads(
        tmp_db.execute("SELECT config_json FROM scans WHERE id = ?", (scan,)).fetchone()[0]
    )
    assert (mark in config) is keeps_the_mark
