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
import gzip
import hashlib
import json
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast
from urllib.parse import urljoin

import httpx
import pytest
from structlog.testing import capture_logs

from audit.crawler import fetcher, orchestrator, url_policy
from audit.crawler import sitemap as sitemap_module
from audit.crawler.fetcher import FetchError, FetchResult, StaticFetcher
from audit.crawler.orchestrator import CrawlConfig, CrawlSummary, _LazyJs, _WorkerContext
from audit.crawler.page_progress import PageProgress
from audit.crawler.sitemap import SitemapReader
from audit.db import crawl_coverage, queue, sitemap_places
from audit.html_tree import as_utf_8
from audit.suggest import context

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


def _html(url: str, body: bytes = b"<html><body>Page</body></html>") -> FetchResult:
    return FetchResult(
        url=url,
        status_code=200,
        content_type="text/html",
        body=body,
        retry_after=None,
    )


class _Limiter:
    @asynccontextmanager
    async def throttle(self, _url: str) -> AsyncIterator[None]:
        yield

    async def pace(self, _url: str) -> None:
        return None


def _site(
    conn: sqlite3.Connection, pages: dict[str, tuple[str, str]], *, max_depth: int = 2
) -> _WorkerContext:
    """A crawl of a site with these pages.

    Each page is given as where the browser ends up, and the one page it
    links to.
    """
    ctx = _context(conn, _scan(conn), max_depth=max_depth, image_extraction_enabled=False)

    async def fetch(url: str) -> FetchResult:
        ends_at, link = pages[url.removeprefix(SEED)]
        return _html(
            SEED + ends_at, f'<html><body><a href="{link}">Next</a></body></html>'.encode()
        )

    ctx.js = None
    ctx.limiter = cast(Any, _Limiter())
    ctx.static = cast(Any, SimpleNamespace(fetch=fetch))
    return ctx


async def _learn(ctx: _WorkerContext, page: str, *, via: crawl_coverage.Via) -> None:
    """The crawl learns of a page: from a link two steps in, or from the sitemap."""
    depth = 2 if via == "link" else orchestrator._SITEMAP_DEPTH
    await orchestrator._consider_url(ctx, SEED + page, depth=depth, via=via, source=via)


async def _visit_next(ctx: _WorkerContext) -> None:
    job = queue.lease(ctx.conn, orchestrator.JOB_KIND, 60, scan_id=ctx.scan_id)
    assert job is not None
    await orchestrator._process_job(ctx, job, PageProgress())


async def _sitemap_is_read(ctx: _WorkerContext, *pages: str) -> None:
    """The crawl's reader finds these pages in the sitemap, and ends."""

    async def listed(*_args: Any, **_kwargs: Any) -> list[str]:
        return [SEED + page for page in pages]

    async def get_info(_url: str) -> SimpleNamespace:
        return SimpleNamespace(sitemaps=[])

    ctx.sitemap_reader = cast(Any, SimpleNamespace(read_site=listed))
    ctx.robots = cast(Any, SimpleNamespace(get_info=get_info))
    await orchestrator._read_sitemap_pages(ctx, SEED)
    assert ctx.sitemap_read.is_set()


def _queued(ctx: _WorkerContext) -> dict[str, int]:
    """The pages the crawl has queued, and how many steps in each one is."""
    rows = [json.loads(row[0]) for row in ctx.conn.execute("SELECT payload_json FROM jobs")]
    return {job["url"].removeprefix(SEED): job["depth"] for job in rows}


async def test_a_sitemap_read_while_a_page_waits_shortens_its_route(
    tmp_db: sqlite3.Connection,
) -> None:
    """The sitemaps are read beside the workers, so a link can queue a page at
    the last depth before the sitemap says it is one step from the start."""
    ctx = _site(tmp_db, {"b.html": ("b.html", "c.html")})
    await _learn(ctx, "b.html", via="link")
    await _learn(ctx, "b.html", via="sitemap")

    await _visit_next(ctx)

    assert _queued(ctx) == {"b.html": 2, "c.html": 2}


async def test_a_sitemap_read_after_a_page_was_visited_shortens_its_route(
    tmp_db: sqlite3.Connection,
) -> None:
    """PR #99 review: a long sitemap can still be read when its pages are done."""
    ctx = _site(tmp_db, {"b.html": ("b.html", "c.html"), "d.html": ("d.html", "e.html")})
    ctx.sitemap_read.clear()
    await _learn(ctx, "b.html", via="link")
    await _learn(ctx, "d.html", via="link")
    await _visit_next(ctx)
    await _visit_next(ctx)
    assert _queued(ctx) == {"b.html": 2, "d.html": 2}

    await _sitemap_is_read(ctx, "b.html")

    # Not the link of d.html: no sitemap says that page is nearer.
    assert _queued(ctx) == {"b.html": 2, "d.html": 2, "c.html": 2}


async def test_a_page_the_sitemap_puts_nearer_brings_the_ones_behind_it_nearer(
    tmp_db: sqlite3.Connection,
) -> None:
    """PR #99 review: c.html was visited too, and the depth of its link stayed."""
    pages = {"b.html": ("b.html", "c.html"), "c.html": ("c.html", "d.html")}
    ctx = _site(tmp_db, pages, max_depth=3)
    ctx.sitemap_read.clear()
    await _learn(ctx, "b.html", via="link")
    await _visit_next(ctx)
    await _visit_next(ctx)
    assert _queued(ctx) == {"b.html": 2, "c.html": 3}

    await _sitemap_is_read(ctx, "b.html")
    await orchestrator._queue_sitemap_pages(ctx)

    # One step to b.html, two to c.html, three to d.html.
    assert _queued(ctx) == {"b.html": 2, "c.html": 3, "d.html": 3}


async def test_links_are_kept_for_the_sitemap_only_where_it_can_matter(
    tmp_db: sqlite3.Connection,
) -> None:
    """PR #99 review: every page's links were kept while a long sitemap is read,
    with the same menu again for each page."""
    pages = {"a.html": ("a.html", "menu.html"), "b.html": ("b.html", "menu.html")}
    ctx = _site(tmp_db, {**pages, "near.html": ("near.html", "menu.html")})
    ctx.sitemap_read.clear()
    # One step in, as near as the sitemap puts any page.
    near = SEED + "near.html"
    await orchestrator._consider_url(ctx, near, depth=1, via="link", source=SEED)
    await _learn(ctx, "a.html", via="link")
    await _learn(ctx, "b.html", via="link")
    for _ in range(3):
        await _visit_next(ctx)

    first, second = ctx.before_sitemap
    assert [first.addresses, second.addresses] == [(SEED + "a.html",), (SEED + "b.html",)]
    assert first.links[0] is second.links[0]

    await _sitemap_is_read(ctx, "a.html")
    assert not ctx.before_sitemap
    assert not ctx.kept_links


async def test_a_redirect_to_a_page_in_the_sitemap_is_as_near_as_that_page(
    tmp_db: sqlite3.Connection,
) -> None:
    """PR #99 review: the page is visited under its old address, and never again."""
    ctx = _site(tmp_db, {"old.html": ("new.html", "c.html")})
    await _learn(ctx, "old.html", via="link")
    await _learn(ctx, "new.html", via="sitemap")

    await _visit_next(ctx)

    assert _queued(ctx).get("c.html") == 2


async def test_a_page_queued_before_depths_were_kept_stays_as_deep_as_it_was(
    tmp_db: sqlite3.Connection,
) -> None:
    """PR #99 review: a scan paused before migration 0051 has queued pages the
    crawl knows no depth of. Taken for the start, they led past the limit."""
    ctx = _site(tmp_db, {"b.html": ("b.html", "c.html")})
    queue.enqueue(
        tmp_db,
        orchestrator.JOB_KIND,
        {"url": SEED + "b.html", "depth": 2, "scan_id": ctx.scan_id},
        dedupe_key=orchestrator._dedupe_key(ctx.scan_id, SEED + "b.html"),
    )

    await _visit_next(ctx)

    assert _queued(ctx) == {"b.html": 2}
    known = crawl_coverage.get_known(tmp_db, scan_id=ctx.scan_id, url=SEED + "c.html")
    assert known is not None and known.min_depth == 3


async def test_only_a_blocked_page_counts_as_found_when_a_link_is_not_opened(
    tmp_db: sqlite3.Connection,
) -> None:
    """A document has a list of its own, and another site is no part of the scan.
    Why a link is not opened: ``test_url_blocklist.py``."""
    ctx = _context(tmp_db, _scan(tmp_db))
    outcomes = {}
    for link in ("b.html", "logout", "form.docx", "https://elsewhere.test/"):
        url = urljoin(SEED, link)
        await orchestrator._consider_url(ctx, url, depth=1, via="link", source=SEED)
        known = crawl_coverage.get_known(tmp_db, scan_id=ctx.scan_id, url=url)
        outcomes[link] = known.outcome if known else "not found"

    assert list(_queued(ctx)) == ["b.html"]
    assert outcomes == {
        "b.html": None,
        "logout": "blocked",
        "form.docx": "not found",
        "https://elsewhere.test/": "not found",
    }
    assert ctx.summary.pages_skipped_blocked == 1


@pytest.mark.parametrize("signed_in", [True, False])
async def test_a_link_with_a_token_stays_closed_only_behind_a_sign_in(
    tmp_db: sqlite3.Connection, signed_in: bool
) -> None:
    """It counted as a page that could not be loaded, and took a place of the limit."""
    ctx = _context(tmp_db, _scan(tmp_db))
    ctx.signed_in = signed_in
    links = ["accept?token=1", "#/courses?state=MI"]
    # The crawl's own form of an address: "%3B" was a ";".
    links.append(url_policy.normalize(f"{SEED}list?view=all;ticket=1").removeprefix(SEED))
    outcomes = set()
    for link in links:
        await orchestrator._consider_url(ctx, SEED + link, depth=1, via="link", source=SEED)
        known = crawl_coverage.get_known(tmp_db, scan_id=ctx.scan_id, url=SEED + link)
        outcomes.add(known.outcome if known else "not found")

    assert list(_queued(ctx)) == ([] if signed_in else links)
    assert outcomes == {"blocked" if signed_in else None}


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


def _folder_site(request: httpx.Request) -> httpx.Response:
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
    async with httpx.AsyncClient(transport=httpx.MockTransport(_folder_site)) as client:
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
    async with httpx.AsyncClient(transport=httpx.MockTransport(_folder_site)) as client:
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
        return _folder_site(request)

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
        return _folder_site(request)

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
        return _folder_site(request)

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
    async with httpx.AsyncClient(transport=httpx.MockTransport(_folder_site)) as client:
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
    """``_folder_site``, its /academics/ page naming its home, and ``files`` besides."""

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
        return _folder_site(request)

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


def test_a_page_that_an_older_version_stored_is_known_again(tmp_db: sqlite3.Connection) -> None:
    """PR #167 review: that version stored the hash of what the server sent. When
    the scan went on, a page not in UTF-8 was counted again under "/about"."""
    scan_id = _scan(tmp_db)
    ctx = _context(tmp_db, scan_id)
    sent = "<p>caf\u00e9</p>".encode("cp1252")
    tmp_db.execute(
        "INSERT INTO pages (scan_id, url_normalized, status_code, render_mode, html_hash) "
        "VALUES (?, ?, 200, 'static', ?)",
        (scan_id, SEED + "About", hashlib.sha256(sent).hexdigest()),
    )
    again = _html(SEED + "about", sent).in_utf_8()
    assert again.body == "<p>caf\u00e9</p>".encode()
    assert orchestrator._fetched_duplicate(ctx, SEED + "about", again) == SEED + "About"


def test_a_long_page_in_another_encoding_keeps_its_copy(tmp_db: sqlite3.Connection) -> None:
    """The limit is 2 MB as the server sent it. In UTF-8 this page of 1 MB has 3."""
    ctx = _context(tmp_db, _scan(tmp_db))
    sent = replace(
        _html(SEED + "a", b"\x80" * 1_000_000), content_type="text/html; charset=windows-1252"
    )
    page = sent.in_utf_8()
    assert page.body == "\u20ac".encode() * 1_000_000
    page_id = orchestrator._record_page(
        ctx,
        page.url,
        status_code=200,
        result=page,
        render_mode="static",
        depth=0,
        progress=PageProgress(),
    )
    row = tmp_db.execute("SELECT rendered_html FROM pages WHERE id = ?", (page_id,)).fetchone()
    assert gzip.decompress(row["rendered_html"]) == page.body
    # A fix suggestion reads the copy too, with a limit of its own.
    assert context._saved_html(row["rendered_html"]) == page.body


_SIGN_IN_FORM = '<form><input type="password"></form>'


@pytest.mark.parametrize(
    ("page", "charset"),
    [
        # Only the first 512,000 bytes are searched. These letters take one byte
        # each as sent, and two in UTF-8.
        ("\u00e9" * 300_000 + _SIGN_IN_FORM, "windows-1252"),
        # In the bytes of UTF-16 no field can be found, only in the copy in UTF-8.
        (_SIGN_IN_FORM, "utf-16"),
    ],
)
async def test_a_sign_in_page_in_another_encoding_is_known_as_one(
    tmp_db: sqlite3.Connection, page: str, charset: str
) -> None:
    """PR #167 review: only the longer copy in UTF-8 was searched, so a scan that
    met nothing but a sign-in page could end as if it had checked the site."""
    sent = page.encode(charset)

    async def fetch(_url: str) -> FetchResult:
        return replace(_html(SEED + "home", sent), content_type=f"text/html; charset={charset}")

    ctx = _site(tmp_db, {})
    ctx.static = cast(Any, SimpleNamespace(fetch=fetch))
    with capture_logs() as logs:
        for asked in ("grades", "courses"):
            await _learn(ctx, asked, via="link")
            await _visit_next(ctx)
    assert ctx.summary.pages_auth_wall == 2
    # Each address keeps a row of its own, which shows that it led there.
    rows = tmp_db.execute("SELECT url_normalized FROM pages ORDER BY id")
    assert [row[0] for row in rows] == [SEED + "grades", SEED + "courses"]
    # The log says how much the server sent.
    assert [line["bytes"] for line in logs if line["event"] == "crawl.page"] == [len(sent)] * 2


async def test_a_file_that_its_server_calls_a_page_is_checked_as_it_was_sent(
    tmp_db: sqlite3.Connection,
) -> None:
    """In UTF-8 a PDF is damaged, so the document check gets the bytes from before."""
    sent = b"%PDF-1.7 \xe9\xff %%EOF"
    given: list[tuple[bytes, bool]] = []

    async def fetch(url: str) -> FetchResult:
        return _html(url, sent)

    async def record_response(*, body: bytes, complete: bool, **_more: Any) -> None:
        given.append((body, complete))

    ctx = _site(tmp_db, {})
    ctx.static = cast(Any, SimpleNamespace(fetch=fetch))
    ctx.linked_files = cast(
        Any,
        SimpleNamespace(
            record_response=record_response,
            record_page=lambda *_args, **_kwargs: None,
            queue_page=lambda _page_id, done: done(True),
        ),
    )
    await _learn(ctx, "report", via="link")
    await _visit_next(ctx)
    assert given == [(sent, True)]


class _Browser:
    """The scan's browser, which opens every page or none."""

    def __init__(self, *, works: bool) -> None:
        self.works = works

    async def fetch(self, url: str, **_options: Any) -> FetchResult:
        if not self.works:
            raise FetchError("the page crashed")
        return _html(url, b"<title>From the browser</title>")


# "Map", in Russian.
_FROM_THE_SERVER = "\u041a\u0430\u0440\u0442\u0430"


@pytest.mark.parametrize(
    ("config", "drawn_by", "title"),
    [
        # A default scan keeps the browser's copy, so nothing reads the server's.
        ({}, _Browser(works=True), "From the browser"),
        # Where the browser fails, it keeps the server's.
        ({}, _Browser(works=False), _FROM_THE_SERVER),
        ({"skip_static_when_rendering": True}, _Browser(works=False), _FROM_THE_SERVER),
        # A Fast scan reads the server's, and tries the browser too for a page this empty.
        ({"js_eager": False}, _Browser(works=False), _FROM_THE_SERVER),
        ({"js_eager": False}, None, _FROM_THE_SERVER),
    ],
)
async def test_a_page_goes_into_utf_8_once_and_only_where_it_is_read(
    tmp_db: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
    config: dict[str, Any],
    drawn_by: _Browser | None,
    title: str,
) -> None:
    """PR #167 review: a default scan did it to every page, for a copy that nothing
    read. A long page held up the other workers and the app's own window."""
    converted: list[bytes] = []

    def convert(page: bytes, content_type: str) -> bytes:
        converted.append(page)
        return as_utf_8(page, content_type)

    monkeypatch.setattr(fetcher, "as_utf_8", convert)
    sent = f"<title>{_FROM_THE_SERVER}</title>".encode("cp1251")
    headers = {"content-type": "text/html; charset=windows-1251"}
    answer = httpx.Response(200, content=sent, headers=headers)
    ctx = _site(tmp_db, {})
    ctx.config = replace(ctx.config, **config)
    ctx.js = _LazyJs(user_agent="test", injected=cast(Any, drawn_by)) if drawn_by else None
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _request: answer)) as client:
        ctx.static = StaticFetcher(client)
        await _learn(ctx, "map", via="link")
        await _visit_next(ctx)
    assert [row["title"] for row in tmp_db.execute("SELECT title FROM pages")] == [title]
    assert converted == ([sent] if title == _FROM_THE_SERVER else [])
