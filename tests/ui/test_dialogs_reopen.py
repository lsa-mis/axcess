"""A dialog opens each time its opener is pressed, right after Escape too.

The image viewer's own test is in ``test_report_images_browser.py``.
"""

from __future__ import annotations

from typing import Any

import pytest

from ._dialogs import escape_then_press_at_once

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]
playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect


@pytest.mark.parametrize(
    ("path", "opener", "name"),
    [
        (
            "scans/{scan}/issues/image:essential_missing",
            {"button": "Issue guidance"},
            "Issue guidance",
        ),
        (
            "scans/{scan}/compare/changes",
            {"button": "What do these terms mean?"},
            "What these terms mean",
        ),
        ("scans", {"key": "?"}, "Keyboard shortcuts"),
    ],
    ids=["issue guidance", "compare terms", "keyboard shortcuts"],
)
async def test_a_dialog_opens_again_when_pressed_right_after_escape(
    live_server: tuple[str, int], new_page: Any, path: str, opener: dict[str, str], name: str
) -> None:
    """The browser's late report of the close shut it again (2026-12-17)."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/{path.format(scan=scan_id)}", wait_until="networkidle")
    if "key" in opener:
        await page.keyboard.press("Shift+?")
    else:
        await page.get_by_role("button", name=opener["button"], exact=True).click()
    dialog = page.get_by_role("dialog", name=name)
    await expect(dialog).to_be_visible()
    await escape_then_press_at_once(page, **opener)
    await expect(dialog).to_be_visible()
    # It still shuts, and stays shut, when nothing is pressed.
    await page.keyboard.press("Escape")
    await page.wait_for_timeout(500)
    await expect(dialog).to_be_hidden()
