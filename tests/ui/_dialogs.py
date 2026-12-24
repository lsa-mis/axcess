"""Answer or reopen the app's dialogs, as a person does."""

from __future__ import annotations

import re
from typing import Any

_PRESS_IN_BETWEEN = """(press) => {
    const dialog = document.querySelector('dialog[open]');
    window.__order = [];
    dialog.addEventListener('close', () => window.__order.push('reported'));
    // The dialog has shut as soon as its `open` attribute goes; the browser
    // says so, in the `close` event, only later.
    const shut = new MutationObserver(() => {
      if (dialog.open) return;
      shut.disconnect();
      window.__order.push('pressed');
      if (press.key) window.dispatchEvent(new KeyboardEvent('keydown', { key: press.key }));
      else [...document.querySelectorAll('button')]
        .find(b => b.textContent.trim().startsWith(press.button)).click();
    });
    shut.observe(dialog, { attributes: true, attributeFilter: ['open'] });
}"""


async def escape_then_press_at_once(page: Any, *, button: str = "", key: str = "") -> None:
    """Escape, then ``button`` (its first words) or ``key``, always in between.

    The browser reports a closed dialog up to 70 ms late, so a person, or a
    test, presses in between only now and then. Fails if it did not happen.
    """
    await page.evaluate(_PRESS_IN_BETWEEN, {"button": button, "key": key})
    await page.keyboard.press("Escape")
    await page.wait_for_function("window.__order.length === 2")
    assert await page.evaluate("window.__order") == ["pressed", "reported"]
    await page.wait_for_timeout(500)


async def give_a_reason(page: Any, reason: str) -> None:
    """Answer the question that a status asks before it is saved
    (components/StatusReasonDialog.tsx)."""
    dialog = page.get_by_role("dialog", name=re.compile("^Change status of "))
    await dialog.get_by_role("textbox", name="Reason (required)", exact=True).fill(reason)
    await dialog.get_by_role("button", name=re.compile("^Change status to ")).click()
