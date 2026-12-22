"""A public scan with a window: one window, a tab per worker.

The scan runs as Shown or Open but minimized, but its browser is started
without a window (``_no_window``), so nothing opens on the computer running
the tests. The tabs and the session they share are the real ones; what the
window manager does with a window is not covered.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from audit.crawler import js_fetcher
from audit.crawler.orchestrator import CrawlConfig, CrawlSummary, run_crawl

PAGES = 6
WORKERS = 3


@dataclass
class _Site:
    address: str = ""
    script: str = ""


@pytest.fixture
def site() -> Iterator[_Site]:
    state = _Site()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args: Any) -> None:
            return None

        def do_GET(self) -> None:
            page = self.path == "/" or self.path.startswith("/p")
            status, body = 404, "<!doctype html><title>None</title>"
            if page:
                links = "".join(f'<a href="/p{n}">Page {n}</a> ' for n in range(PAGES))
                status = 200
                body = (
                    f"<!doctype html><html lang=en><title>Page {self.path}</title>"
                    f"<main><h1>Page</h1>{links}</main>{state.script}</html>"
                )
            data = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state.address = f"http://127.0.0.1:{server.server_address[1]}/"
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def browsers(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The browsers the scan starts, each without a window."""
    started: list[Any] = []
    launch = js_fetcher.launch_scan_browser

    async def _no_window(playwright: Any, *, headless: bool = True) -> Any:
        browser = await launch(playwright, headless=True)
        started.append(browser)
        return browser

    monkeypatch.setattr(js_fetcher, "launch_scan_browser", _no_window)
    return started


def _scan(db: sqlite3.Connection, site: _Site, *, minimized: bool) -> CrawlSummary:
    config = CrawlConfig(
        seed_url=site.address,
        js_eager=True,
        browser_headless=False,
        browser_minimized=minimized,
        max_pages=PAGES + 1,
        rps=1000.0,
        workers=WORKERS,
        concurrency_per_host=WORKERS,
        image_extraction_enabled=False,
        linked_files_enabled=False,
        vlm_enabled=False,
        semantic_enabled=False,
        interaction_checks_enabled=False,
        visual_checks_enabled=False,
        responsive_checks_enabled=False,
    )

    return asyncio.run(asyncio.wait_for(run_crawl(db, config), timeout=60))


def _saved(db: sqlite3.Connection) -> dict[str, tuple[int | None, str | None]]:
    return {
        row["url_normalized"]: (row["status_code"], row["load_problem"])
        for row in db.execute("SELECT url_normalized, status_code, load_problem FROM pages")
    }


@pytest.mark.parametrize("minimized", [False, True])
def test_every_page_loads_in_one_window_with_a_tab_per_worker(
    tmp_db: sqlite3.Connection, site: _Site, browsers: list[Any], minimized: bool
) -> None:
    seen: set[int] = set()
    site.script = (
        "<script>document.cookie='seen=1;path=/';window.open('about:blank','_blank')</script>"
    )
    release = js_fetcher.TabPool.release

    async def counted(pool: Any, page: Any) -> None:
        context = page.context
        assert context.browser.contexts == [context], "a page got a window of its own"
        cover = 1 if minimized else 0
        seen.add(len(context.pages) - cover)
        await release(pool, page)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(js_fetcher.TabPool, "release", counted)
        summary = _scan(tmp_db, site, minimized=minimized)

    assert summary.status == "completed"
    assert len(_saved(tmp_db)) == PAGES + 1
    assert len(browsers) == 1
    # A page's popup is closed with the page: tabs do not pile up. Another
    # worker's page may have its popup open while this one ends.
    assert min(seen) == WORKERS
    assert max(seen) < WORKERS * 2
