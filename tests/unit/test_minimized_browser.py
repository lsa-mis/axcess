"""Keeping a scan's visible browser minimized ("Open but minimized").

``crawler.minimized_browser`` against a stand-in for Chromium's window
commands (the DevTools ``Browser`` domain). A real browser was checked by hand
on Linux on 2026-12-14 (see the module docstring); these pin the decisions:
every window minimized, the cover tab in front, the off-screen fallback, and
the window brought up for a bot check and put away again.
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


async def test_a_browser_with_no_window_yet_is_not_a_failure() -> None:
    """A public scan's browser has no window until its first page."""

    keeper = _keeper()
    try:
        assert not await keeper.start()
        assert keeper._failures == 0
    finally:
        await keeper.stop()


async def test_a_window_shown_for_a_bot_check_stays_up_until_it_is_hidden_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(minimized_browser, "_HIDE_RECHECK_SECONDS", 0)
    windows = _Windows()
    context = _Context(windows, 1)
    first, second, cover = context.open_tab(), context.open_tab(), context.open_tab()
    keeper = _keeper(context)
    keeper.watch(context, scan_pages=(first, second), cover=cover)  # type: ignore[arg-type]
    try:
        assert await keeper.start()

        await keeper.show(second)  # type: ignore[arg-type]
        assert windows.states[1] == "normal"
        assert not keeper.minimized
        # The page that met the check is the one in front.
        assert (first.fronted, second.fronted) == (0, 1)
        # The watch loop, which runs all the time here, leaves it alone.
        for _ in range(20):
            await asyncio.sleep(0)
        assert windows.states[1] == "normal"

        await keeper.hide_again()
        assert windows.states[1] == "minimized"
        # A minimized window does not draw its front tab: the cover is it.
        assert cover.fronted == 2
    finally:
        await keeper.stop()


async def test_a_window_moved_off_screen_comes_back_for_a_bot_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(minimized_browser, "_HIDE_RECHECK_SECONDS", 0)
    monkeypatch.setattr(minimized_browser, "_PARK_AFTER_IGNORED_MINIMIZES", 1)
    windows = _Windows(stubborn={1})
    context = _Context(windows, 1)
    scan, cover = context.open_tab(), context.open_tab()
    keeper = _keeper(context)
    keeper.watch(context, scan_pages=(scan,), cover=cover)  # type: ignore[arg-type]
    try:
        await keeper.start()
        windows.calls.clear()

        await keeper.show(scan)  # type: ignore[arg-type]

        placed = [
            params["bounds"]
            for method, params in windows.calls
            if method == "Browser.setWindowBounds" and "left" in params["bounds"]
        ]
        assert [(bounds["left"], bounds["top"]) for bounds in placed] == [(0, 0)]
    finally:
        await keeper.stop()


async def test_a_tab_opened_after_every_tab_crashed_is_minimized_too() -> None:
    """Its cover was forgotten with the others, so it stayed on screen."""
    windows = _Windows()
    context = _Context(windows, 1)
    scan, cover = context.open_tab(), context.open_tab()
    keeper = _keeper(context)
    keeper.watch(context, scan_pages=(scan,), cover=cover)  # type: ignore[arg-type]
    assert await keeper._hide_windows()
    scan.close()
    cover.close()
    await keeper._hide_windows()

    keeper.add_scan_tab(context.open_tab())  # type: ignore[arg-type]
    await keeper._hide_windows()
    assert context.new_pages == 1, "the new tab got no cover"
    assert windows.states[1] == "minimized"
