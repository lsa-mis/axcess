"""Migration 0059: a new browser check needs no migration of its own.

An occurrence can carry the name of any check, and each check's counts are rows, not
columns. What older reports counted is copied, and the rollback puts it back.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from audit.db import repo

MIGRATION = Path(__file__).parents[2] / "src/audit/db/migrations/0059_any_check"
#: Where the counts were before, and where they are now.
MOVED = {
    "keyboard_pages_probed": ("keyboard", "pages"),
    "responsive_pages_probed": ("responsive", "pages"),
    "focus_pages_checked": ("focus", "pages"),
    "markup_pages_checked": ("markup", "pages"),
    "motion_pages_checked": ("visual", "pages"),
    "reading_order_pages_checked": ("visual", "reading_order_pages"),
    "forms_pages_checked": ("forms", "pages"),
    "forms_pressed": ("forms", "pressed"),
    "forms_skipped": ("forms", "skipped"),
    "forms_not_checked": ("forms", "not_checked"),
}


def _page(conn: sqlite3.Connection) -> tuple[int, int]:
    scan = conn.execute(
        "INSERT INTO scans (seed_url, status, config_json) "
        "VALUES ('https://x.test/', 'completed', '{}')"
    ).lastrowid
    page = conn.execute(
        "INSERT INTO pages (scan_id, url_normalized, render_mode) "
        "VALUES (?, 'https://x.test/', 'js')",
        (scan,),
    ).lastrowid
    return int(scan or 0), int(page or 0)


def _insert(conn: sqlite3.Connection, scan: int, page: int, pipeline: str) -> None:
    conn.execute(
        "INSERT INTO page_a11y_findings (page_id, scan_id, rule_id, help, target_selector, "
        "target_hash, pipeline) VALUES (?, ?, 'r', 'h', 'input', ?, ?)",
        (page, scan, pipeline, pipeline),
    )


def _pipelines(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT pipeline FROM page_a11y_findings ORDER BY 1")]


def test_forward_rollback_forward(tmp_db: sqlite3.Connection) -> None:
    scan, page = _page(tmp_db)
    for pipeline in ("axe", "forms", "a_new_check"):
        _insert(tmp_db, scan, page, pipeline)
    for number, (check, name) in enumerate(MOVED.values(), start=1):
        repo.add_check_counts(tmp_db, scan_id=scan, check=check, counts={name: number})

    tmp_db.executescript(MIGRATION.with_suffix(".rollback.sql").read_text())
    assert _pipelines(tmp_db) == ["axe", "forms"]
    with pytest.raises(sqlite3.IntegrityError):
        _insert(tmp_db, scan, page, "a_new_check")
    row = tmp_db.execute("SELECT * FROM scans WHERE id = ?", (scan,)).fetchone()
    assert {column: row[column] for column in MOVED} == {
        column: number for number, column in enumerate(MOVED, start=1)
    }

    tmp_db.executescript(MIGRATION.with_suffix(".sql").read_text())
    _insert(tmp_db, scan, page, "a_new_check")
    assert _pipelines(tmp_db) == ["a_new_check", "axe", "forms"]
    counts = repo.check_counts(tmp_db, scan)
    assert [counts[check][name] for check, name in MOVED.values()] == list(range(1, len(MOVED) + 1))
    indexes = {r[0] for r in tmp_db.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert {"idx_a11y_pipeline", "idx_a11y_rule_lookup"} <= indexes


def test_counts_add_up_and_go_with_their_scan(tmp_db: sqlite3.Connection) -> None:
    scan, _ = _page(tmp_db)
    for _ in range(2):
        repo.add_check_counts(
            tmp_db, scan_id=scan, check="forms", counts={"pages": 1, "skipped": 0}
        )
    assert repo.check_counts(tmp_db, scan)["forms"] == {"pages": 2}
    tmp_db.execute("DELETE FROM scans WHERE id = ?", (scan,))
    assert tmp_db.execute("SELECT COUNT(*) FROM scan_check_counts").fetchone()[0] == 0


def test_a_name_that_no_check_has_is_refused(tmp_db: sqlite3.Connection) -> None:
    """The table takes any name now, so the code is what catches a misspelt one."""
    scan, page = _page(tmp_db)
    with pytest.raises(ValueError, match="keybord"):
        repo.add_check_counts(tmp_db, scan_id=scan, check="keybord", counts={"pages": 1})
    row = {"rule_id": "r", "help": "h", "help_url": "", "target_selector": "a"}
    more = {"failure_summary": "", "html_snippet": "", "target_hash": "t", "criterion_sc": None}
    wcag = dict.fromkeys(("wcag_sc", "wcag_scs", "wcag_level", "impact"))
    with pytest.raises(ValueError, match="keybord"):
        repo.upsert_check_finding(
            tmp_db, page_id=page, scan_id=scan, pipeline="keybord", **row, **more, **wcag
        )
