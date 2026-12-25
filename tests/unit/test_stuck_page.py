"""A page that stops answering is given up, so that it cannot hold the scan.

``crawler.stuck_page`` against a stand-in for a page. The same with a real
browser, in a whole scan: ``tests/integration/test_stuck_page_scan.py``.
"""

from __future__ import annotations

import asyncio
import contextlib
from types import SimpleNamespace
from typing import Any, cast

import pytest

from audit.analyzer.alfa_states import AlfaPageChecks
from audit.crawler import stuck_page
from audit.crawler.fetcher import FetchResult
from audit.crawler.stuck_page import (
    PageGivenUpError,
    TabClosedError,
    visit_while_it_answers,
    was_given_up,
)
from audit.protected.companion import _ProtectedBrowserCrawler
from audit.protected.egress import ProtectedEgressPolicy
from audit.protected.models import CompanionEvent

RESULT = SimpleNamespace(alfa_checks=None)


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
        self.popup_listeners: list[Any] = []

    def on(self, event: str, listener: Any) -> None:
        listeners = {"crash": self.listeners, "popup": self.popup_listeners}
        listeners[event].append(listener)

    def remove_listener(self, event: str, listener: Any) -> None:
        listeners = {"crash": self.listeners, "popup": self.popup_listeners}
        listeners[event].remove(listener)

    def is_closed(self) -> bool:
        return self.closed.is_set()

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
    return len(asyncio.all_tasks()) == 1 and not (page.listeners or page.popup_listeners)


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


async def test_a_crash_that_is_told_after_the_load_failed_is_a_crash() -> None:
    """A tab whose process was killed as it loaded a page said ERR_ABORTED first.
    Its page was then read with no browser, and had no checks (2026-12-25)."""
    page = _Page()

    async def load(_page: _Page) -> Any:
        asyncio.get_running_loop().call_later(0.02, page.crash)
        raise RuntimeError("Page.goto: net::ERR_ABORTED")

    with pytest.raises(PageGivenUpError, match="crashed") as given_up:
        await _end(page, _start(page, load))
    assert given_up.value.try_again
    assert await _nothing_runs_on(page)


@pytest.mark.parametrize("ends_with", ["a result", "the crash", "its closed tab"])
async def test_alfa_checks_go_on_only_for_a_page_that_is_kept(ends_with: str) -> None:
    """They run in the background, and a visit that ends hands them over. It can
    also end after its tab was closed, when a check takes that for its own error."""
    page = _Page()
    check: asyncio.Task[Any] = asyncio.create_task(asyncio.sleep(60))

    async def ends(_page: _Page) -> Any:
        if ends_with == "the crash":
            page.crash()
        elif ends_with == "its closed tab":
            page.stuck = True
            with contextlib.suppress(asyncio.CancelledError, RuntimeError):
                await page.evaluate("a check")
        return SimpleNamespace(alfa_checks=AlfaPageChecks(load=check))

    kept = ends_with == "a result"
    with contextlib.nullcontext() if kept else pytest.raises(PageGivenUpError):
        await _end(page, _start(page, ends))
    assert bool(check.cancelling()) is not kept
    check.cancel()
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


async def test_the_companion_goes_on_after_a_page_given_up() -> None:
    """It asks for a new sign-in after every other page that does not load. After
    this one that would not help: the next scan comes to the same page."""
    site = "https://app.test/"
    told: list[CompanionEvent] = []

    class Fetcher(contextlib.AbstractAsyncContextManager["Fetcher"]):
        async def __aexit__(self, *_: object) -> None:
            return None

        async def fetch(self, url: str) -> FetchResult:
            if url == f"{site}stuck":
                raise PageGivenUpError("The page crashed.")
            links = b'<a href="/stuck">One</a> <a href="/next">Two</a>'
            return FetchResult(url, 200, "text/html", links, None)

    class Service:
        async def event(self, event: CompanionEvent, **_: Any) -> None:
            told.append(event)

    work = SimpleNamespace(
        seed_url=site,
        approved_target_origins=(site,),
        config={"rps": 1000},
        index_hmac_key="0" * 64,
        run_lease_id="x" * 24,
        protection=SimpleNamespace(allow_local_ai=False),
    )
    session = SimpleNamespace(create_shared_js_fetcher=lambda **_: Fetcher())
    crawler = _ProtectedBrowserCrawler(
        session=cast(Any, session), work=cast(Any, work), client=cast(Any, Service())
    )
    crawler._target_policy = ProtectedEgressPolicy((site,), resolver=lambda _host: ("8.8.8.8",))

    stats = await crawler.crawl()

    assert (stats.pages_indexed, stats.left_out.pages["page_stopped_answering"]) == (2, 1)
    indexed = CompanionEvent.PAGE_INDEXED
    assert told == [indexed, CompanionEvent.PAGE_GIVEN_UP, indexed]


async def test_a_wait_for_a_person_is_not_the_pages_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """A bot check waits for a person as long as it takes, also overnight."""
    monkeypatch.setattr(stuck_page, "ASK_EVERY_S", 0.01)
    monkeypatch.setattr(stuck_page, "MOST_MINUTES", 5)
    page = _Page()
    waits = True

    async def visit() -> Any:
        nonlocal waits
        await asyncio.sleep(0.3)  # six times the limit
        waits = False
        return RESULT

    result, lost = await visit_while_it_answers(
        page,  # type: ignore[arg-type]
        visit(),
        for_a_person=lambda: waits,
    )
    assert (result, lost) == (RESULT, False)


async def test_a_tab_the_person_closed_gives_no_result() -> None:
    """Its checks got an error for an answer, and took it as nothing found."""
    page = _Page()

    async def visit(page: _Page) -> Any:
        await page.close()
        return RESULT

    with pytest.raises(TabClosedError):
        await _end(page, _start(page, visit))
    assert not was_given_up(page)  # type: ignore[arg-type]


async def test_only_a_crash_is_worth_another_tab_and_both_tabs_are_ours() -> None:
    crashed, stuck = _Page(), _Page()

    async def crash(page: _Page) -> Any:
        page.crash()
        await asyncio.sleep(60)

    with pytest.raises(PageGivenUpError) as crash_error:
        await _end(crashed, _start(crashed, crash))
    with pytest.raises(PageGivenUpError) as stuck_error:
        await _end(stuck, _start(stuck, _held))
    assert (crash_error.value.try_again, stuck_error.value.try_again) == (True, False)
    assert was_given_up(crashed) and was_given_up(stuck)  # type: ignore[arg-type]


async def test_a_popup_that_crashed_is_closed_at_once() -> None:
    """Left open, it kept Click-Through from starting in every other tab."""
    page, popup = _Page(), _Page()

    async def visit(page: _Page) -> Any:
        for tell in page.popup_listeners:
            tell(popup)
        popup.crash()
        await asyncio.sleep(0.02)
        return RESULT

    await _end(page, _start(page, visit))
    assert popup.closed.is_set() and not page.closed.is_set()
