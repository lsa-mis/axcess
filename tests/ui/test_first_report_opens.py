"""The first report opened in a window shows one message while it loads.

It waits for the report's record and then for the code of the screen it opens
on. "Loading report…" used to give way to "Loading page…" in between, and
React holds back whatever follows such a message until it has been up for
300 ms. So the first report took about four times as long as it needed to.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import pytest

from .conftest import ALL_HOW_SURE

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]
playwright_async = pytest.importorskip("playwright.async_api")


async def test_one_message_stays_until_the_report_shows(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The record and the screen's code are held back, so no wait depends on speed."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    send_record = asyncio.Event()
    asked_for_code = asyncio.Event()
    send_code = asyncio.Event()

    async def hold_record(route: Any) -> None:
        await send_record.wait()
        await route.continue_()

    async def hold_code(route: Any) -> None:
        asked_for_code.set()
        await send_code.wait()
        await route.continue_()

    await page.route(re.compile(rf"/api/scans/{scan_id}$"), hold_record)
    await page.route(re.compile(r"/assets/Issues-[^/]+\.js$"), hold_code)
    main = page.get_by_role("main")
    try:
        await page.goto(
            f"{base}/app/scans/{scan_id}/issues?{ALL_HOW_SURE}", wait_until="domcontentloaded"
        )
        # By its words: a screen can hold another message area that is empty.
        message = main.get_by_role("status").filter(has_text="Loading")
        await playwright_async.expect(message).to_have_text("Loading report…")
        first = await message.element_handle()
        send_record.set()
        # The code is asked for only once the report's record is here.
        await asyncio.wait_for(asked_for_code.wait(), timeout=30)
        await playwright_async.expect(main).to_have_text("Loading report…")
        # The same element, so a screen reader is not given the message again.
        assert await message.evaluate("(now, first) => now === first", first)
    finally:
        send_record.set()
        send_code.set()

    table = main.get_by_role("table", name="Accessibility issue types")
    await playwright_async.expect(table).to_be_visible()
    await playwright_async.expect(main.get_by_text("Loading report…")).to_have_count(0)
