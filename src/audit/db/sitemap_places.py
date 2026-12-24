"""The sitemaps a scan's pages pointed to, and whether each was read.

Migration 0055. Kept so a continued run reads the ones an earlier run did
not get to (``orchestrator._start_sitemap_reading``): a sitemap file a page
links to, and a folder a page names as its site's home
(``sitemap.sitemap_hints``). Places the crawl only guessed, and the start's
own sitemaps, are not kept: every run reads the start's sitemaps again, and
guesses again from the addresses the report found.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable

from audit.crawler.sitemap import SitemapHints


def record(conn: sqlite3.Connection, scan_id: int, hints: SitemapHints) -> None:
    """Keep where one page points. A place already kept keeps its state."""
    rows = [(scan_id, url, "sitemap") for url in hints.sitemaps]
    rows += [(scan_id, url, "home") for url in hints.homes]
    if rows:
        conn.executemany(
            "INSERT OR IGNORE INTO crawl_sitemap_places (scan_id, url, kind) VALUES (?, ?, ?)",
            rows,
        )


def mark_read(conn: sqlite3.Connection, scan_id: int, url: str) -> None:
    """Note that a run read the place at ``url``; nothing when it is not kept."""
    conn.execute(
        "UPDATE crawl_sitemap_places SET read_at = CURRENT_TIMESTAMP "
        "WHERE scan_id = ? AND url = ? AND read_at IS NULL",
        (scan_id, url),
    )


def not_read(conn: sqlite3.Connection, scan_id: int) -> SitemapHints:
    """The kept places no run has read yet, as a page's hints."""
    rows = conn.execute(
        "SELECT url, kind FROM crawl_sitemap_places WHERE scan_id = ? AND read_at IS NULL "
        "ORDER BY rowid",
        (scan_id,),
    ).fetchall()
    return SitemapHints(
        sitemaps=tuple(str(row["url"]) for row in rows if row["kind"] == "sitemap"),
        homes=tuple(str(row["url"]) for row in rows if row["kind"] == "home"),
    )


def read_places(conn: sqlite3.Connection, scan_id: int) -> list[str]:
    """The kept places a run has read: not to be read, or guessed, again."""
    return [
        str(row["url"])
        for row in conn.execute(
            "SELECT url FROM crawl_sitemap_places WHERE scan_id = ? AND read_at IS NOT NULL",
            (scan_id,),
        )
    ]


def count_not_read(conn: sqlite3.Connection, scan_id: int) -> int:
    """How many kept places no run has read yet, for the Continue scan dialog."""
    row = conn.execute(
        "SELECT COUNT(*) FROM crawl_sitemap_places WHERE scan_id = ? AND read_at IS NULL",
        (scan_id,),
    ).fetchone()
    return int(row[0])


def kept(conn: sqlite3.Connection, scan_id: int) -> bool:
    """Whether the scan keeps its places: false for a report made before 0055."""
    row = conn.execute("SELECT sitemap_places_kept FROM scans WHERE id = ?", (scan_id,)).fetchone()
    return row is not None and bool(row["sitemap_places_kept"])


def mark_kept(conn: sqlite3.Connection, scan_id: int) -> None:
    """From now on the scan's places are kept (or were found again)."""
    conn.execute("UPDATE scans SET sitemap_places_kept = 1 WHERE id = ?", (scan_id,))


def saved_pages(
    conn: sqlite3.Connection, scan_id: int, *, after: int, limit: int
) -> Iterable[tuple[int, str, bytes]]:
    """``(page id, address, saved code)`` of pages with a saved copy, by id, from ``after``."""
    for row in conn.execute(
        "SELECT id, COALESCE(final_url, url_normalized) AS url, rendered_html FROM pages "
        "WHERE scan_id = ? AND id > ? AND rendered_html IS NOT NULL ORDER BY id LIMIT ?",
        (scan_id, after, limit),
    ):
        yield int(row["id"]), str(row["url"]), bytes(row["rendered_html"])
