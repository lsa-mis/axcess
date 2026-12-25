"""Keeping a scan's visible browser minimized ("Open but minimized").

``crawler.minimized_browser`` against a stand-in for Chromium's window
commands (the DevTools ``Browser`` domain). A real browser was checked by hand
on Linux on 2026-12-14 (see the module docstring); these pin the decisions:
every window minimized, the cover tab in front, the off-screen fallback, and
a released context never given a new cover tab while it closes.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

import pytest

from audit.crawler import minimized_browser
from audit.crawler.minimized_browser import MinimizedWindows


@dataclass
class _Windows:
    """Chromium's windows: each one's state and position."""

    states: dict[int, str] = field(default_factory=dict)
    left: dict[int, int] = field(default_factory=dict)
    #: Windows whose minimize requests are ignored, as on a build that cannot.
    stubborn: set[int] = field(default_factory=set)
    calls: list[tuple[str, Any]] = field(default_factory=list)
    #: Windows that were minimized and came back on screen, in order.
    shown_again: list[int] = field(default_factory=list)


@dataclass(eq=False)
class _Cdp:
    windows: _Windows
    page: _Page
    detached: bool = False

    async def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.windows.calls.append((method, params))
        if method == "Browser.getWindowForTarget":
            return {"windowId": self.page.window_id}
        assert params is not None
        window_id = params["windowId"]
        if method == "Browser.getWindowBounds":
            return {
                "bounds": {
                    "windowState": self.windows.states[window_id],
                    "left": self.windows.left.get(window_id, 0),
                    "top": 0,
                }
            }
        if method == "Browser.setWindowBounds":
            bounds = params["bounds"]
            state = bounds.get("windowState")
            if state == "minimized" and window_id in self.windows.stubborn:
                return {}
            if state is not None:
                self.windows.states[window_id] = state
            if "left" in bounds:
                # macOS keeps a strip of the window reachable.
                self.windows.left[window_id] = -1240
            return {}
        raise AssertionError(method)

    async def detach(self) -> None:
        self.detached = True


@dataclass(eq=False)
class _Page:
    context: _Context
    window_id: int
    closed: bool = False
    fronted: int = 0
    content: str = ""
    handlers: dict[str, list[Any]] = field(default_factory=dict)

    def is_closed(self) -> bool:
        return self.closed

    def on(self, event: str, handler: Any) -> None:
        self.handlers.setdefault(event, []).append(handler)

    async def bring_to_front(self) -> None:
        self.fronted += 1
        # As on macOS: the window of a tab brought to the front comes back.
        states = self.context.windows.states
        if states[self.window_id] == "minimized":
            states[self.window_id] = "normal"
            self.context.windows.shown_again.append(self.window_id)

    async def set_content(self, html: str) -> None:
        self.content = html

    def close(self) -> None:
        self.closed = True
        for handler in self.handlers.get("close", []):
            handler(self)


@dataclass(eq=False)
class _Context:
    windows: _Windows
    window_id: int
    tabs: list[_Page] = field(default_factory=list)
    handlers: dict[str, list[Any]] = field(default_factory=dict)
    new_pages: int = 0

    @property
    def pages(self) -> list[_Page]:
        return [page for page in self.tabs if not page.closed]

    def on(self, event: str, handler: Any) -> None:
        self.handlers.setdefault(event, []).append(handler)

    def open_tab(self) -> _Page:
        """A tab Axcess opened before handing the context over."""
        self.windows.states.setdefault(self.window_id, "normal")
        page = _Page(self, self.window_id)
        self.tabs.append(page)
        return page

    async def new_page(self) -> _Page:
        self.new_pages += 1
        page = self.open_tab()
        for handler in self.handlers.get("page", []):
            handler(page)
        return page

    async def new_cdp_session(self, page: _Page) -> _Cdp:
        assert not page.closed
        return _Cdp(self.windows, page)


def _keeper(*contexts: _Context) -> MinimizedWindows:
    return MinimizedWindows(lambda: [page for context in contexts for page in context.pages])


async def test_every_window_is_minimized_with_its_cover_tab_in_front() -> None:
    windows = _Windows()
    first, second = _Context(windows, 1), _Context(windows, 2)
    keeper = _keeper(first, second)
    for context in (first, second):
        scan = context.open_tab()
        cover = context.open_tab()
        keeper.watch(context, scan_pages=(scan,), cover=cover)  # type: ignore[arg-type]

    try:
        assert await keeper.start()
        assert windows.states == {1: "minimized", 2: "minimized"}
        assert keeper.minimized
        # The cover, not a scan tab, is the front tab of each minimized window.
        assert [context.tabs[1].fronted for context in (first, second)] == [1, 1]
        assert [context.tabs[0].fronted for context in (first, second)] == [0, 0]
    finally:
        await keeper.stop()


async def test_a_fullscreen_window_steps_down_before_it_is_minimized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(minimized_browser, "_HIDE_RECHECK_SECONDS", 0)
    windows = _Windows(states={1: "fullscreen"})
    context = _Context(windows, 1)
    scan, cover = context.open_tab(), context.open_tab()
    keeper = _keeper(context)
    keeper.watch(context, scan_pages=(scan,), cover=cover)  # type: ignore[arg-type]
    try:
        # Chromium refuses to minimize a fullscreen window: the first pass
        # makes it normal, a settle pass minimizes it.
        assert await keeper.start()
        assert windows.states[1] == "minimized"
    finally:
        await keeper.stop()


async def test_a_window_that_will_not_minimize_is_moved_off_screen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(minimized_browser, "_HIDE_RECHECK_SECONDS", 0)
    monkeypatch.setattr(minimized_browser, "_PARK_AFTER_IGNORED_MINIMIZES", 2)
    windows = _Windows(stubborn={1})
    context = _Context(windows, 1)
    scan, cover = context.open_tab(), context.open_tab()
    keeper = _keeper(context)
    keeper.watch(context, scan_pages=(scan,), cover=cover)  # type: ignore[arg-type]
    try:
        # Out of the way, not out of sight: never reported as minimized.
        assert not await keeper.start()
        assert windows.left[1] < 0
        assert not keeper.minimized
    finally:
        await keeper.stop()


async def test_a_scan_tab_alone_in_a_window_is_moved_aside_not_minimized() -> None:
    """Minimized, it would be the window's front tab, whose screenshots hang."""

    windows = _Windows()
    context = _Context(windows, 1)
    scan, cover = context.open_tab(), context.open_tab()
    dragged_out = context.open_tab()
    dragged_out.window_id = 2
    windows.states[2] = "normal"
    keeper = _keeper(context)
    keeper.watch(context, scan_pages=(scan, dragged_out), cover=cover)  # type: ignore[arg-type]
    try:
        assert not await keeper.start()
        assert windows.states[1] == "minimized"
        assert windows.states[2] == "normal"
        assert windows.left[2] < 0
    finally:
        await keeper.stop()


async def test_a_cover_tab_closed_by_hand_is_opened_again() -> None:
    windows = _Windows()
    context = _Context(windows, 1)
    scan, cover = context.open_tab(), context.open_tab()
    keeper = _keeper(context)
    keeper.watch(context, scan_pages=(scan,), cover=cover)  # type: ignore[arg-type]
    # One pass at a time, without the loop that ``start`` runs beside it.
    assert await keeper._hide_windows()
    cover.close()
    assert await keeper._hide_windows()
    assert context.new_pages == 1
    assert "Axcess is scanning in this window" in context.pages[-1].content


async def test_a_released_context_gets_no_new_cover_while_it_closes() -> None:
    """A context's cover can close before its scan tab. Opened again in a
    closing context, the close never returned (measured, 2026-12-14)."""

    windows = _Windows()
    context = _Context(windows, 1)
    scan, cover = context.open_tab(), context.open_tab()
    keeper = _keeper(context)
    keeper.watch(context, scan_pages=(scan,), cover=cover)  # type: ignore[arg-type]
    assert await keeper._hide_windows()
    keeper.release(context)  # type: ignore[arg-type]
    cover.close()
    await keeper._hide_windows()
    assert context.new_pages == 0


async def test_a_browser_with_no_window_yet_is_not_a_failure() -> None:
    """A public scan's browser has no window until its first page."""

    keeper = _keeper()
    try:
        assert not await keeper.start()
        assert keeper._failures == 0
    finally:
        await keeper.stop()


# --- ReusedWindows: one minimized window per worker of a public scan ---------


@dataclass(eq=False)
class _Tab(_Page):
    """A tab of a reused window: Playwright's async ``close`` and viewport."""

    viewport: dict[str, int] | None = None

    async def close(self, run_before_unload: bool = False) -> None:  # type: ignore[override]
        _Page.close(self)

    async def set_viewport_size(self, size: dict[str, int]) -> None:
        self.viewport = size


class _Opened:
    def __init__(self, context: _WindowContext) -> None:
        self._context = context
        self._before = len(context.tabs)

    @property
    async def value(self) -> _Page:
        return self._context.tabs[self._before]


class _ExpectPage:
    def __init__(self, context: _WindowContext) -> None:
        self._context = context

    async def __aenter__(self) -> _Opened:
        return _Opened(self._context)

    async def __aexit__(self, *_exc: object) -> None:
        return None


@dataclass(eq=False)
class _WindowCdp(_Cdp):
    async def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if method == "Target.getTargetInfo":
            return {"targetInfo": {"browserContextId": f"context-{self.page.window_id}"}}
        if method == "Storage.clearDataForOrigin":
            self.windows.calls.append((method, params))
            return {}
        return await super().send(method, params)


@dataclass(eq=False)
class _WindowContext(_Context):
    options: dict[str, Any] = field(default_factory=dict)
    cleared: list[str] = field(default_factory=list)
    closed: bool = False

    def open_tab(self) -> _Tab:
        self.windows.states.setdefault(self.window_id, "normal")
        page = _Tab(self, self.window_id)
        self.tabs.append(page)
        return page

    async def new_cdp_session(self, page: _Page) -> _WindowCdp:
        assert not page.closed
        return _WindowCdp(self.windows, page)

    async def expose_binding(self, _name: str, _callback: Any) -> None:
        return None

    async def add_init_script(self, _script: str) -> None:
        return None

    def expect_page(self) -> _ExpectPage:
        return _ExpectPage(self)

    async def clear_cookies(self) -> None:
        self.cleared.append("cookies")

    async def clear_permissions(self) -> None:
        self.cleared.append("permissions")

    async def close(self) -> None:
        self.closed = True
        for page in self.tabs:
            page.closed = True

    def request(self, url: str) -> None:
        """A page of this window asked for ``url``."""
        for handler in self.handlers.get("request", []):
            handler(type("Request", (), {"url": url})())


@dataclass(eq=False)
class _BrowserCdp:
    browser: _Browser

    async def send(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        assert method == "Target.createTarget"
        # Opened behind the cover tab, so the cover stays in front.
        assert params["background"] is True
        context = next(
            context
            for context in self.browser.contexts
            if f"context-{context.window_id}" == params["browserContextId"]
        )
        await context.new_page()
        return {"targetId": "tab"}


@dataclass(eq=False)
class _Browser:
    windows: _Windows = field(default_factory=_Windows)
    contexts: list[_WindowContext] = field(default_factory=list)

    async def new_context(self, **options: Any) -> _WindowContext:
        context = _WindowContext(self.windows, len(self.contexts) + 1, options=options)
        self.contexts.append(context)
        return context

    async def new_browser_cdp_session(self) -> _BrowserCdp:
        return _BrowserCdp(self)


_VIEWPORT = {"width": 1440, "height": 900}


def _reused(browser: _Browser) -> minimized_browser.ReusedWindows:
    keeper = MinimizedWindows(
        lambda: [page for context in browser.contexts for page in context.pages]
    )
    return minimized_browser.ReusedWindows(
        browser,  # type: ignore[arg-type]
        keeper,
        viewport=_VIEWPORT,  # type: ignore[arg-type]
        context_options={"user_agent": "Axcess test"},
    )


async def test_each_worker_window_opens_at_the_start_and_is_minimized_at_once() -> None:
    browser = _Browser()
    pool = _reused(browser)

    await pool.open(2)

    assert len(browser.contexts) == 2
    # Minimized as each one opened, not left for the watch loop's next pass.
    assert browser.windows.states == {1: "minimized", 2: "minimized"}
    for context in browser.contexts:
        # No viewport, or Playwright would resize (and so show) the window.
        assert context.options == {"no_viewport": True, "user_agent": "Axcess test"}
        assert "Axcess is scanning in this window" in context.pages[0].content


async def test_a_window_shows_once_not_again_when_the_watch_begins() -> None:
    """On a Mac, every window of a scan came back on screen as the scan began.

    The first pass of the watch brought each cover tab to the front. It is its
    window's only tab then, so it is in front already.
    """
    browser = _Browser()
    pool = _reused(browser)
    keeper = pool._minimizer
    await pool.open(2)
    try:
        assert await keeper.start()
        for _ in range(3):
            await pool.acquire()  # No window is idle for the third: it opens one.
        assert await keeper.start()  # A pass of the watch, without waiting for it.

        assert browser.windows.shown_again == []
        assert browser.windows.states == {1: "minimized", 2: "minimized", 3: "minimized"}
    finally:
        await keeper.stop()


async def test_pages_reuse_the_windows_in_new_background_tabs() -> None:
    browser = _Browser()
    pool = _reused(browser)
    await pool.open(2)

    first = await pool.acquire()
    second = await pool.acquire()
    assert {first.context, second.context} == set(browser.contexts)  # type: ignore[attr-defined]
    assert first.viewport == _VIEWPORT  # type: ignore[attr-defined]

    await pool.release(first)
    third = await pool.acquire()

    # The released window took the next page: no new window, so none shown.
    assert len(browser.contexts) == 2
    assert third.context is first.context  # type: ignore[attr-defined]
    assert third is not first
    assert first.is_closed()


async def test_a_released_window_is_cleared_for_the_next_page() -> None:
    browser = _Browser()
    pool = _reused(browser)
    page = await pool.acquire()
    context = browser.contexts[0]
    context.request("http://127.0.0.1:8811/a.html")
    context.request("http://127.0.0.1:8811/style.css")
    context.request("https://cdn.example.test/app.js")
    context.request("data:text/plain,hi")
    left_open = context.open_tab()  # A tab a check opened and left.

    await pool.release(page)

    cleared = sorted(
        params["origin"]
        for method, params in browser.windows.calls
        if method == "Storage.clearDataForOrigin"
    )
    assert cleared == ["http://127.0.0.1:8811", "https://cdn.example.test"]
    assert context.cleared == ["cookies", "permissions"]
    assert page.is_closed() and left_open.is_closed()
    assert context.pages == [context.tabs[0]]  # Only the cover is left.
    assert not context.closed

    # Each origin is cleared after the page that reached it, not again.
    browser.windows.calls.clear()
    await pool.release(await pool.acquire())
    assert not [call for call in browser.windows.calls if call[0] == "Storage.clearDataForOrigin"]


async def test_a_window_whose_cover_tab_closed_is_replaced() -> None:
    browser = _Browser()
    pool = _reused(browser)
    page = await pool.acquire()
    await browser.contexts[0].tabs[0].close()

    await pool.release(page)
    await pool.acquire()

    assert browser.contexts[0].closed
    assert len(browser.contexts) == 2


async def test_a_tab_that_never_closes_costs_its_window_not_the_scan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A page whose script never ends: nothing promises that its tab closes."""
    monkeypatch.setattr(minimized_browser, "CLOSE_LIMIT_S", 0.01)
    browser = _Browser()
    pool = _reused(browser)
    page = await pool.acquire()
    monkeypatch.setattr(page, "close", lambda **_kwargs: asyncio.sleep(60))

    await asyncio.wait_for(pool.release(page), 1)
    await asyncio.wait_for(pool.acquire(), 1)

    assert browser.contexts[0].closed
    assert len(browser.contexts) == 2


async def test_a_window_that_reached_too_many_origins_is_replaced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Never partly cleared: what the untracked origins stored would remain."""

    monkeypatch.setattr(minimized_browser, "_MAX_ORIGINS_PER_WINDOW", 1)
    browser = _Browser()
    pool = _reused(browser)
    page = await pool.acquire()
    browser.contexts[0].request("https://one.example.test/")
    browser.contexts[0].request("https://two.example.test/")

    await pool.release(page)

    assert browser.contexts[0].closed
