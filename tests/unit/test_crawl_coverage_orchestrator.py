"""The crawl's side of coverage: sitemap reading, page depth, and duplicates.

Each test is a fix from the review of PR #59 (2026-11-30): a sign-in scan
that loads pages without scripts read the sitemap anonymously, a page the
sitemap lists lost its links when a link reached it deeper first, and a
retried page that had been redirected was skipped as a duplicate of itself.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any, cast

from audit.crawler import orchestrator, url_policy
from audit.crawler.fetcher import FetchResult
from audit.crawler.orchestrator import CrawlConfig, CrawlSummary, _LazyJs, _WorkerContext
from audit.db import queue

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


async def test_a_sitemap_read_while_a_page_waits_shortens_its_route(
    tmp_db: sqlite3.Connection,
) -> None:
    """The sitemaps are read beside the workers, so a link can queue a page at
    the last depth before the sitemap says it is one step from the start."""
    scan_id = _scan(tmp_db)
    ctx = _context(tmp_db, scan_id, max_depth=2, image_extraction_enabled=False)
    page, child = SEED + "b.html", SEED + "c.html"

    async def fetch(url: str) -> FetchResult:
        return _html(url, b'<html><body><a href="c.html">Next</a></body></html>')

    ctx.js = None
    ctx.limiter = cast(Any, _Limiter())
    ctx.static = cast(Any, SimpleNamespace(fetch=fetch))
    await orchestrator._consider_url(ctx, page, depth=2, via="link", source=SEED + "a.html")
    await orchestrator._consider_url(
        ctx, page, depth=orchestrator._SITEMAP_DEPTH, via="sitemap", source="sitemap"
    )
    job = queue.lease(tmp_db, orchestrator.JOB_KIND, 60, scan_id=scan_id)
    assert job is not None and job.payload["depth"] == 2

    await orchestrator._process_job(ctx, job)

    queued = {
        payload["url"]: payload["depth"]
        for payload in map(
            json.loads, (row[0] for row in tmp_db.execute("SELECT payload_json FROM jobs"))
        )
    }
    assert queued.get(child) == 2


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
