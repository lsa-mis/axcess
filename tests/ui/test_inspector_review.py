"""A person's review in the page inspector's "Manual review" section.

One question about the flagged element on screen, "Is this a real problem?",
with three answers: "Yes, confirm it", "Yes, but a repeat" and "No, not a
problem". One press saves the answer and the issue notes, shows for a moment
that it did, and opens the next element. "Undo answer" takes the last one
back. The notes save by themselves.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import re
import sqlite3
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

from ._inspector_case import (
    box_note,
    manual_review_header,
    open_inspector,
    open_manual_review,
    seed,
)
from .test_accessibility_axe import _AXE_TAGS, _AXE_TEXT, _render_violations
from .test_fix_suggestions import GOOD_ANSWER

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect

RULE = "review-case"
CAPTURE = (
    "<!doctype html><html><body><main>"
    '<button id="one"></button><p>Some text between.</p><button id="two"></button>'
    "</main></body></html>"
)
FINDINGS = [("#one", '<button id="one"></button>'), ("#two", '<button id="two"></button>')]
THREE = CAPTURE.replace("</main>", '<p>B</p><button id="three"></button></main>')
THREE_FINDINGS = [*FINDINGS, ("#three", '<button id="three"></button>')]
# What Axcess suggests for each of them.
SUGGESTED = "Edge case.\nWhere: a button with no text.\nedge."
YES, REPEAT, NO = "Yes, confirm it", "Yes, but a repeat", "No, not a problem"


def _reviews(db_path: Path) -> list[tuple[str, str | None, str]]:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            "SELECT f.target_selector, r.decision, r.notes FROM occurrence_reviews r "
            "JOIN page_a11y_findings f ON f.id = r.a11y_finding_id ORDER BY f.id"
        ).fetchall()
    finally:
        conn.close()


def _suggest(db_path: Path, selector: str) -> None:
    """Save an AI suggestion for one element: it shows "AI analysis assistant"."""
    result = {**GOOD_ANSWER, "before_html": None, "confidence": "likely"}
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO fix_suggestions (scan_id, page_id, occurrence_kind, occurrence_id, "
            "status, audience_default, text_model, prompt_version, result_json, check_outcome) "
            "SELECT scan_id, page_id, 'a11y', id, 'ready', 'developer', 'm', 'v2', ?, 'passed' "
            "FROM page_a11y_findings WHERE target_selector = ?",
            (json.dumps(result), selector),
        )
        conn.commit()
    finally:
        conn.close()


async def _tab_to(page: Any, locator: Any, limit: int = 80) -> None:
    """Press Tab until ``locator`` has focus, as a keyboard user would."""
    for _ in range(limit):
        if await locator.evaluate("el => el === document.activeElement"):
            return
        await page.keyboard.press("Tab")
    raise AssertionError("Tab never reached the control")


async def _axe(page: Any, selector: str) -> list[dict[str, Any]]:
    await page.add_script_tag(content=_AXE_TEXT)
    violations: list[dict[str, Any]] = await page.evaluate(
        """async ([selector, tags]) => (await window.axe.run(
            document.querySelector(selector),
            { runOnly: { type: 'tag', values: tags } },
        )).violations""",
        [selector, _AXE_TAGS],
    )
    return violations


def _panel(page: Any) -> Any:
    return page.get_by_role("group", name="The flagged element you are on")


def _question(page: Any) -> Any:
    return _panel(page).get_by_role("group", name="Is this a real problem?")


def _answer(page: Any, name: str) -> Any:
    return _question(page).get_by_role("button", name=name, exact=True)


def _said(page: Any) -> Any:
    """What the last press did. The section's other status is the notes' own."""
    return _panel(page).get_by_role("status").first


def _notes(page: Any) -> Any:
    return _panel(page).get_by_role("textbox", name="Issue notes for the report")


def _place(page: Any) -> Any:
    """Which flagged element the reader is on, as the toolbar says it."""
    return page.get_by_role("group", name="Flagged elements", exact=True).get_by_role("status")


def _step(page: Any, name: str) -> Any:
    return page.get_by_role("button", name=name, exact=True)


async def _stored(db_path: Path, expected: list[tuple[str, str | None, str]]) -> None:
    """Wait for a save that nothing on screen waits for."""
    for _ in range(60):
        if _reviews(db_path) == expected:
            return
        await asyncio.sleep(0.05)
    assert _reviews(db_path) == expected


async def _press(page: Any, button: Any) -> None:
    """Press a button of the review. Right after an answer has moved on, a
    press is ignored for a quarter of a second (ElementReview says why)."""
    await page.wait_for_timeout(300)
    await button.click()


async def test_review_by_keyboard_alone(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """One press of Enter for each element (the developer's choice, 2026-12-23).

    It replaced a dialog: open it, choose, save, then find Next element.
    """
    base, scan_id = live_server
    db_path = seeded_db[0]
    page_id = seed(db_path, scan_id, CAPTURE, RULE, FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    # The review is in "Manual review", closed until opened (2026-11-27):
    # open it by keyboard too.
    section = manual_review_header(page)
    await _tab_to(page, section)
    await page.keyboard.press("Enter")
    await expect(section).to_have_attribute("aria-expanded", "true")

    question, notes, said = _question(page), _notes(page), _said(page)
    confirm, repeat = _answer(page, YES), _answer(page, REPEAT)

    # That a press moves on is said before anyone presses one (the
    # developer's request, 2026-12-23), on screen and to a screen reader.
    moves_on = "Choose an answer to save it and move to the next element."
    await expect(question.get_by_text(moves_on, exact=True)).to_be_visible()
    await expect(question).to_have_accessible_description(moves_on)

    # The question, its three answers, then the notes: read and reached in the
    # order a person needs them (SC 2.4.3 Focus Order, Level A).
    assert await question.get_by_role("button").all_inner_texts() == [YES, REPEAT, NO]
    for control in (confirm, repeat, _answer(page, NO), notes):
        await page.keyboard.press("Tab")
        await expect(control).to_be_focused()

    # The notes start as a suggestion from the scan, and say so.
    await expect(notes).to_have_value(SUGGESTED)
    await expect(notes).to_have_accessible_description("Axcess wrote this. You can change it.")

    # Write over the suggestion, then one press: saved, and on the next one.
    await page.keyboard.press("ControlOrMeta+a")
    await page.keyboard.type("The first button has no accessible name.")
    for _ in range(3):
        await page.keyboard.press("Shift+Tab")
    await expect(confirm).to_be_focused()
    await confirm.evaluate(
        """button => {
            window.__shown = [];
            new MutationObserver(() => window.__shown.push([
                button.getAttribute('aria-current'),
                button.querySelector('svg').classList.contains('lucide-check'),
            ])).observe(button, { attributes: true, attributeFilter: ['aria-current'] });
        }"""
    )
    await page.keyboard.press("Enter")
    await expect(said).to_have_text("Saved element 1 as confirmed. 1 checked, 1 to check.")
    await expect(_place(page)).to_contain_text("Flagged element 2 of 2")
    assert _reviews(db_path) == [("#one", "report", "The first button has no accessible name.")]
    # The pressed answer showed that it took, with a check mark and not by
    # colour alone (SC 1.4.1 Use of Color, Level A), until the next element
    # opened, which has no answer yet.
    assert await page.evaluate("window.__shown") == [["true", True], [None, False]]

    # Focus stays on the answer. The words over it say that this is the last
    # element: a press saves, and there is nowhere further to go.
    await expect(confirm).to_be_focused()
    await expect(question).to_have_accessible_description(
        "Choose an answer to save it. This is the last element."
    )
    await expect(notes).to_have_value(SUGGESTED)
    await page.wait_for_timeout(300)
    await page.keyboard.press("Tab")
    await expect(repeat).to_be_focused()
    await page.keyboard.press("Enter")
    await expect(said).to_have_text("Saved element 2 as a repeat. All 2 checked.")
    await expect(_place(page)).to_contain_text("Flagged element 2 of 2")
    await expect(repeat).to_be_focused()
    await expect(repeat).to_have_attribute("aria-current", "true")
    # Nobody wrote the repeat's notes, so none are stored as a person's.
    assert _reviews(db_path)[1] == ("#two", "repeat", "")

    # Stepping back shows the saved review; a suggestion never replaces it.
    await _step(page, "Previous element").click()
    await expect(said).to_have_text("")
    await expect(confirm).to_have_attribute("aria-current", "true")
    await expect(question.locator("[aria-current]")).to_have_count(1)
    await expect(notes).to_have_value("The first button has no accessible name.")
    await expect(notes).to_have_accessible_description("You can change this. It saves by itself.")
    # Another answer takes its place, and the notes stay.
    await _press(page, repeat)
    await expect(_place(page)).to_contain_text("Flagged element 2 of 2")
    assert _reviews(db_path)[0] == (
        "#one",
        "repeat",
        "The first button has no accessible name.",
    )


async def test_no_and_the_status_not_a_problem_are_one_fact(
    live_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    new_page: Any,
    choose_option: Callable[[Any, str, str], Awaitable[None]],
) -> None:
    """The developer's rule (2026-12-23): nothing marked "not a problem" goes in
    a report, wherever it was marked. So the two places that say it agree, also
    in the few seconds in which a list would not be loaded again."""
    base, scan_id = live_server
    db_path = seeded_db[0]
    seed(db_path, scan_id, CAPTURE, RULE, FINDINGS)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("UPDATE scans SET axe_pages_scanned = 2 WHERE id = ?", (scan_id,))
        conn.commit()
        rows = "SELECT id FROM page_a11y_findings WHERE rule_id = ? ORDER BY id"
        one, two = (int(row[0]) for row in conn.execute(rows, (RULE,)))
    finally:
        conn.close()

    page = await new_page(viewport={"width": 1280, "height": 900})

    async def give_a_reason(dialog: Any) -> None:
        await dialog.accept("It has a name.")

    async def open_from_the_list(finding: int) -> None:
        name = re.compile(rf"opens in the page inspector, occurrence {finding}$")
        await page.get_by_role("link", name=name).click()
        await page.wait_for_url("**/inspect?**")
        await open_manual_review(page)

    async def status_shows(finding: int, status: str) -> None:
        box = page.get_by_role("combobox", name=f"Status for occurrence {finding}", exact=True)
        # On screen, not in the page code: that holds every option.
        await expect(box).to_have_text(status, use_inner_text=True)

    page.on("dialog", give_a_reason)
    await page.goto(f"{base}/app/scans/{scan_id}/a11y?wcag_sc=4.1.2", wait_until="networkidle")
    await page.evaluate("window.__sameDocument = true")
    await status_shows(one, "New")

    # The answer sets the status. It counts as checked, and the notes Axcess
    # suggested are not stored: they say what is wrong with it.
    await open_from_the_list(one)
    await _answer(page, NO).click()
    await expect(_said(page)).to_have_text("Saved as not a problem. 1 checked.")
    assert await _header_words(manual_review_header(page)) == "Manual review 1 checked"
    assert _reviews(db_path) == [("#one", "not_a_problem", "")]
    await page.go_back()
    await page.wait_for_url("**/a11y?**")
    await status_shows(one, "Not a problem (false positive)")
    await status_shows(two, "New")

    # The status sets the answer.
    await choose_option(page, f"Status for occurrence {two}", "false_positive")
    await status_shows(two, "Not a problem (false positive)")
    await open_from_the_list(two)
    await expect(_answer(page, NO)).to_have_attribute("aria-current", "true")
    assert await _header_words(manual_review_header(page)) == "Manual review 1 checked"

    # Taking the answer away gives back the status from before it.
    await _press(page, _panel(page).get_by_role("button", name="Clear answer"))
    await expect(_said(page)).to_have_text("Answer cleared. 1 to check.")
    await page.go_back()
    await page.wait_for_url("**/a11y?**")
    await status_shows(two, "New")
    await status_shows(one, "Not a problem (false positive)")
    assert await page.evaluate("window.__sameDocument") is True


async def test_a_double_press_or_a_held_enter_is_one_answer(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """A press also moves on, so a second one that nobody meant would answer
    for an element nobody has seen."""
    base, scan_id = live_server
    db_path = seeded_db[0]
    page_id = seed(db_path, scan_id, THREE, RULE, THREE_FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await open_manual_review(page)
    confirm = _answer(page, YES)

    await confirm.dblclick()
    await expect(_place(page)).to_contain_text("Flagged element 2 of 3")
    await page.wait_for_timeout(700)
    await expect(_place(page)).to_contain_text("Flagged element 2 of 3")
    assert [row[0] for row in _reviews(db_path)] == ["#one"]

    # Held for longer than an answer shows and the next press is ignored.
    await confirm.focus()
    for _ in range(12):
        await page.keyboard.down("Enter")
        await page.wait_for_timeout(100)
    await page.keyboard.up("Enter")
    await expect(_place(page)).to_contain_text("Flagged element 3 of 3")
    assert [row[0] for row in _reviews(db_path)] == ["#one", "#two"]


async def test_next_element_right_after_an_answer_skips_none(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Someone used to pressing Next element presses it before the answer has
    moved on: they are on the next one, not the one after it."""
    base, scan_id = live_server
    page_id = seed(seeded_db[0], scan_id, THREE, RULE, THREE_FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await open_manual_review(page)
    following = await _step(page, "Next element").element_handle()
    await _answer(page, YES).evaluate("(el, next) => { el.click(); next.click(); }", following)
    await page.wait_for_timeout(1000)
    await expect(_place(page)).to_contain_text("Flagged element 2 of 3")
    assert _reviews(seeded_db[0]) == [("#one", "report", SUGGESTED)]


async def test_undo_puts_back_the_answer_and_keeps_the_typed_notes(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """What makes one press safe (SC 3.3.4 Error Prevention, Level AA)."""
    base, scan_id = live_server
    db_path = seeded_db[0]
    page_id = seed(db_path, scan_id, CAPTURE, RULE, FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await open_manual_review(page)
    panel, notes, said, confirm = _panel(page), _notes(page), _said(page), _answer(page, YES)
    undo = panel.get_by_role("button", name="Undo answer", exact=True)
    clear = panel.get_by_role("button", name="Clear answer", exact=True)
    await expect(undo).to_have_count(0)
    await expect(clear).to_have_count(0)

    await notes.fill("My own words.")
    await confirm.click()
    await expect(_place(page)).to_contain_text("Flagged element 2 of 2")
    await _press(page, undo)
    # Back on the element, with nothing the reviewer typed lost.
    await expect(_place(page)).to_contain_text("Flagged element 1 of 2")
    await expect(said).to_have_text("Answer undone. 2 to check.")
    await expect(notes).to_have_value("My own words.")
    await expect(confirm).to_be_focused()
    await expect(_question(page).locator("[aria-current]")).to_have_count(0)
    await expect(undo).to_have_count(0)
    assert _reviews(db_path) == [("#one", None, "My own words.")]

    # An older answer is taken away on its own element. Only one of the two
    # buttons shows for one element: one job, one control.
    await _press(page, confirm)
    await expect(_place(page)).to_contain_text("Flagged element 2 of 2")
    await expect(clear).to_have_count(0)
    await _step(page, "Previous element").click()
    await expect(undo).to_have_count(0)
    await _press(page, clear)
    await expect(said).to_have_text("Answer cleared. 2 to check.")
    await expect(clear).to_have_count(0)
    await expect(confirm).to_be_focused()
    assert _reviews(db_path) == [("#one", None, "My own words.")]

    # That can be undone too.
    await _press(page, undo)
    await expect(said).to_have_text("Answer undone. 1 checked, 1 to check.")
    await expect(confirm).to_have_attribute("aria-current", "true")
    assert _reviews(db_path) == [("#one", "report", "My own words.")]


async def test_notes_save_by_themselves(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """No "Save notes" button to find (the developer's request, 2026-12-23)."""
    base, scan_id = live_server
    db_path = seeded_db[0]
    page_id = seed(db_path, scan_id, CAPTURE, RULE, FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await open_manual_review(page)
    panel, notes = _panel(page), _notes(page)
    said = panel.get_by_role("status").nth(1)
    assert await panel.get_by_role("button").all_inner_texts() == [YES, REPEAT, NO]

    # A moment after the last key, while the reader is still in the box.
    await notes.fill("My own words.")
    await expect(notes).to_have_accessible_description("Saved.")
    await expect(notes).to_be_focused()
    assert _reviews(db_path) == [("#one", None, "My own words.")]
    # A screen reader hears it once, on leaving the box, not at every pause.
    await expect(said).to_have_text("")
    await page.keyboard.press("Tab")
    await expect(said).to_have_text("Notes: Saved.")

    # And at once on leaving. What may not be in a report is taken out, and
    # that is said, where the reader can see and hear it.
    await notes.fill("Ask pat@example.org about this button.")
    await page.keyboard.press("Tab")
    taken_out = "Saved. An email address, phone number or sign-in token was taken out."
    await expect(said).to_have_text(f"Notes: {taken_out}")
    await expect(notes).to_have_accessible_description(taken_out)
    await expect(notes).not_to_have_value(re.compile("example"))
    [(target, decision, stored)] = _reviews(db_path)
    assert (target, decision) == ("#one", None) and "example.org" not in stored

    # The element is still the same one, and still to check: notes are not an
    # answer. They are there after leaving the page.
    await expect(_place(page)).to_contain_text("Flagged element 1 of 2")
    assert await _header_words(manual_review_header(page)) == "Manual review 2 to check"
    await page.reload(wait_until="networkidle")
    await open_manual_review(page)
    await expect(notes).to_have_value(stored)

    # Stepping away right after the last key loses nothing.
    await notes.fill("Written just before leaving.")
    await _step(page, "Next element").click()
    await expect(notes).to_have_value(SUGGESTED)
    await _step(page, "Previous element").click()
    await expect(notes).to_have_value("Written just before leaving.")
    await _stored(db_path, [("#one", None, "Written just before leaving.")])


@pytest.mark.parametrize(
    ("more_above", "scrolled"),
    [
        pytest.param("two", 0, id="comes-and-goes"),
        # The page cannot scroll up any further to make up for what is gone,
        pytest.param("one", 0, id="goes-at-the-top"),
        # or only part of the way,
        pytest.param("one", 40, id="goes-near-the-top"),
        # or the browser scrolls by itself.
        pytest.param("one", 300, id="goes-off-the-screen"),
    ],
)
async def test_the_answers_stay_under_the_pointer(
    live_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    new_page: Any,
    more_above: str,
    scrolled: int,
) -> None:
    """A note and a saved AI suggestion are over the section for some elements
    only. The answers moved with them, and the next press closed the section
    or landed on another button."""
    base, scan_id = live_server
    names = ("one", "two", "three")
    away = ' style="position:absolute;left:-9999px"'
    buttons = {
        name: f'<button id="{name}"{away if name == more_above else ""}>{name}</button>'
        for name in names
    }
    capture = f"<!doctype html><html><body>{'<p>Text.</p>'.join(buttons.values())}</body></html>"
    findings = [(f"#{name}", snippet) for name, snippet in buttons.items()]
    page_id = seed(seeded_db[0], scan_id, capture, RULE, findings)
    _suggest(seeded_db[0], f"#{more_above}")
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)

    async def late(route: Any) -> None:
        await asyncio.sleep(0.2)
        await route.continue_()

    # The suggestion comes when its element is already on screen.
    await page.route("**/occurrences/**/suggestion", late)
    await open_manual_review(page)
    await page.evaluate("y => window.scrollTo(0, y)", scrolled)
    confirm = _answer(page, YES)
    box = await confirm.bounding_box()
    assert box is not None
    await page.mouse.move(box["x"] + 60, box["y"] + 22)
    await confirm.evaluate(
        """el => {
            const { top } = el.getBoundingClientRect();
            window.__moved = [];
            const look = () => {
                const by = el.getBoundingClientRect().top - top;
                if (Math.abs(by) > 1) window.__moved.push(by);
                requestAnimationFrame(look);
            };
            look();
        }"""
    )
    assistant = page.get_by_role("button", name="AI analysis assistant", exact=True)
    for step, name in enumerate(names, start=1):
        await expect(_place(page)).to_contain_text(f"Flagged element {step} of 3")
        await expect(assistant).to_have_count(int(name == more_above))
        noted = await box_note(page).evaluate("el => el.offsetHeight > 0")
        assert noted == (name == more_above), name
        await page.wait_for_timeout(300)
        await page.mouse.down()
        await page.mouse.up()
    await expect(_said(page)).to_have_text("Saved element 3 as confirmed. All 3 checked.")
    assert await page.evaluate("window.__moved") == []
    assert len(_reviews(seeded_db[0])) == 3


async def test_the_answers_let_go_when_the_reader_scrolls(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Right after an answer the page is held in place, but not against them."""
    base, scan_id = live_server
    page_id = seed(seeded_db[0], scan_id, THREE, RULE, THREE_FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await open_manual_review(page)
    await _press(page, _answer(page, YES))
    await expect(_place(page)).to_contain_text("Flagged element 2 of 3")
    await page.mouse.wheel(0, 150)
    await page.wait_for_function("scrollY > 0")
    # The notes box draws the section again, which is when it would be held.
    await _notes(page).fill("Typed right after scrolling.")
    await page.wait_for_timeout(300)
    assert await page.evaluate("scrollY") == 150


@pytest.mark.parametrize("width", [1280, 1024])
async def test_the_section_keeps_its_height_from_one_answer_to_the_next(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any, width: int
) -> None:
    """The saved page is right under it, and moves with it. At 1280 px a hint
    of two lines, for one element and not the next, moved it at every answer."""
    base, scan_id = live_server
    page_id = seed(seeded_db[0], scan_id, THREE, RULE, THREE_FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await page.set_viewport_size({"width": width, "height": 800})
    await open_manual_review(page)
    await _panel(page).evaluate(
        """panel => {
            window.__heights = [panel.offsetHeight];
            new ResizeObserver(() => {
                if (window.__heights.at(-1) !== panel.offsetHeight) {
                    window.__heights.push(panel.offsetHeight);
                }
            }).observe(panel);
        }"""
    )
    for step, answer in enumerate((YES, REPEAT, NO), start=1):
        await expect(_place(page)).to_contain_text(f"Flagged element {step} of 3")
        await _press(page, _answer(page, answer))
    await expect(_said(page)).to_have_text("Saved element 3 as not a problem. All 3 checked.")
    heights = await page.evaluate("window.__heights")
    assert max(heights) - min(heights) <= 2, heights


async def test_a_save_that_fails_keeps_the_element_and_the_notes(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    base, scan_id = live_server
    db_path = seeded_db[0]
    page_id = seed(db_path, scan_id, CAPTURE, RULE, FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await open_manual_review(page)
    notes, said, confirm = _notes(page), _said(page), _answer(page, YES)

    waits = [2.5]

    async def fail(route: Any) -> None:
        await asyncio.sleep(waits.pop() if waits else 0)
        await route.abort()

    await page.route("**/review", fail)
    await notes.fill("Keep these words.")
    await confirm.click()
    # A save that takes long says that it is running, then why it failed.
    await expect(said).to_have_text("Saving…")
    await expect(said).to_have_text(
        "Axcess could not save your answer. The Axcess server did not respond. "
        "Check that it is still running. Try again."
    )
    # Nothing is chosen, nothing moved on, and nothing typed is lost.
    await expect(_question(page).locator("[aria-current]")).to_have_count(0)
    await expect(_place(page)).to_contain_text("Flagged element 1 of 2")
    await expect(notes).to_have_value("Keep these words.")
    await expect(confirm).to_be_focused()
    assert _reviews(db_path) == []

    # Notes that could not be saved say so at the box, and stay in it.
    await notes.press("End")
    await page.keyboard.type(" All of them.")
    failed = (
        "Axcess could not save your notes. The Axcess server did not respond. "
        "Check that it is still running."
    )
    await expect(notes).to_have_accessible_description(failed)
    await expect(_panel(page).get_by_role("status").nth(1)).to_have_text(failed)
    await expect(notes).to_have_value("Keep these words. All of them.")

    await page.unroute("**/review")
    await _press(page, confirm)
    await expect(_place(page)).to_contain_text("Flagged element 2 of 2")
    assert _reviews(db_path) == [("#one", "report", "Keep these words. All of them.")]


async def test_review_passes_axe_and_fits_narrow_screens(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    base, scan_id = live_server
    page_id = seed(seeded_db[0], scan_id, THREE, RULE, THREE_FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await open_manual_review(page)
    panel = _panel(page)
    group = '[aria-label="The flagged element you are on"]'
    violations = await _axe(page, group)
    assert not violations, _render_violations(violations)

    # What each answer means for the Excel files is its hint, in words.
    for name, means in (
        (YES, "The Excel files list only these, with their issue notes."),
        (REPEAT, "The Excel files leave it out."),
        (NO, "The Excel files leave it out."),
    ):
        await expect(_answer(page, name)).to_have_accessible_description(
            re.compile(re.escape(means) + "$")
        )

    # With every control there is: an answer, its undo, the rest as repeats.
    await _answer(page, YES).click()
    await expect(_place(page)).to_contain_text("Flagged element 2 of 3")
    await expect(panel.get_by_role("button", name="Undo answer")).to_be_visible()
    await expect(panel.get_by_role("button", name="Mark all 2 left as repeats")).to_be_visible()
    violations = await _axe(page, group)
    assert not violations, _render_violations(violations)
    # And on an element that has its answer, filled in.
    await _step(page, "Previous element").click()
    await expect(_answer(page, YES)).to_have_attribute("aria-current", "true")
    await expect(panel.get_by_role("button", name="Clear answer")).to_be_visible()
    violations = await _axe(page, group)
    assert not violations, _render_violations(violations)

    # On a laptop the notes are beside the question. One above the other, the
    # section was 157 px taller and pushed the saved page down.
    beside = await _question(page).bounding_box()
    box = await _notes(page).bounding_box()
    assert beside and box and box["x"] >= beside["x"] + beside["width"]

    await page.set_viewport_size({"width": 320, "height": 640})
    assert await page.evaluate("document.documentElement.scrollWidth") <= 320
    # Each control is a 44 px target, and none lies over another when the
    # lines wrap (SC 2.5.5 Target Size (Enhanced), Level AAA).
    problems = await panel.evaluate(
        """group => {
            const all = [...group.querySelectorAll('button, textarea')]
                .filter(el => el.offsetParent);
            const at = el => el.getBoundingClientRect();
            const name = el => el.textContent.trim().slice(0, 30) || el.tagName;
            const small = all.filter(el => at(el).width < 43.5 || at(el).height < 43.5).map(name);
            const over = all.flatMap((one, i) => all.slice(i + 1).filter(two => {
                const [a, b] = [at(one), at(two)];
                return Math.min(a.right, b.right) - Math.max(a.left, b.left) > 0.5
                    && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 0.5;
            }).map(two => `${name(one)} / ${name(two)}`));
            return [...small, ...over];
        }"""
    )
    assert problems == []


def _header_words(header: Any) -> Any:
    """The header's name as a screen reader gets it, on one line."""
    return header.evaluate("el => el.textContent.replace(/\\s+/g, ' ').replace(' ,', ',').trim()")


async def test_the_header_counts_what_is_checked_and_what_is_left(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The developer's request, 2026-12-22: "this many checked, this many to
    check", on the section's header, so it shows while the section is closed."""
    base, scan_id = live_server
    page_id = seed(seeded_db[0], scan_id, THREE, RULE, THREE_FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    header = manual_review_header(page)
    await expect(header).to_have_attribute("aria-expanded", "false")
    # Nothing checked: only what is left, not "0 checked".
    assert await _header_words(header) == "Manual review 3 to check"

    # Every answer counts as checked, and the last one leaves nothing.
    await header.click()
    await _answer(page, YES).click()
    await expect(header).to_contain_text("1 checked")
    assert await _header_words(header) == "Manual review 1 checked, 2 to check"
    await expect(_place(page)).to_contain_text("Flagged element 2 of 3")
    await _press(page, _answer(page, REPEAT))
    await expect(header).to_contain_text("2 checked")
    assert await _header_words(header) == "Manual review 2 checked, 1 to check"
    await expect(_place(page)).to_contain_text("Flagged element 3 of 3")
    await _press(page, _answer(page, NO))
    await expect(header).to_contain_text("All 3 checked")
    assert await _header_words(header) == "Manual review All 3 checked"

    # At 320 px the counts go under the title; nothing is cut or scrolls.
    await page.set_viewport_size({"width": 320, "height": 640})
    assert await page.evaluate("document.documentElement.scrollWidth") <= 320
    violations = await _axe(page, "h2:has(#inspect-review-button)")
    assert not violations, _render_violations(violations)


async def test_inspector_still_outlines_when_reviews_cannot_be_read(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """A database whose review table is out of date still shows the elements.

    This is the failure a reviewer hit: 0032 applied, 0033 not, so the page
    evidence failed and the inspector said the issue had no element to mark.
    """
    base, scan_id = live_server
    db_path = seeded_db[0]
    page_id = seed(db_path, scan_id, CAPTURE, RULE, FINDINGS)
    conn = sqlite3.connect(db_path)
    conn.execute("DROP TABLE occurrence_reviews")
    conn.commit()
    conn.close()

    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await expect(page.get_by_text("Flagged element 1 of 2")).to_be_visible()
    await expect(page.get_by_text("This issue has no element to mark")).to_have_count(0)


def _seed_finding(
    db_path: Path,
    scan_id: int,
    capture: str,
    *,
    rule: str,
    target: str,
    snippet: str,
    summary: str,
    state: tuple[str, str, str] | None = None,
) -> int:
    """One rule-check occurrence with the check's own sentence, as axe stores it.

    ``state`` is ``(state_key, control label, saved document)`` for an
    occurrence found only after clicking that control.
    """
    conn = sqlite3.connect(db_path)
    try:
        page_id = conn.execute(
            "SELECT id FROM pages WHERE scan_id = ? ORDER BY id LIMIT 1", (scan_id,)
        ).fetchone()[0]
        conn.execute(
            "UPDATE pages SET rendered_html = ? WHERE id = ?",
            (gzip.compress(capture.encode()), page_id),
        )
        key = label = None
        if state:
            key, label, dom = state
            conn.execute(
                "INSERT INTO page_dom_states (page_id, scan_id, state_key, revealed_by, "
                "path_labels, encoding, dom) VALUES (?, ?, ?, ?, ?, 'gzip', ?)",
                (page_id, scan_id, key, label, f'["{label}"]', gzip.compress(dom.encode())),
            )
        conn.execute(
            "INSERT INTO page_a11y_findings (page_id, scan_id, pipeline, rule_id, wcag_sc, "
            "wcag_level, impact, help, target_selector, failure_summary, html_snippet, "
            "target_hash, revealed_by, revealed_state_key) "
            "VALUES (?, ?, 'axe', ?, '1.4.3', 'AA', 'serious', 'Rule help', ?, ?, ?, ?, ?, ?)",
            (page_id, scan_id, rule, target, summary, snippet, f"suggest-{rule}", label, key),
        )
        conn.commit()
        return int(page_id)
    finally:
        conn.close()


async def _suggestion(new_page: Any, base: str, scan_id: int, page_id: int, rule: str) -> str:
    page = await open_inspector(new_page, base, scan_id, page_id, rule)
    await open_manual_review(page)
    notes = _notes(page)
    await expect(notes).not_to_have_value("")
    value: str = await notes.input_value()
    await page.context.close()
    return value


async def test_suggested_notes_say_the_problem_the_place_and_the_numbers(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """One kind of fact on each line, in plain words (the developer's request,
    2026-12-23), not the rule check's own sentence with "<p> element" in it."""
    base, scan_id = live_server
    page_id = _seed_finding(
        seeded_db[0],
        scan_id,
        '<!doctype html><html><body><p id="low">Low text</p></body></html>',
        rule="color-contrast",
        target="#low",
        snippet='<p id="low">Low text</p>',
        summary=(
            "Fix any of the following:\n  Element has insufficient color contrast of 2.81 "
            "(foreground color: #555555, background color: #000000, font size: 13.2pt "
            "(17.6px), font weight: normal). Expected contrast ratio of 4.5:1"
        ),
    )
    assert await _suggestion(new_page, base, scan_id, page_id, "color-contrast") == (
        "Text does not stand out enough from its background.\n"
        "Where: “Low text” (paragraph).\n"
        "Contrast is 2.81:1. It needs at least 4.5:1. Text #555555 on #000000."
    )


async def test_suggested_notes_end_with_the_click_that_shows_it(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """For an element found after a click, the last line says how to see it."""
    base, scan_id = live_server
    dom = (
        '<!doctype html><html><body><div id="acc" tabindex="0" aria-expanded="true">'
        "Bonus Points</div></body></html>"
    )
    page_id = _seed_finding(
        seeded_db[0],
        scan_id,
        "<!doctype html><html><body><p>Before clicking.</p></body></html>",
        rule="aria-allowed-attr",
        target="#acc",
        snippet='<div id="acc" tabindex="0" aria-expanded="true">',
        summary='Fix all of the following:\n  ARIA attribute is not allowed: aria-expanded="true"',
        state=("click:bonus", "Bonus Points", dom),
    )
    assert await _suggestion(new_page, base, scan_id, page_id, "aria-allowed-attr") == (
        "Element has an ARIA attribute its role does not support.\n"
        "Where: “Bonus Points” (text).\n"
        'Not allowed here: aria-expanded="true".\n'
        "To see it, click “Bonus Points”."
    )


async def test_suggested_notes_leave_out_axes_other_ways_to_fix(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """ "Fix any of the following" lists other ways to fix it, not the problem.

    A link with no name fails every way a link can get one; listing them all,
    or taking "Element has no title attribute" as the problem, misleads.
    """
    base, scan_id = live_server
    page_id = _seed_finding(
        seeded_db[0],
        scan_id,
        '<!doctype html><html><body><a id="x" href="/next"></a></body></html>',
        rule="link-name",
        target="#x",
        snippet='<a id="x" href="/next"></a>',
        summary="\n".join(
            [
                "Fix all of the following:",
                "  Element is in tab order and does not have accessible text",
                "",
                "Fix any of the following:",
                "  Element does not have text that is visible to screen readers",
                "  aria-label attribute does not exist or is empty",
                "  Element has no title attribute",
            ]
        ),
    )
    assert await _suggestion(new_page, base, scan_id, page_id, "link-name") == (
        "Links have no name for screen readers.\nWhere: a link with no text."
    )


async def test_mark_all_left_as_repeats_in_one_press(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Confirm the first, step through the rest, mark them all as repeats; undo."""
    base, scan_id = live_server
    db_path = seeded_db[0]
    page_id = seed(db_path, scan_id, THREE, RULE, THREE_FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await open_manual_review(page)
    panel, notes, said, confirm = _panel(page), _notes(page), _said(page), _answer(page, YES)
    bulk = panel.get_by_role("button", name=re.compile(r"^Mark .* left as"))
    undo = panel.get_by_role("button", name="Undo 2 repeats", exact=True)

    # Nothing confirmed in this issue yet: a repeat would be a repeat of
    # nothing, so the bulk button is not offered.
    await expect(confirm).to_be_visible()
    await expect(bulk).to_have_count(0)

    # Confirm the first element; then the other two can be marked.
    await notes.fill("No name on the button.")
    await confirm.click()
    await expect(_place(page)).to_contain_text("Flagged element 2 of 3")
    await expect(bulk).to_have_text("Mark all 2 left as repeats")
    await expect(bulk).to_have_accessible_description(
        "Every flagged element in this page state with no answer yet becomes a repeat. "
        "Elements already answered are not changed."
    )

    # Notes on the second, typed right before, with no answer: they must
    # survive. By keyboard: one press, said in words, focus on its undo.
    await notes.fill("Looked at it.")
    await page.keyboard.press("Shift+Tab")
    await expect(bulk).to_be_focused()
    await page.wait_for_timeout(300)
    await page.keyboard.press("Enter")
    await expect(undo).to_be_focused()
    await expect(said).to_have_text("2 elements marked as repeats. All 3 checked.")
    await expect(_answer(page, REPEAT)).to_have_attribute("aria-current", "true")
    assert _reviews(db_path) == [
        ("#one", "report", "No name on the button."),
        ("#two", "repeat", "Looked at it."),
        ("#three", "repeat", ""),
    ]

    # Undo puts exactly those back, notes kept, and focus returns.
    await page.wait_for_timeout(300)
    await page.keyboard.press("Enter")
    await expect(said).to_have_text(
        "2 elements set back to not checked yet. 1 checked, 2 to check."
    )
    await expect(bulk).to_be_focused()
    assert _reviews(db_path) == [
        ("#one", "report", "No name on the button."),
        ("#two", None, "Looked at it."),
        ("#three", None, ""),
    ]

    # Only the last thing done can be undone: an answer given after the bulk
    # one ends its undo, so that undo can never take the answer back.
    await page.wait_for_timeout(300)
    await page.keyboard.press("Enter")
    await expect(undo).to_be_focused()
    await _press(page, confirm)
    await expect(panel.get_by_role("button", name="Undo answer")).to_be_visible()
    await expect(undo).to_have_count(0)
    assert _reviews(db_path)[1:] == [("#two", "report", "Looked at it."), ("#three", "repeat", "")]


async def test_the_last_one_left_is_marked_from_another_element(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """On the last one itself, "Yes, but a repeat" is the same thing, so only
    that is offered there."""
    base, scan_id = live_server
    db_path = seeded_db[0]
    page_id = seed(db_path, scan_id, CAPTURE, RULE, FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await open_manual_review(page)
    panel = _panel(page)
    bulk = panel.get_by_role("button", name="Mark the last one left as a repeat", exact=True)

    await _answer(page, YES).click()
    await expect(_place(page)).to_contain_text("Flagged element 2 of 2")
    await expect(panel.get_by_role("button", name="Undo answer")).to_be_visible()
    await expect(bulk).to_have_count(0)

    await _step(page, "Previous element").click()
    await _press(page, bulk)
    await expect(_said(page)).to_have_text("1 element marked as a repeat. All 2 checked.")
    await expect(panel.get_by_role("button", name="Undo 1 repeat", exact=True)).to_be_focused()
    assert _reviews(db_path) == [("#one", "report", SUGGESTED), ("#two", "repeat", "")]
