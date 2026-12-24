"""The network guard always lifts itself, even when a time limit cancels it.

On a real page (get.foundation) the form error check's 30-second limit fired
while the guard was being installed. Playwright had recorded the route but
the guard's cleanup never ran, so every later request in that browser
context was refused. A stand-in page pins both moments a cancellation can
land, while the route is installed and while it is removed, and that a
cleanup the browser never answers cannot hang the caller.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from audit.analyzer.interaction.safety import asks_by_itself, exploration_guard, open_page


class _Context:
    def __init__(self, *, slow_route: bool = False, slow_unroute: bool = False) -> None:
        self.service_workers: list[Any] = []
        self.routes: list[Any] = []
        self.slow_route = slow_route
        self.slow_unroute = slow_unroute

    async def route(self, pattern: str, handler: Any) -> None:
        # As Playwright does: record the handler first, then wait on the browser.
        self.routes.append(handler)
        if self.slow_route:
            await asyncio.sleep(10)

    async def unroute(self, pattern: str, handler: Any) -> None:
        if self.slow_unroute:
            await asyncio.sleep(0.05)
        self.routes.remove(handler)


class _Page:
    def __init__(self, context: _Context, *, opened_by: _Page | None = None) -> None:
        self.url = "https://example.org/form"
        self.context = context
        self.main_frame = SimpleNamespace(page=self)
        self.listeners: dict[str, Any] = {}
        self._opened_by = opened_by

    async def opener(self) -> _Page | None:
        return self._opened_by

    def on(self, event: str, handler: Any) -> None:
        self.listeners[event] = handler

    def remove_listener(self, event: str, handler: Any) -> None:
        assert self.listeners.pop(event) == handler


async def test_cancelled_while_installing_still_lifts() -> None:
    context = _Context(slow_route=True)
    page = _Page(context)

    async def guarded() -> None:
        async with exploration_guard(page, set(), (), strict=True):  # type: ignore[arg-type]
            raise AssertionError("the body must not run")

    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05):
            await guarded()
    assert context.routes == []
    assert not page.listeners


async def test_cancelled_while_lifting_still_finishes() -> None:
    context = _Context(slow_unroute=True)
    page = _Page(context)

    async def guarded() -> None:
        async with exploration_guard(page, set(), (), strict=True):  # type: ignore[arg-type]
            await asyncio.sleep(0.04)

    # The limit lands after the body, during the slow unroute.
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.06):
            await guarded()
    assert context.routes == []
    assert not page.listeners


async def test_after_axcess_used_a_page_it_can_be_why_the_page_asks() -> None:
    """What a click sets off can come much later, also on a page that the click led to.
    Until the reviews of PR #172 that could count as the page's own doing."""
    page: Any = _Page(_Context())
    request: Any = SimpleNamespace(frame=page.main_frame)
    opened: list[tuple[str, bool]] = []

    async def goto(address: str, **_options: Any) -> str:
        page.url = address
        opened.append((address, await asks_by_itself(request)))
        return "The site's answer"

    page.goto = goto
    assert await asks_by_itself(request)
    async with exploration_guard(page, set(), ()):
        assert not await asks_by_itself(request)
    page.url = "https://example.org/next"
    assert not await asks_by_itself(request)

    # Only Axcess ends that: it empties the tab, and then opens the next page.
    route = "https://example.org/next#/route"
    assert await open_page(page, route, timeout_ms=1000) == "The site's answer"
    assert opened == [("about:blank", False), (route, True)]

    page.url = "about:blank"  # A new tab is empty already.
    await open_page(page, route, timeout_ms=1000)
    assert opened[2:] == [(route, True)]


async def test_a_new_window_never_asks_by_itself() -> None:
    page = _Page(_Context())
    window = _Page(page.context, opened_by=page)
    early: Any = SimpleNamespace()  # Its first request can come before the window itself.
    later: Any = SimpleNamespace(frame=window.main_frame)
    assert not await asks_by_itself(early)
    assert not await asks_by_itself(later)


async def test_cleanup_that_never_finishes_cannot_hang(monkeypatch: pytest.MonkeyPatch) -> None:
    import audit.analyzer.interaction.safety as safety

    monkeypatch.setattr(safety, "_LIFT_TIMEOUT_S", 0.1)

    class _Stuck(_Context):
        async def unroute(self, pattern: str, handler: Any) -> None:
            await asyncio.Event().wait()  # a browser that stopped answering

    page = _Page(_Stuck())

    async def guarded() -> None:
        async with exploration_guard(page, set(), (), strict=True):  # type: ignore[arg-type]
            await asyncio.sleep(10)

    started = asyncio.get_running_loop().time()
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05):
            await guarded()
    assert asyncio.get_running_loop().time() - started < 2
