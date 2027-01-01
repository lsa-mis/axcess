"""How the browser that loads scanned pages is started."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from playwright.async_api import Error, async_playwright

from audit.crawler.scan_browser import (
    SCAN_BROWSER_ARGS,
    SOUND_STARTS_BY_ITSELF,
    launch_scan_browser,
)
from audit.protected import session


@pytest.mark.parametrize("headless", [True, False])
async def test_the_scan_browser_is_the_full_chromium(headless: bool) -> None:
    """Windowless, Playwright would otherwise start chrome-headless-shell, a
    stripped-down build a site can tell apart (``FULL_CHROMIUM``)."""

    launch = AsyncMock()
    playwright = SimpleNamespace(chromium=SimpleNamespace(launch=launch))
    await launch_scan_browser(playwright, headless=headless)  # type: ignore[arg-type]
    launch.assert_awaited_once_with(
        headless=headless, channel="chromium", args=list(SCAN_BROWSER_ARGS)
    )


def test_every_scan_browser_lets_sound_start_by_itself() -> None:
    """Without it the motion check never finds sound, and says nothing about it."""
    assert SOUND_STARTS_BY_ITSELF in SCAN_BROWSER_ARGS
    assert SOUND_STARTS_BY_ITSELF in session._BROWSER_ARGS


@pytest.mark.skipif(os.name != "posix", reason="the stand-in browser is a shell script")
async def test_our_browser_features_include_playwrights_own(tmp_path: Path) -> None:
    """Chromium obeys only the last ``--enable-features``, and that is ours. So a
    feature a new Playwright turns on is lost unless ours names it too.

    A stand-in browser writes down the switches Playwright starts it with."""

    given = tmp_path / "switches.txt"
    stand_in = tmp_path / "chromium"
    stand_in.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{given}'\n", encoding="utf-8")
    stand_in.chmod(0o755)
    async with async_playwright() as playwright:
        with pytest.raises(Error):
            await playwright.chromium.launch(executable_path=stand_in, args=list(SCAN_BROWSER_ARGS))
    start = "--enable-features="
    playwrights, ours = (
        set(switch.removeprefix(start).split(","))
        for switch in given.read_text(encoding="utf-8").splitlines()
        if switch.startswith(start)
    )
    assert playwrights - ours == set(), "add these to SCAN_BROWSER_ARGS"
