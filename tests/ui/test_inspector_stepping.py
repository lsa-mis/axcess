"""Stepping through an issue's flagged elements on the inspector's rendered page.

The Loaded DOM tab has had Previous / Next for its flagged markup; the
Rendered page tab now has the same control. These tests pin the position
text, which element is set apart as current (blue on maize, the others
red), that each step brings its element into view, and the ends of the
range.
"""

from __future__ import annotations

import asyncio
import gzip
import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from audit.db.schema import connect

from .test_accessibility_axe import _render_violations, _run_axe

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")

# Three flagged inputs, far enough apart that each needs its own scroll.
CAPTURE = (
    "<!doctype html><html><head><title>Stepping fixture</title></head><body>"
    + "".join(
        f'<div style="height:1200px"><input id="field-{n}" aria-label=""></div>' for n in (1, 2, 3)
    )
    + "</body></html>"
)
ISSUE_KEY = "axe:aria-input-field-name"
# The whole line the page code field's text cursor is on.
CURSOR_LINE = """e => e.value.split('\\n')[
    e.value.slice(0, e.selectionStart).split('\\n').length - 1]"""


async def _tab_into_code(page: Any) -> None:
    """Press Tab from the control just before the code, as a keyboard user would.

    Since 2026-12-18 the drawer row (Issue guidance and the rest) is above the
    code in HTML view too, after Copy page code in the View bar. Its drawers
    start closed, so its last button is the code's neighbour; without the row
    it is Copy page code.
    """
    row = page.get_by_role("group", name="Issue and element details", exact=True)
    if await row.count():
        await row.get_by_role("button").last.focus()
    else:
        await page.get_by_role("button", name="Copy page code").focus()
    await page.keyboard.press("Tab")


def _seed(db_path: Path, scan_id: int, capture: str = CAPTURE) -> int:
    """Give a page the capture and one finding per input; returns the page id."""
    conn = connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        page = conn.execute(
            "SELECT id FROM pages WHERE scan_id = ? ORDER BY id LIMIT 1", (scan_id,)
        ).fetchone()
        conn.execute(
            "UPDATE pages SET rendered_html = ? WHERE id = ?",
            (gzip.compress(capture.encode()), page["id"]),
        )
        for n in (1, 2, 3):
            conn.execute(
                "INSERT INTO page_a11y_findings (page_id, scan_id, rule_id, wcag_sc, "
                "wcag_level, impact, help, target_selector, failure_summary, "
                "html_snippet, target_hash) "
                "VALUES (?, ?, 'aria-input-field-name', '4.1.2', 'A', 'serious', "
                "'ARIA input fields must have an accessible name', ?, 'no name', ?, ?)",
                (
                    page["id"],
                    scan_id,
                    f"#field-{n}",
                    f'<input id="field-{n}" aria-label="">',
                    f"step-{n}",
                ),
            )
        conn.commit()
        return int(page["id"])
    finally:
        conn.close()


async def test_previous_and_next_step_through_the_rendered_page(
    seeded_db: tuple[Path, Path, int],
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    db_path, _, _ = seeded_db
    base, scan_id = live_server
    page_id = _seed(db_path, scan_id)
    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        await page.goto(
            f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect?issue={ISSUE_KEY}",
            wait_until="networkidle",
        )
        group = page.get_by_role("group", name="Flagged elements", exact=True)
        status = group.get_by_role("status")
        previous = group.get_by_role("button", name="Previous element")
        following = group.get_by_role("button", name="Next element")
        # After the count, a screen reader also hears what the element is.
        await playwright_async.expect(status).to_have_text("Flagged element 1 of 3: Text field")
        await playwright_async.expect(previous).to_be_disabled()
        # The buttons say what they do, and each name starts with the word a
        # voice control user sees and says (SC 2.5.3).
        await playwright_async.expect(previous).to_have_text("Previous element")
        await playwright_async.expect(following).to_have_text("Next element")

        frame = page.frame_locator("iframe[title^='Saved copy']")

        async def assert_on(n: int) -> None:
            await playwright_async.expect(status).to_have_text(
                f"Flagged element {n} of 3: Text field"
            )
            # The current element is blue on a maize halo; the rest stay red,
            # so the one you are on is told apart by more than thickness.
            for other in (1, 2, 3):
                colour = "rgb(0, 39, 76)" if other == n else "rgb(190, 0, 30)"
                await playwright_async.expect(frame.locator(f"#field-{other}")).to_have_css(
                    "outline-color", colour
                )
            # And the step brought it into the frame's view.
            await playwright_async.expect(frame.locator(f"#field-{n}")).to_be_in_viewport()

        # The first is marked as current from the start, not only after a click.
        await assert_on(1)
        await following.click()
        await assert_on(2)
        await following.click()
        await assert_on(3)
        await playwright_async.expect(following).to_be_disabled()
        await previous.click()
        await assert_on(2)

        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)
    finally:
        await page.context.close()


async def test_a_step_taken_while_the_saved_copy_loads_is_kept(
    seeded_db: tuple[Path, Path, int],
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """The box went back to the first element once the copy's pictures had loaded.

    The count and Manual review stayed on the one that was stepped to, so an
    answer could be saved for an element that was not the one shown.
    """
    db_path, _, _ = seeded_db
    base, scan_id = live_server
    page_id = _seed(db_path, scan_id, CAPTURE.replace("</body>", '<img src="late.png"></body>'))
    page = await new_page(viewport={"width": 1280, "height": 900})
    stepped = asyncio.Event()

    async def late(route: Any) -> None:
        await stepped.wait()
        await route.fulfill(status=404)

    await page.route("**/late.png", late)
    await page.goto(f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect?issue={ISSUE_KEY}")
    group = page.get_by_role("group", name="Flagged elements", exact=True)
    box = page.frame_locator("iframe[title^='Saved copy']").locator("[data-axcess-current]")
    loaded = """() => {
        const copy = document.querySelector("iframe[title^='Saved copy']").contentDocument;
        return copy.readyState === "complete" && copy.querySelector("[data-axcess-current]");
    }"""

    await group.get_by_role("button", name="Next element").click()
    await playwright_async.expect(box).to_have_id("field-2")
    stepped.set()
    await page.wait_for_function(loaded)
    await page.wait_for_timeout(300)

    await playwright_async.expect(box).to_have_id("field-2")
    await playwright_async.expect(group.get_by_role("status")).to_contain_text(
        "Flagged element 2 of 3"
    )


async def test_the_page_code_view_sets_the_current_element_apart(
    seeded_db: tuple[Path, Path, int],
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """In HTML view, the element you are on reads differently from the rest.

    Every flagged block used to share one maize tint, the current one told
    apart only by the colour of a 3px edge.
    """
    db_path, _, _ = seeded_db
    base, scan_id = live_server
    page_id = _seed(db_path, scan_id)
    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        await page.goto(
            f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect?issue={ISSUE_KEY}",
            wait_until="networkidle",
        )
        await page.get_by_role("link", name="HTML view", exact=True).click()
        group = page.get_by_role("group", name="Flagged elements", exact=True)
        status = group.get_by_role("status")
        await playwright_async.expect(status).to_have_text("Flagged element 1 of 3")
        code = page.locator("[data-index]")
        current = page.locator("[data-current]")
        await playwright_async.expect(current.first).to_contain_text('id="field-1"')

        await group.get_by_role("button", name="Next element").click()
        await playwright_async.expect(status).to_have_text("Flagged element 2 of 3")
        await playwright_async.expect(current.first).to_contain_text('id="field-2"')
        earlier = code.filter(has_text='id="field-1"')
        await playwright_async.expect(earlier).not_to_have_attribute("data-current", "true")
        colours = await page.evaluate(
            """() => [...document.querySelectorAll('[data-index]')]
                .filter(line => /field-[12]/.test(line.textContent))
                .map(line => getComputedStyle(line).backgroundColor)"""
        )
        assert len(set(colours)) == 2, colours

        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)
    finally:
        await page.context.close()


async def test_the_page_code_view_lets_a_keyboard_reach_the_flagged_code(
    seeded_db: tuple[Path, Path, int],
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Tab into the code lands in a text field on the flagged element.

    The coloured rows are drawn only near the scroll position, so a screen
    reader reading them ran out of code. It now reads a text field holding
    every line, as VS Code does, with its cursor on the flagged element
    Previous / Next are on. Moving into or out of flagged code is said in a
    status, since a text field cannot hold a <mark>.
    """
    db_path, _, _ = seeded_db
    base, scan_id = live_server
    page_id = _seed(db_path, scan_id)
    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        await page.goto(
            f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect?issue={ISSUE_KEY}",
            wait_until="networkidle",
        )
        await page.get_by_role("link", name="HTML view", exact=True).click()
        editor = page.get_by_label("Page code (DOM)", exact=True)
        await playwright_async.expect(editor).to_have_accessible_description(
            re.compile(r"^You can read this code but not change it\.")
        )

        # Every line of this short page is in the field, not only the rows
        # drawn near the scroll position (a long page's field holds a window
        # of them: see the next test), and the drawn rows are hidden from
        # screen readers.
        count = await page.get_by_text(re.compile(r"^[\d,]+ lines$")).inner_text()
        lines = int(count.split()[0].replace(",", ""))
        text = await editor.input_value()
        assert len(text.split("\n")) == lines
        assert await page.locator("[data-index]:not([aria-hidden=true])").count() == 0

        await _tab_into_code(page)
        await playwright_async.expect(editor).to_be_focused()
        assert 'id="field-1"' in await editor.evaluate(CURSOR_LINE)
        # The code's own status, not the stepper's count in the group.
        said = page.locator("[role=status]:not([role=group] [role=status])").filter(
            has_text="lagged element"
        )
        # The element Previous / Next are on (drawn in blue) is said to be it.
        on_first = "Flagged element 1 of 3, the one you are on"
        await playwright_async.expect(said).to_have_text(on_first)
        # The line above the element is not flagged.
        await page.keyboard.press("ArrowUp")
        await playwright_async.expect(said).to_have_text("Out of flagged element 1 of 3")
        assert "field-1" not in await editor.evaluate(CURSOR_LINE)
        await page.keyboard.press("ArrowDown")
        await playwright_async.expect(said).to_have_text(on_first)
        # Another flagged element (drawn in yellow) gets its number only.
        for _ in range(3):
            await page.keyboard.press("ArrowDown")
        assert 'id="field-2"' in await editor.evaluate(CURSOR_LINE)
        await playwright_async.expect(said).to_have_text("Flagged element 2 of 3")

        # Nothing typed changes the code.
        await page.keyboard.type("x")
        await page.keyboard.press("Backspace")
        await page.keyboard.press("Enter")
        assert await editor.input_value() == text

        # Next puts the cursor on the next element and keeps focus on itself.
        group = page.get_by_role("group", name="Flagged elements", exact=True)
        following = group.get_by_role("button", name="Next element")
        await following.click()
        await playwright_async.expect(following).to_be_focused()
        await _tab_into_code(page)
        assert 'id="field-2"' in await editor.evaluate(CURSOR_LINE)
        await playwright_async.expect(said).to_have_text(
            "Flagged element 2 of 3, the one you are on"
        )
        # The view outlines the cursor's line.
        await playwright_async.expect(page.locator("[data-caret]")).to_contain_text('id="field-2"')

        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)
    finally:
        await page.context.close()


# A page long enough that the page code field holds only a window of it.
LONG = (
    "<!doctype html><html><head><title>Long fixture</title></head><body>"
    + "".join(f"<p>Paragraph {n}</p>" for n in range(1, 1201))
    + '<input id="far" aria-label="">'
    + "".join(f"<p>After {n}</p>" for n in range(1, 301))
    + "</body></html>"
)


def _seed_long(db_path: Path, scan_id: int) -> int:
    """Give a page the long capture and one finding far down it."""
    conn = connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        page = conn.execute(
            "SELECT id FROM pages WHERE scan_id = ? ORDER BY id LIMIT 1", (scan_id,)
        ).fetchone()
        conn.execute(
            "UPDATE pages SET rendered_html = ? WHERE id = ?",
            (gzip.compress(LONG.encode()), page["id"]),
        )
        conn.execute(
            "INSERT INTO page_a11y_findings (page_id, scan_id, rule_id, wcag_sc, "
            "wcag_level, impact, help, target_selector, failure_summary, "
            "html_snippet, target_hash) "
            "VALUES (?, ?, 'aria-input-field-name', '4.1.2', 'A', 'serious', "
            "'ARIA input fields must have an accessible name', '#far', 'no name', "
            "'<input id=\"far\" aria-label=\"\">', 'long-1')",
            (page["id"], scan_id),
        )
        conn.commit()
        return int(page["id"])
    finally:
        conn.close()


async def test_a_long_page_code_field_holds_a_window_that_follows_the_cursor(
    seeded_db: tuple[Path, Path, int],
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """The field holds 400 lines around the cursor, as VS Code's does.

    With all of a 10,868-line page in it, Orca took over two seconds to read
    each line in Chromium. The window moves as the cursor nears an edge,
    one line per key, and Ctrl+Home and Ctrl+End reach the whole code.
    """
    db_path, _, _ = seeded_db
    base, scan_id = live_server
    page_id = _seed_long(db_path, scan_id)
    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        await page.goto(
            f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect?issue={ISSUE_KEY}",
            wait_until="networkidle",
        )
        await page.get_by_role("link", name="HTML view", exact=True).click()
        editor = page.get_by_label("Page code (DOM)", exact=True)
        await playwright_async.expect(editor).to_have_accessible_description(
            re.compile(r"The field holds 400 lines at a time")
        )
        assert len((await editor.input_value()).split("\n")) == 400

        await _tab_into_code(page)
        assert 'id="far"' in await editor.evaluate(CURSOR_LINE)
        caret = page.locator("[data-caret]")
        start = int(await caret.get_attribute("data-index") or "-1")
        # Past the window's lower edge and back, one line per key.
        for step in range(1, 251):
            await page.keyboard.press("ArrowDown")
            await playwright_async.expect(caret).to_have_attribute("data-index", str(start + step))
        for _ in range(250):
            await page.keyboard.press("ArrowUp")
        assert 'id="far"' in await editor.evaluate(CURSOR_LINE)
        assert len((await editor.input_value()).split("\n")) == 400

        await page.keyboard.press("Control+End")
        assert (await editor.evaluate(CURSOR_LINE)).strip() == "</html>"
        await page.keyboard.press("Control+Home")
        assert (await editor.evaluate(CURSOR_LINE)).strip() == "<!DOCTYPE html>"

        # Scroll to element from the top brings the cursor back to the element,
        # applied when focus returns to the field.
        await page.get_by_role("button", name="Scroll to element").click()
        await _tab_into_code(page)
        assert 'id="far"' in await editor.evaluate(CURSOR_LINE)

        # Nothing typed changes the code or moves the cursor.
        text = await editor.input_value()
        for key in ("x", "Enter", "Backspace", "Delete"):
            await page.keyboard.press(key)
        assert await editor.input_value() == text
        assert 'id="far"' in await editor.evaluate(CURSOR_LINE)
    finally:
        await page.context.close()


async def test_the_stepper_fits_a_phone(
    seeded_db: tuple[Path, Path, int],
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """With words on the buttons, the group wraps rather than running off a 320px screen."""
    db_path, _, _ = seeded_db
    base, scan_id = live_server
    page_id = _seed(db_path, scan_id)
    page = await new_page(viewport={"width": 320, "height": 800})
    try:
        await page.goto(
            f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect?issue={ISSUE_KEY}",
            wait_until="networkidle",
        )
        group = page.get_by_role("group", name="Flagged elements", exact=True)
        await playwright_async.expect(group.get_by_role("status")).to_have_text(
            "Flagged element 1 of 3: Text field"
        )
        box = await group.bounding_box()
        assert box and box["x"] >= 0 and box["x"] + box["width"] <= 320, box
        for name in ("Previous element", "Next element"):
            button = await group.get_by_role("button", name=name).bounding_box()
            assert button and button["x"] + button["width"] <= 320, (name, button)
            assert button["height"] >= 44, (name, button)
    finally:
        await page.context.close()
