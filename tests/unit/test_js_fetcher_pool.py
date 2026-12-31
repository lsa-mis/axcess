"""Authenticated JsFetcher tab-pool behavior."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
import structlog
from playwright.async_api import TimeoutError as BrowserTimeout

from audit.analyzer.browser_check import BrowserCheck
from audit.analyzer.browser_check_finding import ProbeResult
from audit.analyzer.focus.check import FocusCheck
from audit.analyzer.forms.check import FormsCheck
from audit.analyzer.interaction import InteractionResult
from audit.analyzer.interaction.safety import asks_by_itself
from audit.analyzer.keyboard.check import KeyboardCheck
from audit.analyzer.markup.check import MarkupCheck
from audit.analyzer.page_checks import by_key
from audit.analyzer.responsive.check import ResponsiveCheck
from audit.analyzer.visual import VisualResult
from audit.analyzer.visual.check import VisualCheck
from audit.crawler import stuck_page
from audit.crawler.fetcher import FetchError
from audit.crawler.js_fetcher import JsFetcher
from audit.crawler.stuck_page import PageGivenUpError
from audit.crawler.tab_pool import NoTabLeftError, TabPool

APP = "https://app.example.test"
#: A real page with a password field of its own.
CHANGE_PASSWORD = f"{APP}/account/change-password"
#: What can go wrong with a load that says nothing about the tab's sign-in.
TROUBLES = ["error page", "empty error", "no answer"]
#: An error page that looks like a sign-in page, so another tab is always asked.
ERROR_LIKE_SIGN_IN = "error page with a password field"


@dataclass
class _Response:
    url: str
    status: int = 200
    headers: dict[str, str] = field(default_factory=lambda: {"content-type": "text/html"})


#: Compared by identity, as Playwright's own objects: tabs are kept in sets.
@dataclass(eq=False)
class _Page:
    goto_calls: list[str] = field(default_factory=list)
    closed: bool = False
    url: str = "about:blank"
    status: int = 200
    main_frame: object = field(default_factory=object)
    #: Listeners still on the tab. A reused tab must not collect them.
    listeners: list[Any] = field(default_factory=list)

    def on(self, event: str, listener: Any) -> None:
        self.listeners.append((event, listener))

    def remove_listener(self, event: str, listener: Any) -> None:
        self.listeners.remove((event, listener))

    async def opener(self) -> None:
        return None

    async def goto(self, url: str, *, timeout: int, wait_until: str = "load") -> _Response | None:
        assert timeout == 30_000
        assert wait_until == "load"
        # A browser keeps the page when only the part after the "#" differs.
        same_document = "#" in url and url.partition("#")[0] == self.url.partition("#")[0]
        self.url = url
        await asyncio.sleep(0)
        if url == "about:blank":  # Before the next page, or when the pool tries the tab.
            return None
        self.goto_calls.append(url)
        return None if same_document else _Response(url, status=self.status)

    async def wait_for_load_state(self, state: str, *, timeout: int) -> None:
        assert state == "networkidle"
        assert timeout == 10_000

    async def content(self) -> str:
        return "<html><head><title>pooled</title></head><body></body></html>"

    async def close(self) -> None:
        self.closed = True

    def is_closed(self) -> bool:
        return self.closed


@dataclass(eq=False)
class _Context:
    new_page_calls: int = 0
    #: None to watch: a tab's own watch has its own tests (test_stuck_page).
    pages: tuple[_Page, ...] = ()

    def on(self, event: str, listener: Any) -> None:
        assert event in {"page", "close"}

    async def new_page(self) -> _Page:
        self.new_page_calls += 1
        return _Page()


@pytest.mark.asyncio
async def test_shared_page_pool_reuses_prepared_tabs_without_opening_new_windows() -> None:
    context = _Context()
    pages = (_Page(), _Page())
    fetcher = JsFetcher(
        user_agent="test",
        shared_context=context,  # type: ignore[arg-type]
        shared_pages=pages,  # type: ignore[arg-type]
        private_context=True,
    )

    first, second = await asyncio.gather(
        fetcher.fetch("https://app.example.test/one"),
        fetcher.fetch("https://app.example.test/two"),
    )
    third = await fetcher.fetch("https://app.example.test/three")

    assert {first.url, second.url, third.url} == {
        "https://app.example.test/one",
        "https://app.example.test/two",
        "https://app.example.test/three",
    }
    assert context.new_page_calls == 0
    assert sum(len(page.goto_calls) for page in pages) == 3
    assert not any(page.listeners for page in pages)
    assert all(not page.closed for page in pages)
    assert not any(result.interaction_evaluated for result in (first, second, third))


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [200, 401, 404, 503])
async def test_another_route_of_the_same_app_loads_in_full(status: int) -> None:
    """So it has a status of its own, and the checks see it as a public scan would."""
    page = _Page(url=f"{APP}/#/home", status=status)
    fetcher = JsFetcher(
        user_agent="test",
        shared_context=_Context(),  # type: ignore[arg-type]
        shared_pages=(page,),  # type: ignore[arg-type]
    )
    result = await fetcher.fetch("https://app.example.test/#/projects")
    assert result.status_code == status
    assert result.url.endswith("#/projects")
    assert page.goto_calls == [result.url]
    assert not page.closed


@pytest.mark.asyncio
@pytest.mark.parametrize("ends_at", [f"{APP}/#/form", f"{APP}/#/form?token=1"])
async def test_a_page_is_used_from_the_first_key_press_on(ends_at: str) -> None:
    """A check that presses keys or moves the focus can be why the page asks for something.

    The form check also opens the page again. By then the page can have an address that
    a sign-in scan does not open.
    """
    page = _Page()
    request: Any = SimpleNamespace(frame=SimpleNamespace(page=page))
    by_itself: dict[str, bool] = {}

    def check(name: str, page_goes_to: str = "") -> Any:
        async def run(tab: _Page, **_options: Any) -> ProbeResult[Any]:
            by_itself[name] = await asks_by_itself(request)
            tab.url = page_goes_to or tab.url
            return ProbeResult([])

        return SimpleNamespace(run=run)

    fetcher = JsFetcher(
        user_agent="test",
        shared_context=_Context(),  # type: ignore[arg-type]
        shared_pages=(page,),  # type: ignore[arg-type]
        private_context=True,
        may_open=lambda address: "token" not in address,
        checks=by_key(
            MarkupCheck(check("page code")),
            KeyboardCheck(check("keys", page_goes_to=ends_at)),
            FormsCheck(check("forms")),
        ),
    )
    with structlog.testing.capture_logs() as logs:
        result = await fetcher.fetch(f"{APP}/form")

    checked = "token" not in ends_at
    assert by_itself == {"page code": True, "keys": False} | ({"forms": False} if checked else {})
    assert ("forms" in result.checks) is checked
    not_run = [entry for entry in logs if entry["event"] == "check.not_run"]
    assert [entry["check"] for entry in not_run] == ([] if checked else ["forms"])
    assert "token" not in str(not_run)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [200, 404])
@pytest.mark.parametrize(
    ("check", "finds"),
    [
        (MarkupCheck, ProbeResult([])),
        (KeyboardCheck, ProbeResult([])),
        (FocusCheck, ProbeResult([])),
        (VisualCheck, VisualResult([], motion_checked=True, reading_order_checked=False)),
        (None, InteractionResult()),
        (ResponsiveCheck, ProbeResult([])),
    ],
)
async def test_a_page_that_no_check_used_may_go_on_by_itself(
    check: Callable[[Any], BrowserCheck] | None, finds: Any, status: int
) -> None:
    """It may still check its session, with ``/me?key=1``. In a scan with only the checks
    that read, that was refused until the tab opened the next page. No check: Click-Through."""
    page = _Page(status=status)
    probe = AsyncMock()
    probe.run.return_value = finds
    fetcher = JsFetcher(
        user_agent="test",
        shared_context=_Context(),  # type: ignore[arg-type]
        shared_pages=(page,),  # type: ignore[arg-type]
        private_context=True,
        checks=by_key(check(probe)) if check else None,
        interaction_probe=None if check else probe,
    )
    await fetcher.fetch(f"{APP}/page")

    request: Any = SimpleNamespace(frame=SimpleNamespace(page=page))
    assert probe.run.await_count == (status == 200)
    uses_the_page = status == 200 and check is not MarkupCheck
    assert await asks_by_itself(request) is not uses_the_page


@pytest.mark.asyncio
async def test_no_check_runs_on_a_page_that_the_scan_may_not_check() -> None:
    """The site sent the browser on to another website."""
    page = _Page()
    probe = AsyncMock()
    asked: list[str] = []

    def may_check(address: str) -> bool:
        asked.append(address)
        page.url = f"{APP}/later"  # A page can move on. What was asked about is what counts.
        return False

    fetcher = JsFetcher(
        user_agent="test",
        shared_context=_Context(),  # type: ignore[arg-type]
        shared_pages=(page,),  # type: ignore[arg-type]
        private_context=True,
        may_check=may_check,
        axe_analyzer=probe,
        checks=by_key(MarkupCheck(probe), KeyboardCheck(probe), FormsCheck(probe)),
    )
    result = await fetcher.fetch(f"{APP}/leaves")

    assert probe.run.await_count == 0
    assert asked == [result.url] == [f"{APP}/leaves"]
    assert (result.status_code, result.body, result.axe_checked) == (200, b"", None)


@dataclass
class _Hold:
    """A page whose load ends only when the test says so."""

    started: asyncio.Event = field(default_factory=asyncio.Event)
    may_end: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass(eq=False)
class _SignedInTab(_Page):
    """A tab with a sign-in of its own, which the site may have ended."""

    signed_in: bool = True
    holds: dict[str, _Hold] = field(default_factory=dict)
    #: What goes wrong with the tab's first loads (``TROUBLES``).
    troubles: list[str] = field(default_factory=list)
    trouble: str | None = None

    async def goto(self, url: str, *, timeout: int, wait_until: str = "load") -> _Response | None:
        response = await super().goto(url, timeout=timeout, wait_until=wait_until)
        if url == "about:blank":
            return response
        if url in self.holds:
            self.holds[url].started.set()
            await self.holds[url].may_end.wait()
        self.trouble = self.troubles.pop(0) if self.troubles else None
        if self.trouble in ("error page", ERROR_LIKE_SIGN_IN):
            return _Response(url, status=503)
        if self.trouble == "empty error":  # what Playwright does without content
            request = SimpleNamespace(is_navigation_request=lambda: True, frame=self.main_frame)
            for event, listener in self.listeners:
                if event == "response":
                    listener(SimpleNamespace(url=url, status=503, headers={}, request=request))
            raise RuntimeError("net::ERR_HTTP_RESPONSE_CODE_FAILURE")
        if self.trouble == "no answer":
            raise TimeoutError("Timeout 30000ms exceeded.")
        return response

    async def content(self) -> str:
        if self.trouble:
            box = '<input type="password">' if self.trouble == ERROR_LIKE_SIGN_IN else ""
            return f"<html><title>Error</title><body>{box}</body></html>"
        if self.signed_in and self.url != CHANGE_PASSWORD:
            return await super().content()
        title = "Change password" if self.signed_in else "Sign in"
        return f'<html><title>{title}</title><body><input type="password"></body></html>'

    async def close(self, *, run_before_unload: bool = False) -> None:
        await super().close()


def _with_copies(*tabs: _SignedInTab) -> tuple[JsFetcher, TabPool]:
    """A sign-in scan's fetcher: the tabs hold copies of one sign-in."""
    fetcher = JsFetcher(
        user_agent="test",
        shared_context=_Context(),  # type: ignore[arg-type]
        shared_pages=tabs,  # type: ignore[arg-type]
        copied_session=True,
        private_context=True,
    )
    assert fetcher.tab_pool is not None
    return fetcher, fetcher.tab_pool


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "copies",
    [pytest.param(1, id="same-copy-lent-again"), pytest.param(2, id="another-copy")],
)
async def test_a_copy_still_loading_at_the_fall_back_is_checked_too(copies: int) -> None:
    """A sign-in page in a copied tab is never kept, whenever its load ends.

    The site signs the copies out. One shows a sign-in page where the first
    tab shows the real page, so the scan falls back to the first tab, while
    a copy is still loading another page. Until 2026-12-23 that page was no
    longer checked, and its sign-in page was saved as the site's page.
    """
    home, page, late = f"{APP}/home", f"{APP}/page", f"{APP}/late"
    holds = {home: _Hold(), late: _Hold()}
    first = _SignedInTab(holds=holds)
    signed_out = [_SignedInTab(signed_in=False, holds=holds) for _ in range(copies)]
    fetcher, pool = _with_copies(first, *signed_out)

    async with asyncio.timeout(10):  # a change that breaks the order fails, not hangs
        others = asyncio.gather(fetcher.fetch(home), fetcher.fetch(page))
        last = asyncio.create_task(fetcher.fetch(late))
        # It can only be in a copy: the first tab is still loading the home page.
        await holds[late].started.wait()
        holds[home].may_end.set()
        await others
        assert pool.fell_back and not last.done()

        holds[late].may_end.set()
        result = await last

    assert b"pooled" in result.body, "the page as the first tab shows it"
    assert first.goto_calls == [home, page, late]
    assert all(tab.closed for tab in signed_out) and not first.closed


@pytest.mark.asyncio
@pytest.mark.parametrize("works", [1, 2, 3])
async def test_the_scan_goes_on_in_the_tab_that_still_works(works: int) -> None:
    """The site ends every tab's sign-in but one, and the first tab's is not that one.

    The first tab's sign-in page is not believed either, nor is one that a
    second signed-out tab shows too. Until 2026-12-23 the first tab was
    trusted: all its pages were saved as the site's sign-in page.
    """
    tabs = [_SignedInTab(signed_in=i == works) for i in range(4)]
    fetcher, pool = _with_copies(*tabs)

    pages = [f"{APP}/page", f"{APP}/next"]
    results = [await fetcher.fetch(page) for page in pages]

    assert all(b"pooled" in result.body for result in results), "the real pages"
    assert pool.fell_back and pool.size == 4
    assert [i for i, tab in enumerate(tabs) if not tab.closed] == [works]
    # Each tab was asked once, and the next page went straight to the one left.
    assert [tab.goto_calls for tab in tabs[:works]] == [pages[:1]] * works
    assert tabs[works].goto_calls == pages


@pytest.mark.asyncio
async def test_a_sign_in_page_every_tab_shows_is_kept() -> None:
    """The page really is one, or the whole sign-in has ended: no tab is at fault."""
    tabs = [_SignedInTab(signed_in=False) for _ in range(3)]
    fetcher, pool = _with_copies(*tabs)

    result = await fetcher.fetch(f"{APP}/account/password")

    assert b"Sign in" in result.body
    assert [len(tab.goto_calls) for tab in tabs] == [1, 1, 1], "one load in each tab"
    assert not pool.fell_back and not any(tab.closed for tab in tabs)


@pytest.mark.asyncio
async def test_the_sign_in_page_of_a_tab_the_scan_has_left_is_not_kept() -> None:
    """Not even when the tab the scan goes on in was asked before.

    "Change password" has a password field, so it looks like a sign-in page in
    the tab that works too. A signed-out tab is asked next, and is still loading
    it when the scan falls back.
    """
    hold = _Hold()
    works = _SignedInTab()
    loading = _SignedInTab(signed_in=False, holds={CHANGE_PASSWORD: hold})
    fetcher, pool = _with_copies(works, loading, _SignedInTab(signed_in=False))

    async with asyncio.timeout(10):
        last = asyncio.create_task(fetcher.fetch(CHANGE_PASSWORD))
        await hold.started.wait()
        await fetcher.fetch(f"{APP}/page")
        assert pool.fell_back and not last.done()
        hold.may_end.set()
        result = await last

    assert b"Change password" in result.body, "the page as the tab that works shows it"
    assert works.goto_calls == [CHANGE_PASSWORD, f"{APP}/page", CHANGE_PASSWORD]


async def _saved(fetcher: JsFetcher) -> str:
    """What a scan saves for a page: the real one, a sign-in page or an error."""
    try:
        result = await fetcher.fetch(f"{APP}/page")
    except FetchError:
        return "no answer"
    if result.status_code != 200:
        if b"password" in result.body:
            return ERROR_LIKE_SIGN_IN
        return "error page" if result.body else "empty error"
    return "real page" if b"pooled" in result.body else "sign-in page"


@pytest.mark.asyncio
@pytest.mark.parametrize("trouble", TROUBLES)
async def test_an_error_does_not_prove_that_a_tab_is_signed_in(trouble: str) -> None:
    """Or the scan goes on in a signed-out tab, or gives the page up."""
    signed_out = _SignedInTab(signed_in=False)
    with_error = _SignedInTab(signed_in=False, troubles=[trouble])
    works = _SignedInTab()
    fetcher, pool = _with_copies(signed_out, with_error, works)

    assert await _saved(fetcher) == "real page"
    assert pool.fell_back and not works.closed
    assert signed_out.closed and with_error.closed


@pytest.mark.asyncio
@pytest.mark.parametrize("times", [1, 2])
@pytest.mark.parametrize("trouble", [*TROUBLES, ERROR_LIKE_SIGN_IN])
async def test_a_tab_with_an_error_is_asked_once_more_after_the_others(
    trouble: str, times: int
) -> None:
    """It can be the one that works. An error it gives again is the page's own."""
    works = _SignedInTab(troubles=[trouble] * times)
    tabs = [_SignedInTab(signed_in=False), works, _SignedInTab(signed_in=False)]
    fetcher, pool = _with_copies(*tabs)

    assert await _saved(fetcher) == ("real page" if times == 1 else trouble)
    assert [len(tab.goto_calls) for tab in tabs] == [1, 2, 1]
    assert pool.fell_back is (times == 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("trouble", TROUBLES)
async def test_an_error_on_the_first_load_is_kept(trouble: str) -> None:
    """No tab showed a sign-in page, so there is nothing to ask the others."""
    tabs = [_SignedInTab(troubles=[trouble]), _SignedInTab()]
    fetcher, _ = _with_copies(*tabs)

    assert await _saved(fetcher) == trouble
    assert [len(tab.goto_calls) for tab in tabs] == [1, 0]


@pytest.mark.asyncio
async def test_an_error_page_with_a_password_field_closes_no_tab() -> None:
    """Another tab is asked, but no tab showed a sign-in page, so none was signed out."""
    tabs = [_SignedInTab(troubles=[ERROR_LIKE_SIGN_IN]), _SignedInTab()]
    fetcher, pool = _with_copies(*tabs)

    assert await _saved(fetcher) == "real page"
    assert not pool.fell_back and not any(tab.closed for tab in tabs)


@pytest.mark.asyncio
async def test_an_extra_load_waits_for_the_request_limit_with_its_tab_in_hand() -> None:
    """The first load of a page has its turn already (``HostLimiter.throttle``).

    A turn taken while every tab is busy would be spent before the load starts.
    """
    home = f"{APP}/home"
    hold = _Hold()
    busy = _SignedInTab(signed_in=False, holds={home: hold})
    other = _SignedInTab(signed_in=False)
    fetcher, _ = _with_copies(busy, other)
    turns: list[str] = []

    async def pace(url: str) -> None:
        turns.append(url)

    async with asyncio.timeout(10):
        first = asyncio.create_task(fetcher.fetch(home, pace=pace))
        await hold.started.wait()
        second = asyncio.create_task(fetcher.fetch(f"{APP}/page", pace=pace))
        for _ in range(100):  # long enough to load its page and look for another tab
            await asyncio.sleep(0)
        assert other.goto_calls == [f"{APP}/page"] and turns == []
        hold.may_end.set()
        await asyncio.gather(first, second)

    assert sorted(turns) == [home, f"{APP}/page"], "one turn for each second load"


@dataclass(eq=False)
class _StuckTab(_SignedInTab):
    """A tab with pages that never let go of it.

    ``/stuck`` answers nothing once it has loaded, until the tab closes.
    ``/hang`` never finishes loading, and ``/crash`` crashes instead. Nothing is
    wrong with ``/frame``, but a frame in it crashes.
    """

    gone: asyncio.Event = field(default_factory=asyncio.Event)
    #: What every load fails with from now on.
    lost: Exception | None = None

    async def goto(self, url: str, *, timeout: int, wait_until: str = "load") -> _Response | None:
        response = None
        if self.lost is None:
            response = await super().goto(url, timeout=timeout, wait_until=wait_until)
            if url == f"{APP}/hang":
                self.lost = BrowserTimeout("Timeout 30000ms exceeded.")
            elif url == f"{APP}/crash":
                self._crash()
        if self.lost is not None:
            raise self.lost
        return response

    def _crash(self) -> None:
        self.lost = RuntimeError("Page crashed")
        for event, listener in list(self.listeners):
            if event == "crash":
                listener(self)

    async def evaluate(self, *_question: object) -> None:
        if self.url == f"{APP}/stuck":
            await self.gone.wait()
            raise RuntimeError("Target page, context or browser has been closed")

    async def content(self) -> str:
        await self.evaluate()
        if self.url == f"{APP}/frame":
            self._crash()
        return await super().content()

    async def close(self, *, run_before_unload: bool = False) -> None:
        await super().close()
        self.lost = RuntimeError("Target page, context or browser has been closed")
        self.gone.set()


@pytest.fixture
def _short_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    """A page is asked every 10 ms, and given up after 50 ms without an answer."""
    monkeypatch.setattr(stuck_page, "ASK_EVERY_S", 0.01)
    monkeypatch.setattr(stuck_page, "SILENT_MINUTES", 5)


@pytest.mark.asyncio
@pytest.mark.usefixtures("_short_limits")
async def test_a_page_that_never_answers_costs_its_tab_not_the_scan() -> None:
    """Until 2026-12-23 its worker waited for it for ever."""
    tabs = [_StuckTab(), _StuckTab()]
    fetcher, pool = _with_copies(*tabs)

    async with asyncio.timeout(10):
        with pytest.raises(PageGivenUpError):
            await fetcher.fetch(f"{APP}/stuck")
        results = [await fetcher.fetch(f"{APP}/{page}") for page in ("one", "two")]

    assert all(b"pooled" in result.body for result in results)
    assert [tab.closed for tab in tabs] == [True, False] and not pool.ran_out


@pytest.mark.asyncio
async def test_a_tab_a_frame_crashed_in_is_not_lent_again() -> None:
    """The page keeps its results, but the browser opens no other in that tab."""
    tabs = [_StuckTab(), _StuckTab()]
    fetcher, _ = _with_copies(*tabs)

    async with asyncio.timeout(10):
        results = [await fetcher.fetch(f"{APP}/{page}") for page in ("frame", "one", "two")]

    assert all(b"pooled" in result.body for result in results)
    assert [tab.closed for tab in tabs] == [True, False]


@pytest.mark.asyncio
@pytest.mark.usefixtures("_short_limits")
async def test_without_a_tab_left_the_scan_ends_as_when_its_browser_closes() -> None:
    """So the pages after it stay in the queue, and are not reported as failed."""
    fetcher, pool = _with_copies(_StuckTab())

    async with asyncio.timeout(10):
        with pytest.raises(PageGivenUpError):
            await fetcher.fetch(f"{APP}/stuck")
        assert not pool.ran_out, "this page did fail, and could be the last one"
        with pytest.raises(NoTabLeftError):
            await fetcher.fetch(f"{APP}/next")
    assert fetcher.browser_closed


@pytest.mark.asyncio
@pytest.mark.usefixtures("_short_limits")
@pytest.mark.parametrize("page", ["stuck", "hang", "crash"])
async def test_a_page_costs_the_scan_one_tab_at_most(page: str) -> None:
    """It is not loaded in the next one, as it would be after another error."""
    tabs = [_SignedInTab(signed_in=False), _StuckTab(), _StuckTab()]
    fetcher, _ = _with_copies(*tabs)

    async with asyncio.timeout(10):
        with pytest.raises(PageGivenUpError):
            await fetcher.fetch(f"{APP}/{page}")
    assert [len(tab.goto_calls) for tab in tabs] == [1, 1, 0]
