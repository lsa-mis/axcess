"""The signed-in tab pool: lending tabs, and falling back to the first."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pytest

from audit.crawler.tab_pool import TabPool


@dataclass(eq=False)
class _Tab:
    name: str
    closed: bool = False

    def is_closed(self) -> bool:
        return self.closed

    async def close(self, *, run_before_unload: bool) -> None:
        assert not run_before_unload
        self.closed = True


def _pool(n: int = 3, *, copied: bool = True) -> tuple[TabPool, list[_Tab]]:
    tabs = [_Tab(f"t{i}") for i in range(n)]
    return TabPool(tuple(tabs), copied_session=copied), tabs  # type: ignore[arg-type]


def test_only_copies_are_checked() -> None:
    assert _pool(3, copied=True)[0].checks_copies
    assert not _pool(3, copied=False)[0].checks_copies
    # One tab holds no copy, whatever the caller says.
    assert not _pool(1, copied=True)[0].checks_copies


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
async def test_primary_waits_for_the_first_tab_only() -> None:
    pool, tabs = _pool(3)
    held = await pool.acquire(primary=True)
    assert held is tabs[0]

    waiting = asyncio.create_task(pool.acquire(primary=True))
    await asyncio.sleep(0)
    assert not waiting.done(), "another tab is free, but only the first will do"
    await pool.release(held)
    assert await asyncio.wait_for(waiting, 1) is tabs[0]


@pytest.mark.asyncio
async def test_fall_back_closes_copies_now_or_when_returned() -> None:
    pool, tabs = _pool(3)
    busy = await pool.acquire()  # a worker holds a copy mid-page
    assert busy is tabs[0]
    busy = await pool.acquire()
    assert busy is tabs[1]

    assert await pool.fall_back() is True
    assert await pool.fall_back() is False, "reported once"
    assert pool.fell_back and not pool.checks_copies
    assert tabs[2].closed, "an idle copy closes at once"
    assert not tabs[1].closed, "a copy in use finishes its page first"

    await pool.release(tabs[1])
    assert tabs[1].closed
    await pool.release(tabs[0])
    assert not tabs[0].closed
    # From now on every page gets the first tab.
    assert await pool.acquire() is tabs[0]
    waiting = asyncio.create_task(pool.acquire())
    await asyncio.sleep(0)
    assert not waiting.done()
    await pool.release(tabs[0])
    assert await asyncio.wait_for(waiting, 1) is tabs[0]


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
    assert not pool.all_closed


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

    assert pool.all_closed


async def test_a_page_that_crashed_the_only_tab_does_not_end_the_scan() -> None:
    """With one worker there is one tab. No person closed it (2026-12-24)."""
    tab, opened = _ClosingTab(), _ClosingTab()

    async def open_tab() -> _ClosingTab:
        return opened

    pool = TabPool((tab,), open_tab=open_tab, crashed=lambda page: page is tab)  # type: ignore[arg-type]
    page = await pool.acquire()
    tab.closed = True
    assert not pool.all_closed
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
    # Nothing waits for the first tab for ever: another takes its part.
    assert pool.primary in tabs[1:]  # type: ignore[comparison-overlap]
    assert not pool.all_closed
