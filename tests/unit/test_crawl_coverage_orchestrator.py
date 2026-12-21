"""The crawl's side of coverage: sitemap reading, page depth, and duplicates.

The first tests are fixes from the review of PR #59 (2026-11-30): a sign-in
scan that loads pages without scripts read the sitemap anonymously, a page
the sitemap lists lost its links when a link reached it deeper first, and a
retried page that had been redirected was skipped as a duplicate of itself.
The full crawls after them cover sitemaps in folders (2026-12-19).
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import sqlite3
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest

from audit.crawler import orchestrator, url_policy
from audit.crawler import sitemap as sitemap_module
from audit.crawler.fetcher import FetchResult
from audit.crawler.orchestrator import CrawlConfig, CrawlSummary, _LazyJs, _WorkerContext
from audit.crawler.sitemap import SitemapReader
from audit.db import sitemap_places

SEED = "https://x.test/docs/"


def _scan(conn: sqlite3.Connection) -> int:
    cur = conn.execute(
        "INSERT INTO scans (seed_url, status, page_count, finding_count, config_json) "
        "VALUES (?, 'running', 0, 0, '{}')",
        (SEED,),
    )
    return int(cur.lastrowid or 0)


def _context(conn: sqlite3.Connection, scan_id: int, **config: Any) -> _WorkerContext:
    none = cast(Any, None)
    return _WorkerContext(
        conn=conn,
        config=CrawlConfig(seed_url=SEED, ignore_robots=True, **config),
        scope=url_policy.build_scope(SEED),
        scan_id=scan_id,
        limiter=none,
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


def test_no_sign_in_scan_reads_the_sitemap() -> None:
    assert orchestrator._reads_sitemaps(CrawlConfig(seed_url=SEED))
    assert not orchestrator._reads_sitemaps(CrawlConfig(seed_url=SEED, read_sitemaps=False))
    # Pages rendered in the signed-in browser.
    assert not orchestrator._reads_sitemaps(CrawlConfig(seed_url=SEED, browser_only=True))
    # "Load pages without running scripts": not browser_only, still signed in.
    assert not orchestrator._reads_sitemaps(
        CrawlConfig(seed_url=SEED, browser_only=False, documents_signed_in=True)
    )


async def test_a_sitemap_page_reached_by_a_deeper_link_keeps_the_sitemap_depth(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id = _scan(tmp_db)
    ctx = _context(tmp_db, scan_id, max_depth=2)
    page = SEED + "b.html"
    await orchestrator._consider_url(
        ctx, page, depth=orchestrator._SITEMAP_DEPTH, via="sitemap", source="sitemap"
    )
    await orchestrator._consider_url(ctx, page, depth=2, via="link", source=SEED + "a.html")

    payload = json.loads(tmp_db.execute("SELECT payload_json FROM jobs").fetchone()[0])
    # Depth 1, so its own links (depth 2) are within the limit of 2.
    assert payload["depth"] == orchestrator._SITEMAP_DEPTH


def _html(url: str) -> FetchResult:
    return FetchResult(
        url=url,
        status_code=200,
        content_type="text/html",
        body=b"<html><body>Page</body></html>",
        retry_after=None,
    )


def test_a_retried_redirect_is_not_a_duplicate_of_its_own_row(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id = _scan(tmp_db)
    ctx = _context(tmp_db, scan_id)
    old, new = SEED + "old.html", SEED + "new.html"
    # The first try saved the page under the address requested, then failed
    # in a later check.
    tmp_db.execute(
        "INSERT INTO pages (scan_id, url_normalized, final_url, status_code, render_mode) "
        "VALUES (?, ?, ?, 200, 'static')",
        (scan_id, old, new),
    )
    assert orchestrator._fetched_duplicate(ctx, old, _html(new)) is None
    # Another address redirected to the same page is still a duplicate.
    assert orchestrator._fetched_duplicate(ctx, SEED + "older.html", _html(new)) == old


# --- sitemaps in folders the crawl finds (2026-12-19) -------------------------
#
# rossweb.bus.umich.edu is one WordPress site per folder, each with its own
# /folder/sitemaps.xml, and its root sitemap lists none of them. The developer:
# "design our scanner in a way that it would not expect that sitemap only
# appear at root level".

_SITE = "https://site.test/"
_PAGES = {
    "/": '<a href="/academics/">Academics</a>',
    "/academics/": "Academics",
    "/academics/hidden/": "Only the folder's own sitemap lists this page.",
}
_FOLDER_SITEMAP = (
    '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
    "<url><loc>https://site.test/academics/hidden/</loc></url></urlset>"
)


def _site(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path in _PAGES:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=f"<!doctype html><html lang=en><title>t</title><main>{_PAGES[path]}</main></html>",
        )
    if path == "/academics/sitemaps.xml":
        return httpx.Response(200, content=_FOLDER_SITEMAP)
    return httpx.Response(404)


def _crawl_config(**overrides: Any) -> CrawlConfig:
    settings: dict[str, Any] = {
        "seed_url": _SITE,
        "max_pages": 10,
        "rps": 100.0,
        "workers": 1,
        "js_enabled": False,
        "js_eager": False,
        "axe_enabled": False,
        "alfa_enabled": False,
        "ocr_enabled": False,
        "vlm_enabled": False,
        "semantic_enabled": False,
        "keyboard_probe_enabled": False,
        "responsive_checks_enabled": False,
        "focus_checks_enabled": False,
        "visual_checks_enabled": False,
        "interaction_checks_enabled": False,
        "synthesize_enabled": False,
        "image_extraction_enabled": False,
        **overrides,
    }
    return CrawlConfig(**settings)


@pytest.mark.asyncio
async def test_a_whole_site_crawl_reads_a_sitemap_in_a_folder_it_finds(
    tmp_db: sqlite3.Connection,
) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(_site)) as client:
        summary = await asyncio.wait_for(
            orchestrator.run_crawl(tmp_db, _crawl_config(), http_client=client), timeout=60
        )
    visited = {
        str(row["url_normalized"])
        for row in tmp_db.execute(
            "SELECT url_normalized FROM pages WHERE scan_id = ?", (summary.scan_id,)
        )
    }
    assert "https://site.test/academics/hidden/" in visited
    in_sitemap = tmp_db.execute(
        "SELECT in_sitemap FROM crawl_known_urls WHERE scan_id = ? AND url_normalized = ?",
        (summary.scan_id, "https://site.test/academics/hidden/"),
    ).fetchone()
    assert in_sitemap["in_sitemap"] == 1


@pytest.mark.asyncio
async def test_the_sitemap_search_goes_on_past_the_page_limit_without_visiting(
    tmp_db: sqlite3.Connection,
) -> None:
    # The developer's choice (2026-12-19): the pages found do not depend on
    # when the limit was reached, and Continue scan gets them all. The page
    # limit still holds: the page the folder's sitemap lists is found, not
    # visited.
    async with httpx.AsyncClient(transport=httpx.MockTransport(_site)) as client:
        summary = await asyncio.wait_for(
            orchestrator.run_crawl(tmp_db, _crawl_config(max_pages=1), http_client=client),
            timeout=60,
        )
    pages = tmp_db.execute(
        "SELECT COUNT(*) FROM pages WHERE scan_id = ?", (summary.scan_id,)
    ).fetchone()[0]
    assert pages == 1
    hidden = tmp_db.execute(
        "SELECT in_sitemap, outcome FROM crawl_known_urls WHERE scan_id = ? AND url_normalized = ?",
        (summary.scan_id, "https://site.test/academics/hidden/"),
    ).fetchone()
    assert hidden is not None
    assert hidden["in_sitemap"] == 1
    assert hidden["outcome"] != "visited"


@pytest.mark.asyncio
async def test_stopping_a_scan_stops_the_sitemap_search(tmp_db: sqlite3.Connection) -> None:
    # A folder's sitemap that never answers, read after the page limit:
    # Stop scan (the crawl task cancelled) still ends the crawl at once.
    answered = asyncio.Event()

    async def slow_site(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/academics/") and request.url.path.endswith(".xml"):
            answered.set()
            await asyncio.sleep(3600)
        return _site(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(slow_site)) as client:
        crawl = asyncio.ensure_future(
            orchestrator.run_crawl(tmp_db, _crawl_config(max_pages=1), http_client=client)
        )
        await asyncio.wait_for(answered.wait(), timeout=60)
        crawl.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait_for(crawl, timeout=60)
    assert crawl.done()


@pytest.mark.asyncio
async def test_a_slow_sitemap_does_not_hold_a_finished_scan_open(
    tmp_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A folder's sitemap that never answers, read after the page limit: the
    # search ends when its time after the last page is up.
    monkeypatch.setattr(orchestrator, "_SITEMAP_SEARCH_AFTER_PAGES_SECONDS", 0.5)

    async def slow_site(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/academics/") and request.url.path.endswith(".xml"):
            await asyncio.sleep(3600)
        return _site(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(slow_site)) as client:
        summary = await asyncio.wait_for(
            orchestrator.run_crawl(tmp_db, _crawl_config(max_pages=1), http_client=client),
            timeout=60,
        )
    assert summary.status == "completed"
    pages = tmp_db.execute(
        "SELECT COUNT(*) FROM pages WHERE scan_id = ?", (summary.scan_id,)
    ).fetchone()[0]
    assert pages == 1


@pytest.mark.asyncio
async def test_a_folder_a_page_names_as_its_home_is_read_without_guessing(
    tmp_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Every WordPress page names its site's home (rossweb's /academics/,
    # 2026-12-19). With no guess allowed, only that pointer finds the page.
    monkeypatch.setattr(
        orchestrator, "SitemapReader", functools.partial(SitemapReader, max_guesses=0)
    )
    home = '<link rel="https://api.w.org/" href="https://site.test/academics/wp-json/">'

    def wordpress_site(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/academics/":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=f"<!doctype html><html lang=en><title>t</title>{home}<main>A</main></html>",
            )
        return _site(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(wordpress_site)) as client:
        summary = await asyncio.wait_for(
            orchestrator.run_crawl(tmp_db, _crawl_config(), http_client=client), timeout=60
        )
    visited = {
        str(row["url_normalized"])
        for row in tmp_db.execute(
            "SELECT url_normalized FROM pages WHERE scan_id = ?", (summary.scan_id,)
        )
    }
    assert "https://site.test/academics/hidden/" in visited


@pytest.mark.asyncio
async def test_with_no_pointer_and_no_guess_the_folder_s_sitemap_is_not_found(
    tmp_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The other half of the test above: the same site without the home
    # pointer. With guesses allowed, a guess finds the page
    # (test_a_whole_site_crawl_reads_a_sitemap_in_a_folder_it_finds).
    monkeypatch.setattr(
        orchestrator, "SitemapReader", functools.partial(SitemapReader, max_guesses=0)
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(_site)) as client:
        summary = await asyncio.wait_for(
            orchestrator.run_crawl(tmp_db, _crawl_config(), http_client=client), timeout=60
        )
    known = tmp_db.execute(
        "SELECT 1 FROM crawl_known_urls WHERE scan_id = ? AND url_normalized = ?",
        (summary.scan_id, "https://site.test/academics/hidden/"),
    ).fetchone()
    assert known is None


def test_continuing_a_report_looks_in_the_folders_it_found(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan(tmp_db)
    tmp_db.execute(
        "INSERT INTO crawl_known_urls (scan_id, url_normalized, linked, in_sitemap, min_depth) "
        "VALUES (?, ?, 1, 0, 1)",
        (scan_id, SEED + "guides/intro.html"),
    )
    ctx = _context(tmp_db, scan_id)
    ctx.limiter = cast(Any, SimpleNamespace(throttle=lambda _url: contextlib.nullcontext()))
    orchestrator._start_sitemap_reading(ctx, cast(Any, None), SEED)
    assert ctx.sitemap_folders is not None
    place = ctx.sitemap_folders.pop()
    assert place is not None
    assert place.url == SEED + "guides/"


# Continue scan reads the sitemaps an earlier run did not get to
# (sitemap_places, 2026-12-19). Two runs of one report: the second is the
# continued run.

_HOME = '<link rel="https://api.w.org/" href="https://site.test/academics/wp-json/">'


def _sitemap_index(*children: str) -> str:
    entries = "".join(
        f"<sitemap><loc>https://site.test{child}</loc></sitemap>" for child in children
    )
    return (
        '<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"{entries}</sitemapindex>"
    )


def _urlset(*paths: str) -> str:
    entries = "".join(f"<url><loc>https://site.test{path}</loc></url>" for path in paths)
    return (
        '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"{entries}</urlset>"
    )


def _pointing_site(files: dict[str, str]) -> Any:
    """``_site``, its /academics/ page naming its home, and ``files`` besides."""

    def site(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/academics/":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=f"<!doctype html><html lang=en><title>t</title>{_HOME}<main>A</main></html>",
            )
        if path in files:
            return httpx.Response(200, content=files[path])
        return _site(request)

    return site


def _known_from_sitemap(conn: sqlite3.Connection, scan_id: int, path: str) -> bool:
    row = conn.execute(
        "SELECT in_sitemap FROM crawl_known_urls WHERE scan_id = ? AND url_normalized = ?",
        (scan_id, "https://site.test" + path),
    ).fetchone()
    return row is not None and row["in_sitemap"] == 1


@pytest.mark.asyncio
async def test_a_place_cut_short_by_the_sitemap_cap_is_read_again_by_continue_scan(
    tmp_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The first run's file cap runs out inside the home's sitemap index:
    # its children are not read, so the place is not kept as read, and the
    # continued run, with caps of its own, reads it whole.
    site = _pointing_site(
        {
            "/academics/sitemap.xml": _sitemap_index("/academics/one.xml", "/academics/two.xml"),
            "/academics/one.xml": _urlset("/academics/hidden/"),
            "/academics/two.xml": _urlset("/academics/two/"),
        }
    )
    monkeypatch.setattr(sitemap_module, "MAX_SITEMAP_FILES", 1)
    async with httpx.AsyncClient(transport=httpx.MockTransport(site)) as client:
        first = await asyncio.wait_for(
            orchestrator.run_crawl(tmp_db, _crawl_config(), http_client=client), timeout=60
        )
    scan_id = first.scan_id
    assert not _known_from_sitemap(tmp_db, scan_id, "/academics/two/")
    assert sitemap_places.not_read(tmp_db, scan_id).homes == ("https://site.test/academics/",)

    monkeypatch.setattr(sitemap_module, "MAX_SITEMAP_FILES", 200)
    async with httpx.AsyncClient(transport=httpx.MockTransport(site)) as client:
        await asyncio.wait_for(
            orchestrator.run_crawl(tmp_db, _crawl_config(scan_id=scan_id), http_client=client),
            timeout=60,
        )
    assert _known_from_sitemap(tmp_db, scan_id, "/academics/two/")
    assert sitemap_places.count_not_read(tmp_db, scan_id) == 0


@pytest.mark.asyncio
async def test_continue_scan_reads_unread_places_before_the_start_s_sitemaps(
    tmp_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The start's sitemaps use up the file cap, so the first run reads no
    # place a page points to. Read again first, they would use it up in
    # every continued run too, and the home's sitemap would never be read.
    site = _pointing_site(
        {
            "/sitemap.xml": _sitemap_index("/s1.xml", "/s2.xml"),
            "/s1.xml": _urlset("/"),
            "/s2.xml": _urlset("/"),
        }
    )
    monkeypatch.setattr(sitemap_module, "MAX_SITEMAP_FILES", 2)
    async with httpx.AsyncClient(transport=httpx.MockTransport(site)) as client:
        first = await asyncio.wait_for(
            orchestrator.run_crawl(tmp_db, _crawl_config(), http_client=client), timeout=60
        )
        scan_id = first.scan_id
        assert not _known_from_sitemap(tmp_db, scan_id, "/academics/hidden/")
        assert sitemap_places.count_not_read(tmp_db, scan_id) == 1

        await asyncio.wait_for(
            orchestrator.run_crawl(tmp_db, _crawl_config(scan_id=scan_id), http_client=client),
            timeout=60,
        )
    assert _known_from_sitemap(tmp_db, scan_id, "/academics/hidden/")
    assert sitemap_places.count_not_read(tmp_db, scan_id) == 0
