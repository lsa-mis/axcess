"""A page that stops answering is given up, so that it cannot hold the scan.

``crawler.stuck_page`` against a stand-in for a page. The same with a real
browser, in a whole scan: ``tests/integration/test_stuck_page_scan.py``.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from audit.crawler import stuck_page
from audit.crawler.stuck_page import PageGivenUpError, visit_while_it_answers

RESULT = object()


class _Page:
    """Answers after ``takes`` seconds, until it is stuck or crashes.

    What a stuck page is asked waits until the page closes, and fails, as
    does what a page was asked before it crashed. Afterwards that one refuses
    every question, except a script when it had not answered any.
    """

    def __init__(self) -> None:
        self.asked = 0
        self.takes = 0.0
        self.stuck = False
        self.crashed = False
        self.closed = asyncio.Event()
        self.listeners: list[Any] = []

    def on(self, event: str, listener: Any) -> None:
        assert event == "crash"
        self.listeners.append(listener)

    def remove_listener(self, event: str, listener: Any) -> None:
        self.listeners.remove(listener)

    def crash(self, *, only_a_frame: bool = False) -> None:
        """The browser says the same, whichever process is gone."""
        self.crashed = not only_a_frame
        for tell in list(self.listeners):
            tell(self)

    async def evaluate(self, _script: str) -> None:
        self.asked += 1
        await self._answer(refuse=not self.stuck)

    def locator(self, _selector: str) -> _Page:
        return self

    async def count(self) -> int:
        await self._answer(refuse=True)
        return 1

    async def _answer(self, *, refuse: bool) -> None:
        if self.crashed and refuse:
            raise RuntimeError("Target crashed")
        if self.stuck:
            await self.closed.wait()
            raise RuntimeError("Target page, context or browser has been closed")
        await asyncio.sleep(self.takes)

    async def close(self) -> None:
        self.closed.set()


async def _slow(_page: _Page) -> Any:
    """A visit that takes six times the silence that ends one."""
    await asyncio.sleep(0.3)
    return RESULT


async def _held(page: _Page) -> Any:
    """A check that changes the page and changes it back, as text spacing does.

    Cancelled in a stuck page, it waits there again, so a limit that only
    cancels it (``asyncio.timeout``) never ends it.
    """
    page.stuck = True
    try:
        await page.evaluate("change the page")
    finally:
        await page.evaluate("change it back")
    return RESULT


def _start(page: Any, visit: Any) -> asyncio.Task[Any]:
    return asyncio.create_task(visit_while_it_answers(page, visit(page)))


async def _end(page: _Page, visit: asyncio.Task[Any]) -> Any:
    """The visit's result. One that never ends fails the test, not hangs it."""
    done, _ = await asyncio.wait({visit}, timeout=10)
    if not done:
        page.closed.set()  # or it would hold the test's own end as well
    assert done, "the page still holds its worker"
    return visit.result()


async def _nothing_runs_on(page: _Page) -> bool:
    """Neither the visit nor the watcher, and nothing listens to the page."""
    await asyncio.sleep(0.05)  # the watcher is cancelled last, and not waited for
    return len(asyncio.all_tasks()) == 1 and not page.listeners


@pytest.fixture(autouse=True)
def _short_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    """A minute is 10 ms, and a page is given up after 50 ms without an answer."""
    monkeypatch.setattr(stuck_page, "ASK_EVERY_S", 0.01)
    monkeypatch.setattr(stuck_page, "SILENT_MINUTES", 5)


@pytest.mark.parametrize("takes", [0, 0.025])
async def test_a_slow_page_that_answers_is_not_cut(takes: float) -> None:
    """Also when every answer takes half the silence that ends a page."""
    page = _Page()
    page.takes = takes
    assert await _end(page, _start(page, _slow)) == (RESULT, False)
    assert page.asked > 1, "it was asked while it worked"
    assert not page.closed.is_set() and await _nothing_runs_on(page)


async def test_a_page_that_refuses_the_question_is_not_cut(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """As one does on its way to another address. An error is an answer."""
    page = _Page()

    async def refuse(_script: str) -> None:
        page.asked += 1
        raise RuntimeError("Execution context was destroyed")

    monkeypatch.setattr(page, "evaluate", refuse)
    assert await _end(page, _start(page, _slow)) == (RESULT, False)
    assert page.asked > 1


async def test_a_silent_page_is_given_up_and_closed() -> None:
    page = _Page()
    with pytest.raises(PageGivenUpError, match="did not answer"):
        await _end(page, _start(page, _held))
    assert page.closed.is_set() and await _nothing_runs_on(page)


@pytest.mark.parametrize("ask_every", [0.01, 60], ids=["while it is asked", "between questions"])
async def test_a_page_that_crashes_is_given_up_at_once(
    monkeypatch: pytest.MonkeyPatch, ask_every: float
) -> None:
    """Also one too busy to answer, which a page often is before it crashes."""
    monkeypatch.setattr(stuck_page, "ASK_EVERY_S", ask_every)
    monkeypatch.setattr(stuck_page, "SILENT_MINUTES", 6000)
    page = _Page()
    visit = _start(page, _held)
    await asyncio.sleep(0.05)
    page.crash()
    with pytest.raises(PageGivenUpError, match="crashed"):
        await _end(page, visit)
    assert page.closed.is_set() and await _nothing_runs_on(page)


@pytest.mark.parametrize("fails", [False, True])
async def test_a_visit_that_ends_with_the_crash_is_no_result(fails: bool) -> None:
    """Every check after a crash fails at once, so the visit can end before
    anyone asks. What it says then is not kept: the checks have not run."""
    page = _Page()

    async def ends(_page: _Page) -> Any:
        page.crash()
        if fails:
            raise RuntimeError("Page.content: Target crashed")
        return RESULT

    with pytest.raises(PageGivenUpError, match="crashed"):
        await _end(page, _start(page, ends))
    assert await _nothing_runs_on(page)


async def test_a_page_goes_on_when_only_a_frame_in_it_crashed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Its results are kept, and its tab is reported as lost. So also when it
    is on its way to another address, and refuses every question."""
    page = _Page()
    refused = 0

    async def refuse(*_: Any) -> None:
        nonlocal refused
        refused += 1
        raise RuntimeError("Execution context was destroyed")

    visit = _start(page, _slow)
    await asyncio.sleep(0.05)
    monkeypatch.setattr(page, "evaluate", refuse)
    monkeypatch.setattr(page, "count", refuse)
    page.crash(only_a_frame=True)
    assert await _end(page, visit) == (RESULT, True)
    assert refused > 2
    assert not page.closed.is_set() and await _nothing_runs_on(page)


async def test_stop_scan_does_not_wait_for_a_stuck_page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stuck_page, "SILENT_MINUTES", 6000)
    page = _Page()
    visit = _start(page, _held)
    await asyncio.sleep(0.05)
    visit.cancel()
    with pytest.raises(asyncio.CancelledError):
        await _end(page, visit)
    assert page.closed.is_set() and await _nothing_runs_on(page)


@pytest.mark.parametrize(("minutes_for_an_answer", "questions"), [(0, 4), (1.5, 2)])
async def test_a_page_that_is_never_done_is_given_up_in_the_end(
    monkeypatch: pytest.MonkeyPatch, minutes_for_an_answer: float, questions: int
) -> None:
    """It answers every question, but a check in it never comes back. The time
    it takes for its answers counts too."""
    monkeypatch.setattr(stuck_page, "ASK_EVERY_S", 0.05)
    monkeypatch.setattr(stuck_page, "MOST_MINUTES", 5)
    page = _Page()
    page.takes = minutes_for_an_answer * 0.05
    with pytest.raises(PageGivenUpError, match="was not done"):
        await _end(page, _start(page, lambda _page: asyncio.sleep(60)))
    assert page.asked == questions
    assert page.closed.is_set() and await _nothing_runs_on(page)


async def test_a_tab_that_never_closes_does_not_hold_the_scan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Chromium closes a stuck tab, but nothing promises that it does."""
    monkeypatch.setattr(stuck_page, "CLOSE_LIMIT_S", 0.2)
    page = _Page()
    monkeypatch.setattr(page, "close", lambda: asyncio.sleep(60))
    with pytest.raises(PageGivenUpError, match="did not answer"):
        await _end(page, _start(page, _held))
    assert await _nothing_runs_on(page), "the check was cancelled until it ended"
