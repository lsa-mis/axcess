"""A page whose script never ends, in the browser that a scan starts.

In a whole sign-in scan it costs that page and the tab it was in. Without
another tab the scan ends early, says why, and leaves the other pages waiting
instead of reporting them as pages that could not be loaded. Only the sign-in
is left out: the scan's tabs open straight on the site.

When only a frame from another site is stuck, the page around it is checked.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, cast

import pytest
import pytest_asyncio
from playwright.async_api import Browser, BrowserContext, Page, Route, async_playwright

from audit.analyzer.keyboard import KeyboardProbe
from audit.crawler import stuck_page
from audit.crawler.js_fetcher import JsFetcher
from audit.crawler.orchestrator import CrawlConfig
from audit.crawler.scan_browser import launch_scan_browser
from audit.web import server

pytestmark = pytest.mark.asyncio(loop_scope="module")

# Every request is answered by the test. Named "localhost" because a scan of
# any other site first checks whether the connection was lost.
SITE = "http://localhost:8799"
PAGES = ["/a", "/stuck", "/b", "/c", "/d"]


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def browser() -> AsyncIterator[Browser]:
    """The other tests' browser runs a page and all its frames in one process."""
    async with async_playwright() as playwright:
        browser = await launch_scan_browser(playwright)
        yield browser
        await browser.close()


async def _serve(route: Route) -> None:
    path = route.request.url.removeprefix(SITE)
    links = "".join(f'<a href="{page}">Page {page}</a> ' for page in PAGES)
    script = "<script>setTimeout(() => { for (;;) {} }, 100)</script>"
    await route.fulfill(
        content_type="text/html",
        body=f"<!doctype html><html lang='en'><title>{path}</title><body><h1>{path}</h1>"
        f"{links if path == '/' else ''}{script if path == '/stuck' else ''}</body></html>",
    )


class _Session:
    """What a sign-in leaves behind: a browser that is signed in."""

    window_open = True

    def __init__(self, context: BrowserContext) -> None:
        self._context = context

    def enter_scan_mode(self) -> str:
        return f"{SITE}/"

    async def switch_to_headless(self, count: int) -> tuple[Page, ...]:
        return tuple([await self._context.new_page() for _ in range(count)])

    def create_shared_js_fetcher(self, **kwargs: Any) -> JsFetcher:
        return JsFetcher(
            user_agent="test", shared_context=self._context, private_context=True, **kwargs
        )

    async def close(self) -> None:
        await self._context.close()


async def _scan(
    browser: Browser,
    conn: sqlite3.Connection,
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    tabs: int,
) -> tuple[dict[str, Any], dict[str, int | None]]:
    """The scan's row, and each page's status: None for one that failed."""
    # Ten minutes of silence are too long for a test.
    monkeypatch.setattr(stuck_page, "ASK_EVERY_S", 0.5)
    monkeypatch.setattr(stuck_page, "SILENT_MINUTES", 10)
    context = await browser.new_context()
    await context.route("**/*", _serve)
    scan_id = conn.execute(
        "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'running', '{}')",
        (f"{SITE}/",),
    ).lastrowid
    config = CrawlConfig(
        seed_url=f"{SITE}/",
        scan_id=scan_id,
        browser_only=True,
        whole_host=True,
        workers=tabs,
        concurrency_per_host=tabs,
        rps=100,
        ignore_robots=True,
        read_sitemaps=False,
        image_extraction_enabled=False,
        linked_files_enabled=False,
        vlm_enabled=False,
        semantic_enabled=False,
        alfa_enabled=False,
        keyboard_probe_enabled=False,
        responsive_checks_enabled=False,
        focus_checks_enabled=False,
        visual_checks_enabled=False,
        interaction_checks_enabled=False,
        form_error_checks_enabled=False,
    )
    run = server._LocalLoginRun(scan_id=cast(int, scan_id), session=cast(Any, _Session(context)))
    async with asyncio.timeout(90):  # it used to wait for ever
        await server._run_local_login_background(folder / "audit.db", folder, config, run)
    scan = dict(conn.execute("SELECT * FROM scans WHERE id = ?", (scan_id,)).fetchone())
    rows = conn.execute("SELECT url_normalized, status_code FROM pages")
    return scan, {url.removeprefix(SITE): status for url, status in rows}


async def test_the_scan_goes_on_in_its_other_tab(
    browser: Browser, tmp_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scan, pages = await _scan(browser, tmp_db, tmp_path, monkeypatch, tabs=2)

    assert scan["status"] == "completed" and scan["scan_note"] is None
    assert pages == {"/": 200, "/a": 200, "/stuck": None, "/b": 200, "/c": 200, "/d": 200}
    assert scan["error_count"] == 1
    assert scan["axe_pages_scanned"] == 5, "the stuck page does not count as checked"


async def test_without_another_tab_the_scan_ends_and_says_why(
    browser: Browser, tmp_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scan, pages = await _scan(browser, tmp_db, tmp_path, monkeypatch, tabs=1)

    assert scan["status"] == "interrupted"
    assert scan["scan_note"] == server.TABS_LOST_NOTE
    assert pages == {"/": 200, "/a": 200, "/stuck": None}
    waiting = tmp_db.execute("SELECT COUNT(*) FROM jobs WHERE state = 'pending'").fetchone()[0]
    assert waiting == 3, "the pages after it are not reported as failed"


async def test_a_stuck_widget_does_not_hold_the_checks_that_press_a_key(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The key goes to the widget. The page around it still answers, so nothing
    else would end the wait."""
    monkeypatch.setattr(stuck_page, "KEY_LIMIT_S", 1.0)
    sites = {
        "http://page.test/": "<a href='#'>A link</a><iframe src='http://widget.test/'></iframe>",
        "http://widget.test/": "<button onfocus='for (;;) {}'>In the widget</button>",
    }

    async def serve(route: Route) -> None:
        await route.fulfill(content_type="text/html", body=sites.get(route.request.url, ""))

    async with await browser.new_context() as context, asyncio.timeout(30):
        await context.route("**/*", serve)
        page = await context.new_page()
        await page.goto("http://page.test/")

        assert not (await KeyboardProbe().run(page)).checked
        assert await page.evaluate("document.activeElement.tagName") == "IFRAME"
        fetcher = JsFetcher(user_agent="test")
        assert await fetcher._capture_element(page, "a", focus=True) is None
