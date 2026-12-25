"""The signed-in tab pool: lending tabs, falling back to one, and losing them."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

import pytest
from playwright.async_api import TimeoutError as BrowserTimeout

from audit.crawler import tab_pool
from audit.crawler.tab_pool import NoTabLeftError, TabPool


@dataclass(eq=False)
class _Tab:
    name: str
    closed: bool = False
    #: Its page crashed, or runs a script that never ends.
    lost: bool = False
    #: What sending it to an empty page fails with, once each.
    errors: list[Exception] = field(default_factory=list)

    async def goto(self, url: str, **_limits: Any) -> None:
        assert url == "about:blank"
        await asyncio.sleep(0.001)  # as a real one: the other workers go on
        if self.lost:
            raise BrowserTimeout("Timeout 30000ms exceeded.")
        if self.errors:
            raise self.errors.pop()

    def is_closed(self) -> bool:
        return self.closed

    async def close(self, *, run_before_unload: bool) -> None:
        assert not run_before_unload
        self.closed = True


def _pool(n: int = 3, *, copied: bool = True) -> tuple[TabPool, list[_Tab]]:
    tabs = [_Tab(f"t{i}") for i in range(n)]
    return TabPool(tuple(tabs), copied_session=copied), tabs  # type: ignore[arg-type]


def test_only_copies_are_checked() -> None:
    assert _pool(3, copied=True)[0].copied_session
    assert not _pool(3, copied=False)[0].copied_session
    # One tab holds no copy, whatever the caller says.
    assert not _pool(1, copied=True)[0].copied_session


@pytest.mark.asyncio
async def test_lends_every_tab_and_waits_when_none_is_free() -> None:
    pool, tabs = _pool(2)
    first = await pool.acquire()
    second = await pool.acquire()
    assert {first, second} == set(tabs)

    waiting = asyncio.create_task(pool.acquire())
    await asyncio.sleep(0)
    assert not waiting.done()
    await pool.release(first)
    assert await asyncio.wait_for(waiting, 1) is first


@pytest.mark.asyncio
async def test_a_tab_already_asked_is_not_lent_while_another_is_in_use() -> None:
    pool, tabs = _pool(3)
    assert [await pool.acquire() for _ in tabs] == tabs
    await pool.release(tabs[0])

    # The first showed a sign-in page, and the second gave an error.
    waiting = asyncio.create_task(pool.acquire({tabs[0]: True, tabs[1]: False}))
    await asyncio.sleep(0)
    assert not waiting.done(), "a tab is free, but it was asked already"
    await pool.release(tabs[1])
    await asyncio.sleep(0)
    assert not waiting.done()
    await pool.release(tabs[2])
    assert await asyncio.wait_for(waiting, 1) is tabs[2]


@pytest.mark.asyncio
async def test_a_wait_ends_with_the_tab_left_when_the_others_close() -> None:
    """Or a worker would wait for ever for a tab the scan no longer uses."""
    pool, tabs = _pool(2)
    assert [await pool.acquire() for _ in tabs] == tabs
    waiting = asyncio.create_task(pool.acquire({tabs[0]: True}))
    await asyncio.sleep(0)

    await pool.fall_back(tabs[0])
    await pool.release(tabs[1])
    await pool.release(tabs[0])

    assert await asyncio.wait_for(waiting, 1) is tabs[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("kept", [0, 1])
async def test_fall_back_closes_the_other_tabs_now_or_when_returned(kept: int) -> None:
    """Any tab can be the one that still works, the first or another."""
    pool, tabs = _pool(3)
    assert [await pool.acquire(), await pool.acquire()] == tabs[:2]  # two workers, mid-page
    left, busy = tabs[kept], tabs[1 - kept]

    assert await pool.fall_back(left) is True
    assert await pool.fall_back(busy) is False, "the first one counts, and is reported once"
    assert pool.fell_back and pool.copied_session, "a tab in use still holds a copy"
    assert tabs[2].closed, "an idle tab closes at once"
    assert not busy.closed, "a tab in use finishes its page first"

    await pool.release(busy)
    assert busy.closed
    await pool.release(left)
    assert not left.closed
    # From now on every page gets the tab that was kept.
    assert await pool.acquire() is left
    waiting = asyncio.create_task(pool.acquire())
    await asyncio.sleep(0)
    assert not waiting.done()
    await pool.release(left)
    assert await asyncio.wait_for(waiting, 1) is left


@pytest.mark.asyncio
async def test_a_sign_in_page_is_kept_once_every_tab_in_use_has_shown_it() -> None:
    pool, tabs = _pool(3)
    asked: dict[Any, bool] = {}
    assert [pool.settles(tab, asked, sign_in=True) for tab in tabs] == [False, False, True]

    # But never from a tab the scan has left. The one in use is asked once more.
    await pool.fall_back(tabs[0])
    assert not pool.settles(tabs[1], asked, sign_in=True)
    assert await pool.acquire(asked) is tabs[0]
    assert not pool.settles(tabs[0], asked, sign_in=False), "one error settles nothing"
    assert pool.settles(tabs[0], asked, sign_in=True)


@pytest.mark.asyncio
async def test_a_tab_with_an_error_is_lent_once_more_after_the_others() -> None:
    """An error says nothing about a tab's sign-in, so the first one settles nothing."""
    pool, tabs = _pool(3)
    asked: dict[Any, bool] = {}
    for tab, sign_in in zip(tabs, (True, False, True), strict=True):
        assert await pool.acquire(asked) is tab
        assert not pool.settles(tab, asked, sign_in=sign_in)
        await pool.release(tab)

    assert await pool.acquire(asked) is tabs[1]
    assert pool.settles(tabs[1], asked, sign_in=False), "an error it gives again is kept"


@pytest.mark.asyncio
async def test_a_lost_tab_is_closed_and_the_others_do_its_work() -> None:
    """Until 2026-12-23 it was lent for page after page, and each failed in it."""
    pool, tabs = _pool(2)
    assert [await pool.acquire() for _ in tabs] == tabs
    tabs[0].lost = True
    await pool.release(tabs[0], in_doubt=True)

    waiting = asyncio.create_task(pool.acquire())
    await asyncio.sleep(0.05)
    assert tabs[0].closed and not waiting.done()
    await pool.release(tabs[1])
    assert await asyncio.wait_for(waiting, 1) is tabs[1]


@pytest.mark.asyncio
async def test_a_tab_is_not_lost_because_its_page_failed() -> None:
    """It opens the next one. Just after a page the site refused, the browser's
    own error page interrupts it once."""
    pool, (tab,) = _pool(1)
    assert await pool.acquire() is tab
    tab.errors = [RuntimeError("interrupted by another navigation")]
    await pool.release(tab, in_doubt=True)

    assert await asyncio.wait_for(pool.acquire(), 2) is tab
    assert not tab.errors and not tab.closed


@pytest.mark.asyncio
async def test_no_worker_waits_for_a_tab_once_the_last_is_lost() -> None:
    pool, (tab,) = _pool(1)
    assert await pool.acquire() is tab
    waiting = [asyncio.create_task(pool.acquire()) for _ in range(3)]
    await asyncio.sleep(0)
    tab.lost = True
    await pool.release(tab, in_doubt=True)

    ends = await asyncio.wait_for(asyncio.gather(*waiting, return_exceptions=True), 1)
    assert [type(end) for end in ends] == [NoTabLeftError] * 3
    assert pool.ran_out and tab.closed


@pytest.mark.asyncio
async def test_a_tab_that_never_closes_holds_no_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tab_pool, "CLOSE_LIMIT_S", 0.01)
    pool, (kept, left) = _pool(2)
    monkeypatch.setattr(left, "close", lambda **_kwargs: asyncio.sleep(60))

    await asyncio.wait_for(pool.fall_back(kept), 1)
    assert await asyncio.wait_for(pool.acquire(), 1) is kept


def test_needs_a_tab() -> None:
    with pytest.raises(ValueError):
        TabPool(())


class _ClosingTab:
    def __init__(self) -> None:
        self.closed = False

    def is_closed(self) -> bool:
        return self.closed


async def test_a_public_scans_closed_tab_is_opened_again() -> None:
    """One crashed page, or a tab the person closed, does not cost a worker."""
    tabs = (_ClosingTab(), _ClosingTab())
    opened = _ClosingTab()

    async def open_tab() -> _ClosingTab:
        return opened

    pool = TabPool(tabs, open_tab=open_tab)  # type: ignore[arg-type]
    page = await pool.acquire()
    page.closed = True  # type: ignore[attr-defined]
    await pool.release(page)

    assert {await pool.acquire(), await pool.acquire()} == {tabs[1], opened}
    assert not pool.ran_out


async def test_a_closed_window_is_not_opened_again() -> None:
    """Every tab closed: the person closed the window, and the scan ends."""
    tabs = (_ClosingTab(), _ClosingTab())

    async def open_tab() -> _ClosingTab:
        raise AssertionError("the window was opened again")

    pool = TabPool(tabs, open_tab=open_tab)  # type: ignore[arg-type]
    page = await pool.acquire()
    for tab in tabs:
        tab.closed = True
    await pool.release(page)

    assert pool.ran_out


async def test_a_page_that_crashed_the_only_tab_does_not_end_the_scan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With one worker there is one tab. No person closed it (2026-12-24)."""
    tab, opened = _ClosingTab(), _ClosingTab()

    async def open_tab() -> _ClosingTab:
        return opened

    monkeypatch.setattr(tab_pool, "was_given_up", lambda page: page is tab)
    pool = TabPool((tab,), open_tab=open_tab)  # type: ignore[arg-type]
    page = await pool.acquire()
    tab.closed = True
    assert not pool.ran_out
    await pool.release(page)
    assert await pool.acquire() is opened


async def test_a_tab_that_closed_while_free_is_not_lent() -> None:
    tabs = (_ClosingTab(), _ClosingTab())
    opened = _ClosingTab()

    async def open_tab() -> _ClosingTab:
        return opened

    pool = TabPool(tabs, open_tab=open_tab)  # type: ignore[arg-type]
    tabs[0].closed = True
    assert {await pool.acquire(), await pool.acquire()} == {tabs[1], opened}


async def test_a_sign_in_scan_goes_on_with_the_tabs_it_has_left() -> None:
    """It cannot open another, and a closed one would fail every page."""
    pool, tabs = _pool(3)
    first = await pool.acquire()
    assert first is tabs[0]
    tabs[0].closed = True
    await pool.release(first)

    assert {await pool.acquire(), await pool.acquire()} == {tabs[1], tabs[2]}  # type: ignore[comparison-overlap]
    assert not pool.ran_out
