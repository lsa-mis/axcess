"""The signed-in tab pool: lending tabs, and falling back to one."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pytest

from audit.crawler.tab_pool import TabPool


@dataclass(eq=False)
class _Tab:
    name: str
    closed: bool = False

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

    waiting = asyncio.create_task(pool.acquire(tabs[:2]))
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
    waiting = asyncio.create_task(pool.acquire(tabs[:1]))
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


def test_needs_a_tab() -> None:
    with pytest.raises(ValueError):
        TabPool(())
