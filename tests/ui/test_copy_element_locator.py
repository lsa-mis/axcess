"""The page inspector's "Copy element locator" copies, and says whether it did.

The desktop app's window refuses every permission, the clipboard's too
(``configureWindowSecurity`` in desktop/src/main.cjs), and a page opened over
plain http has no clipboard API. Until 2026-12-23 this button used that API
itself, so in both it never copied. ``copyText`` in lib/clipboard.ts has a
second way. ESLint keeps ``navigator.clipboard`` out of the rest of the
frontend (``no-restricted-properties`` in eslint.config.js).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from ._inspector_case import open_inspector, seed

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect

RULE = "locator-case"
LINK = '<a class="story-link" href="/story">Read</a>'
CAPTURE = (
    "<!doctype html><html><body><main>"
    f'<section class="stories">{LINK}</section></main></body></html>'
)
LOCATOR = "html > body > main > section.stories > a.story-link"

REFUSED = """() => {
  navigator.clipboard.writeText = () =>
    Promise.reject(new DOMException("Write permission denied.", "NotAllowedError"));
}"""
MISSING = """() => {
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: undefined });
}"""
# The second way copies from a text box that has focus while it runs.
WATCH_COPIES = """() => {
  window.__copied = [];
  document.addEventListener("copy", () => window.__copied.push(document.activeElement.value));
}"""


async def _press_copy(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any, *scripts: str
) -> tuple[Any, Any]:
    """Run ``scripts`` in the inspector, press the button with the keyboard, and
    return the page and its Element information."""
    base, scan_id = live_server
    page_id = seed(seeded_db[0], scan_id, CAPTURE, RULE, [(LOCATOR, LINK)])
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    for script in scripts:
        await page.evaluate(script)
    await page.get_by_role("button", name="Element information", exact=True).click()
    facts = page.locator("#inspect-element-panel")
    button = facts.get_by_role("button", name="Copy element locator", exact=True)
    await button.focus()
    await page.keyboard.press("Enter")
    await expect(facts.get_by_role("status")).not_to_have_text("")
    await expect(button).to_be_focused()
    return page, facts


@pytest.mark.parametrize("clipboard", [REFUSED, MISSING], ids=["desktop app", "plain http"])
async def test_it_copies_where_the_clipboard_api_does_not_work(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any, clipboard: str
) -> None:
    page, facts = await _press_copy(seeded_db, live_server, new_page, clipboard, WATCH_COPIES)
    await expect(facts.get_by_role("status")).to_have_text("Copied")
    assert await page.evaluate("window.__copied") == [LOCATOR]


async def test_a_locator_that_cannot_be_copied_is_selected(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any
) -> None:
    page, facts = await _press_copy(
        seeded_db, live_server, new_page, MISSING, "() => { document.execCommand = () => false; }"
    )
    await expect(facts.get_by_role("status")).to_have_text(
        "Your browser did not allow copying. The element locator is now shown in full and "
        "selected. Press Ctrl+C, or Command+C on a Mac, to copy it."
    )
    await expect(
        facts.get_by_role("button", name="Show less of the element locator", exact=True)
    ).to_be_visible()
    # Shown in full, each step of the locator is on its own line.
    assert (await page.evaluate("String(getSelection())")).split() == LOCATOR.split()
