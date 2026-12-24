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
from typing import Any, cast

import pytest

from audit.analyzer.forms import ErrorIdentificationProbe
from audit.analyzer.interaction.safety import asks_by_itself, exploration_guard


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
        self.main_frame = SimpleNamespace(page=self, url=self.url)
        self.listeners: dict[str, Any] = {}
        self._opened_by = opened_by

    async def opener(self) -> _Page | None:
        return self._opened_by

    def on(self, event: str, handler: Any) -> None:
        self.listeners[event] = handler

    def remove_listener(self, event: str, handler: Any) -> None:
        assert self.listeners.pop(event) == handler

    def site_answers(self, address: str, status: int = 200) -> None:
        """To a request for another document. The one before it is still there."""
        navigation = SimpleNamespace(is_navigation_request=lambda: True)
        self.listeners["response"](
            SimpleNamespace(request=navigation, frame=self.main_frame, status=status, url=address)
        )

    def shows(self, address: str) -> None:
        """Another document, or the same one with another address."""
        self.main_frame.url = address
        self.listeners["framenavigated"](self.main_frame)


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
    # What is left waits for the page's next document (the test below).
    assert list(page.listeners) == ["response", "framenavigated"]


async def test_after_axcess_used_a_page_it_can_be_why_the_page_asks() -> None:
    """What a click sets off can come after the guard, even while the browser leaves
    the page. Until the review of PR #172 that counted as the page's own doing."""
    page = _Page(_Context())
    request: Any = SimpleNamespace(frame=page.main_frame)
    assert await asks_by_itself(request)
    async with exploration_guard(page, set(), ()):  # type: ignore[arg-type]
        assert not await asks_by_itself(request)

    page.shows("https://example.org/form?state=MI")  # by its own script
    page.site_answers("https://example.org/nothing", 204)
    page.shows("https://example.org/nothing")
    page.site_answers("https://example.org/next")
    assert not await asks_by_itself(request)
    page.shows("https://example.org/next#top")
    assert await asks_by_itself(request)
    assert not page.listeners


async def test_the_form_check_is_why_a_page_loads_again() -> None:
    page: Any = _Page(_Context())
    by_itself = []

    async def goto(_address: str, **_options: Any) -> None:
        by_itself.append(await asks_by_itself(cast(Any, SimpleNamespace(frame=page.main_frame))))

    page.goto = goto
    assert await ErrorIdentificationProbe()._reload(page, page.url)
    assert by_itself == [False]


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
