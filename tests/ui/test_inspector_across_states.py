"""One stepper for the whole page, across its page states (2026-12-17).

An issue can be on a page as it loads and in page states the scan reached
by clicking. Previous and Next go through all of them in the Page state
list's order: from the last element of one page state, Next opens the next
page state on its first element, and Previous comes back to the last one.
The count, the box on the copy and the Page state list agree, focus stays
on the button, and the list's box names only the last click. An answer in
Manual review goes on the same way (2026-12-23), also when the other page states
are still being read, and so do the problems that a repeat can be of. What a
"yes" includes is in the page state on screen.
"""

from __future__ import annotations

import asyncio
import gzip
import re
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest

from audit.db.schema import connect

from ._inspector_case import open_manual_review
from .test_accessibility_axe import _render_violations, _run_axe
from .test_inspector_review import (
    NO,
    YES,
    _answer,
    _counts,
    _mark_as_repeat,
    _notes,
    _panel,
    _place,
    _press,
    _question,
    _repeat,
    _said,
)

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")

ISSUE_KEY = "axe:aria-input-field-name"
CHAT, FULL = "https://x.test/|#chat|Open Maizey Chat", "https://x.test/|#full|Expand to full screen"


def _seed(db_path: Path, scan_id: int, *, alike: bool = False) -> int:
    """Two occurrences at page load, one after a click, one after two.

    No two are of one kind (each has a class of its own), unless ``alike``.
    """

    def field(name: str) -> str:
        return f'<input id="{name}" class="{"field" if alike else name}" aria-label="">'

    def copy(*names: str) -> bytes:
        fields = "".join(f'<div style="height:900px">{field(name)}</div>' for name in names)
        return gzip.compress(
            f"<!doctype html><html><body><h1>Help</h1>{fields}</body></html>".encode()
        )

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
            (copy("load-1", "load-2"), page),
        )
        for key, path, ids in (
            (CHAT, '["Open Maizey Chat"]', ("chat-1",)),
            (FULL, '["Open Maizey Chat", "Expand to full screen"]', ("full-1",)),
        ):
            conn.execute(
                "INSERT INTO page_dom_states (page_id, scan_id, state_key, revealed_by, "
                "path_labels, encoding, dom) VALUES (?, ?, ?, ?, ?, 'gzip', ?)",
                (page, scan_id, key, key.rsplit("|", 1)[1], path, copy(*ids)),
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
                    field(target),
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


@pytest.mark.parametrize("view", ["", "&view=dom"], ids=["page-view", "html-view"])
async def test_an_answer_goes_on_into_the_next_page_state(
    seeded_db: tuple[Path, Path, int],
    live_server: tuple[str, int],
    new_page: Any,
    view: str,
) -> None:
    """One way to go through a page: an answer opens the element Next would
    open, and the counts are the page's. The answers stay in place and keep
    focus while the other page state's copy opens."""
    db_path, _, _ = seeded_db
    base, scan_id = live_server
    page_id = _seed(db_path, scan_id)
    page = await _open(new_page, base, scan_id, page_id, view)
    expect = playwright_async.expect
    answers = "SELECT count(*) FROM occurrence_reviews WHERE decision IS NOT NULL"

    def answered() -> int:
        conn = sqlite3.connect(db_path)
        try:
            return int(conn.execute(answers).fetchone()[0])
        finally:
            conn.close()

    try:
        await open_manual_review(page)
        panel, said, confirm = _panel(page), _said(page), _answer(page, YES)
        notes = panel.get_by_role("textbox", name="Issue notes for the report")
        place = page.get_by_role("group", name="Flagged elements", exact=True).get_by_role("status")
        picker = page.get_by_role("combobox", name="Page state")
        click = re.compile("To see it, click “Open Maizey Chat”")
        await expect(place).to_contain_text("Flagged element 1 of 4", timeout=10000)
        await expect(panel).to_contain_text("4 to check")
        await expect(notes).not_to_have_value(click)

        box = await confirm.bounding_box()
        assert box
        await confirm.click()
        await expect(place).to_contain_text("Flagged element 2 of 4")
        await expect(panel).to_contain_text("move to the next element to check")
        await page.wait_for_timeout(300)

        # From the last element at page load into the page state after a click.
        await page.keyboard.press("Enter")
        await expect(picker).to_have_attribute("data-value", CHAT, timeout=10000)
        await expect(place).to_contain_text("Flagged element 3 of 4")
        await expect(said).to_have_text("Saved element 2 as “Text field”. 2 checked, 2 to check.")
        await expect(notes).to_have_value(click)
        await expect(confirm).to_be_focused()
        await expect(confirm).not_to_have_attribute("aria-current", "true")
        after = await confirm.bounding_box()
        assert after and abs(after["y"] - box["y"]) <= 1, (box, after)
        assert answered() == 2

        # The undo comes back to where the answer was given.
        await _press(page, panel.get_by_role("button", name="Undo answer", exact=True))
        await expect(picker).to_have_attribute("data-value", "", timeout=10000)
        await expect(place).to_contain_text("Flagged element 2 of 4")
        await expect(said).to_have_text("Answer undone. 1 checked, 3 to check.")
        await expect(confirm).to_be_focused()
        assert answered() == 1
    finally:
        await page.context.close()


async def _while_the_others_are_read(
    new_page: Any, base: str, scan_id: int, page_id: int, *, fail: bool = False
) -> tuple[Any, asyncio.Event]:
    """Answer the two elements at page load before the copies of the other page
    states are here. They come, or ``fail``, once the event is set."""
    page = await new_page(viewport={"width": 1280, "height": 900})
    come = asyncio.Event()

    async def hold(route: Any) -> None:
        await come.wait()
        await (route.abort() if fail else route.continue_())

    await page.route("**/inspect?state=*", hold)
    await page.goto(f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect?issue={ISSUE_KEY}")
    await open_manual_review(page)
    expect = playwright_async.expect
    for place in ("1 of 2", "2 of 2"):
        await expect(_place(page)).to_contain_text(f"Flagged element {place}")
        await _press(page, _answer(page, YES))
    await expect(_question(page)).to_have_accessible_description(
        "Looking for the next element to check…"
    )
    # A screen reader hears that too (SC 4.1.3 Status Messages, Level AA).
    await expect(_panel(page).get_by_role("status").nth(1)).to_have_text(
        "Looking for the next element to check…"
    )
    # It is not known to be all of them.
    await expect(_counts(page)).to_have_text("2 checked")
    return page, come


@pytest.mark.parametrize("fail", [False, True], ids=["read", "not-read"])
async def test_an_answer_waits_for_page_states_that_are_still_being_read(
    seeded_db: tuple[Path, Path, int],
    live_server: tuple[str, int],
    new_page: Any,
    fail: bool,
) -> None:
    """The last element known so far was taken for the last one of all. The rest
    came a moment later, and the reader was left behind (2026-12-23)."""
    db_path, _, _ = seeded_db
    base, scan_id = live_server
    page_id = _seed(db_path, scan_id)
    page, come = await _while_the_others_are_read(new_page, base, scan_id, page_id, fail=fail)
    expect = playwright_async.expect
    try:
        yes, no = _answer(page, YES), _answer(page, NO)
        await expect(yes).to_have_attribute("aria-current", "true")
        await expect(no).to_have_attribute("aria-disabled", "true")
        come.set()
        await expect(no).not_to_have_attribute("aria-disabled", "true")
        await expect(yes).to_be_focused()
        if fail:
            # Nobody has seen what they hold, so it does not say "All" (2026-12-24).
            await expect(_counts(page)).to_have_text("2 checked")
            await expect(_question(page)).to_have_accessible_description(
                "Choose an answer to save it. The elements in 2 page states are not counted."
            )
            await expect(_place(page)).to_contain_text("Flagged element 2 of 2")
            await expect(yes).to_have_attribute("aria-current", "true")
            return
        await expect(_place(page)).to_contain_text("Flagged element 3 of 4", timeout=10000)
        await expect(_said(page)).to_have_text(
            "Saved element 2 as “Text field”. 2 checked, 2 to check."
        )
        await expect(yes).not_to_have_attribute("aria-current", "true")
    finally:
        await page.context.close()


async def test_page_load_without_a_copy_is_not_counted(
    seeded_db: tuple[Path, Path, int],
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Only the live site can show it then, so the page is loaded only when a reader
    asks for it. "All 2 checked" was said without a word of it (2026-12-24)."""
    db_path, _, _ = seeded_db
    base, scan_id = live_server
    page_id = _seed(db_path, scan_id)
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE pages SET rendered_html = NULL WHERE id = ?", (page_id,))
    conn.commit()
    conn.close()
    page = await _open(new_page, base, scan_id, page_id, f"&state={quote(CHAT, safe='')}")
    expect = playwright_async.expect
    try:
        await open_manual_review(page)
        for place in ("1 of 2", "2 of 2"):
            await expect(_place(page)).to_contain_text(f"Flagged element {place}", timeout=10000)
            await _press(page, _answer(page, YES))
        await expect(_counts(page)).to_have_text("2 checked")
        await expect(_question(page)).to_have_accessible_description(
            "Choose an answer to save it. The elements in 1 page state are not counted."
        )
    finally:
        await page.context.close()


async def test_what_a_reader_does_meanwhile_ends_the_wait(
    seeded_db: tuple[Path, Path, int],
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """They stay with the answer that they take back, or the notes that they write."""
    db_path, _, _ = seeded_db
    base, scan_id = live_server
    page_id = _seed(db_path, scan_id)
    page, come = await _while_the_others_are_read(new_page, base, scan_id, page_id)
    expect = playwright_async.expect
    try:
        said, how = _said(page), _question(page)
        await _panel(page).get_by_role("button", name="Undo answer", exact=True).click()
        await expect(said).to_have_text("Answer undone. 1 checked, 1 to check.")
        await expect(how).to_have_accessible_description(re.compile("^Choose an answer"))
        await _press(page, _answer(page, YES))
        await expect(how).to_have_accessible_description(re.compile("^Looking for"))
        await _notes(page).fill("Look at the label again.")
        await expect(how).to_have_accessible_description(re.compile("^Choose an answer"))
        come.set()
        await expect(_counts(page)).to_have_text("2 checked, 2 to check", timeout=10000)
        # It would have moved on by now.
        await page.wait_for_timeout(1000)
        await expect(_place(page)).to_contain_text("Flagged element 2 of 4")
        await expect(_notes(page)).to_have_value("Look at the label again.")
    finally:
        come.set()
        await page.context.close()


async def test_a_yes_includes_this_page_state_and_a_repeat_can_be_of_any(
    seeded_db: tuple[Path, Path, int],
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """A person sees what a "yes" includes, so it stays in the page state on
    screen, and says so. What they confirmed there is a problem in the others."""
    db_path, _, _ = seeded_db
    base, scan_id = live_server
    page_id = _seed(db_path, scan_id, alike=True)
    page = await _open(new_page, base, scan_id, page_id)
    expect = playwright_async.expect
    try:
        await open_manual_review(page)
        panel, said = _panel(page), _said(page)
        include = panel.get_by_role("checkbox")
        place = page.get_by_role("group", name="Flagged elements", exact=True).get_by_role("status")
        picker = page.get_by_role("combobox", name="Page state")

        # Three others are like it, and one of them is in this page state.
        await expect(include).to_have_accessible_name(
            "If yes, include 1 more like this one in this page state"
        )
        await _press(page, _answer(page, YES))
        await expect(picker).to_have_attribute("data-value", CHAT, timeout=10000)
        await expect(place).to_contain_text("Flagged element 3 of 4")
        await expect(said).to_have_text("Saved 2 elements as “Text field”. 2 checked, 2 to check.")
        await expect(include).to_have_count(0)

        await _mark_as_repeat(page, "“Text field”")
        await expect(place).to_contain_text("Flagged element 4 of 4", timeout=10000)
        await expect(said).to_have_text(
            "Saved element 3 as a repeat of “Text field”. 3 checked, 1 to check."
        )
        # The undo of each comes back to its page state.
        await _press(page, panel.get_by_role("button", name="Undo answer", exact=True))
        await expect(picker).to_have_attribute("data-value", CHAT, timeout=10000)
        await expect(place).to_contain_text("Flagged element 3 of 4")
        await expect(said).to_have_text("Answer undone. 2 checked, 2 to check.")
        await expect(_repeat(page)).not_to_have_attribute("aria-current", "true")
    finally:
        await page.context.close()
