"""The download button on Images and Pages visited (``FileDownload.tsx``)."""

from __future__ import annotations

import re
from typing import Any

import pytest

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]
playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect


@pytest.mark.parametrize(
    ("path", "button_name"),
    [("images", "Download images and sheet (ZIP)"), ("pages", "Download list of pages (CSV)")],
)
async def test_a_download_buttons_message_takes_room_only_when_it_has_words(
    live_server: tuple[str, int], new_page: Any, path: str, button_name: str
) -> None:
    """Its empty line left 25 px more under the title (2026-12-17)."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/{path}", wait_until="networkidle")
    button = page.get_by_role("button", name=button_name, exact=True)
    block = button.locator("..")
    message = block.get_by_role("status")
    await expect(message).to_have_count(1)
    before = await button.bounding_box()
    around = await block.bounding_box()
    assert before and around
    assert around["height"] - before["height"] < 2
    await button.click()
    await expect(message).to_have_text(re.compile("downloads|could not"))
    shown = await message.bounding_box()
    after = await button.bounding_box()
    assert shown and after
    assert shown["height"] > 10 and shown["width"] > 50
    assert after["y"] == before["y"], "the button moved as its message came"
