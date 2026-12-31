"""The queries behind the hot paths must reach their indexes.

These assert query *plans*, not results, and they exist because the failure
they guard is silent. An index on an expression is matched against the text
of the predicate, so re-spelling ``json_extract(payload_json, '$.scan_id')``
anywhere in the queue or the progress endpoints puts the queue back on a
full index scan with every test still green. The same goes for reordering
the columns of a covering index: nothing breaks, the work just comes back.

If one of these fails, the fix is either to restore the predicate's spelling
or to update migration 0029 to match the new one.
"""

from __future__ import annotations

import functools
import sqlite3
from collections.abc import Callable

import pytest
from support.rich_scan import seed_rich_scan

from audit import evaluation
from audit.db import queue, repo
from audit.web import a11y_queries, issues
from audit.web.pages_queries import list_scan_pages
from audit.web.program_access import picture_is_shown
from audit.web.server import _public_report_has_screenshot


def _plan(conn: sqlite3.Connection, sql: str, args: tuple[object, ...] = ()) -> str:
    """The query plan for ``sql``, as one lowercase string."""
    rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}", args).fetchall()
    return " | ".join(str(row[-1]) for row in rows).lower()


def _plan_of(conn: sqlite3.Connection, call: Callable[[], object]) -> str:
    """The plans of the queries that ``call`` runs, as the code spells them.

    A copy of a query in a test goes on passing when the code changes. The
    screenshot lookup got a second column in 0035, and its copy here did not.
    """
    ran: list[str] = []
    conn.set_trace_callback(ran.append)
    try:
        call()
    finally:
        conn.set_trace_callback(None)
    return " | ".join(_plan(conn, sql) for sql in ran)


def test_queue_lease_uses_the_scan_index(tmp_db: sqlite3.Connection) -> None:
    """Leasing the next page must not scan the pending frontier."""
    plan = _plan(
        tmp_db,
        """
        SELECT id FROM jobs
         WHERE state = 'pending' AND kind = 'fetch'
           AND json_extract(payload_json, '$.scan_id') = ?
         ORDER BY id LIMIT 1
        """,
        (1,),
    )
    assert "idx_jobs_scan" in plan
    assert "scan jobs" not in plan


def test_queue_pending_count_uses_the_scan_index(tmp_db: sqlite3.Connection) -> None:
    """The between-lease frontier count runs once per idle worker tick."""
    queue.enqueue(tmp_db, "fetch", {"url": "https://example.com/", "scan_id": 1})
    assert queue.pending_count(tmp_db, kind="fetch", scan_id=1) == 1
    plan = _plan(
        tmp_db,
        "SELECT COUNT(*) FROM jobs WHERE state = 'pending' AND kind = ? "
        "AND json_extract(payload_json, '$.scan_id') = ?",
        ("fetch", 1),
    )
    assert "idx_jobs_scan" in plan


@pytest.mark.parametrize("lookup", [_public_report_has_screenshot, picture_is_shown])
def test_screenshot_hash_lookup_is_indexed(
    tmp_db: sqlite3.Connection, lookup: Callable[[sqlite3.Connection, str], bool]
) -> None:
    """Every picture on a page's evidence is looked up by its hash, in two columns."""
    plan = _plan_of(tmp_db, lambda: lookup(tmp_db, "0" * 64))
    assert "idx_a11y_screenshot (screenshot_hash=?)" in plan
    assert "idx_a11y_before_screenshot (before_screenshot_hash=?)" in plan


def test_pages_list_counts_by_page(tmp_db: sqlite3.Connection) -> None:
    """By report, the count of each page would read the rows of all the others."""
    plan = _plan_of(tmp_db, lambda: list_scan_pages(tmp_db, 1, sort="occurrences_desc"))
    counts = [step for step in plan.split(" | ") if step.startswith(("search a ", "search d "))]
    assert len(counts) == 2
    assert all(step.endswith("(page_id=?)") for step in counts), counts


def test_findings_grouped_by_rule_is_covered(tmp_db: sqlite3.Connection) -> None:
    """The Issues projection groups a whole scan's findings by rule."""
    plan = _plan(
        tmp_db,
        "SELECT rule_id, COUNT(*) FROM page_a11y_findings WHERE scan_id = ? GROUP BY rule_id",
        (1,),
    )
    assert "idx_a11y_rule_lookup" in plan


def test_pages_for_one_rule_is_covered(tmp_db: sqlite3.Connection) -> None:
    """The per-issue detail lists the pages carrying one rule's findings."""
    plan = _plan(
        tmp_db,
        "SELECT page_id, COUNT(*) FROM page_a11y_findings "
        "WHERE scan_id = ? AND pipeline = ? AND rule_id = ? GROUP BY page_id",
        (1, "axe", "color-contrast"),
    )
    assert "idx_a11y_rule_lookup" in plan
    # The index carries page_id, so the grouping needs no temporary B-tree.
    assert "temp b-tree" not in plan


def test_the_screens_read_counters_and_not_occurrences(tmp_db: sqlite3.Connection) -> None:
    """Reports and Issues read every occurrence once: a large report took 28 s."""
    seed_rich_scan(tmp_db)
    for ask in (issues._count_page_checks, issues._counted_groups):
        plan = _plan_of(tmp_db, functools.partial(ask, tmp_db, 1))
        assert "report_issues using index sqlite_autoindex_report_issues_1 (scan_id=?)" in plan
        # Those of the two checks whose words say how sure Axcess is are few.
        # Two indexes begin with these columns (0059, 0064), and either will do.
        reads = [step for step in plan.split(" | ") if "page_a11y_findings using" in step]
        assert all(
            step.endswith(("(scan_id=? and pipeline=?)", "integer primary key (rowid=?)"))
            for step in reads
        ), reads


def test_the_issues_list_reads_no_page_from_the_table(tmp_db: sqlite3.Connection) -> None:
    """A page's row holds its saved code: 30,447 addresses took 5 s from there."""
    plan = _plan_of(tmp_db, lambda: issues._groups_by_element(tmp_db, 1, None))
    assert "using covering index idx_pages_names (scan_id=?)" in plan
    assert "using covering index idx_a11y_issue_list (scan_id=? and pipeline=?)" in plan


def test_one_page_is_read_by_page(tmp_db: sqlite3.Connection) -> None:
    """By report, opening one page read every occurrence of a large report (0064)."""
    scan_id = seed_rich_scan(tmp_db)
    page_id = tmp_db.execute("SELECT MIN(id) FROM pages WHERE scan_id = ?", (scan_id,)).fetchone()[
        0
    ]
    plan = _plan_of(
        tmp_db, lambda: evaluation.get_page_evidence(tmp_db, scan_id=scan_id, page_id=page_id)
    )
    assert "search a using index idx_a11y_page (page_id=?)" in plan
    assert "page_a11y_findings using covering index idx_a11y_issue_list (scan_id=?)" not in plan
    plan = _plan_of(
        tmp_db, lambda: repo.saved_copy_styles(tmp_db, scan_id=scan_id, page_id=page_id)
    )
    assert "sqlite_autoindex_saved_copy_styles_1 (page_id=?)" in plan


def test_report_screens_read_no_page_rows(tmp_db: sqlite3.Connection) -> None:
    """A page's row holds its saved copy, and an occurrence's its code (0064)."""
    scan_id = seed_rich_scan(tmp_db)
    plan = _plan_of(tmp_db, lambda: list_scan_pages(tmp_db, scan_id))
    assert "search p using covering index idx_pages_loading (scan_id=?)" in plan
    assert "search pages using covering index idx_pages_loading (scan_id=?)" in plan
    plan = _plan_of(tmp_db, lambda: a11y_queries.by_sc(tmp_db, scan_id))
    assert plan.count("using covering index idx_a11y_rollup (scan_id=?)") == 2
    plan = _plan_of(tmp_db, lambda: a11y_queries.ids_by_rule(tmp_db, scan_id))
    assert "using covering index idx_a11y_rollup (scan_id=?)" in plan
    plan = _plan_of(tmp_db, lambda: a11y_queries.findings_by_id(tmp_db, scan_id, (1, 2)))
    assert "search a using integer primary key (rowid=?)" in plan


def test_no_outdated_statistics(tmp_db: sqlite3.Connection) -> None:
    """Statistics of an early, small report made SQLite read whole reports (0064)."""
    assert tmp_db.execute("SELECT COUNT(*) FROM sqlite_stat1").fetchone()[0] == 0
