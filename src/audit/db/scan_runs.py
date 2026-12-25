"""Every run of a scan (migration 0053).

A scan runs once, then again each time **Continue scan** carries it on
(``audit.web.continuing``). Each run has its own limits: the page and
document limits count one run, not the report. So a continued report
keeps a row per run, and "How this scan ran" lists them.

The latest run has no end of its own here: it ends when the scan does, and
the scan's row says how (``audit.db.reports.scan_coverage``). Before a
continued run starts, :func:`close_latest` copies that end onto the run
that is ending, because the scan's row then reads "running" again.
"""

from __future__ import annotations

import sqlite3
from typing import Any, Literal

from pydantic import BaseModel

RunEnd = Literal["all_found", "page_limit", "stopped", "failed"]


class ScanRun(BaseModel):
    """One run of a scan, as the report shows it."""

    run: int
    started_at: str | None
    #: None for the latest run: it ends when the scan does.
    finished_at: str | None
    #: How the run ended; ``running`` for the latest run while it runs.
    ended: RunEnd | Literal["running"]
    #: The run's page limit: None means no limit, 0 that it visited no pages.
    page_limit: int | None
    depth_limit: int | None
    #: The run's document download limit; None means no limit.
    document_limit: int | None
    #: Pages the report held when the run began.
    pages_at_start: int
    #: Pages the run added.
    pages_added: int


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return str(value.isoformat())
    return str(value)


def _page_count(conn: sqlite3.Connection, scan_id: int) -> int:
    row = conn.execute("SELECT COUNT(*) FROM pages WHERE scan_id = ?", (scan_id,)).fetchone()
    return int(row[0])


def has_table(conn: sqlite3.Connection) -> bool:
    """Whether the database has migration 0053."""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'scan_runs'"
    ).fetchone()
    return row is not None


def begin(
    conn: sqlite3.Connection,
    scan_id: int,
    *,
    max_pages: int | None,
    max_depth: int | None,
    max_documents: int | None,
) -> int:
    """Record the run that is starting, and return its number.

    A scan with no run yet gets its first, dated when the scan started. A
    scan whose latest run is still open is the same run going on (the row
    the web layer made for the progress view, taken over by the crawl), so
    nothing is added. After :func:`close_latest`, the next run is added,
    dated now, with the pages the report already holds.
    """
    if not has_table(conn):
        return 1
    latest = conn.execute(
        "SELECT run, finished_at FROM scan_runs WHERE scan_id = ? ORDER BY run DESC LIMIT 1",
        (scan_id,),
    ).fetchone()
    if latest is not None and latest["finished_at"] is None:
        return int(latest["run"])
    if latest is None:
        conn.execute(
            """
            INSERT INTO scan_runs (scan_id, run, started_at, pages_at_start,
                                   max_pages, max_depth, max_documents)
            SELECT id, 1, started_at, 0, ?, ?, ? FROM scans WHERE id = ?
            """,
            (max_pages, max_depth, max_documents, scan_id),
        )
        return 1
    run = int(latest["run"]) + 1
    conn.execute(
        """
        INSERT INTO scan_runs (scan_id, run, started_at, pages_at_start,
                               max_pages, max_depth, max_documents)
        VALUES (?, ?, CURRENT_TIMESTAMP, ?, ?, ?, ?)
        """,
        (scan_id, run, _page_count(conn, scan_id), max_pages, max_depth, max_documents),
    )
    return run


def close_latest(conn: sqlite3.Connection, scan_id: int, *, ended: RunEnd) -> None:
    """Copy the scan's end onto its latest run, before another run starts.

    ``ended`` is how the scan's row says it ended, worked out by the caller
    while the row still says so (``scan_coverage``).
    """
    if not has_table(conn):
        return
    conn.execute(
        """
        UPDATE scan_runs
           SET finished_at = COALESCE(
                   (SELECT finished_at FROM scans WHERE id = ?), CURRENT_TIMESTAMP
               ),
               ended = ?,
               pages_at_end = ?
         WHERE scan_id = ?
           AND finished_at IS NULL
           AND run = (SELECT MAX(run) FROM scan_runs WHERE scan_id = ?)
        """,
        (scan_id, ended, _page_count(conn, scan_id), scan_id, scan_id),
    )


def rows(conn: sqlite3.Connection, scan_id: int) -> list[sqlite3.Row]:
    """The scan's runs, first to latest; empty before migration 0053."""
    if not has_table(conn):
        return []
    return conn.execute(
        "SELECT * FROM scan_runs WHERE scan_id = ? ORDER BY run", (scan_id,)
    ).fetchall()


def to_runs(
    stored: list[sqlite3.Row],
    *,
    latest_ended: RunEnd | Literal["running"],
    latest_finished_at: Any,
    page_count: int,
) -> list[ScanRun]:
    """The stored runs as the report shows them; the latest ends as the scan does."""
    runs: list[ScanRun] = []
    for index, row in enumerate(stored):
        latest = index == len(stored) - 1
        at_start = int(row["pages_at_start"] or 0)
        at_end = page_count if latest else int(row["pages_at_end"] or at_start)
        runs.append(
            ScanRun(
                run=int(row["run"]),
                started_at=_iso(row["started_at"]),
                finished_at=_iso(latest_finished_at if latest else row["finished_at"]),
                ended=latest_ended if latest else (row["ended"] or "stopped"),
                page_limit=row["max_pages"],
                depth_limit=row["max_depth"],
                document_limit=row["max_documents"],
                pages_at_start=at_start,
                pages_added=max(0, at_end - at_start),
            )
        )
    return runs
