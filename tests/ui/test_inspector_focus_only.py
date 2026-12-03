"""A flagged element that shows only with keyboard focus is shown as it looks focused.

A skip link is often placed off the screen (``left: -9999px``) until it has
keyboard focus. The numbered box followed it off the screen, so the reader
saw no box at all. The inspector now shows the link where it appears when
focused, draws the box there, and says it shows only with keyboard focus.
Its focused look is read from the saved copy's own `:focus` rules; nothing
is focused. (A first version focused the link for an instant and put focus
back, which still fired blur and focus events on the reader's control and
could make a screen reader announce the link.) Focus stays where it was, on
page load and after the reader asks for the element, and no focus event
fires. A link whose focused look cannot be read gets no box, and the table
says it is off the screen and why that is common; any other off-screen
element is just said to be off the screen.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from ._inspector_case import (
    BOX_RECT,
    DOC,
    box_note,
    open_inspector,
    rect_of,
    seed,
    settled,
)

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")

CAPTURE = (
    "<!doctype html><html><head><title>Skip link fixture</title>"
    "<style>.skip{position:absolute;left:-9999px;top:0;padding:8px;background:#fff}"
    ".skip:focus{left:16px;top:16px}</style></head>"
    "<body style='margin:0'><a class='skip' id='skip' href='#main'>Skip to content</a>"
    "<header style='height:120px'>Site name</header>"
    "<main id='main' style='height:1600px'>Main content</main></body></html>"
)

# The box is around the link, and the link is where its focus style puts it.
_BOX_ON_LINK = f"""() => {{
  const b = ({BOX_RECT})();
  if (!b) return false;
  const e = {rect_of("#skip")};
  return e.left >= 0 && e.left < 100 && b.left <= e.left && b.top <= e.top
    && e.right <= b.right && e.bottom <= b.bottom;
}}"""

# Neither the inspector's focus nor the saved copy's is on the link.
_FOCUS = f"""() => {{
  const frame = document.querySelector('iframe[title^="Saved copy"]');
  return [document.activeElement === frame, {DOC}.activeElement?.id === 'skip'];
}}"""


async def test_a_skip_link_is_shown_where_it_appears_with_focus(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any
) -> None:
    db_path, _, _ = seeded_db
    base, scan_id = live_server
    page_id = seed(
        db_path,
        scan_id,
        CAPTURE,
        "skip-link",
        [("#skip", '<a class="skip" id="skip" href="#main">Skip to content</a>')],
    )
    page = await open_inspector(new_page, base, scan_id, page_id, "skip-link")
    try:
        box = page.frame_locator("iframe[title^='Saved copy']").locator("#axcess-spotlight")
        await playwright_async.expect(box).to_have_text("Flagged element")
        await page.wait_for_function(_BOX_ON_LINK)
        await settled(page)
        assert await page.evaluate(_BOX_ON_LINK)
        await playwright_async.expect(box_note(page)).to_contain_text(
            "Where the highlight is: "
            "It shows only when it has keyboard focus. The box is where it shows then."
        )
        # Page load did not move the reader's focus into the saved copy.
        assert await page.evaluate(_FOCUS) == [False, False]

        # Asked for from the keyboard, the element is shown again and the
        # reader's focus stays on the button they used.
        jump = page.get_by_role("button", name="Show element")
        await jump.focus()
        # From here on, nothing may move focus: count every focus change.
        await page.evaluate(
            """() => {
              window.__focusMoves = 0;
              const count = () => { window.__focusMoves += 1; };
              document.addEventListener('focusout', count, true);
              document.addEventListener('focusin', count, true);
              window.addEventListener('blur', count);
            }"""
        )
        await page.keyboard.press("Enter")
        await settled(page)
        assert await page.evaluate(_BOX_ON_LINK)
        assert await page.evaluate(_FOCUS) == [False, False]
        await playwright_async.expect(jump).to_be_focused()
        assert await page.evaluate("window.__focusMoves") == 0
        # A screen reader hears the press: the count says what Previous and
        # Next would, in a paragraph inside the status (Orca skips text added
        # straight into a status, and Chromium gives a plain span no object
        # of its own), and says it again on the next press.
        group = page.get_by_role("group", name="Flagged elements", exact=True)
        status = group.get_by_role("status")
        await playwright_async.expect(status).to_contain_text("Flagged element 1 of 1")
        await playwright_async.expect(status.locator(":scope > [role=paragraph]")).to_have_count(1)
        await page.evaluate(
            """() => {
              const block = document.querySelector('[role=group] [role=status] > span');
              window.__statusTexts = [];
              new MutationObserver(() => window.__statusTexts.push(block.textContent))
                .observe(block, { childList: true, characterData: true, subtree: true });
            }"""
        )
        await page.keyboard.press("Enter")
        await playwright_async.expect(status).to_contain_text("Flagged element 1 of 1")
        await page.wait_for_function(
            "window.__statusTexts.some(t => t.startsWith('Flagged element 1 of 1'))"
        )
        assert "" in await page.evaluate("window.__statusTexts")
    finally:
        await page.context.close()


OFF_SCREEN = (
    "<!doctype html><html><head><title>Off-screen fixture</title></head>"
    "<body style='margin:0'><header style='height:120px'>Site name</header>"
    "<span id='note' style='position:absolute;left:-9999px'>Opens in a new window</span>"
    "<main style='height:1600px'>Main content</main></body></html>"
)


async def test_an_element_focus_does_not_bring_on_screen_gets_no_box(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any
) -> None:
    db_path, _, _ = seeded_db
    base, scan_id = live_server
    page_id = seed(
        db_path,
        scan_id,
        OFF_SCREEN,
        "skip-link",
        [
            (
                "#note",
                '<span id="note" style="position:absolute;left:-9999px">'
                "Opens in a new window</span>",
            )
        ],
    )
    page = await open_inspector(new_page, base, scan_id, page_id, "skip-link")
    try:
        await playwright_async.expect(box_note(page)).to_contain_text(
            "Where the highlight is: Not highlighted. The page hides it when it loads (off-screen "
            "position). "
            "Screen readers can still read it."
        )
        await settled(page)
        assert await page.evaluate(f"({BOX_RECT})()") is None
        assert await page.evaluate(_FOCUS) == [False, False]
    finally:
        await page.context.close()


UNREAD = (
    "<!doctype html><html><head><title>Unread skip link fixture</title></head>"
    "<body style='margin:0'>"
    "<a id='skip' href='#main' style='position:absolute;left:-9999px'>Skip to content</a>"
    "<header style='height:120px'>Site name</header>"
    "<main id='main' style='height:1600px'>Main content</main></body></html>"
)


async def test_a_link_whose_focused_look_cannot_be_read_is_said_to_be_off_screen(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any
) -> None:
    """No readable :focus rule (as when it lives in another site's stylesheet)."""
    db_path, _, _ = seeded_db
    base, scan_id = live_server
    page_id = seed(
        db_path,
        scan_id,
        UNREAD,
        "skip-link",
        [
            (
                "#skip",
                '<a id="skip" href="#main" style="position:absolute;left:-9999px">'
                "Skip to content</a>",
            )
        ],
    )
    page = await open_inspector(new_page, base, scan_id, page_id, "skip-link")
    try:
        await playwright_async.expect(box_note(page)).to_contain_text(
            "Where the highlight is: "
            "Not highlighted. It is off the screen in this saved copy. Pages often place a link "
            "there and show it only when it has keyboard focus."
        )
        # Not highlighted, so the words are orange and stand out, and they
        # come right after the line on what the copy is, before the copy
        # itself (the developer's request, 2026-12-03).
        await playwright_async.expect(
            box_note(page).locator(".text-sev-major", has_text="Not highlighted.")
        ).to_be_visible()
        assert await page.evaluate(
            """() => {
                const note = document.getElementById('inspect-box-note');
                const saved = [...document.querySelectorAll('#inspect-panel-page p')]
                    .find((p) => p.textContent.startsWith('A copy the scan saved.'));
                const frame = document.querySelector('#inspect-panel-page iframe');
                return saved.nextElementSibling === note
                    && Boolean(note.compareDocumentPosition(frame)
                        & Node.DOCUMENT_POSITION_FOLLOWING);
            }"""
        )
        await settled(page)
        assert await page.evaluate(f"({BOX_RECT})()") is None
        assert await page.evaluate(_FOCUS) == [False, False]
    finally:
        await page.context.close()


# Every load of the saved copy in the app's page, and whether that copy was
# already outlined. A load event does not bubble, so it is caught on the way
# down. Only in the app's own window: the copy runs no scripts.
_COUNT_COPY_LOADS = """
if (window.top === window) {
  window.__copyLoads = [];
  document.addEventListener("load", (event) => {
    const frame = event.target;
    if (!(frame instanceof HTMLIFrameElement)) return;
    window.__copyLoads.push(
      Boolean(frame.contentDocument?.querySelector(".axcess-inspect-highlight"))
    );
  }, true);
}
"""


async def test_the_saved_copy_loads_once_already_outlined(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any
) -> None:
    """The copy waits for its outline and loads once, so the note that says
    where the highlight is does not wait for a second load (2026-12-03)."""
    db_path, _, _ = seeded_db
    base, scan_id = live_server
    page_id = seed(
        db_path,
        scan_id,
        UNREAD,
        "skip-link",
        [
            (
                "#skip",
                '<a id="skip" href="#main" style="position:absolute;left:-9999px">'
                "Skip to content</a>",
            )
        ],
    )
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.add_init_script(script=_COUNT_COPY_LOADS)
    await page.goto(
        f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect?issue=axe:skip-link",
        wait_until="networkidle",
    )
    try:
        await playwright_async.expect(box_note(page)).to_contain_text(
            "Where the highlight is: Not highlighted."
        )
        await settled(page)
        assert await page.evaluate("window.__copyLoads") == [True]
    finally:
        await page.context.close()
