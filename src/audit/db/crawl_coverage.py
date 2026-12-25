"""The pages a crawl knew about, and the count of those it did not visit.

One row per in-scope address in ``crawl_known_urls`` (migration 0051). The
orchestrator writes a row the moment it learns of an address, from the start
address, a sitemap, or a page, before deciding whether to queue it. That is
what lets a report say how many pages it left out: an address the crawl
refused or never reached still has a row, with no ``visited`` outcome.

A report counts four reasons, and only these:

* ``page_limit``: known, within the depth limit, never visited, and the scan
  stopped because it reached its page limit.
* ``depth_limit``: known, never visited, and found only more steps from the
  start than the depth limit allows.
* ``blocked``: refused by robots.txt, the blocked-address patterns (a sign-out
  link) or the operator's excluded addresses, or, behind a sign-in, because of a
  parameter that can hold a secret (``?token=``).
* ``stopped``: known, within the depth limit, never visited, and the scan
  ended before it reached its page limit: someone pressed Stop, Axcess
  closed, or the scan failed.

The scan's ``pages_found`` is the pages it visited plus the ones it could not
load and the four counts, so "Pages found" in a report is every in-scope page
the scan learned of, and the counts say why the rest were not visited.

Out-of-scope addresses are never recorded: they are not pages under the
starting address, so they are not pages the report missed.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

Outcome = Literal["visited", "duplicate", "blocked", "failed"]
Via = Literal["link", "sitemap"]


@dataclass(frozen=True, slots=True)
class KnownUrl:
    """What the crawl knows about one address after recording it."""

    min_depth: int
    outcome: str | None
    new: bool


@dataclass(frozen=True, slots=True)
class UnvisitedCounts:
    """Known pages a finished scan did not visit, by reason."""

    page_limit: int
    depth_limit: int
    blocked: int
    stopped: int


def directory_twin(url: str) -> str | None:
    """The same address with a trailing slash, for a folder-like path.

    ``/docs/guides`` and ``/docs/guides/`` are one page on nearly every server
    (the first redirects to the second). A path whose last part has a dot
    (``/a.html``) is a file and has no twin.
    """
    parts = urlsplit(url)
    path = parts.path or "/"
    if path.endswith("/") or "." in path.rsplit("/", 1)[-1]:
        return None
    return urlunsplit(parts._replace(path=path + "/"))


def note_known(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    url: str,
    depth: int,
    via: Via,
) -> KnownUrl:
    """Record that the crawl learned of ``url`` at ``depth``; return its state.

    Repeat sightings only widen what is known: a link sets ``linked`` even if a
    sitemap listed the page first, and a shorter path lowers ``min_depth``.
    """
    linked = 1 if via == "link" else 0
    in_sitemap = 1 if via == "sitemap" else 0
    existed = (
        conn.execute(
            "SELECT 1 FROM crawl_known_urls WHERE scan_id = ? AND url_normalized = ?",
            (scan_id, url),
        ).fetchone()
        is not None
    )
    row = conn.execute(
        """
        INSERT INTO crawl_known_urls (scan_id, url_normalized, linked, in_sitemap, min_depth)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(scan_id, url_normalized) DO UPDATE SET
            linked = MAX(linked, excluded.linked),
            in_sitemap = MAX(in_sitemap, excluded.in_sitemap),
            min_depth = MIN(min_depth, excluded.min_depth)
        RETURNING min_depth, outcome
        """,
        (scan_id, url, linked, in_sitemap, depth),
    ).fetchone()
    return KnownUrl(min_depth=int(row["min_depth"]), outcome=row["outcome"], new=not existed)


def get_known(conn: sqlite3.Connection, *, scan_id: int, url: str) -> KnownUrl | None:
    """The stored state of ``url``, or None when the crawl never learned of it."""
    row = conn.execute(
        "SELECT min_depth, outcome FROM crawl_known_urls WHERE scan_id = ? AND url_normalized = ?",
        (scan_id, url),
    ).fetchone()
    if row is None:
        return None
    return KnownUrl(min_depth=int(row["min_depth"]), outcome=row["outcome"], new=False)


def set_outcome(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    url: str,
    outcome: Outcome,
    depth: int,
) -> None:
    """Set what happened to ``url``. ``visited`` is final and is never replaced.

    Inserts the row when the address was not known yet (a redirect landing
    page, or a job queued before this table existed), at ``depth``. It has no
    default: at 0, a page several steps in would count as the start, and its
    links would be followed past the depth limit.
    """
    conn.execute(
        """
        INSERT INTO crawl_known_urls (scan_id, url_normalized, linked, min_depth, outcome)
        VALUES (?, ?, 1, ?, ?)
        ON CONFLICT(scan_id, url_normalized) DO UPDATE SET outcome = excluded.outcome
        WHERE crawl_known_urls.outcome IS NULL OR crawl_known_urls.outcome != 'visited'
        """,
        (scan_id, url, depth, outcome),
    )


def finalize(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    max_depth: int,
    page_limit_reached: bool,
) -> UnvisitedCounts:
    """Store the unvisited counts and pages found on the scan; mark sitemap-only pages.

    Known pages within the depth limit that were never visited are counted
    against the page limit when the scan reached it, and as ``stopped``
    otherwise (the scan ended first).
    """
    blocked = 0
    deep = 0
    waiting = 0
    failed = 0
    rows = conn.execute(
        "SELECT url_normalized, min_depth, outcome FROM crawl_known_urls WHERE scan_id = ?",
        (scan_id,),
    ).fetchall()
    known = {str(r["url_normalized"]) for r in rows}
    recorded = {
        str(r["url_normalized"])
        for r in conn.execute("SELECT url_normalized FROM pages WHERE scan_id = ?", (scan_id,))
    }
    for r in rows:
        if r["outcome"] == "blocked":
            blocked += 1
        elif r["outcome"] == "failed":
            # A page that could not be loaded and left no page row is still
            # a page found. One with a row is counted with the pages visited.
            if str(r["url_normalized"]) not in recorded:
                failed += 1
        elif r["outcome"] is None:
            # ``/docs/guides`` beside a known ``/docs/guides/`` is one page,
            # counted once under the spelling with the slash.
            twin = directory_twin(str(r["url_normalized"]))
            if twin is not None and twin in known:
                continue
            if int(r["min_depth"]) > max_depth:
                deep += 1
            else:
                waiting += 1
    counts = UnvisitedCounts(
        page_limit=waiting if page_limit_reached else 0,
        depth_limit=deep,
        blocked=blocked,
        stopped=0 if page_limit_reached else waiting,
    )
    found = len(recorded) + failed + waiting + deep + blocked
    conn.execute(
        """
        UPDATE scans
           SET unvisited_page_limit = ?,
               unvisited_depth_limit = ?,
               unvisited_blocked = ?,
               unvisited_stopped = ?,
               pages_found = ?
         WHERE id = ?
        """,
        (counts.page_limit, counts.depth_limit, counts.blocked, counts.stopped, found, scan_id),
    )
    # Set for every page, 1 or 0, not only raised to 1: a scan stopped and
    # then continued can find a link to a page it first knew only from the
    # sitemap, and the mark must follow what is known now.
    conn.execute(
        """
        UPDATE pages
           SET found_only_in_sitemap = CASE
               WHEN url_normalized IN (
                   SELECT url_normalized FROM crawl_known_urls
                    WHERE scan_id = ? AND in_sitemap = 1 AND linked = 0
               ) THEN 1 ELSE 0 END
         WHERE scan_id = ?
        """,
        (scan_id, scan_id),
    )
    return counts


@dataclass(frozen=True, slots=True)
class UnvisitedPage:
    """A page the scan found and has not visited (``outcome`` still NULL)."""

    url: str
    min_depth: int
    #: 1 when a link (or the start address) led to it; 0 for a page only
    #: the sitemap names.
    linked: bool


def unvisited_pages(conn: sqlite3.Connection, *, scan_id: int) -> list[UnvisitedPage]:
    """Every page found and not visited, shallowest first, then as first found.

    The same pages ``finalize`` counts as waiting or beyond the link depth:
    a folder address beside its known twin with the slash is one page, and
    only the twin is listed. Continue scan counts these and queues them
    (``audit.web.continuing``), so what the dialog offers and what the run
    visits are one list.
    """
    rows = conn.execute(
        "SELECT url_normalized, min_depth, linked, outcome FROM crawl_known_urls "
        "WHERE scan_id = ? ORDER BY min_depth, rowid",
        (scan_id,),
    ).fetchall()
    known = {str(r["url_normalized"]) for r in rows}
    pages: list[UnvisitedPage] = []
    for r in rows:
        if r["outcome"] is not None:
            continue
        url = str(r["url_normalized"])
        twin = directory_twin(url)
        if twin is not None and twin in known:
            continue
        pages.append(
            UnvisitedPage(url=url, min_depth=int(r["min_depth"]), linked=bool(r["linked"]))
        )
    return pages


def has_known(conn: sqlite3.Connection, scan_id: int) -> bool:
    """Whether the scan recorded the addresses it knew of (migration 0051 on)."""
    try:
        row = conn.execute(
            "SELECT 1 FROM crawl_known_urls WHERE scan_id = ? LIMIT 1", (scan_id,)
        ).fetchone()
    except sqlite3.OperationalError:
        return False
    return row is not None


def count_found_live(conn: sqlite3.Connection, scan_id: int) -> int:
    """Pages found so far by a running scan, from the addresses it knows of.

    The same count ``finalize`` stores, less exact: a redirect's landing
    address and a slash-less folder twin are left out by a quick rule rather
    than one by one. It is replaced by the exact count when the scan ends.
    """
    row = conn.execute(
        """
        SELECT COUNT(*) AS n FROM crawl_known_urls k
         WHERE k.scan_id = ?
           AND (k.outcome IS NULL OR k.outcome != 'duplicate')
           AND NOT (
               -- IS, not =: for a waiting address (outcome NULL) "=" gives
               -- NULL, the NOT gives NULL, and the row was left out.
               k.outcome IS 'visited'
               AND NOT EXISTS (
                   SELECT 1 FROM pages p
                    WHERE p.scan_id = k.scan_id AND p.url_normalized = k.url_normalized
               )
           )
           AND NOT (
               k.outcome IS NULL
               AND EXISTS (
                   SELECT 1 FROM crawl_known_urls t
                    WHERE t.scan_id = k.scan_id AND t.url_normalized = k.url_normalized || '/'
               )
           )
        """,
        (scan_id,),
    ).fetchone()
    return int(row["n"])


def sitemap_not_visited(conn: sqlite3.Connection, *, scan_id: int) -> list[str]:
    """The sitemap's addresses with no outcome yet, in the order first learned of.

    Rowid order is insertion order, so a sitemap's own order is kept for the
    pages first learned of from it.
    """
    rows = conn.execute(
        """
        SELECT url_normalized FROM crawl_known_urls
         WHERE scan_id = ? AND in_sitemap = 1 AND outcome IS NULL
         ORDER BY rowid
        """,
        (scan_id,),
    ).fetchall()
    return [str(r["url_normalized"]) for r in rows]


def known_addresses(conn: sqlite3.Connection, *, scan_id: int) -> list[str]:
    """Every address the scan has found, in the order first learned of."""
    rows = conn.execute(
        "SELECT url_normalized FROM crawl_known_urls WHERE scan_id = ? ORDER BY rowid",
        (scan_id,),
    ).fetchall()
    return [str(r["url_normalized"]) for r in rows]


def page_exists(conn: sqlite3.Connection, *, scan_id: int, url: str) -> bool:
    """Whether a page row was recorded under exactly this requested address."""
    row = conn.execute(
        "SELECT 1 FROM pages WHERE scan_id = ? AND url_normalized = ?", (scan_id, url)
    ).fetchone()
    return row is not None


def page_landing_on(conn: sqlite3.Connection, *, scan_id: int, url: str) -> str | None:
    """The requested address of a page whose redirect landed on ``url``."""
    row = conn.execute(
        "SELECT url_normalized FROM pages WHERE scan_id = ? AND final_url = ? LIMIT 1",
        (scan_id, url),
    ).fetchone()
    return str(row["url_normalized"]) if row is not None else None


def page_for_address(conn: sqlite3.Connection, *, scan_id: int, url: str, raw: str) -> str | None:
    """A recorded page that is ``url``: requested as it, or redirected to it.

    ``raw`` is the address as the server returned it; a redirect's landing
    address is stored unnormalized, so both spellings are matched.
    """
    row = conn.execute(
        """
        SELECT url_normalized FROM pages
         WHERE scan_id = ? AND (url_normalized = ? OR final_url IN (?, ?))
         LIMIT 1
        """,
        (scan_id, url, url, raw),
    ).fetchone()
    return str(row["url_normalized"]) if row is not None else None


def pages_with_hash(conn: sqlite3.Connection, *, scan_id: int, html_hash: str) -> list[str]:
    """Requested addresses of the scan's pages with this content hash."""
    rows = conn.execute(
        "SELECT url_normalized FROM pages WHERE scan_id = ? AND html_hash = ? LIMIT 50",
        (scan_id, html_hash),
    ).fetchall()
    return [str(row["url_normalized"]) for row in rows]
