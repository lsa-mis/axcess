"""The tables of migrations 0060 and 0063 say what reading every occurrence says.

SQLite's triggers keep them, so whatever writes an occurrence must leave the
same rows as ``numbers=True``, which reads the occurrences themselves.
"""

from __future__ import annotations

import importlib.util
import random
import sqlite3
from pathlib import Path
from unittest import mock

import pytest
from support.rich_scan import dom_finding, seed_rich_scan

from audit import browser_checks
from audit.db import repo
from audit.web import issues

_TABLES = ("report_issue_pages", "report_elements", "report_issues")
_MIGRATIONS = Path(issues.__file__).parents[1] / "db" / "migrations"
#: The last four never merge: they are about the whole page.
_TARGETS = ("#menu", "#logo", "li:nth-child(2)", "html", " BODY\n", "", '{"type": "document"}')


def _agree(conn: sqlite3.Connection, scan_id: int) -> None:
    whole = issues.list_issues(conn, scan_id)
    screen = issues.list_issues(conn, scan_id, numbers=False)
    assert [issues.without_numbers(row) for row in screen] == [
        issues.without_numbers(row) for row in whole
    ]
    assert {
        (c.issue_key, c.review_lane, c.occurrence_count) for c in issues.issue_counts(conn, scan_id)
    } == {(row.issue_key, row.review_lane, row.occurrence_count) for row in whole}
    assert issues.review_counts(conn, scan_id, screen) == issues.review_counts(conn, scan_id, whole)


def _write_at_random(conn: sqlite3.Connection, scan_id: int, luck: random.Random) -> None:
    """What scans and people do: pages in any order, seen again, and statuses."""
    for number in range(12):
        conn.execute(
            "INSERT INTO pages (scan_id, url_normalized, status_code, render_mode, title) "
            "VALUES (?, ?, 200, 'js', ?)",
            (scan_id, f"https://example.edu/{luck.randrange(10**6)}-{number}", f"Page {number}"),
        )
    pages = [row[0] for row in conn.execute("SELECT id FROM pages WHERE scan_id = ?", (scan_id,))]
    for _ in range(300):
        target, code = luck.choice(_TARGETS), luck.choice(("<a>", "<b>", None))
        pipeline, outcome = luck.choice(
            (
                ("axe", "failed"),
                ("axe", "cant_tell"),
                ("alfa", "cant_tell"),
                *((check, "failed") for check in browser_checks.KEYS),
            )
        )
        try:
            dom_finding(
                conn,
                scan_id=scan_id,
                page_id=luck.choice(pages),
                pipeline=pipeline,
                rule_id=f"{pipeline}-rule-{luck.randrange(2)}",
                engine_outcome=outcome,
                help_text="Fixture",
                target=target,
                impact=luck.choice(("critical", "minor")),
                html_snippet=code,
                revealed_by=luck.choice((None, "#open")),
                status=luck.choice(("new", "remediated")),
            )
        except sqlite3.IntegrityError:
            continue  # That page has it.
    numbers = [row[0] for row in conn.execute("SELECT id FROM page_a11y_findings")]
    for status in ("reviewing", "accepted_risk", "new"):
        repo.bulk_set_a11y_findings_status(
            conn, finding_ids=luck.sample(numbers, 60), status=status, rationale="Because."
        )


@pytest.mark.parametrize("seed", range(5))
def test_the_tables_agree_whatever_is_written(tmp_db: sqlite3.Connection, seed: int) -> None:
    luck = random.Random(seed)  # noqa: S311, test data
    scan_id = seed_rich_scan(tmp_db)
    _agree(tmp_db, scan_id)
    _write_at_random(tmp_db, scan_id, luck)
    _agree(tmp_db, scan_id)

    # 0061 fills them for an older report with the same as the triggers wrote.
    kept = [_rows(tmp_db, table) for table in _TABLES]
    for table in _TABLES:
        tmp_db.execute(f"DELETE FROM {table}")  # noqa: S608, fixed tables
    # When 0061 runs there are no triggers yet, nor 0063's columns.
    for (trigger,) in tmp_db.execute(
        "SELECT name FROM sqlite_master WHERE type = 'trigger' AND name GLOB 'report_*'"
    ).fetchall():
        tmp_db.execute(f"DROP TRIGGER {trigger}")
    spec = importlib.util.spec_from_file_location(
        "fill", _MIGRATIONS / "0061_fill_report_elements.py"
    )
    assert spec and spec.loader
    fill = importlib.util.module_from_spec(spec)
    with mock.patch("yoyo.step", lambda *args, **kwargs: None):
        spec.loader.exec_module(fill)
    fill.apply_step(tmp_db)
    counting = (_MIGRATIONS / "0063_count_report_issues.sql").read_text()
    tmp_db.executescript(counting[counting.index("UPDATE") : counting.index("CREATE TRIGGER")])
    assert [_rows(tmp_db, table) for table in _TABLES] == kept


def _rows(conn: sqlite3.Connection, table: str) -> list[tuple[object, ...]]:
    """A table's rows, with an issue type's key for its number."""
    names = {row[0]: tuple(row[2:5]) for row in conn.execute("SELECT * FROM report_issues")}
    start = {"report_elements": 1, "report_issues": 1, "report_issue_pages": 0}[table]
    rows = [tuple(row)[start:] for row in conn.execute(f"SELECT * FROM {table}")]  # noqa: S608
    if table != "report_issues":
        rows = [(names[row[0]], *row[1:]) for row in rows]
    return sorted(rows, key=repr)


def test_what_a_scan_never_does_is_counted_from_the_occurrences(
    tmp_db: sqlite3.Connection,
) -> None:
    """A deleted page, or an occurrence that becomes another element."""
    scan_id = seed_rich_scan(tmp_db)
    _write_at_random(tmp_db, scan_id, random.Random(9))  # noqa: S311, test data
    tmp_db.execute(
        "UPDATE page_a11y_findings SET html_snippet = '<i>' WHERE id IN "
        "(SELECT finding_id FROM report_elements LIMIT 3)"
    )
    _agree(tmp_db, scan_id)
    tmp_db.execute("DELETE FROM pages WHERE id = (SELECT MIN(page_id) FROM page_a11y_findings)")
    _agree(tmp_db, scan_id)


def test_a_deleted_report_leaves_nothing(tmp_db: sqlite3.Connection) -> None:
    scan_id = seed_rich_scan(tmp_db)
    tmp_db.execute("UPDATE images SET first_seen_scan_id = NULL")  # As the server does.
    tmp_db.execute("DELETE FROM scans WHERE id = ?", (scan_id,))
    for table in _TABLES:
        assert tmp_db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0  # noqa: S608
