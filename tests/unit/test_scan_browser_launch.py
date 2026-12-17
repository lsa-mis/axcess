"""The browser that loads scanned pages is the full Chromium, with a window or not."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from audit.crawler.scan_browser import SCAN_BROWSER_ARGS, launch_scan_browser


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
