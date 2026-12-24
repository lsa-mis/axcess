"""The first screen in a window shows as soon as its code is here.

A screen opened by its address (a reload, a new tab, a saved link) shows
"Loading page…" while its code loads. React holds back whatever follows such a
message until it has been up for 300 ms, so every one of them took about 340 ms
from a server that sends the code in 10.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import pytest

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]
playwright_async = pytest.importorskip("playwright.async_api")


@pytest.mark.parametrize(
    ("path", "heading"),
    [("about", "About Axcess"), ("settings", "Settings"), ("scans/new", "New scan")],
)
async def test_the_first_screen_waits_for_no_clock(
    live_server: tuple[str, int], new_page: Any, path: str, heading: str
) -> None:
    """The page's clock stands still, so a screen held back for a time never shows."""
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.clock.install(time=0)
    await page.clock.pause_at(1_000)
    await page.goto(f"{base}/app/{path}", wait_until="domcontentloaded")
    await playwright_async.expect(
        page.get_by_role("heading", level=1, name=heading, exact=True)
    ).to_be_visible()
    await playwright_async.expect(page.get_by_text("Loading page…")).to_have_count(0)


async def test_one_message_stays_while_the_code_is_slow(
    live_server: tuple[str, int], new_page: Any
) -> None:
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    asked_for_code = asyncio.Event()
    send_code = asyncio.Event()

    async def hold_code(route: Any) -> None:
        asked_for_code.set()
        await send_code.wait()
        await route.continue_()

    await page.route(re.compile(r"/assets/About-[^/]+\.js$"), hold_code)
    main = page.get_by_role("main")
    try:
        await page.goto(f"{base}/app/about", wait_until="domcontentloaded")
        # By its words: a screen can hold another message area that is empty.
        message = main.get_by_role("status").filter(has_text="Loading")
        await playwright_async.expect(message).to_have_text("Loading page…")
        first = await message.element_handle()
        await asyncio.wait_for(asked_for_code.wait(), timeout=30)
        await playwright_async.expect(main).to_have_text("Loading page…")
        # The same element, so a screen reader is not given the message again.
        assert await message.evaluate("(now, first) => now === first", first)
    finally:
        send_code.set()

    await playwright_async.expect(
        main.get_by_role("heading", level=1, name="About Axcess")
    ).to_be_visible()
    await playwright_async.expect(main.get_by_text("Loading page…")).to_have_count(0)
