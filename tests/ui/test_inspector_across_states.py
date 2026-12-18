"""One stepper for the whole page, across its page states (2026-12-17).

An issue can be on a page as it loads and in page states the scan reached
by clicking. Previous and Next go through all of them in the Page state
list's order: from the last element of one page state, Next opens the next
page state on its first element, and Previous comes back to the last one.
The count, the box on the copy and the Page state list agree, focus stays
on the button, and the list's box names only the last click.
"""

from __future__ import annotations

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

ISSUE_KEY = "axe:aria-input-field-name"
CHAT, FULL = "https://x.test/|#chat|Open Maizey Chat", "https://x.test/|#full|Expand to full screen"


def _copy(*ids: str) -> bytes:
    fields = "".join(f'<div style="height:900px"><input id="{n}" aria-label=""></div>' for n in ids)
    return f"<!doctype html><html><body><h1>Help</h1>{fields}</body></html>".encode()


def _seed(db_path: Path, scan_id: int) -> int:
    """Two occurrences at page load, one after a click, one after two."""
    conn = connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        page = int(
            conn.execute(
                "SELECT id FROM pages WHERE scan_id = ? ORDER BY id LIMIT 1", (scan_id,)
            ).fetchone()["id"]
        )
        conn.execute(
            "UPDATE pages SET rendered_html = ? WHERE id = ?",
            (gzip.compress(_copy("load-1", "load-2")), page),
        )
        for key, path, ids in (
            (CHAT, '["Open Maizey Chat"]', ("chat-1",)),
            (FULL, '["Open Maizey Chat", "Expand to full screen"]', ("full-1",)),
        ):
            conn.execute(
                "INSERT INTO page_dom_states (page_id, scan_id, state_key, revealed_by, "
                "path_labels, encoding, dom) VALUES (?, ?, ?, ?, ?, 'gzip', ?)",
                (page, scan_id, key, key.rsplit("|", 1)[1], path, gzip.compress(_copy(*ids))),
            )
        for target, key in (
            ("load-1", None),
            ("load-2", None),
            ("chat-1", CHAT),
            ("full-1", FULL),
        ):
            conn.execute(
                "INSERT INTO page_a11y_findings (page_id, scan_id, rule_id, wcag_sc, "
                "wcag_level, impact, help, target_selector, failure_summary, "
                "html_snippet, target_hash, revealed_by, revealed_state_key) "
                "VALUES (?, ?, 'aria-input-field-name', '4.1.2', 'A', 'serious', "
                "'ARIA input fields must have an accessible name', ?, 'no name', ?, ?, ?, ?)",
                (
                    page,
                    scan_id,
                    f"#{target}",
                    f'<input id="{target}" aria-label="">',
                    f"across-{target}",
                    key.rsplit("|", 1)[1] if key else None,
                    key,
                ),
            )
        conn.commit()
        return page
    finally:
        conn.close()


async def _open(new_page: Any, base: str, scan_id: int, page_id: int, extra: str = "") -> Any:
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(
        f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect?issue={ISSUE_KEY}{extra}",
        wait_until="networkidle",
    )
    return page


async def test_next_goes_on_into_the_next_page_state_and_previous_comes_back(
    seeded_db: tuple[Path, Path, int],
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    db_path, _, _ = seeded_db
    base, scan_id = live_server
    page_id = _seed(db_path, scan_id)
    page = await _open(new_page, base, scan_id, page_id)
    expect = playwright_async.expect
    try:
        group = page.get_by_role("group", name="Flagged elements", exact=True)
        status = group.get_by_role("status")
        previous = group.get_by_role("button", name="Previous element")
        following = group.get_by_role("button", name="Next element")
        picker = page.get_by_role("combobox", name="Page state")
        frame = page.frame_locator("iframe[title^='Saved copy']")

        async def assert_on(n: int, where: str, element: str) -> None:
            # The count is the page's, and a screen reader hears which page
            # state the element is in, since Next can change it.
            await expect(status).to_have_text(
                f"Flagged element {n} of 4: Text field. Page state: {where}", timeout=10000
            )
            marked = frame.locator(f"#{element}")
            await expect(marked).to_have_css("outline-color", "rgb(0, 39, 76)")
            # The box on the copy gives the element the stepper's number.
            await expect(frame.get_by_text(f"{n} of 4", exact=True)).to_be_attached()

        await assert_on(1, "At page load", "load-1")
        # The box's text holds every choice, laid out unseen to set its
        # width: what shows is its visible text.
        await expect(picker).to_have_text("At page load", use_inner_text=True)
        await following.click()
        await assert_on(2, "At page load", "load-2")

        # Next from the last element at page load opens the next page state.
        await following.click()
        await assert_on(3, "After “Open Maizey Chat”", "chat-1")
        await expect(picker).to_have_attribute("data-value", CHAT)
        await expect(picker).to_have_text("After “Open Maizey Chat”", use_inner_text=True)
        # Focus stayed on the button, so the reader can press it again.
        await expect(following).to_be_focused()

        await page.keyboard.press("Enter")
        await assert_on(4, "After “Expand to full screen”", "full-1")
        # The box names only the last click, and no line under the bar
        # repeats every click (the developer's decision, 2026-12-18): the
        # open list says them (the next test).
        await expect(picker).to_have_text("After “Expand to full screen”", use_inner_text=True)
        await expect(page.get_by_text("To get here")).to_have_count(0)
        await expect(picker).not_to_have_accessible_description(re.compile("click", re.IGNORECASE))
        await expect(following).to_be_disabled()

        # Previous comes back, onto the last element of each page state.
        await previous.click()
        await assert_on(3, "After “Open Maizey Chat”", "chat-1")
        await previous.click()
        await assert_on(2, "At page load", "load-2")
        await expect(picker).to_have_attribute("data-value", "")

        # Next reaches every occurrence, so no sentence sends the reader to the
        # Page state list as well.
        await expect(page.locator("#inspect-state-elsewhere")).to_have_count(0)

        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)
    finally:
        await page.context.close()


async def test_the_page_state_list_says_the_count_and_every_click(
    seeded_db: tuple[Path, Path, int],
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """The closed box is short; each choice in the open list has a second line."""
    db_path, _, _ = seeded_db
    base, scan_id = live_server
    page_id = _seed(db_path, scan_id)
    page = await _open(new_page, base, scan_id, page_id)
    expect = playwright_async.expect
    try:
        picker = page.get_by_role("combobox", name="Page state")
        await picker.click()
        options = page.get_by_role("option")
        # Chromium puts a space before the full stop that ends the choice's
        # name (its parts are laid out side by side), which a screen reader
        # does not say.
        await expect(options.nth(0)).to_have_accessible_name(
            re.compile(r"^At page load ?\. 2 occurrences\. Before any click\.$")
        )
        await expect(options.nth(1)).to_have_accessible_name(
            re.compile(r"^After “Open Maizey Chat” ?\. 1 occurrence\. Click “Open Maizey Chat”\.$")
        )
        await expect(options.nth(2)).to_have_accessible_name(
            re.compile(
                r"^After “Expand to full screen” ?\. 1 occurrence\. "
                r"Click “Open Maizey Chat”, then “Expand to full screen”\.$"
            )
        )
        # The list is on the views' row, after them.
        views = page.get_by_role("navigation", name="How to view this page")
        after_views = await views.evaluate(
            "(nav, picker) => Boolean(nav.compareDocumentPosition(picker) & "
            "Node.DOCUMENT_POSITION_FOLLOWING)",
            await picker.element_handle(),
        )
        assert after_views
    finally:
        await page.context.close()


async def test_html_view_steps_across_page_states_too(
    seeded_db: tuple[Path, Path, int],
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """One stepper for both views (FlaggedStepper), so they count the same."""
    db_path, _, _ = seeded_db
    base, scan_id = live_server
    page_id = _seed(db_path, scan_id)
    page = await _open(new_page, base, scan_id, page_id, "&view=dom")
    expect = playwright_async.expect
    try:
        group = page.get_by_role("group", name="Flagged elements", exact=True)
        status = group.get_by_role("status")
        following = group.get_by_role("button", name="Next element")
        picker = page.get_by_role("combobox", name="Page state")
        await expect(status).to_have_text("Flagged element 1 of 4", timeout=10000)
        await following.click()
        await expect(status).to_have_text("Flagged element 2 of 4")
        await following.click()
        await expect(picker).to_have_attribute("data-value", CHAT, timeout=10000)
        await expect(status).to_have_text("Flagged element 3 of 4")
        await expect(following).to_be_focused()
        # The code view moved its text cursor to the new page state's element.
        code = page.get_by_role("textbox", name="Page code (DOM)")
        line = await code.evaluate(
            "e => e.value.split('\\n')[e.value.slice(0, e.selectionStart).split('\\n').length - 1]"
        )
        assert 'id="chat-1"' in line
        # And back: Previous lands on the page load's last element. The pressed
        # button keeps focus both ways; for one render the new code was once
        # numbered from the old place, which disabled it (focus fell to body).
        previous = group.get_by_role("button", name="Previous element")
        await previous.click()
        await expect(picker).to_have_attribute("data-value", "", timeout=10000)
        await expect(status).to_have_text("Flagged element 2 of 4")
        await expect(previous).to_be_focused()
    finally:
        await page.context.close()
