"""Authenticated JsFetcher tab-pool behavior."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

import pytest

from audit.crawler.js_fetcher import JsFetcher
from audit.crawler.tab_pool import TabPool

APP = "https://app.example.test"


@dataclass
class _Response:
    url: str
    status: int = 200
    headers: dict[str, str] = field(default_factory=lambda: {"content-type": "text/html"})


@dataclass
class _Page:
    goto_calls: list[str] = field(default_factory=list)
    closed: bool = False
    url: str = "about:blank"
    same_document: bool = False
    reload_status: int = 200
    reload_calls: int = 0
    main_frame: object = field(default_factory=object)
    #: Listeners still on the tab. A reused tab must not collect them.
    listeners: list[Any] = field(default_factory=list)

    def on(self, event: str, listener: Any) -> None:
        self.listeners.append((event, listener))

    def remove_listener(self, event: str, listener: Any) -> None:
        self.listeners.remove((event, listener))

    async def goto(self, url: str, *, timeout: int, wait_until: str) -> _Response | None:
        assert timeout == 30_000
        assert wait_until == "load"
        self.goto_calls.append(url)
        self.url = url
        await asyncio.sleep(0)
        return None if self.same_document else _Response(url)

    async def reload(self, *, timeout: int, wait_until: str) -> _Response:
        assert timeout == 30_000
        assert wait_until == "load"
        self.reload_calls += 1
        return _Response(self.url, status=self.reload_status)

    async def wait_for_load_state(self, state: str, *, timeout: int) -> None:
        assert state == "networkidle"
        assert timeout == 10_000

    async def content(self) -> str:
        return "<html><head><title>pooled</title></head><body></body></html>"

    async def close(self) -> None:
        self.closed = True


@dataclass
class _Context:
    new_page_calls: int = 0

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
async def test_same_document_route_uses_real_reload_status(status: int) -> None:
    page = _Page(same_document=True, reload_status=status)
    fetcher = JsFetcher(
        user_agent="test",
        shared_context=_Context(),  # type: ignore[arg-type]
        shared_pages=(page,),  # type: ignore[arg-type]
    )
    result = await fetcher.fetch("https://app.example.test/#/projects")
    assert result.status_code == status
    assert result.url.endswith("#/projects")
    assert page.reload_calls == 1
    assert not page.closed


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

    async def goto(self, url: str, *, timeout: int, wait_until: str) -> _Response | None:
        response = await super().goto(url, timeout=timeout, wait_until=wait_until)
        if url in self.holds:
            self.holds[url].started.set()
            await self.holds[url].may_end.wait()
        return response

    async def content(self) -> str:
        if self.signed_in:
            return await super().content()
        return '<html><title>Sign in</title><body><input type="password"></body></html>'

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
