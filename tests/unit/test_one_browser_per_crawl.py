"""A crawl starts one browser, however many workers ask for it at once.

2026-12-21: a continued scan's queue is full from its first moment, so all
its workers asked for the browser while it was still starting, and each
started one of its own. In "Open but minimized" each of those opened a
window per worker: 10 workers left 100 windows open, and only the last
browser was closed when the scan ended.
"""

from __future__ import annotations

import asyncio
from typing import Any, ClassVar, cast

import pytest

from audit.crawler.orchestrator import _LazyJs


class _SlowStart:
    """Stands in for the page fetcher: starting it takes a while, as Chromium does."""

    made: ClassVar[list[_SlowStart]] = []

    def __init__(self, checks: object, *, fail: bool = False) -> None:
        self.fail = fail
        _SlowStart.made.append(self)

    async def __aenter__(self) -> _SlowStart:
        await asyncio.sleep(0.05)
        if self.fail:
            raise RuntimeError("The browser did not start.")
        return self


@pytest.fixture(autouse=True)
def _forget_made() -> None:
    _SlowStart.made.clear()


async def test_workers_asking_at_once_share_one_browser() -> None:
    lazy = _LazyJs(user_agent="test", checks=cast(Any, object()), make=cast(Any, _SlowStart))

    got = await asyncio.gather(*(lazy.get() for _ in range(10)))

    assert len(_SlowStart.made) == 1
    assert all(fetcher is got[0] for fetcher in got)


async def test_a_browser_that_failed_to_start_is_started_again_on_the_next_ask() -> None:
    tries = iter([True, False])

    def make(checks: object) -> _SlowStart:
        return _SlowStart(checks, fail=next(tries))

    lazy = _LazyJs(user_agent="test", checks=cast(Any, object()), make=cast(Any, make))

    with pytest.raises(RuntimeError):
        await lazy.get()
    started = await lazy.get()

    assert len(_SlowStart.made) == 2
    assert started is _SlowStart.made[1]
