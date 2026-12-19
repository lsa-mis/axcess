"""Continue scan reads the sitemaps an earlier run did not get to.

The developer, 2026-12-19: "when doing continue scans, if sitemap is not
scanned you need to scan it". Where a scan's pages point is kept
(``audit.db.sitemap_places``, migration 0055) with whether each place was
read; a continued run starts with the ones not read, and a report made
before they were kept finds them again in its saved page code.
"""

from __future__ import annotations

import gzip
import sqlite3
from typing import Any, cast

import httpx
import pytest

from audit.crawler import orchestrator, url_policy
from audit.crawler.orchestrator import CrawlConfig, CrawlSummary, _LazyJs, _WorkerContext
from audit.crawler.rate_limit import HostLimiter
from audit.crawler.sitemap import FolderQueue, SitemapHints
from audit.db import sitemap_places
from audit.web import continuing

SEED = "https://site.test/"
_WORDPRESS_PAGE = (
    b'<html><head><link rel="https://api.w.org/" href="https://site.test/academics/wp-json/">'
    b'</head><body><a class="brand" href="https://site.test/academics/" rel="home">Home</a>'
    b"</body></html>"
)


def _scan(conn: sqlite3.Connection, *, kept: bool) -> int:
    cur = conn.execute(
        "INSERT INTO scans (seed_url, status, page_count, finding_count, config_json, "
        "sitemap_places_kept) VALUES (?, 'completed', 0, 0, '{}', ?)",
        (SEED, int(kept)),
    )
    return int(cur.lastrowid or 0)


def _context(conn: sqlite3.Connection, scan_id: int) -> _WorkerContext:
    none = cast(Any, None)
    return _WorkerContext(
        conn=conn,
        config=CrawlConfig(seed_url=SEED, ignore_robots=True),
        scope=url_policy.build_scope(SEED),
        scan_id=scan_id,
        limiter=HostLimiter(rps=100.0),
        robots=none,
        static=none,
        js=_LazyJs(user_agent="test", injected=none),
        downloader=none,
        blob_store=none,
        ocr=None,
        vlm=None,
        in_flight=0,
        summary=CrawlSummary(scan_id=scan_id, seed_url=SEED),
    )


def _start(ctx: _WorkerContext) -> FolderQueue:
    client = cast(httpx.AsyncClient, None)
    orchestrator._start_sitemap_reading(ctx, client, SEED)
    assert ctx.sitemap_folders is not None
    return ctx.sitemap_folders


def test_kept_places_remember_what_was_read(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan(tmp_db, kept=True)
    hints = SitemapHints(
        sitemaps=("https://site.test/news/sitemap.xml",), homes=("https://site.test/academics/",)
    )
    sitemap_places.record(tmp_db, scan_id, hints)
    sitemap_places.record(tmp_db, scan_id, hints)  # a second page pointing the same way
    assert sitemap_places.count_not_read(tmp_db, scan_id) == 2
    sitemap_places.mark_read(tmp_db, scan_id, "https://site.test/news/sitemap.xml")
    assert sitemap_places.not_read(tmp_db, scan_id) == SitemapHints(
        sitemaps=(), homes=("https://site.test/academics/",)
    )
    assert sitemap_places.read_places(tmp_db, scan_id) == ["https://site.test/news/sitemap.xml"]
    # Read again by a later page: stays read, not queued again.
    sitemap_places.record(tmp_db, scan_id, hints)
    assert sitemap_places.count_not_read(tmp_db, scan_id) == 1


def test_a_place_read_before_is_not_guessed_again() -> None:
    folders = FolderQueue(SEED)
    folders.already_read("https://site.test/academics/")
    folders.add_address("https://site.test/academics/page/")
    popped = []
    while (place := folders.pop()) is not None:
        popped.append(place.url)
    assert "https://site.test/academics/" not in popped
    assert "https://site.test/academics/page/" in popped


def test_a_home_outside_the_scan_s_folder_is_not_kept() -> None:
    folders = FolderQueue("https://site.test/docs/", "/docs/")
    taken = folders.add_hints(
        SitemapHints(sitemaps=(), homes=("https://site.test/other/", "https://site.test/docs/a/"))
    )
    assert taken.homes == ("https://site.test/docs/a/",)


def test_a_continued_run_reads_first_what_an_earlier_run_did_not(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id = _scan(tmp_db, kept=True)
    sitemap_places.record(
        tmp_db,
        scan_id,
        SitemapHints(sitemaps=(), homes=("https://site.test/academics/", "https://site.test/it/")),
    )
    sitemap_places.mark_read(tmp_db, scan_id, "https://site.test/it/")
    folders = _start(_context(tmp_db, scan_id))
    first = folders.pop(guesses=False)
    assert first is not None
    assert (first.url, first.kind) == ("https://site.test/academics/", "home")
    # The one read before is not read again.
    rest = []
    while (place := folders.pop()) is not None:
        rest.append(place.url)
    assert "https://site.test/it/" not in rest


@pytest.mark.asyncio
async def test_a_report_made_before_places_were_kept_finds_them_in_its_saved_pages(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id = _scan(tmp_db, kept=False)
    tmp_db.execute(
        "INSERT INTO pages (scan_id, url_normalized, status_code, render_mode, rendered_html) "
        "VALUES (?, ?, 200, 'js', ?)",
        (scan_id, "https://site.test/academics/about/", gzip.compress(_WORDPRESS_PAGE)),
    )
    ctx = _context(tmp_db, scan_id)
    folders = _start(ctx)
    assert ctx.recall_saved_pages
    await orchestrator._recall_sitemap_places(ctx, folders)
    assert sitemap_places.kept(tmp_db, scan_id)
    assert sitemap_places.not_read(tmp_db, scan_id).homes == ("https://site.test/academics/",)
    first = folders.pop(guesses=False)
    assert first is not None
    assert (first.url, first.kind) == ("https://site.test/academics/", "home")


def test_a_new_scan_keeps_its_places_from_the_start(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan(tmp_db, kept=False)
    ctx = _context(tmp_db, scan_id)
    _start(ctx)
    # No saved page to read: nothing to find again.
    assert not ctx.recall_saved_pages
    assert sitemap_places.kept(tmp_db, scan_id)


def test_continue_scan_counts_sitemaps_not_read_and_offers_to_read_them(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id = _scan(tmp_db, kept=True)
    sitemap_places.record(
        tmp_db, scan_id, SitemapHints(sitemaps=(), homes=("https://site.test/academics/",))
    )
    scan = dict(tmp_db.execute("SELECT * FROM scans WHERE id = ?", (scan_id,)).fetchone())
    options = continuing.continue_options(tmp_db, scan)
    assert options is not None
    assert options.sitemaps_not_read == 1
    assert options.missed() >= 1
