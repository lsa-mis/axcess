"""When a keyboard shortcut may act: the setting is On, and no dialog is open.

Until 2026-12-23 the number keys on an image's page changed its status with
Settings > Keyboard shortcuts set to Off. A shortcut of one character must be
possible to turn off (WCAG 2.2 SC 2.1.4 Character Key Shortcuts, Level A).
And every shortcut acted on the page behind an open dialog (``dialogIsOpen``
in hooks/useModalDialog.ts says what that did). Alt+1 to 3 also left the page in
the middle of a note, where a Mac types a character with them (``isTyping`` in
lib/typing.ts), and a key held down acted again and again.
"""

from __future__ import annotations

import re
from typing import Any

import pytest

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect

SEARCH = "ControlOrMeta+k"
SIDEBAR_BUTTON = "aside button[aria-expanded]"
# All that act on an image's page. 0 and 1 save at once, 2 to 5 ask for a reason.
SHORTCUTS = (
    *(SEARCH, "ControlOrMeta+b", "Alt+Digit1", "Alt+Digit2", "Alt+Digit3", "Shift+?"),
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


@pytest.mark.parametrize(
    ("opener", "dialog", "button", "closes"),
    [
        ("3", "Change status of image #1 to Fixed?", "Cancel status change", "Escape"),
        ("Shift+?", "Keyboard shortcuts", "Close keyboard shortcuts", "Escape"),
        (SEARCH, "Search everything", "Close search", SEARCH),
    ],
    ids=["a question", "the list of shortcuts", "Search"],
)
async def test_no_shortcut_reaches_behind_an_open_dialog(
    live_server: tuple[str, int],
    new_page: Any,
    opener: str,
    dialog: str,
    button: str,
    closes: str,
) -> None:
    """Focus is on a button, where a digit or "?" is not text. Search closes
    with its own key, and only with that one."""
    base, _ = live_server
    page, sent = await _open_image(new_page, base)
    await page.keyboard.press(opener)
    await expect(page.get_by_role("dialog", name=dialog, exact=True)).to_be_visible()
    await page.get_by_role("button", name=button, exact=True).focus()
    for key in SHORTCUTS:
        if key != closes:
            await page.keyboard.press(key)
    await page.wait_for_timeout(300)
    await expect(page.get_by_role("dialog")).to_have_count(1)
    await expect(page.get_by_role("dialog", name=dialog, exact=True)).to_be_visible()
    await expect(page).to_have_url(f"{base}/app/findings/1")
    assert sent == []

    # Nothing was left behind it, and the shortcuts act again.
    await page.keyboard.press(closes)
    await expect(page.get_by_role("dialog")).to_have_count(0)
    await expect(page.locator(SIDEBAR_BUTTON)).to_have_attribute("aria-expanded", "true")
    await page.keyboard.press("ControlOrMeta+b")
    await expect(page.locator(SIDEBAR_BUTTON)).to_have_attribute("aria-expanded", "false")


async def test_no_shortcut_acts_while_you_type(live_server: tuple[str, int], new_page: Any) -> None:
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    search = page.get_by_role("searchbox", name="Search issues", exact=True)
    await search.focus()
    for key in ("Alt+Digit1", "Alt+Digit2", "Alt+Digit3", "Shift+?"):
        await page.keyboard.press(key)
    await page.wait_for_timeout(300)
    # What was typed may be in the address as a search; the page is the same.
    await expect(page).to_have_url(re.compile(rf"/app/scans/{scan_id}/issues(\?|$)"))
    await expect(page.get_by_role("dialog")).to_have_count(0)
    await expect(search).to_be_focused()

    # A radio button takes no text, so there they act.
    await page.goto(f"{base}/app/settings", wait_until="networkidle")
    setting = page.get_by_role("radiogroup", name="Keyboard shortcuts")
    await setting.get_by_role("radio", name="On", exact=True).focus()
    await page.keyboard.press("Alt+Digit1")
    await expect(page).to_have_url(f"{base}/app/scans")


async def test_a_key_held_down_acts_once(live_server: tuple[str, int], new_page: Any) -> None:
    base, _ = live_server
    page, sent = await _open_image(new_page, base)

    async def hold(key: str, modifier: str | None = None) -> None:
        """The first press, and three repeats: an even number, so on and off again."""
        if modifier:
            await page.keyboard.down(modifier)
        for _press in range(4):
            await page.keyboard.down(key)
        await page.keyboard.up(key)
        if modifier:
            await page.keyboard.up(modifier)

    await hold("b", "ControlOrMeta")
    await expect(page.locator(SIDEBAR_BUTTON)).to_have_attribute("aria-expanded", "false")
    await hold("1")
    await expect(page.get_by_text("Status changed to Reviewing", exact=True)).to_be_visible()
    assert len(sent) == 1
    await hold("Digit2", "Alt")
    await expect(page).to_have_url(f"{base}/app/about")
    await page.go_back()
    await expect(page).to_have_url(f"{base}/app/findings/1")
    await hold("k", "ControlOrMeta")
    await expect(page.get_by_role("dialog", name="Search everything")).to_be_visible()
