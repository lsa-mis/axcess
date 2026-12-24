"""A tab that crashed or froze is closed, which ends every call waiting on it.

Found by stress testing the app (2026-12-24): one such tab held its scan for
ever. ``tests/integration/test_one_window_scan.py`` has the same with a browser.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest

from audit.crawler import tab_watch
from audit.crawler.tab_watch import TabWatch


class _Tab:
    def __init__(self, *, answers: bool = True) -> None:
        self.answers = answers
        self.asked = 0
        self.closed = False
        self.listeners: dict[str, Callable[[Any], None]] = {}

    def on(self, event: str, listener: Callable[[Any], None]) -> None:
        self.listeners[event] = listener

    def is_closed(self) -> bool:
        return self.closed

    async def evaluate(self, _script: str) -> int:
        self.asked += 1
        if not self.answers:
            await asyncio.Event().wait()
        return 1

    async def close(self, *, run_before_unload: bool) -> None:
        # A page's own "leave this page?" question must not hold the close.
        assert not run_before_unload
        self.closed = True
        self.listeners["close"](self)


class _Context:
    def __init__(self, *pages: _Tab) -> None:
        self.pages = pages
        self.listeners: dict[str, Callable[[Any], None]] = {}

    def on(self, event: str, listener: Callable[[Any], None]) -> None:
        assert event not in self.listeners, "watched twice"
        self.listeners[event] = listener


@pytest.fixture(autouse=True)
def _soon(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tab_watch, "ASK_EVERY_SECONDS", 0.0)
    monkeypatch.setattr(tab_watch, "SILENT_SECONDS", 0.05)


async def test_a_frozen_tab_is_closed_and_an_answering_one_is_not() -> None:
    frozen, fine = _Tab(answers=False), _Tab()
    watch = TabWatch()
    context = _Context(frozen, fine)
    watch.watch(context)  # type: ignore[arg-type]
    watch.watch(context)  # type: ignore[arg-type]
    await asyncio.sleep(0.2)

    assert (frozen.closed, fine.closed) == (True, False)
    assert watch.crashed_or_froze(frozen)  # type: ignore[arg-type]
    assert watch.gone(frozen)  # type: ignore[arg-type]
    assert not watch.gone(fine)  # type: ignore[arg-type]
    assert fine.asked > 1
    await fine.close(run_before_unload=False)


async def test_a_crashed_tab_is_closed_at_once_whenever_it_was_opened() -> None:
    watch = TabWatch()
    context = _Context()
    watch.watch(context)  # type: ignore[arg-type]
    later = _Tab()
    context.listeners["page"](later)

    later.listeners["crash"](later)
    # Known at once: a check's own error can arrive before the tab has closed.
    assert watch.gone(later)  # type: ignore[arg-type]
    await asyncio.sleep(0.01)
    assert later.closed


async def test_the_browsers_own_words_for_a_crash_count_before_its_event() -> None:
    watch, tab = TabWatch(), _Tab()
    assert watch.gone(tab, RuntimeError("Page.evaluate: Target crashed"))  # type: ignore[arg-type]
    assert not watch.gone(tab, RuntimeError("Timeout 30000ms exceeded."))  # type: ignore[arg-type]


async def test_a_tab_the_person_closed_did_not_crash() -> None:
    watch, tab = TabWatch(), _Tab()
    watch.watch(_Context(tab))  # type: ignore[arg-type]
    await tab.close(run_before_unload=False)
    await asyncio.sleep(0.02)
    assert watch.gone(tab)  # type: ignore[arg-type]
    assert not watch.crashed_or_froze(tab)  # type: ignore[arg-type]
