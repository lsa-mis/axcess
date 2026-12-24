"""How much of the site one scan covered, as facts rather than a label.

How a scan ended does not decide whether it is a report: a scan stopped
after 100 pages covers more of a site than one that completed at a 10-page
limit, and calling the first "partial" and the second "full" told the reader
the opposite of the truth. Coverage is said with numbers instead
(``ScanCoverage``): the pages found, the pages visited, the page limit
chosen, and how the scan ended, and why the pages found but not visited
were left out (``UnvisitedPages``).
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel

from audit.db import crawl_coverage, scan_runs
from audit.db.scan_runs import ScanRun

#: Every address the crawl added to its list for one scan. Jobs are kept
#: after they run, so this counts pages visited, skipped and still waiting.
#: Only for a scan from before migration 0051: a newer one counts the
#: addresses it knew of (``audit.db.crawl_coverage``), which include the
#: pages past its limits that were never queued.
_FOUND_SQL = (
    "SELECT COUNT(*) FROM jobs WHERE kind = 'fetch' AND json_extract(payload_json, '$.scan_id') = ?"
)

EndReason = Literal["running", "all_found", "page_limit", "stopped", "failed"]


def count_pages_found(conn: sqlite3.Connection, scan_id: int) -> int:
    """Pages found so far: every in-scope address ``scan_id`` knows of.

    A scan from before migration 0051 counts the addresses it queued.
    """
    if crawl_coverage.has_known(conn, scan_id):
        return crawl_coverage.count_found_live(conn, scan_id)
    return int(conn.execute(_FOUND_SQL, (scan_id,)).fetchone()[0])


def end_scan(
    conn: sqlite3.Connection,
    scan_id: int,
    status: str,
    *,
    reason: str | None = None,
    errors: int | None = None,
    keep_finished_at: bool = False,
) -> None:
    """End a scan's row in one write: how it ended, when, why it failed, and
    its page count; then its pages found.

    Without a ``reason``, one already saved stays, and the column is not named:
    Stop must also work on a database from before migration 0021. An empty
    ``reason`` clears it, which only the crawl's own finish does.

    The one way every path ends a scan (2026-12-04): the crawl's own finish,
    Stop, the clean-up of scans left running at start-up, a hosted scan whose
    lease ran out, a public scan that failed to start, and a sign-in scan.
    Each had written its own UPDATE, and two left out the page count and
    pages found, which a stopped or failed scan that saved pages needs to be
    a report (``audit.db.reports``). ``keep_finished_at`` keeps a finish time
    already written, for the clean-up paths. ``errors`` is the crawl's error
    count; the other paths leave it as it is.
    """
    finished = (
        "COALESCE(finished_at, CURRENT_TIMESTAMP)" if keep_finished_at else "CURRENT_TIMESTAMP"
    )
    set_reason = "" if reason is None else "failure_reason = NULLIF(?, ''),"
    conn.execute(
        f"""
        UPDATE scans
           SET status = ?,
               finished_at = {finished},
               {set_reason}
               page_count = (SELECT COUNT(*) FROM pages WHERE pages.scan_id = scans.id),
               error_count = COALESCE(?, error_count)
         WHERE id = ?
        """,  # noqa: S608, only fixed expressions are interpolated
        (status, *(() if reason is None else (reason,)), errors, scan_id),
    )
    record_pages_found(conn, scan_id)


def record_pages_found(conn: sqlite3.Connection, scan_id: int) -> None:
    """Store the pages found, never lowering a count already stored.

    Stop empties the queue of waiting addresses, so it records the count
    first; the crawl's own finish runs after that and must not overwrite it
    with the smaller number left. A database from before migration 0040 has
    no column to store it in; the scan still ends, without the count.

    A scan that recorded the addresses it knew of (migration 0051) gets its
    exact count from the crawl when it ends (``crawl_coverage.finalize``,
    which runs first and which Stop cannot spoil: Stop does not empty that
    table). Here it only gets the live count when it has none yet, so a
    scan just stopped does not read "Not recorded" while its crawl winds
    down.
    """
    if crawl_coverage.has_known(conn, scan_id):
        conn.execute(
            "UPDATE scans SET pages_found = ? WHERE id = ? AND pages_found IS NULL",
            (crawl_coverage.count_found_live(conn, scan_id), scan_id),
        )
        return
    with contextlib.suppress(sqlite3.OperationalError):
        conn.execute(
            "UPDATE scans SET pages_found = MAX(COALESCE(pages_found, 0), ("  # noqa: S608
            + _FOUND_SQL
            + ")) WHERE id = ?",
            (scan_id, scan_id),
        )


class UnvisitedPages(BaseModel):
    """Pages a scan found but did not visit, by reason (``crawl_coverage``)."""

    #: Within the link depth, left out because the scan reached its page limit.
    page_limit: int
    #: Found only more clicks from the start page than the link depth allows.
    depth_limit: int
    #: Refused by the site's robots.txt or the blocked addresses.
    blocked: int
    #: Within the limits, not reached before the scan was stopped or failed.
    stopped: int


class ScanCoverage(BaseModel):
    """How much of the site one scan covered, as facts rather than a label."""

    #: How the scan ended, or ``running``.
    ended: EndReason
    #: Pages the scan found: every in-scope page it learned of from a link
    #: or a sitemap, visited or not (queued to visit, for a scan from before
    #: migration 0051). None for a scan stopped before this was recorded.
    #: Never less than ``pages_visited``.
    pages_found: int | None
    #: ``pages_found`` counts every page the scan learned of (migration
    #: 0051 on), not only the pages it queued.
    counts_known_pages: bool = False
    pages_visited: int
    #: The page limit chosen for the scan; None means no limit.
    page_limit: int | None
    #: The link depth limit chosen for the scan, when recorded.
    depth_limit: int | None
    #: Why the pages found were not visited. None for a running scan or one
    #: from before migration 0051.
    unvisited: UnvisitedPages | None = None
    #: Each run of the scan, first to latest (migration 0053): one for a
    #: report never continued. ``page_limit`` and ``depth_limit`` above are
    #: the latest run's that visited pages.
    runs: list[ScanRun] = []

    def pages_this_run(self) -> int:
        """Pages the latest run added: what its page limit counts."""
        return self.runs[-1].pages_added if self.runs else self.pages_visited

    def run_page_limit(self) -> int | None:
        """The latest run's page limit, which the crawl stops at."""
        return self.runs[-1].page_limit if self.runs else self.page_limit


def _config(scan: Mapping[str, Any]) -> dict[str, Any]:
    try:
        value = json.loads(scan.get("config_json") or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return int(value)


def scan_coverage(
    conn: sqlite3.Connection, scan: Mapping[str, Any], *, page_count: int
) -> ScanCoverage:
    """Coverage facts for one ``scans`` row.

    ``page_count`` is the caller's count of saved pages (the live count for a
    scan that has not completed; see ``api_scan_detail``).
    """
    config = _config(scan)
    page_limit = _int_or_none(config.get("max_pages"))
    status = str(scan["status"])
    if status == "running":
        found: int | None = count_pages_found(conn, int(scan["id"]))
    else:
        stored = scan.get("pages_found")
        found = int(stored) if stored is not None else None
    if found is not None:
        found = max(found, page_count)
    stored_runs = scan_runs.rows(conn, int(scan["id"]))
    ended = _ended(status, stored_runs, page_limit=page_limit, page_count=page_count)
    runs = scan_runs.to_runs(
        stored_runs,
        latest_ended=_run_ended(status, stored_runs, page_count=page_count),
        latest_finished_at=None if status == "running" else scan.get("finished_at"),
        page_count=page_count,
    )
    return ScanCoverage(
        ended=ended,
        pages_found=found,
        counts_known_pages=crawl_coverage.has_known(conn, int(scan["id"])),
        pages_visited=page_count,
        page_limit=page_limit,
        depth_limit=_int_or_none(config.get("max_depth")),
        unvisited=_unvisited(scan) if status != "running" else None,
        runs=runs,
    )


def _run_ended(status: str, stored_runs: list[sqlite3.Row], *, page_count: int) -> EndReason:
    """How the latest run ended, judged on that run alone.

    Its page limit counts the pages it added, not the report's: a report
    continued with "Maximum pages to add: 50" that found 30 more visited
    every page it found, although it holds more than 50.
    """
    if status == "running":
        return "running"
    if status == "failed":
        return "failed"
    if status == "interrupted":
        return "stopped"
    latest = stored_runs[-1] if stored_runs else None
    if latest is None:
        return "all_found"
    limit = latest["max_pages"]
    added = page_count - int(latest["pages_at_start"] or 0)
    if limit is not None and int(limit) > 0 and added >= int(limit):
        return "page_limit"
    return "all_found"


def _ended(
    status: str,
    stored_runs: list[sqlite3.Row],
    *,
    page_limit: int | None,
    page_count: int,
) -> EndReason:
    """How the report's pages ended: as its latest run that visited pages.

    A run that only checked documents (``max_pages`` 0) says nothing about
    the pages, so the report keeps the ending of the run before it, unless
    this one was stopped or failed. A database before migration 0053 has no
    runs, and the report is judged on its whole page count, as it was.
    """
    if not stored_runs:
        if status in ("running", "failed", "interrupted"):
            return _run_ended(status, [], page_count=page_count)
        if page_limit is not None and page_count >= page_limit:
            return "page_limit"
        return "all_found"
    latest = stored_runs[-1]
    if status == "completed" and latest["max_pages"] == 0:
        earlier = [row for row in stored_runs[:-1] if row["max_pages"] != 0]
        if earlier and earlier[-1]["ended"] is not None:
            return earlier[-1]["ended"]  # type: ignore[no-any-return]
        return "all_found"
    return _run_ended(status, stored_runs, page_count=page_count)


def _unvisited(scan: Mapping[str, Any]) -> UnvisitedPages | None:
    values = {
        "page_limit": scan.get("unvisited_page_limit"),
        "depth_limit": scan.get("unvisited_depth_limit"),
        "blocked": scan.get("unvisited_blocked"),
        "stopped": scan.get("unvisited_stopped"),
    }
    counts: dict[str, int] = {}
    for key, value in values.items():
        number = _int_or_none(value)
        if number is None:
            return None
        counts[key] = number
    return UnvisitedPages(**counts)
