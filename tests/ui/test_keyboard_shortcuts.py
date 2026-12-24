"""When a keyboard shortcut may act: the setting is On.

Until 2026-12-23 the number keys on an image's page changed its status with
Settings > Keyboard shortcuts set to Off. A shortcut of one character must be
possible to turn off (WCAG 2.2 SC 2.1.4 Character Key Shortcuts, Level A).
"""

from __future__ import annotations

from typing import Any

import pytest

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect

SIDEBAR_BUTTON = "aside button[aria-expanded]"
# All that act on an image's page. 0 and 1 save at once, 2 to 5 ask for a reason.
SHORTCUTS = (
    *("ControlOrMeta+k", "ControlOrMeta+b", "Alt+Digit1", "Alt+Digit2", "Alt+Digit3", "Shift+?"),
    *"012345",
)


async def _open_image(new_page: Any, base: str) -> tuple[Any, list[str]]:
    """An image's page, and every request it sends that changes something."""
    page = await new_page(viewport={"width": 1280, "height": 900})
    sent: list[str] = []
    page.on("request", lambda r: sent.append(r.url) if r.method == "POST" else None)
    await page.goto(f"{base}/app/findings/1", wait_until="networkidle")
    return page, sent


async def _set_shortcuts(page: Any, base: str, value: str) -> None:
    await page.goto(f"{base}/app/settings", wait_until="networkidle")
    setting = page.get_by_role("radiogroup", name="Keyboard shortcuts")
    await setting.get_by_role("radio", name=value, exact=True).check()
    await page.goto(f"{base}/app/findings/1", wait_until="networkidle")


async def test_off_turns_off_every_shortcut_and_names_none(
    live_server: tuple[str, int], new_page: Any
) -> None:
    base, _ = live_server
    page, sent = await _open_image(new_page, base)
    names_a_key = page.locator('kbd:visible, [aria-keyshortcuts], [title*="Ctrl"]')
    search = page.locator("aside").get_by_role("button", name="Search everything")
    await expect(names_a_key).not_to_have_count(0)

    await _set_shortcuts(page, base, "Off")
    await expect(names_a_key).to_have_count(0)
    await expect(page.get_by_text("Or press a number key")).to_have_count(0)
    await expect(search).to_have_accessible_name("Search everything")
    for key in SHORTCUTS:
        await page.keyboard.press(key)
    await page.wait_for_timeout(300)
    await expect(page.get_by_role("dialog")).to_have_count(0)
    await expect(page).to_have_url(f"{base}/app/findings/1")
    await expect(page.locator(SIDEBAR_BUTTON)).to_have_attribute("aria-expanded", "true")
    assert sent == []
    await search.click()
    await expect(page.get_by_role("dialog", name="Search everything")).to_be_visible()
    await expect(page.get_by_text("opens search anytime")).to_have_count(0)

    await _set_shortcuts(page, base, "On")
    await page.keyboard.press("1")
    await expect(page.get_by_text("Status changed to Reviewing", exact=True)).to_be_visible()
    assert len(sent) == 1
