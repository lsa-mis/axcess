"""SQLite-backed job queue with lease/claim semantics.

Used by the crawler orchestrator (and later the analysis pipeline) to persist
pending work so a crash or Ctrl-C can resume where it left off. All operations
are synchronous; callers that need async can ``run_in_executor``.

State machine::

    pending -> leased -> completed
                       `-> failed
    leased  -> pending  (reclaim_expired; release and release_scan, which give
                         the try back; try_later, which keeps the try and sets
                         a wait)
    failed  -> pending  (retry_failed, when a scan is continued)

A pending job with a ``not_before`` time (migration 0054) is not leased
before then. It still counts as pending, so a crawl does not end while a
page waits to be tried again.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any


@dataclass(frozen=True)
class Job:
    """Leased unit of work returned by :func:`lease`."""

    id: int
    kind: str
    payload: dict[str, Any]
    attempts: int


def _now(now: datetime | None) -> datetime:
    return now if now is not None else datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat()


def enqueue(
    conn: sqlite3.Connection,
    kind: str,
    payload: dict[str, Any],
    *,
    dedupe_key: str | None = None,
) -> int | None:
    """Insert a pending job. Returns row id, or ``None`` if ``dedupe_key`` collides."""
    payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    cur = conn.execute(
        """
        INSERT OR IGNORE INTO jobs (kind, payload_json, state, dedupe_key)
        VALUES (?, ?, 'pending', ?)
        """,
        (kind, payload_json, dedupe_key),
    )
    if cur.rowcount == 0:
        return None
    return int(cur.lastrowid) if cur.lastrowid is not None else None


def lease(
    conn: sqlite3.Connection,
    kind: str,
    lease_secs: float,
    *,
    scan_id: int | None = None,
    now: datetime | None = None,
) -> Job | None:
    """Atomically claim one pending job of ``kind``. Returns ``None`` when queue is empty.

    A job waiting to be tried again (``try_later``) is not claimed before its
    ``not_before`` time.

    The claim is expressed as a single ``UPDATE ... WHERE id = (SELECT ...) RETURNING``
    so concurrent callers cannot double-lease the same row.
    """
    current = _now(now)
    lease_until = current + timedelta(seconds=lease_secs)
    if scan_id is None:
        cur = conn.execute(
            """
            UPDATE jobs
               SET state       = 'leased',
                   lease_until = ?,
                   attempts    = attempts + 1,
                   updated_at  = ?
             WHERE id = (
                   SELECT id FROM jobs
                    WHERE state = 'pending' AND kind = ?
                      AND (not_before IS NULL OR not_before <= ?)
                    ORDER BY id
                    LIMIT 1
             )
             RETURNING id, kind, payload_json, attempts
            """,
            (_iso(lease_until), _iso(current), kind, _iso(current)),
        )
    else:
        cur = conn.execute(
            """
            UPDATE jobs
               SET state       = 'leased',
                   lease_until = ?,
                   attempts    = attempts + 1,
                   updated_at  = ?
             WHERE id = (
                   SELECT id FROM jobs
                    WHERE state = 'pending' AND kind = ?
                      AND json_extract(payload_json, '$.scan_id') = ?
                      AND (not_before IS NULL OR not_before <= ?)
                    ORDER BY id
                    LIMIT 1
             )
             RETURNING id, kind, payload_json, attempts
            """,
            (_iso(lease_until), _iso(current), kind, scan_id, _iso(current)),
        )
    row = cur.fetchone()
    if row is None:
        return None
    return Job(
        id=int(row["id"]),
        kind=str(row["kind"]),
        payload=json.loads(row["payload_json"]),
        attempts=int(row["attempts"]),
    )


def complete(conn: sqlite3.Connection, job_id: int, *, now: datetime | None = None) -> None:
    """Mark a leased job completed."""
    conn.execute(
        """
        UPDATE jobs
           SET state = 'completed', updated_at = ?, lease_until = NULL, last_error = NULL
         WHERE id = ?
        """,
        (_iso(_now(now)), job_id),
    )


def fail(
    conn: sqlite3.Connection,
    job_id: int,
    error: str,
    *,
    max_attempts: int = 3,
    now: datetime | None = None,
) -> None:
    """Record a failure. Returns the job to ``pending`` if retries remain, else ``failed``."""
    ts = _iso(_now(now))
    conn.execute(
        """
        UPDATE jobs
           SET state = CASE
                         WHEN attempts >= ? THEN 'failed'
                         ELSE 'pending'
                       END,
               last_error = ?,
               lease_until = NULL,
               updated_at = ?
         WHERE id = ?
        """,
        (max_attempts, error, ts, job_id),
    )


def release(conn: sqlite3.Connection, job_id: int, *, now: datetime | None = None) -> None:
    """Return a leased job to ``pending`` without counting the try it used.

    For a job that could not run for a reason outside the page, such as the
    crawl's browser having closed. Counting that try is how a scan lost 29
    pages: the browser closed as the app restarted, and the workers spent
    every waiting page's three tries in 40 seconds (scan 71, 2026-11-17).
    """
    conn.execute(
        """
        UPDATE jobs
           SET state = 'pending',
               attempts = MAX(attempts - 1, 0),
               lease_until = NULL,
               updated_at = ?
         WHERE id = ? AND state = 'leased'
        """,
        (_iso(_now(now)), job_id),
    )


def release_scan(conn: sqlite3.Connection, scan_id: int, *, now: datetime | None = None) -> int:
    """Return every job one scan had leased to ``pending``, tries given back.

    For a scan that is not running: its workers ended with the crawl, so
    nobody holds these leases, whatever time they have left. Waiting for
    them to expire lost the pages: a scan continued within the two minutes
    after Axcess closed found nothing to lease and ended at once, with the
    pages its workers had been loading unvisited (scans 109 and 111,
    2026-12-22). Returns the count.
    """
    cur = conn.execute(
        """
        UPDATE jobs
           SET state = 'pending',
               attempts = MAX(attempts - 1, 0),
               lease_until = NULL,
               updated_at = ?
         WHERE state = 'leased' AND json_extract(payload_json, '$.scan_id') = ?
        """,
        (_iso(_now(now)), scan_id),
    )
    return int(cur.rowcount)


def try_later(
    conn: sqlite3.Connection,
    job_id: int,
    *,
    wait_seconds: float,
    error: str,
    now: datetime | None = None,
) -> None:
    """Return a leased job to ``pending``, to be leased again after a wait.

    For a page that did not load while its site could still be reached
    (``audit.crawler.load_problems``). Unlike :func:`release`, the try it
    used counts: the caller stops trying after its own number of tries.
    """
    ready = _now(now) + timedelta(seconds=max(0.0, wait_seconds))
    conn.execute(
        """
        UPDATE jobs
           SET state = 'pending',
               not_before = ?,
               last_error = ?,
               lease_until = NULL,
               updated_at = ?
         WHERE id = ? AND state = 'leased'
        """,
        (_iso(ready), error, _iso(_now(now)), job_id),
    )


def retry_failed(
    conn: sqlite3.Connection,
    kind: str,
    *,
    scan_id: int,
    now: datetime | None = None,
) -> int:
    """Put one scan's failed jobs of ``kind`` back to ``pending`` with no tries used.

    Called when a crawl continues an interrupted scan. A failed job keeps its
    dedupe key, so the address can never be queued again: without this, a
    page that failed once (and every page only linked from it) stays out of
    the report however often the scan is continued. Returns the count.
    """
    cur = conn.execute(
        """
        UPDATE jobs
           SET state = 'pending', attempts = 0, lease_until = NULL, not_before = NULL,
               updated_at = ?
         WHERE state = 'failed' AND kind = ?
           AND json_extract(payload_json, '$.scan_id') = ?
        """,
        (_iso(_now(now)), kind, scan_id),
    )
    return int(cur.rowcount)


def retry_completed(
    conn: sqlite3.Connection,
    dedupe_keys: list[str],
    *,
    now: datetime | None = None,
) -> int:
    """Put completed jobs back to ``pending`` with no tries used, by dedupe key.

    For a page that was saved as not loaded and is tried again when its scan
    is continued (``orchestrator.retry_failed_pages``). Returns the count.
    """
    ts = _iso(_now(now))
    retried = 0
    for start in range(0, len(dedupe_keys), 500):
        chunk = dedupe_keys[start : start + 500]
        placeholders = ", ".join("?" for _ in chunk)
        cur = conn.execute(
            f"""
            UPDATE jobs
               SET state = 'pending', attempts = 0, lease_until = NULL, not_before = NULL,
                   last_error = NULL, updated_at = ?
             WHERE state = 'completed' AND dedupe_key IN ({placeholders})
            """,  # noqa: S608 - placeholders only
            (ts, *chunk),
        )
        retried += int(cur.rowcount)
    return retried


def reclaim_expired(conn: sqlite3.Connection, *, now: datetime | None = None) -> int:
    """Move leased jobs whose lease has expired back to pending. Returns count reclaimed."""
    ts = _iso(_now(now))
    cur = conn.execute(
        """
        UPDATE jobs
           SET state = 'pending', lease_until = NULL, updated_at = ?
         WHERE state = 'leased' AND lease_until IS NOT NULL AND lease_until < ?
        """,
        (ts, ts),
    )
    return int(cur.rowcount)


def pending_count(
    conn: sqlite3.Connection,
    kind: str | None = None,
    *,
    scan_id: int | None = None,
) -> int:
    """Count jobs currently in ``pending`` state."""
    if kind is None and scan_id is None:
        cur = conn.execute("SELECT COUNT(*) AS n FROM jobs WHERE state = 'pending'")
    elif kind is not None and scan_id is None:
        cur = conn.execute(
            "SELECT COUNT(*) AS n FROM jobs WHERE state = 'pending' AND kind = ?",
            (kind,),
        )
    elif kind is None:
        cur = conn.execute(
            "SELECT COUNT(*) AS n FROM jobs WHERE state = 'pending' "
            "AND json_extract(payload_json, '$.scan_id') = ?",
            (scan_id,),
        )
    else:
        cur = conn.execute(
            "SELECT COUNT(*) AS n FROM jobs WHERE state = 'pending' AND kind = ? "
            "AND json_extract(payload_json, '$.scan_id') = ?",
            (kind, scan_id),
        )
    row = cur.fetchone()
    return int(row["n"]) if row is not None else 0


def waiting_count(
    conn: sqlite3.Connection,
    kind: str,
    *,
    scan_id: int,
    now: datetime | None = None,
) -> int:
    """Count one scan's pending jobs still waiting to be tried again.

    They are pending (:func:`pending_count` counts them) but not ready:
    their ``not_before`` time (:func:`try_later`) is still to come.
    """
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM jobs WHERE state = 'pending' AND kind = ? "
        "AND json_extract(payload_json, '$.scan_id') = ? "
        "AND not_before IS NOT NULL AND not_before > ?",
        (kind, scan_id, _iso(_now(now))),
    ).fetchone()
    return int(row["n"]) if row is not None else 0
