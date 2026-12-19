"""The crawl's side of coverage: sitemap reading, page depth, and duplicates.

Each test is a fix from the review of PR #59 (2026-11-30): a sign-in scan
that loads pages without scripts read the sitemap anonymously, a page the
sitemap lists lost its links when a link reached it deeper first, and a
retried page that had been redirected was skipped as a duplicate of itself.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import sqlite3
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest

from audit.crawler import orchestrator, url_policy
from audit.crawler.fetcher import FetchResult
from audit.crawler.orchestrator import CrawlConfig, CrawlSummary, _LazyJs, _WorkerContext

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
async def test_the_page_limit_ends_the_crawl_while_folders_are_still_waiting(
    tmp_db: sqlite3.Connection,
) -> None:
    # A folder's sitemap that never answers: the crawl must still end when
    # its page limit is reached, not wait for the folder reader.
    async def slow_site(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/academics/") and request.url.path.endswith(".xml"):
            await asyncio.sleep(3600)
        return _site(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(slow_site)) as client:
        summary = await asyncio.wait_for(
            orchestrator.run_crawl(tmp_db, _crawl_config(max_pages=2), http_client=client),
            timeout=60,
        )
    pages = tmp_db.execute(
        "SELECT COUNT(*) FROM pages WHERE scan_id = ?", (summary.scan_id,)
    ).fetchone()[0]
    assert pages == 2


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
