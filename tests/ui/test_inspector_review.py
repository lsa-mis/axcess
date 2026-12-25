"""A person's review in the page inspector, and the drawers it is in.

"Manual review" is one of the drawers above the page. In it is one question
about the flagged element on screen, "Is this a real problem?", with three
answers: "Yes, confirm it", "No, not a problem" and "Yes, but a repeat of…",
which lists the confirmed problems to choose from. One press saves the answer
and the issue notes, shows for a moment that it did, and opens the next element
to check (in the next page state too: test_inspector_across_states). "Undo
answer" takes the last one back. The notes save by themselves; leaving the page
asks first only when they could not be saved.

No two elements here are of one kind (each has a class of its own), so a "yes"
is about one element. What it can include, which problem a repeat is of, and
titles are in test_inspector_repeats.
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

from audit.db.schema import connect
from audit.occurrence_reviews import set_status

from ._dialogs import give_a_reason
from ._inspector_case import box_note, open_inspector, open_manual_review, seed
from .test_accessibility_axe import _AXE_TAGS, _AXE_TEXT, _render_violations
from .test_fix_suggestions import GOOD_ANSWER

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect

RULE = "review-case"
ONE, TWO, THIRD = (
    f'<button id="{name}" class="{name}"></button>' for name in ("one", "two", "three")
)
CAPTURE = (
    f"<!doctype html><html><body><main>{ONE}<p>Some text between.</p>{TWO}</main></body></html>"
)
FINDINGS = [("#one", ONE), ("#two", TWO)]
THREE = CAPTURE.replace("</main>", f"<p>B</p>{THIRD}</main>")
THREE_FINDINGS = [*FINDINGS, ("#three", THIRD)]
# What Axcess suggests for each of them.
SUGGESTED = "Edge case.\nWhere: a button with no text.\nedge."
YES, NO = "Yes, confirm it", "No, not a problem"
# It opens the list of confirmed problems. Once one is chosen, its name says it.
REPEAT = "Yes, but a repeat of…"
# What a button with no text is called until a person gives the problem a title.
NO_WORDS = "“Button”"
NO_SERVER = "The Axcess server did not respond. Check that it is still running."
# The Manual review button's name while notes on this page could not be saved.
# Chromium puts a space around the hidden comma (the button lays out its parts
# as flex items), which a screen reader does not say.
NOT_SAVED = re.compile(r"^Manual review\s*, Not saved yet\s*$")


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


def _drawer_button(page: Any, name: str) -> Any:
    """One of the Analysis bar's drawer buttons, by the start of its name."""
    bar = page.get_by_role("group", name="Issue and element details", exact=True)
    return bar.get_by_role("button", name=re.compile(rf"^{re.escape(name)}"))


def _panel(page: Any) -> Any:
    return page.get_by_role("group", name="The flagged element you are on")


def _question(page: Any) -> Any:
    return _panel(page).get_by_role("group", name="Is this a real problem?")


def _answer(page: Any, name: str) -> Any:
    return _question(page).get_by_role("button", name=name, exact=True)


def _repeat(page: Any) -> Any:
    """The third answer, whatever problem its name says.

    It says if its list is open. Each problem in that is the whole answer too.
    """
    answers = _question(page).get_by_role("button", name=re.compile("^Yes, but a repeat"))
    return answers.and_(page.locator("[aria-expanded]"))


def _problem(page: Any, name: str) -> Any:
    """One confirmed problem in that answer's open list, by the start of its name."""
    listed = _question(page).get_by_role("listitem")
    whole = re.compile(rf"^Yes, but a repeat of {re.escape(name)}")
    return listed.get_by_role("button", name=whole)


def _counts(page: Any) -> Any:
    """How many are checked and how many are left, beside the question."""
    return _question(page).locator("p + span")


# What tells a reader that something can be pressed, on it or on a part of it:
# an outline, a fill, a shadow or an underline.
LOOKS_PRESSABLE = """part => [part, ...part.querySelectorAll("*")].some(one => {
    const look = getComputedStyle(one);
    return look.borderTopWidth !== "0px" || look.backgroundColor !== "rgba(0, 0, 0, 0)"
        || look.boxShadow !== "none" || look.textDecorationLine !== "none";
})"""


def _said(page: Any) -> Any:
    """What the last press did, or what the element is answered as.

    The section's other statuses are for a screen reader only: the element just
    opened, its title, and the notes (``_notes_said``).
    """
    return _panel(page).get_by_role("status").first


def _notes_said(page: Any) -> Any:
    return _panel(page).get_by_role("status").last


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


async def _mark_as_repeat(page: Any, problem: str) -> None:
    """Answer "Yes, but a repeat of" that problem, with the pointer."""
    await _press(page, _repeat(page))
    await _problem(page, problem).click()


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
    # The review is the "Manual review" drawer, closed until opened: open it
    # by keyboard too.
    drawer = _drawer_button(page, "Manual review")
    await _tab_to(page, drawer)
    await page.keyboard.press("Enter")
    await expect(drawer).to_have_attribute("aria-expanded", "true")
    await expect(drawer).to_have_accessible_name("Manual review")

    question, notes, said = _question(page), _notes(page), _said(page)
    confirm, repeat = _answer(page, YES), _repeat(page)

    # That a press moves on is said before anyone presses one (the
    # developer's request, 2026-12-23), on screen and to a screen reader.
    moves_on = "Choose an answer to save it and move to the next element to check."
    await expect(question.get_by_text(moves_on, exact=True)).to_be_visible()
    await expect(question).to_have_accessible_description(moves_on)

    # The question, its three answers, then the notes: read and reached in the
    # order a person needs them (SC 2.4.3 Focus Order, Level A), after the
    # drawer button that is left in the row. Nothing here is like another, so
    # there is no tick box to include more.
    assert await question.get_by_role("button").all_inner_texts() == [YES, NO, REPEAT]
    await expect(question.get_by_role("checkbox")).to_have_count(0)
    for control in (
        _drawer_button(page, "Element information"),
        confirm,
        _answer(page, NO),
        repeat,
        notes,
    ):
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
    # Named by its own words, until a person gives it a title.
    await expect(said).to_have_text(f"Saved element 1 as {NO_WORDS}. 1 checked, 1 to check.")
    await expect(_place(page)).to_contain_text("Flagged element 2 of 2")
    assert _reviews(db_path) == [("#one", "report", "The first button has no accessible name.")]
    # The pressed answer showed that it took, with a check mark and not by
    # colour alone (SC 1.4.1 Use of Color, Level A), until the next element
    # opened, which has no answer yet.
    assert await page.evaluate("window.__shown") == [["true", True], [None, False]]

    # Focus stays on the answer. The words over it no longer promise another
    # element: this is the last one to check.
    await expect(confirm).to_be_focused()
    await expect(question).to_have_accessible_description("Choose an answer to save it.")
    await expect(notes).to_have_value(SUGGESTED)
    await page.wait_for_timeout(300)
    # A repeat says of which problem: Down opens the list on the first one.
    for control in (_answer(page, NO), repeat):
        await page.keyboard.press("Tab")
        await expect(control).to_be_focused()
    await page.keyboard.press("ArrowDown")
    await expect(_problem(page, NO_WORDS)).to_be_focused()
    await page.keyboard.press("Enter")
    await expect(said).to_have_text(f"Saved element 2 as a repeat of {NO_WORDS}. All 2 checked.")
    await expect(_place(page)).to_contain_text("Flagged element 2 of 2")
    await expect(repeat).to_be_focused()
    await expect(repeat).to_have_attribute("aria-current", "true")
    # Nobody wrote the repeat's notes, so none are stored as a person's.
    assert _reviews(db_path)[1] == ("#two", "repeat", "")

    # Stepping back shows the saved review; a suggestion never replaces it.
    await _step(page, "Previous element").click()
    await expect(said).to_have_text(f"Element 1, checked: {NO_WORDS} and 1 repeat.")
    await expect(confirm).to_have_attribute("aria-current", "true")
    await expect(question.locator("[aria-current]")).to_have_count(1)
    await expect(notes).to_have_value("The first button has no accessible name.")
    await expect(notes).to_have_accessible_description("You can change this. It saves by itself.")
    # Another answer takes its place, and the notes stay. A repeat of what is no
    # problem is none, so the other one is to check again, and comes up next.
    await _press(page, _answer(page, NO))
    await expect(said).to_have_text(
        "Saved element 1 as not a problem. Its 1 repeat is back to check. 1 checked, 1 to check."
    )
    await expect(_place(page)).to_contain_text("Flagged element 2 of 2")
    assert _reviews(db_path) == [
        ("#one", "not_a_problem", "The first button has no accessible name."),
        ("#two", None, ""),
    ]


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

    async def open_from_the_list(finding: int) -> None:
        name = re.compile(rf"opens in the page inspector, occurrence {finding}$")
        await page.get_by_role("link", name=name).click()
        await page.wait_for_url("**/inspect?**")
        await open_manual_review(page)

    async def status_shows(finding: int, status: str) -> None:
        box = page.get_by_role("combobox", name=f"Status for occurrence {finding}", exact=True)
        # On screen, not in the page code: that holds every option.
        await expect(box).to_have_text(status, use_inner_text=True)

    await page.goto(f"{base}/app/scans/{scan_id}/a11y?wcag_sc=4.1.2", wait_until="networkidle")
    await page.evaluate("window.__sameDocument = true")
    await status_shows(one, "New")

    # The answer sets the status. It counts as checked, and the notes Axcess
    # suggested are not stored: they say what is wrong with it.
    await open_from_the_list(one)
    await _answer(page, NO).click()
    await expect(_said(page)).to_have_text("Saved as not a problem. 1 checked.")
    await expect(_counts(page)).to_have_text("1 checked")
    assert _reviews(db_path) == [("#one", "not_a_problem", "")]
    await page.go_back()
    await page.wait_for_url("**/a11y?**")
    await status_shows(one, "Not a problem (false positive)")
    await status_shows(two, "New")

    # The status sets the answer.
    await choose_option(page, f"Status for occurrence {two}", "false_positive")
    await give_a_reason(page, "It has a name.")
    await status_shows(two, "Not a problem (false positive)")
    await open_from_the_list(two)
    await expect(_answer(page, NO)).to_have_attribute("aria-current", "true")
    await expect(_counts(page)).to_have_text("1 checked")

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


async def test_undo_takes_back_axcess_words_and_leaves_the_readers(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Confirming stores the notes Axcess suggested. An undo takes those back,
    but not what the reader has written since."""
    base, scan_id = live_server
    db_path = seeded_db[0]
    page_id = seed(db_path, scan_id, CAPTURE, RULE, FINDINGS[:1])
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await open_manual_review(page)
    notes, confirm = _notes(page), _answer(page, YES)
    undo = _panel(page).get_by_role("button", name="Undo answer", exact=True)

    # A letter typed and taken out again leaves the suggestion a suggestion.
    await notes.press("End")
    await page.keyboard.type("x")
    await page.keyboard.press("Backspace")
    await page.wait_for_timeout(1300)
    assert _reviews(db_path) == []

    await confirm.click()
    await _stored(db_path, [("#one", "report", SUGGESTED)])
    await _press(page, undo)
    await expect(confirm).not_to_have_attribute("aria-current", "true")
    await expect(notes).to_have_value(SUGGESTED)
    assert _reviews(db_path) == [("#one", None, "")]

    await _press(page, confirm)
    await expect(undo).to_be_visible()
    await notes.fill("My own words.")
    await expect(notes).to_have_accessible_description("Saved.")
    assert _reviews(db_path) == [("#one", "report", "My own words.")]
    await _press(page, undo)
    await expect(confirm).not_to_have_attribute("aria-current", "true")
    await expect(notes).to_have_value("My own words.")
    assert _reviews(db_path) == [("#one", None, "My own words.")]


async def test_words_typed_while_an_answer_is_being_saved_are_kept(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """They are newer than the ones the answer stores, and saving them must not
    take the answer back. The reader is still writing, so nothing moves on."""
    base, scan_id = live_server
    db_path = seeded_db[0]
    page_id = seed(db_path, scan_id, CAPTURE, RULE, FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await open_manual_review(page)
    notes, confirm = _notes(page), _answer(page, YES)

    async def slow_answers(route: Any) -> None:
        if "decision" in json.loads(route.request.post_data):
            await asyncio.sleep(1.6)
        await route.continue_()

    await page.route("**/review", slow_answers)
    await confirm.click()
    await notes.evaluate("(box) => { box.focus(); box.selectionStart = box.value.length; }")
    await page.keyboard.type(" Its icon too.")
    await _stored(db_path, [("#one", "report", f"{SUGGESTED} Its icon too.")])
    await expect(notes).to_have_value(f"{SUGGESTED} Its icon too.")
    await expect(confirm).to_have_attribute("aria-current", "true")
    await expect(_counts(page)).to_have_text("1 checked, 1 to check")
    await expect(_place(page)).to_contain_text("Flagged element 1 of 2")

    await _press(page, _panel(page).get_by_role("button", name="Undo answer", exact=True))
    await _stored(db_path, [("#one", None, f"{SUGGESTED} Its icon too.")])


async def test_undo_gives_each_result_on_an_element_its_own_answer_back(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Two results on one element are reviewed as one. A person had set the
    status of the second in a list, and the first is still to check."""
    base, scan_id = live_server
    db_path = seeded_db[0]
    page_id = seed(db_path, scan_id, CAPTURE, RULE, [FINDINGS[0], FINDINGS[0]])
    conn = connect(db_path)
    try:
        [second] = conn.execute("SELECT MAX(id) FROM page_a11y_findings").fetchone()
        table, no = "page_a11y_findings", "false_positive"
        set_status(conn, table=table, finding_ids=[second], status=no, rationale="It has a name.")  # type: ignore[arg-type]
        status = f"SELECT status FROM {table} WHERE id = {second}"  # noqa: S608
        page = await open_inspector(new_page, base, scan_id, page_id, RULE)
        await open_manual_review(page)
        confirm = _answer(page, YES)
        await expect(_counts(page)).to_have_text("1 to check")
        await expect(_question(page).locator("[aria-current]")).to_have_count(0)

        await confirm.click()
        await expect(_counts(page)).to_have_text("1 checked")
        await _stored(db_path, [("#one", "report", SUGGESTED)] * 2)
        assert conn.execute(status).fetchone()[0] == "new"
        await _press(page, _panel(page).get_by_role("button", name="Undo answer", exact=True))
        await _stored(db_path, [("#one", None, ""), ("#one", "not_a_problem", "")])
        await expect(_counts(page)).to_have_text("1 to check")
        assert conn.execute(status).fetchone()[0] == no
    finally:
        conn.close()


async def test_notes_save_by_themselves(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """No "Save notes" button to find (the developer's request, 2026-12-23)."""
    base, scan_id = live_server
    db_path = seeded_db[0]
    page_id = seed(db_path, scan_id, CAPTURE, RULE, FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await open_manual_review(page)
    notes, said = _notes(page), _notes_said(page)
    assert await _panel(page).get_by_role("button").all_inner_texts() == [YES, NO, REPEAT]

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
    await expect(_counts(page)).to_have_text("2 to check")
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
    # Nor does going to the answers, and then stepping on without one.
    await notes.fill("Written before looking at the answers.")
    await page.keyboard.press("Shift+Tab")
    await expect(_repeat(page)).to_be_focused()
    await _step(page, "Next element").click()
    await _stored(db_path, [("#one", None, "Written before looking at the answers.")])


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
        name: f'<button id="{name}" class="{name}"{away * (name == more_above)}>{name}</button>'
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
    await expect(_said(page)).to_have_text("Saved element 3 as “three”. All 3 checked.")
    assert await page.evaluate("window.__moved") == []
    assert len(_reviews(seeded_db[0])) == 3


async def test_a_saved_suggestion_asks_about_the_ai_setup_once(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Only the desktop app has an AI setup to ask about; this server answers
    404. The page hid and showed the saved suggestion without end, asking again
    each time (2026-12-23)."""
    base, scan_id = live_server
    page_id = seed(seeded_db[0], scan_id, CAPTURE, RULE, FINDINGS)
    _suggest(seeded_db[0], "#one")
    page = await new_page()
    asked: list[str] = []
    page.on("request", lambda one: asked.append(one.url) if "/api/ai/plan" in one.url else None)
    await page.goto(f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect?issue=axe:{RULE}")
    assistant = _drawer_button(page, "AI analysis assistant")
    await assistant.wait_for()
    await page.wait_for_timeout(500)
    await expect(assistant).to_have_count(1)
    assert len(asked) <= 2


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


@pytest.mark.parametrize("pressed", ["Element information", "Manual review"])
async def test_closing_the_section_right_after_an_answer_leaves_no_gap(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any, pressed: str
) -> None:
    """The answer that is held in place is gone with its section. The page made
    room for it at the top, over 500 px of nothing (2026-12-23)."""
    base, scan_id = live_server
    page_id = seed(seeded_db[0], scan_id, THREE, RULE, THREE_FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await open_manual_review(page)
    heading = page.get_by_role("heading", level=1)
    before = await heading.bounding_box()
    await _answer(page, YES).click()
    await expect(_place(page)).to_contain_text("Flagged element 2 of 3")
    await _drawer_button(page, pressed).click()
    await expect(_panel(page)).to_be_hidden()
    await page.wait_for_timeout(300)
    assert await heading.bounding_box() == before


async def test_the_room_an_answer_made_goes_once_the_reader_is_past_it(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The first element has a note above the section, and the second has none, so
    the page makes up for it at its top. That was still there after the section
    was closed (2026-12-23). It cannot go at once: everything would move up, also
    the button that closed it."""
    base, scan_id = live_server
    away = ONE.replace(">", ' style="position:absolute;left:-9999px">', 1)
    findings = [("#one", away), *THREE_FINDINGS[1:]]
    page_id = seed(seeded_db[0], scan_id, THREE.replace(ONE, away), RULE, findings)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    # The answers are in view, so that a press on one scrolls nothing.
    await page.set_viewport_size({"width": 1280, "height": 720})
    await open_manual_review(page)
    await expect(box_note(page)).to_be_visible()
    top = "document.querySelector('h1').getBoundingClientRect().top + scrollY"
    before = await page.evaluate(top)
    await _press(page, _answer(page, YES))
    await expect(_place(page)).to_contain_text("Flagged element 2 of 3")
    await expect(box_note(page)).to_be_hidden()
    assert await page.evaluate(top) > before + 10

    close = _drawer_button(page, "Manual review")
    at = await close.bounding_box()
    await close.click()
    await expect(_panel(page)).to_be_hidden()
    await page.wait_for_timeout(300)
    assert await close.bounding_box() == at
    # Down past it, and back to the top: the page starts where it did.
    await page.mouse.wheel(0, 400)
    await page.wait_for_function(f"before => Math.abs({top} - before) < 1", arg=before)
    assert await page.evaluate("scrollY") > 0
    await page.mouse.wheel(0, -1000)
    await page.wait_for_function("scrollY === 0")
    assert await page.evaluate(top) == pytest.approx(before, abs=1)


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
    await _press(page, _answer(page, YES))
    await expect(_place(page)).to_contain_text("Flagged element 2 of 3")
    await _mark_as_repeat(page, NO_WORDS)
    await expect(_place(page)).to_contain_text("Flagged element 3 of 3")
    await _press(page, _answer(page, NO))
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
    await expect(said).to_have_text(f"Axcess could not save your answer. {NO_SERVER} Try again.")
    # Nothing is chosen, nothing moved on, and nothing typed is lost.
    await expect(_question(page).locator("[aria-current]")).to_have_count(0)
    await expect(_place(page)).to_contain_text("Flagged element 1 of 2")
    await expect(notes).to_have_value("Keep these words.")
    await expect(confirm).to_be_focused()
    assert _reviews(db_path) == []

    # Notes that could not be saved say so at the box, and stay in it. The
    # drawer's button says so too, for a reader who opens another drawer.
    drawer = _drawer_button(page, "Manual review")
    failed = f"Axcess could not save your notes. {NO_SERVER}"
    for typed in ("Keep these words.", "Keep these words. All of them."):
        await expect(notes).to_have_accessible_description(failed)
        await expect(_notes_said(page)).to_have_text(failed)
        await expect(notes).to_have_value(typed)
        await expect(drawer).to_have_accessible_name(NOT_SAVED)
        if typed == "Keep these words.":
            # Typing on is a new try, a moment after the last key.
            await notes.press("End")
            await page.keyboard.type(" All of them.")
            await expect(drawer).to_have_accessible_name("Manual review")
    violations = await _axe(page, "#inspect-panel-page")
    assert not violations, _render_violations(violations)
    await _drawer_button(page, "Element information").click()
    await expect(_panel(page)).to_be_hidden()
    await expect(drawer).to_have_accessible_name(NOT_SAVED)
    await drawer.click()
    await expect(notes).to_have_value("Keep these words. All of them.")

    # A button to try again, only while there is something to try.
    again = _panel(page).get_by_role("button", name="Save notes again", exact=True)
    await again.click()
    await expect(again).to_be_visible()
    await page.unroute("**/review")
    await again.click()
    await expect(again).to_have_count(0)
    await expect(drawer).to_have_accessible_name("Manual review")
    assert _reviews(db_path) == [("#one", None, "Keep these words. All of them.")]

    # An answer saves the notes with it.
    await _press(page, confirm)
    await expect(_place(page)).to_contain_text("Flagged element 2 of 2")
    assert _reviews(db_path) == [("#one", "report", "Keep these words. All of them.")]


async def test_leaving_asks_only_when_notes_could_not_be_saved(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Notes save by themselves, so leaving asks nothing: a link pressed right
    after the last key waits for the save. When Axcess could not save them, the
    dialog says which element's they are. It is modal, starts on "Stay on this
    page", and Escape stays. A new view of the same page is not leaving it.
    """
    base, scan_id = live_server
    db_path = seeded_db[0]
    page_id = seed(db_path, scan_id, CAPTURE, RULE, FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    inspector_url = page.url
    await open_manual_review(page)
    notes = _notes(page)
    crumbs = page.get_by_role("navigation", name="Breadcrumb")
    reports = crumbs.get_by_role("link", name="Reports", exact=True)
    dialog = page.get_by_role("dialog", name="Leave without saving your notes?")
    inspector = re.compile(rf"/scans/{scan_id}/pages/{page_id}/inspect")

    await notes.fill("Typed right before leaving.")
    await reports.click()
    await expect(page.get_by_role("heading", level=1, name="Reports")).to_be_visible()
    await expect(dialog).to_have_count(0)
    assert _reviews(db_path) == [("#one", None, "Typed right before leaving.")]

    await page.goto(inspector_url, wait_until="networkidle")
    await open_manual_review(page)
    await _step(page, "Next element").click()
    await page.route("**/review", lambda route: route.abort())
    await notes.fill("Not saved anywhere.")
    await reports.click()
    await expect(dialog).to_be_visible()
    await expect(dialog).to_have_accessible_description(
        "Your issue notes for element 2 are not saved yet. If you leave, they are lost. "
        "To keep them, stay on this page."
    )
    stay = dialog.get_by_role("button", name="Stay on this page")
    await expect(stay).to_be_focused()
    violations = await _axe(page, "dialog[open]")
    assert not violations, _render_violations(violations)
    await page.keyboard.press("Escape")
    await expect(dialog).to_be_hidden()
    await expect(page).to_have_url(inspector)
    await expect(notes).to_have_value("Not saved anywhere.")

    # HTML view is another view of this page, not leaving it.
    await page.get_by_role("link", name="HTML view", exact=True).click()
    await expect(page).to_have_url(re.compile(r"view=dom"))
    await expect(_drawer_button(page, "Manual review")).to_have_accessible_name(NOT_SAVED)
    await expect(notes).to_have_value("Not saved anywhere.")
    await expect(dialog).to_be_hidden()
    await page.get_by_role("link", name="Page view", exact=True).click()

    # Leave without saving: the notes are gone, and what was stored stays.
    await reports.click()
    await dialog.get_by_role("button", name="Leave without saving").click()
    await expect(page.get_by_role("heading", level=1, name="Reports")).to_be_visible()
    assert _reviews(db_path) == [("#one", None, "Typed right before leaving.")]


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
        (NO, "The Excel files leave it out."),
        (REPEAT, "The LSA audit report counts it with the problem that it repeats."),
    ):
        await expect(_answer(page, name)).to_have_accessible_description(
            re.compile(re.escape(means) + "$")
        )

    # With what can be done about an answer. The tick box, the open list and the
    # title's field have the same checks in test_inspector_repeats.
    await _answer(page, YES).click()
    await expect(_place(page)).to_contain_text("Flagged element 2 of 3")
    await expect(panel.get_by_role("button", name="Undo answer")).to_be_visible()
    await expect(panel.get_by_role("button", name="Change title")).to_be_visible()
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


async def test_drawers_open_one_at_a_time_and_are_remembered(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The Analysis bar is a row of drawer buttons (2026-12-15).

    Each is a disclosure button; pressing one opens its drawer under the row
    and closes the other, pressing it again closes it, and the drawer left
    open is open again on the next visit. Scan evidence names the check
    once, then lists the occurrences as "Occurrence 1 of 2", "Occurrence 2
    of 2", in a real list.
    """
    base, scan_id = live_server
    page_id = seed(seeded_db[0], scan_id, CAPTURE, RULE, FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    bar = page.get_by_role("group", name="Issue and element details", exact=True)
    await expect(bar.get_by_role("button")).to_have_text(
        [
            "Issue guidance",
            re.compile(r"^Scan evidence 2 occurrences$"),
            "Manual review",
            "Element information",
        ]
    )
    for button in await bar.get_by_role("button").all():
        await expect(button).to_have_attribute("aria-expanded", "false")

    evidence = _drawer_button(page, "Scan evidence")
    element = _drawer_button(page, "Element information")
    evidence_panel = page.locator("#inspect-evidence-panel")
    await evidence.click()
    await expect(evidence).to_have_attribute("aria-expanded", "true")
    await expect(evidence).to_have_attribute("aria-controls", "inspect-evidence-panel")
    await expect(evidence_panel).to_be_visible()
    # A heading of its own for screen readers, then the check named once.
    await expect(
        evidence_panel.get_by_role("heading", name="Scan evidence", level=2)
    ).to_have_count(1)
    await expect(evidence_panel.get_by_role("heading", level=3)).to_have_count(1)
    await expect(evidence_panel.get_by_role("heading", level=3)).to_contain_text(f"({RULE})")
    occurrences = evidence_panel.get_by_role("list").get_by_role("listitem")
    await expect(occurrences).to_have_count(2)
    await expect(occurrences.nth(0)).to_contain_text("Occurrence 1 of 2")
    await expect(occurrences.nth(0)).to_contain_text(ONE)
    await expect(occurrences.nth(1)).to_contain_text("Occurrence 2 of 2")

    # One at a time: opening another closes it, and it stays in the page.
    await element.click()
    await expect(element).to_have_attribute("aria-expanded", "true")
    await expect(evidence).to_have_attribute("aria-expanded", "false")
    await expect(evidence_panel).to_be_hidden()
    await expect(evidence_panel).to_have_count(1)
    # Pressed again, it closes: every drawer can be closed.
    await element.click()
    await expect(element).to_have_attribute("aria-expanded", "false")
    await expect(page.locator("#inspect-element-panel")).to_be_hidden()

    # The drawer left open is open again on the next visit.
    await evidence.click()
    await page.reload(wait_until="networkidle")
    await expect(evidence).to_have_attribute("aria-expanded", "true")
    await expect(evidence_panel).to_be_visible()
    violations = await _axe(page, "#inspect-panel-page")
    assert not violations, _render_violations(violations)


async def test_settings_choose_the_drawer_that_is_open_first(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Settings can name one drawer to open on every page (2026-12-23).

    It starts as "Last one used", which the test above covers. With Manual
    review chosen, a page opens with it, whatever was open before. Another
    drawer the reader opens stays open from one element to the next. Changed
    in Search, over the inspector, the choice shows at once.
    """
    base, scan_id = live_server
    page_id = seed(seeded_db[0], scan_id, CAPTURE, RULE, FINDINGS)
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/settings", wait_until="networkidle")
    first = page.get_by_role("radiogroup", name="Open first in the page inspector")
    await expect(first.get_by_role("radio", name="Last one used")).to_be_checked()
    await first.get_by_role("radio", name="Manual review").check()

    await page.goto(
        f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect?issue=axe:{RULE}",
        wait_until="networkidle",
    )
    review = _drawer_button(page, "Manual review")
    element = _drawer_button(page, "Element information")
    await expect(review).to_have_attribute("aria-expanded", "true")
    await expect(_question(page)).to_be_visible()

    await element.click()
    await _step(page, "Next element").click()
    await expect(_place(page)).to_contain_text("Flagged element 2 of 2")
    await expect(element).to_have_attribute("aria-expanded", "true")
    await page.reload(wait_until="networkidle")
    await expect(review).to_have_attribute("aria-expanded", "true")
    await expect(element).to_have_attribute("aria-expanded", "false")

    await (
        page.get_by_role("complementary", name="Primary")
        .get_by_role("button", name="Search everything (Cmd+K)", exact=True)
        .click()
    )
    search = page.get_by_role("dialog", name="Search everything")
    await search.get_by_role("textbox", name="Search").fill("open first")
    label = "Open first in the page inspector"
    await search.get_by_role("option", name=re.compile(f"^{label}: Scan evidence")).click()
    await expect(search.get_by_role("status")).to_have_text(f"{label} is now Scan evidence.")
    await page.keyboard.press("Escape")
    await expect(_drawer_button(page, "Scan evidence")).to_have_attribute("aria-expanded", "true")
    await expect(review).to_have_attribute("aria-expanded", "false")


async def test_scan_evidence_shows_all_occurrences_on_request(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Scan evidence lists three occurrences, then "Show all 5 occurrences"
    lists the rest, moves focus to the first one it showed, and is gone
    (2026-12-15)."""
    base, scan_id = live_server
    ids = ["one", "two", "three", "four", "five"]
    capture = (
        "<!doctype html><html><body><main>"
        + "".join(f'<button id="{i}"></button>' for i in ids)
        + "</main></body></html>"
    )
    findings = [(f"#{i}", f'<button id="{i}"></button>') for i in ids]
    page_id = seed(seeded_db[0], scan_id, capture, RULE, findings)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await _drawer_button(page, "Scan evidence").click()
    drawer = page.locator("#inspect-evidence-panel")
    entries = drawer.get_by_role("listitem")
    await expect(entries).to_have_count(3)
    await expect(entries.first).to_contain_text("Occurrence 1 of 5")
    show_all = drawer.get_by_role("button", name="Show all 5 occurrences", exact=True)
    await _tab_to(page, show_all)
    await page.keyboard.press("Enter")
    await expect(entries).to_have_count(5)
    await expect(show_all).to_have_count(0)
    await expect(entries.nth(3)).to_be_focused()
    await expect(entries.nth(3)).to_contain_text("Occurrence 4 of 5")
    await expect(entries.nth(4)).to_contain_text("Occurrence 5 of 5")


async def test_header_and_view_notes(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The header says the page title, the page URL, then the issue type; the
    title is larger than the two lines under it but not bold. The notes on
    what each view shows are in the View bar, not in the view's panel
    (2026-12-15); HTML view has none while all is well (2026-12-18)."""
    base, scan_id = live_server
    page_id = seed(seeded_db[0], scan_id, CAPTURE, RULE, FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    header = page.locator("main header").first
    heading = header.get_by_role("heading", level=1)
    await expect(heading).to_contain_text("Page title:")
    url_line = header.locator("p", has_text="Page URL:")
    issue_line = header.locator("p", has_text="Issue type:")
    await expect(issue_line).to_be_visible()
    order = await header.evaluate(
        """el => [...el.querySelectorAll('h1, p')]
            .map(node => node.textContent.trim().split(':')[0])
            .filter(label => ['Page title', 'Page URL', 'Issue type'].includes(label))"""
    )
    assert order == ["Page title", "Page URL", "Issue type"], order
    size = "el => parseFloat(getComputedStyle(el).fontSize)"
    weight = "el => getComputedStyle(el).fontWeight"
    assert await url_line.evaluate(size) == await issue_line.evaluate(size)
    assert await heading.evaluate(size) > await url_line.evaluate(size)
    assert await heading.evaluate(weight) == await issue_line.evaluate(weight)

    # What the copy is, is in the "?" beside the views; the line that said it
    # too was removed at the developer's request (2026-12-17).
    await expect(page.get_by_text("A copy the scan saved.", exact=False)).to_have_count(0)
    await page.get_by_role("button", name="What do Page view and HTML view show").click()
    await expect(page.locator("[popover]:popover-open")).to_contain_text(
        "Both views show a copy of this page, not the live site."
    )
    await page.keyboard.press("Escape")
    box_notes = page.locator("#inspect-box-note")
    inside_panel = "el => document.getElementById('inspect-panel-page').contains(el)"
    assert not await box_notes.evaluate(inside_panel)
    # In the View bar: the same box as Page view and HTML view.
    views = page.get_by_role("navigation", name="How to view this page")
    same_box = await views.evaluate(
        """(nav, note) => {
            let box = nav.parentElement;
            while (box && !box.contains(note)) box = box.parentElement;
            return box !== null && !box.contains(document.getElementById('inspect-panel-page'));
        }""",
        await box_notes.element_handle(),
    )
    assert same_box

    # HTML view says nothing about its code while all is well: the line
    # naming it and the count of marked elements were removed at the
    # developer's request (2026-12-18); the count is in the stepper.
    await page.get_by_role("link", name="HTML view", exact=True).click()
    await expect(page.get_by_label("Page code (DOM)", exact=True)).to_be_attached()
    await expect(page.get_by_text("as the browser built it", exact=False)).to_have_count(0)
    await expect(page.get_by_text("marked in the code below", exact=False)).to_have_count(0)
    in_dom_panel = "el => document.getElementById('inspect-panel-dom').contains(el)"
    # HTML view's Previous / Next and Copy page code are in the bar too, where
    # Page view's stepper is, not above the code (2026-12-18).
    for name in ("Next element", "Copy page code"):
        control = page.get_by_role("button", name=name)
        await expect(control).to_be_visible()
        assert not await control.evaluate(in_dom_panel), name
        assert await views.evaluate(
            """(nav, control) => {
                let box = nav.parentElement;
                while (box && !box.contains(control)) box = box.parentElement;
                return box !== null && !box.contains(document.getElementById('inspect-panel-dom'));
            }""",
            await control.element_handle(),
        ), name


async def test_both_views_are_on_one_element(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Page view and HTML view are on the same flagged element (2026-12-18).

    HTML view opens on the element Page view is on, its Previous / Next move
    Page view too, and the drawer row is in both views, so Element
    information and Manual review are about the element the code shows, and
    a review goes on in either. Page view's copy stays
    laid out behind HTML view (so Element information can measure it), out
    of reach: no region, nothing to focus.
    """
    base, scan_id = live_server
    one, two = (ONE.replace("></", ">First</"), TWO.replace("></", ">Second</"))
    capture = CAPTURE.replace(ONE, one).replace(TWO, two)
    findings = [("#one", one), ("#two", two)]
    page_id = seed(seeded_db[0], scan_id, capture, RULE, findings)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    info = page.locator("#inspect-element-panel")
    await _drawer_button(page, "Element information").click()
    await page.get_by_role("button", name="Next element").click()
    await expect(info).to_contain_text("“Second”")

    await page.get_by_role("link", name="HTML view", exact=True).click()
    # The row in HTML view's card, not Page view's row before it is redrawn.
    bar = page.locator("#inspect-panel-dom").get_by_role(
        "group", name="Issue and element details", exact=True
    )
    await expect(bar.get_by_role("button")).to_have_text(
        [
            "Issue guidance",
            re.compile(r"^Scan evidence 2 occurrences$"),
            "Manual review",
            "Element information",
        ]
    )
    editor = page.get_by_label("Page code (DOM)", exact=True)
    await expect(editor).to_be_attached()
    line = "e => e.value.split('\\n')[e.value.slice(0, e.selectionStart).split('\\n').length - 1]"
    assert 'id="two"' in await editor.evaluate(line)
    await expect(info).to_contain_text("“Second”")
    # Measured in the copy behind, not as an element with no size.
    await expect(info).not_to_contain_text("0 pixels wide")
    await expect(page.get_by_role("region", name="Page view")).to_have_count(0)

    await page.get_by_role("button", name="Previous element").click()
    await expect(info).to_contain_text("“First”")
    await page.get_by_role("link", name="Page view", exact=True).click()
    await expect(info).to_contain_text("“First”")

    # The review is in both, about the same element. Typed notes are kept when
    # the view changes, and an answer moves both views on.
    await open_manual_review(page)
    await _notes(page).fill("Checked by hand")
    await page.get_by_role("link", name="HTML view", exact=True).click()
    await expect(_notes(page)).to_have_value("Checked by hand")
    await _press(page, _answer(page, YES))
    await expect(_place(page)).to_contain_text("Flagged element 2 of 2")
    await expect(_answer(page, YES)).to_be_focused()
    assert 'id="two"' in await editor.evaluate(line)
    await page.get_by_role("link", name="Page view", exact=True).click()
    await expect(_place(page)).to_contain_text("Flagged element 2 of 2")
    assert _reviews(seeded_db[0]) == [("#one", "report", "Checked by hand")]


async def test_the_question_counts_what_is_checked_and_what_is_left(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The developer's request, 2026-12-22: "this many checked, this many to
    check". Beside the question, not on the drawer's button: the five buttons
    just fit on one line in a 1366 px window, and still do."""
    base, scan_id = live_server
    page_id = seed(seeded_db[0], scan_id, THREE, RULE, THREE_FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await open_manual_review(page)
    counts = _counts(page)
    # They are words, not something to press (the developer's request,
    # 2026-12-23): in the question's own ink, not a link's blue, and with
    # nothing of what an answer under them has.
    ink = await _question(page).locator("p").first.evaluate("p => getComputedStyle(p).color")
    await expect(counts).to_have_css("color", ink)
    assert await _answer(page, YES).evaluate(LOOKS_PRESSABLE)
    # Nothing checked: only what is left, not "0 checked".
    await expect(counts).to_have_text("3 to check")
    assert not await counts.evaluate(LOOKS_PRESSABLE)

    # Every answer counts as checked, and the last one leaves nothing.
    await _answer(page, YES).click()
    await expect(counts).to_have_text("1 checked, 2 to check")
    assert not await counts.evaluate(LOOKS_PRESSABLE)
    await expect(_place(page)).to_contain_text("Flagged element 2 of 3")
    await _mark_as_repeat(page, NO_WORDS)
    await expect(counts).to_have_text("2 checked, 1 to check")
    await expect(_place(page)).to_contain_text("Flagged element 3 of 3")
    await _press(page, _answer(page, NO))
    await expect(counts).to_have_text("All 3 checked")
    assert not await counts.evaluate(LOOKS_PRESSABLE)
    await expect(_drawer_button(page, "Manual review")).to_have_accessible_name("Manual review")

    # At 320 px the counts go under the question; nothing is cut or scrolls.
    await page.set_viewport_size({"width": 320, "height": 640})
    assert await page.evaluate("document.documentElement.scrollWidth") <= 320
    violations = await _axe(page, "#inspect-review-panel")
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


async def test_suggested_notes_say_how_far_across_the_space_to_press_is(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The rule check measures a circle, not the free space on each side."""
    base, scan_id = live_server
    page_id = _seed_finding(
        seeded_db[0],
        scan_id,
        '<!doctype html><html><body><a id="x" href="/">x</a></body></html>',
        rule="target-size",
        target="#x",
        snippet='<a id="x" href="/">x</a>',
        summary=(
            "Fix any of the following:\n  Target has insufficient space to its closest "
            "neighbors. Safe clickable space has a diameter of 6px instead of at least 24px."
        ),
    )
    said = await _suggestion(new_page, base, scan_id, page_id, "target-size")
    assert said.endswith("\nThe space to press it safely is 6 pixels across. It needs at least 24.")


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
