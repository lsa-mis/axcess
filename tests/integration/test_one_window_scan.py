"""A public scan with a window: one window, and a pause at a bot check.

The scan runs as Shown or Open but minimized, but its browser is started
without a window (``_no_window``), so nothing opens on the computer running
the tests. The tabs, the session they share, and the wait for a person are
the real ones; what the window manager does with a window is not covered.

The site's bot check stands in for Cloudflare's: HTTP 403 and its "Just a
moment..." title until the browser has a cookie, which the check's own button
sets. The "person" is a task that presses it.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from audit.crawler import bot_check_pause, js_fetcher, live_progress, stuck_page
from audit.crawler.orchestrator import CrawlConfig, CrawlSummary, run_crawl

PAGES = 6
WORKERS = 3

_CHECK = (
    "<!doctype html><title>Just a moment...</title><h1>Are you human?</h1>"
    "<button onclick=\"document.cookie='human=1;path=/';location.reload()\">I am human</button>"
)


@dataclass
class _Site:
    address: str = ""
    #: Paths that show the bot check until the browser has its cookie.
    checked: Callable[[str], bool] = lambda path: False
    script: str = ""
    #: Scripts of single pages, by path.
    scripts: dict[str, str] = field(default_factory=dict)
    #: Each page asked for by the browser, and whether it had the cookie.
    asked: list[tuple[str, bool]] = field(default_factory=list)


@pytest.fixture
def site() -> Iterator[_Site]:
    state = _Site()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args: Any) -> None:
            return None

        def do_GET(self) -> None:
            page = self.path == "/" or self.path.startswith("/p")
            human = "human=1" in (self.headers.get("Cookie") or "")
            status, body = 404, "<!doctype html><title>None</title>"
            if page:
                state.asked.append((self.path, human))
                if state.checked(self.path) and not human:
                    status, body = 403, _CHECK
                else:
                    links = "".join(f'<a href="/p{n}">Page {n}</a> ' for n in range(PAGES))
                    script = state.script + state.scripts.get(self.path, "")
                    status = 200
                    body = (
                        f"<!doctype html><html lang=en><title>Page {self.path}</title>"
                        f"<main><h1>Page</h1>{links}</main>{script}</html>"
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
    monkeypatch.setattr(js_fetcher, "BOT_CHECK_WAIT_SECONDS", 1.0)
    return started


def _scan(
    db: sqlite3.Connection,
    site: _Site,
    *,
    minimized: bool,
    person: Callable[[int], Awaitable[None]] | None = None,
    interaction_checks_enabled: bool = False,
) -> CrawlSummary:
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
        interaction_checks_enabled=interaction_checks_enabled,
        visual_checks_enabled=False,
        responsive_checks_enabled=False,
    )

    async def run() -> CrawlSummary:
        crawl = asyncio.create_task(run_crawl(db, config))
        helper = asyncio.create_task(_at_the_check(crawl, person)) if person else None
        summary = await asyncio.wait_for(crawl, timeout=60)
        if helper is not None:
            await helper
        return summary

    return asyncio.run(run())


async def _at_the_check(
    crawl: asyncio.Task[CrawlSummary], person: Callable[[int], Awaitable[None]]
) -> None:
    """Run ``person`` once for each bot check the scan asks about.

    Told apart by when each began: the next page can ask at once, so there may
    be no moment in between when the scan asks nothing.
    """
    answered: set[str] = set()
    while not crawl.done():
        for scan_id in list(bot_check_pause._pauses):
            wait = live_progress.bot_check(scan_id)
            if (
                live_progress.waiting_for_bot_check(scan_id)
                and wait is not None
                and wait["since"] not in answered
            ):
                answered.add(wait["since"])
                await person(scan_id)
        await asyncio.sleep(0.05)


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

    async def counted(pool: Any, page: Any, **doubt: Any) -> None:
        context = page.context
        assert context.browser.contexts == [context], "a page got a window of its own"
        cover = 1 if minimized else 0
        seen.add(len(context.pages) - cover)
        # A print dialog holds its page until a person closes it.
        assert "native code" not in await page.evaluate("String(window.print)")
        await release(pool, page, **doubt)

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


@pytest.mark.parametrize("minimized", [False, True])
def test_a_scan_waits_for_a_person_to_pass_a_bot_check(
    tmp_db: sqlite3.Connection, site: _Site, browsers: list[Any], minimized: bool
) -> None:
    site.checked = lambda path: path != "/"  # Several tabs meet it together.
    asked: list[dict[str, Any]] = []

    async def person(scan_id: int) -> None:
        wait = live_progress.bot_check(scan_id)
        assert wait is not None
        asked.append(wait)
        before = len(site.asked)
        await asyncio.sleep(1.5)
        # Held: no worker takes another page meanwhile.
        assert len(site.asked) == before
        (context,) = browsers[0].contexts
        page = next(tab for tab in context.pages if tab.url == wait["url"])
        await page.get_by_role("button", name="I am human").click()

    summary = _scan(tmp_db, site, minimized=minimized, person=person)

    assert summary.status == "completed"
    assert set(_saved(tmp_db).values()) == {(200, None)}
    assert len(_saved(tmp_db)) == PAGES + 1
    # Passed once, in one tab: the session they share lets the others in.
    assert len(asked) == 1
    assert asked[0]["service"] == "cloudflare"


def test_skipping_bot_checks_saves_their_pages_and_does_not_ask_again(
    tmp_db: sqlite3.Connection, site: _Site, browsers: list[Any]
) -> None:
    site.checked = lambda path: path != "/"
    asked: list[int] = []
    skipped_at: list[float] = []

    async def person(scan_id: int) -> None:
        asked.append(scan_id)
        assert bot_check_pause.skip(scan_id)
        # At once, so the progress page stops asking.
        assert not live_progress.waiting_for_bot_check(scan_id)
        # From here no page waits for its check to clear.
        js_fetcher.BOT_CHECK_WAIT_SECONDS = 30.0  # type: ignore[misc]
        skipped_at.append(time.monotonic())

    summary = _scan(tmp_db, site, minimized=False, person=person)

    assert summary.status == "completed"
    saved = _saved(tmp_db)
    assert saved.pop(site.address) == (200, None)
    assert set(saved.values()) == {(403, "bot_check")}
    assert len(asked) == 1
    assert time.monotonic() - skipped_at[0] < 15
    # The scan has ended: there is nothing left to skip.
    assert not bot_check_pause.skip(asked[0])


def test_closing_the_window_at_a_bot_check_ends_the_scan(
    tmp_db: sqlite3.Connection, site: _Site, browsers: list[Any]
) -> None:
    """Interrupted, with the page still waiting, so Continue scan takes it on."""
    site.checked = lambda path: path != "/"

    async def person(_scan_id: int) -> None:
        for page in list(browsers[0].contexts[0].pages):
            await page.close()

    summary = _scan(tmp_db, site, minimized=False, person=person)

    assert summary.status == "interrupted"
    waiting = tmp_db.execute("SELECT COUNT(*) AS n FROM jobs WHERE state = 'pending'").fetchone()
    assert waiting["n"] == PAGES


def test_a_scan_with_no_window_does_not_wait_for_a_person(
    tmp_db: sqlite3.Connection, site: _Site, browsers: list[Any]
) -> None:
    site.checked = lambda path: True
    config = CrawlConfig(
        seed_url=site.address,
        js_eager=True,
        max_pages=1,
        image_extraction_enabled=False,
        vlm_enabled=False,
        semantic_enabled=False,
    )

    summary = asyncio.run(asyncio.wait_for(run_crawl(tmp_db, config), timeout=60))

    assert summary.status == "completed"
    assert set(_saved(tmp_db).values()) == {(403, "bot_check")}


def _titles(db: sqlite3.Connection) -> dict[str, str]:
    return {
        row["url_normalized"].rsplit("/", 1)[1]: row["title"]
        for row in db.execute("SELECT url_normalized, title FROM pages")
    }


def _own_titles() -> dict[str, str]:
    return {name: f"Page /{name}" for name in ["", *(f"p{n}" for n in range(PAGES))]}


def test_another_address_opened_in_the_checks_tab_is_not_saved_as_the_page(
    tmp_db: sqlite3.Connection, site: _Site, browsers: list[Any]
) -> None:
    """It was: the report then held another page's content (2026-12-24)."""
    site.checked = lambda path: path not in {"/", "/p-elsewhere"}

    async def person(scan_id: int) -> None:
        wait = live_progress.bot_check(scan_id)
        assert wait is not None
        (context,) = browsers[0].contexts
        page = next(tab for tab in context.pages if tab.url == wait["url"])
        await page.goto(f"{site.address}p-elsewhere")
        # Back at the check, which is still to be passed.
        await page.get_by_role("button", name="I am human").click()

    summary = _scan(tmp_db, site, minimized=False, person=person)

    assert summary.status == "completed"
    assert _titles(tmp_db) == _own_titles()


def test_closing_only_the_checks_tab_does_not_cost_its_page(
    tmp_db: sqlite3.Connection, site: _Site, browsers: list[Any]
) -> None:
    """Its page is loaded in another tab, not saved as blocked."""
    site.checked = lambda path: path != "/"
    closed: list[str] = []

    async def person(scan_id: int) -> None:
        wait = live_progress.bot_check(scan_id)
        assert wait is not None
        (context,) = browsers[0].contexts
        page = next(tab for tab in context.pages if tab.url == wait["url"])
        if not closed:
            closed.append(wait["url"])
            await page.close()
        else:
            await page.get_by_role("button", name="I am human").click()

    summary = _scan(tmp_db, site, minimized=False, person=person)

    assert closed
    assert summary.status == "completed"
    assert set(_saved(tmp_db).values()) == {(200, None)}
    assert _titles(tmp_db) == _own_titles()


@pytest.mark.parametrize("minimized", [False, True])
def test_a_crashed_tab_does_not_hang_the_scan(
    tmp_db: sqlite3.Connection, site: _Site, browsers: list[Any], minimized: bool
) -> None:
    crashed: list[str] = []
    capture = js_fetcher.capture_styles

    async def crash_first(page: Any, *args: Any, **kwargs: Any) -> Any:
        if not crashed and page.url.endswith("/p1"):
            crashed.append(page.url)
            session = await page.context.new_cdp_session(page)
            crash = asyncio.ensure_future(session.send("Page.crash"))
            crash.add_done_callback(lambda done: done.exception())
            # What a check waits for when its tab dies: no answer ever comes.
            await page.evaluate("new Promise(() => {})")
        return await capture(page, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(js_fetcher, "capture_styles", crash_first)
        summary = _scan(tmp_db, site, minimized=minimized)

    assert crashed
    assert summary.status == "completed"
    assert set(_saved(tmp_db).values()) == {(200, None)}
    assert _titles(tmp_db) == _own_titles()


def test_a_page_whose_script_never_ends_does_not_hang_the_scan(
    tmp_db: sqlite3.Connection,
    site: _Site,
    browsers: list[Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(stuck_page, "ASK_EVERY_S", 0.5)
    monkeypatch.setattr(stuck_page, "SILENT_MINUTES", 6)
    site.scripts["/p1"] = "<script>setTimeout(() => { while (true); }, 300)</script>"

    summary = _scan(tmp_db, site, minimized=False)

    assert summary.status == "completed"
    # Read without a browser, and only once: its script would freeze it again.
    assert _titles(tmp_db) == _own_titles()
    assert sum(path == "/p1" for path, _human in site.asked) == 2


def test_a_frozen_page_does_not_hold_the_checks_of_the_other_tabs(
    tmp_db: sqlite3.Connection,
    site: _Site,
    browsers: list[Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Click-Through in another tab waited until the frozen page was given up."""
    monkeypatch.setattr(stuck_page, "ASK_EVERY_S", 1.0)
    monkeypatch.setattr(stuck_page, "SILENT_MINUTES", 15)
    site.scripts["/p1"] = "<script>setTimeout(() => { while (true); }, 300)</script>"

    summary = _scan(tmp_db, site, minimized=False, interaction_checks_enabled=True)

    assert summary.status == "completed"
    saved = [
        row["url_normalized"].rsplit("/", 1)[1]
        for row in tmp_db.execute("SELECT url_normalized FROM pages ORDER BY id")
    ]
    assert len(saved) == PAGES + 1
    assert saved[-1] == "p1", "another page was done only after the frozen one"
