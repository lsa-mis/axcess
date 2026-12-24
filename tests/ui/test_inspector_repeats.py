"""Repeats in the page inspector: which confirmed problem each one is the same as.

One issue type can hold several different problems (the developer's question,
2026-12-23). Here they are grey links and yellow ones, both hard to read. "If
yes, include 2 more with the same colors" takes the rest of one kind with the
first "yes", and rings them in the saved copy before anything is pressed. "Yes,
but a repeat of…" lists the confirmed problems, the likeliest first, also those
on other pages. Each has a title for the report. When a problem is taken back,
its repeats follow, and "Undo answer" puts back all that one press changed, but
nothing that was answered in another window since.

What the server decides (what is one kind, where repeats go) is in
tests/unit/test_repeat_groups.py. What the outlines look like, and pressing
them, is in test_inspector_outlines.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import re
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest

from audit.analyzer.forms.base import RULE_UNCLEAR
from audit.db.schema import connect
from audit.occurrence_reviews import KEEP, Decision, Keep, save_review, set_status

from ._inspector_case import (
    CONTRAST,
    GREY,
    LINKS,
    YELLOW,
    element_status,
    open_inspector,
    open_manual_review,
    rings_round,
    seed,
    seed_links,
)
from .test_accessibility_axe import _render_violations
from .test_inspector_needs_review_highlight import _seed as seed_images
from .test_inspector_review import (
    NO,
    NO_SERVER,
    NOT_SAVED,
    YES,
    _answer,
    _axe,
    _drawer_button,
    _mark_as_repeat,
    _notes,
    _panel,
    _press,
    _problem,
    _question,
    _repeat,
    _reviews,
    _said,
    _step,
)

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect

# The same page's links on a second page of the report.
MORE_LINKS = (("team", "Team", GREY), ("jobs", "Jobs", GREY))
NOT_LOADED = (
    "Axcess could not load the latest problems confirmed on other pages. "
    "To try again, close this list and open it again."
)


async def _open(
    new_page: Any, live_server: tuple[str, int], page_id: int, rule: str = CONTRAST
) -> Any:
    base, scan_id = live_server
    page = await open_inspector(new_page, base, scan_id, page_id, rule)
    await open_manual_review(page)
    return page


def _findings(conn: sqlite3.Connection, link: str) -> tuple[int, list[int]]:
    """A link's page, and its occurrences: one, or one for each fault it has."""
    rows = conn.execute(
        "SELECT page_id, id FROM page_a11y_findings WHERE target_selector = ? ORDER BY id",
        (f"#{link}",),
    ).fetchall()
    return int(rows[0][0]), [int(row[1]) for row in rows]


def _save(
    db_path: Path,
    link: str,
    decision: Decision | Keep | None,
    *,
    of: str = "",
    title: str | None = None,
    notes: str = "",
) -> None:
    """An answer, or notes, for the link with this id: from before the page is
    opened, or from another window."""
    conn = connect(db_path)
    try:
        page_id, finding_ids = _findings(conn, link)
        [scan_id] = conn.execute("SELECT scan_id FROM pages WHERE id = ?", (page_id,)).fetchone()
        problem = conn.execute(
            "SELECT r.id FROM occurrence_reviews r JOIN page_a11y_findings f "
            "ON f.id = r.a11y_finding_id WHERE f.target_selector = ?",
            (f"#{of}",),
        ).fetchone()
        save_review(
            conn,
            scan_id=scan_id,
            page_id=page_id,
            a11y_finding_ids=finding_ids,
            page_image_ids=[],
            decision=decision,
            notes=notes,
            title=title,
            repeat_of=problem[0] if problem else None,
        )
    finally:
        conn.close()


def _stored(db_path: Path) -> dict[str, str]:
    """What is stored for each link with an answer, by its id.

    A title stays with a problem that is taken back, for when it is confirmed
    again, and means nothing until then.
    """
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            """
            SELECT substr(f.target_selector, 2), r.decision,
                   CASE r.decision WHEN 'report' THEN r.title ELSE '' END,
                   substr(problem.target_selector, 2)
              FROM occurrence_reviews r
              JOIN page_a11y_findings f ON f.id = r.a11y_finding_id
              LEFT JOIN occurrence_reviews p ON p.id = r.repeat_of
              LEFT JOIN page_a11y_findings problem ON problem.id = p.a11y_finding_id
             WHERE r.decision IS NOT NULL
             ORDER BY f.id
            """
        ).fetchall()
    finally:
        conn.close()
    said = {"report": "confirmed", "repeat": "a repeat", "not_a_problem": "not a problem"}
    return {
        link: (f"repeats {of}" if of else said[decision]) + (f" as “{title}”" if title else "")
        for link, decision, title, of in rows
    }


def _seed_buttons(
    db_path: Path, scan_id: int, results: Sequence[tuple[str, str]], *, nth_page: int = 0
) -> int:
    """A page of buttons, and a result for each of these: a button's id, and its fault."""
    buttons = {name: f'<button id="{name}">{name.capitalize()}</button>' for name, _ in results}
    lines = "".join(f"<p>{button}</p>" for button in buttons.values())
    return seed(
        db_path,
        scan_id,
        f"<!doctype html><html><body><main>{lines}</main></body></html>",
        "fault-case",
        [(f"#{name}", buttons[name]) for name, _ in results],
        nth_page=nth_page,
        summaries=[fault for _, fault in results],
    )


def _no_in_a_list(db_path: Path, link: str, results: slice = slice(None)) -> None:
    """Set "Not a problem" for these results on a link, as a list of results does."""
    conn = connect(db_path)
    try:
        set_status(
            conn,
            table="page_a11y_findings",
            finding_ids=_findings(conn, link)[1][results],
            status="false_positive",
            rationale="It is on a dark picture.",
        )
    finally:
        conn.close()


def _choices(*problems: str) -> list[str]:
    """What these are in the open list, for a screen reader: each is the whole answer."""
    return [f"Yes, but a repeat of {problem}" for problem in problems]


async def _open_row(
    page: Any, live_server: tuple[str, int], path: str, rule: str, occurrence: int
) -> None:
    """Open the review from a list of results, by the row of one of this rule."""
    base, scan_id = live_server
    await page.goto(f"{base}/app/scans/{scan_id}/{path}", wait_until="networkidle")
    group = page.get_by_role("button", name=re.compile(rule))
    if await group.count() and await group.get_attribute("aria-expanded") != "true":
        await group.click()
    name = re.compile(rf"opens in the page inspector, occurrence {occurrence}$")
    await page.get_by_role("link", name=name).click()
    await open_manual_review(page)


def _undo(page: Any) -> Any:
    return _panel(page).get_by_role("button", name="Undo answer", exact=True)


def _clear(page: Any) -> Any:
    return _panel(page).get_by_role("button", name="Clear answer", exact=True)


def _rename(page: Any) -> Any:
    return _panel(page).get_by_role("button", name="Change title", exact=True)


def _title(page: Any) -> Any:
    return _panel(page).get_by_role("textbox", name="Title for the report")


def _title_said(page: Any) -> Any:
    """For a screen reader: that a title was saved, or why it was not."""
    return _panel(page).get_by_role("status").nth(2)


async def test_a_yes_includes_the_others_of_its_kind(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """One "yes" often settles the rest of a menu. What it will include is said
    and ringed before the press, one press takes it back, and it can be left out."""
    db_path = seeded_db[0]
    page = await _open(new_page, live_server, seed_links(db_path, seeded_db[2]))
    include = _question(page).get_by_role("checkbox")
    said, place = _said(page), element_status(page)

    # Of the four others, the two in the same grey. It says which ones, for a
    # person who cannot see the rings.
    await expect(include).to_have_accessible_name("If yes, include 2 more with the same colors")
    await expect(include).to_have_accessible_description("Elements 2 and 4")
    await expect(include).to_be_checked()
    await rings_round(page, "news", "contact")
    await _press(page, _answer(page, YES))
    await expect(said).to_have_text("Saved 3 elements as “Partners”. 3 checked, 2 to check.")
    assert _stored(db_path) == {
        "partners": "confirmed",
        "news": "repeats partners",
        "contact": "repeats partners",
    }
    # On to the next one to check, past the one that was included. A screen
    # reader hears what a "yes" would include there, in a status of its own.
    await expect(place).to_contain_text("Flagged element 3 of 5")
    await expect(include).to_have_accessible_name("If yes, include 1 more with the same colors")
    await expect(_panel(page).get_by_role("status").nth(1)).to_have_text(
        "Element 3, not checked yet. "
        "If yes, include 1 more with the same colors: element 5, ticked."
    )
    # That one is the only other one left. The line over the answers said that
    # they all move on to another one, and a "yes" would not (2026-12-23).
    await expect(_question(page)).to_have_accessible_description(
        "Choose an answer to save it. “No” moves to the next element to check."
    )

    await _press(page, _undo(page))
    await expect(said).to_have_text("Answer undone. 5 to check.")
    await expect(place).to_contain_text("Flagged element 1 of 5")
    assert _stored(db_path) == {}

    # Unticked, an answer is about one element. It stays as the reader left it.
    await include.uncheck()
    await rings_round(page)
    await _press(page, _answer(page, YES))
    await expect(said).to_have_text("Saved element 1 as “Partners”. 1 checked, 4 to check.")
    await expect(place).to_contain_text("Flagged element 2 of 5")
    await expect(include).to_have_accessible_name("If yes, include 1 more with the same colors")
    await expect(include).not_to_be_checked()
    assert _stored(db_path) == {"partners": "confirmed"}


async def test_no_is_about_one_element(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """That one is fine says nothing about the others, ticked or not."""
    db_path = seeded_db[0]
    page = await _open(new_page, live_server, seed_links(db_path, seeded_db[2]))
    await expect(_question(page).get_by_role("checkbox")).to_be_checked()
    await _press(page, _answer(page, NO))
    await expect(_said(page)).to_have_text(
        "Saved element 1 as not a problem. 1 checked, 4 to check."
    )
    await expect(element_status(page)).to_contain_text("Flagged element 2 of 5")
    assert _stored(db_path) == {"partners": "not a problem"}


async def test_an_included_element_keeps_its_notes_and_its_own_answer(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """One of the two others has notes, and the other got an answer from a list
    while this page was open. Neither is written over, and only what the press
    changed is counted, and undone. The answer from the list shows here from then
    on: this one was still "to check" (2026-12-23)."""
    db_path = seeded_db[0]
    page = await _open(new_page, live_server, seed_links(db_path, seeded_db[2]))
    notes = _notes(page)
    await _step(page, "Next element").click()
    await notes.fill("Written before anyone answered.")
    await expect(notes).to_have_accessible_description("Saved.")
    await _step(page, "Previous element").click()
    _no_in_a_list(db_path, "contact")

    await _press(page, _answer(page, YES))
    await expect(_said(page)).to_have_text("Saved 2 elements as “Partners”. 3 checked, 2 to check.")
    assert _stored(db_path) == {
        "partners": "confirmed",
        "news": "repeats partners",
        "contact": "not a problem",
    }
    assert ("#news", "repeat", "Written before anyone answered.") in _reviews(db_path)
    await _press(page, _undo(page))
    await expect(_said(page)).to_have_text("Answer undone. 1 checked, 4 to check.")
    assert _stored(db_path) == {"contact": "not a problem"}
    assert ("#news", None, "Written before anyone answered.") in _reviews(db_path)


async def test_an_answer_given_somewhere_else_meanwhile_shows_too(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The first one was confirmed in another window after this page was opened.
    The same answer here changes nothing that is stored, so nothing came back,
    and the page still showed it as not checked (2026-12-23). So do notes."""
    db_path = seeded_db[0]
    page = await _open(new_page, live_server, seed_links(db_path, seeded_db[2]))
    include = _question(page).get_by_role("checkbox")
    await include.uncheck()
    _save(db_path, "partners", "report")
    await _press(page, _answer(page, YES))
    await expect(_said(page)).to_have_text("Saved element 1 as “Partners”. 1 checked, 4 to check.")
    await expect(element_status(page)).to_contain_text("Flagged element 2 of 5")
    # An undo would take back what the other window said.
    await expect(_undo(page)).to_have_count(0)
    await _press(page, _repeat(page))
    await expect(_problem(page, "“Partners”")).to_be_visible()
    await page.keyboard.press("Escape")

    # On one that a "yes" here includes.
    _save(db_path, "contact", KEEP, notes="Written in the other window.")
    await include.check()
    await _press(page, _answer(page, YES))
    await expect(element_status(page)).to_contain_text("Flagged element 3 of 5")
    await _step(page, "Next element").click()
    await expect(_notes(page)).to_have_value("Written in the other window.")


async def test_an_undo_leaves_what_was_answered_somewhere_else_since(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """It gave each element the answer from before the press, also one that had a
    newer answer by then (2026-12-23). It says so, and shows the newer one."""
    db_path = seeded_db[0]
    page = await _open(new_page, live_server, seed_links(db_path, seeded_db[2]))
    said, place = _said(page), element_status(page)
    await _press(page, _answer(page, YES))
    await expect(said).to_have_text("Saved 3 elements as “Partners”. 3 checked, 2 to check.")
    _save(db_path, "news", "report", title="News in grey")
    _save(db_path, "contact", "not_a_problem")
    await _press(page, _undo(page))
    await expect(said).to_have_text(
        "Answer undone, except where there is a newer answer or status. 2 checked, 3 to check."
    )
    await expect(place).to_contain_text("Flagged element 1 of 5")
    assert _stored(db_path) == {
        "news": "confirmed as “News in grey”",
        "contact": "not a problem",
    }
    await _step(page, "Next element").click()
    await expect(said).to_have_text("Element 2, checked: “News in grey”.")

    # Nothing of the press is left to undo.
    await _step(page, "Next element").click()
    await _question(page).get_by_role("checkbox").uncheck()
    await _press(page, _answer(page, YES))
    await expect(place).to_contain_text("Flagged element 5 of 5")
    _save(db_path, "map", "not_a_problem")
    await _press(page, _undo(page))
    await expect(said).to_have_text(
        "Not undone: there is a newer answer or status. 3 checked, 2 to check."
    )
    await expect(place).to_contain_text("Flagged element 3 of 5")
    await expect(_answer(page, NO)).to_have_attribute("aria-current", "true")
    assert _stored(db_path)["map"] == "not a problem"


async def test_an_undo_leaves_a_newer_answer_that_says_the_same(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Another window took it back, confirmed it again, and gave it a repeat. It
    looked like the answer that was given here, so the undo took it back, and its
    repeat with it (2026-12-23)."""
    db_path = seeded_db[0]
    page = await _open(new_page, live_server, seed_links(db_path, seeded_db[2]))
    await _question(page).get_by_role("checkbox").uncheck()
    await _press(page, _answer(page, YES))
    await expect(element_status(page)).to_contain_text("Flagged element 2 of 5")
    for decision in (None, "report"):
        _save(db_path, "partners", decision)
    _save(db_path, "news", "repeat", of="partners")
    await _press(page, _undo(page))
    await expect(_said(page)).to_have_text(
        "Not undone: there is a newer answer or status. 2 checked, 3 to check."
    )
    await expect(element_status(page)).to_contain_text("Flagged element 1 of 5")
    await expect(_answer(page, YES)).to_have_attribute("aria-current", "true")
    assert _stored(db_path) == {"partners": "confirmed", "news": "repeats partners"}


async def test_the_list_has_what_another_window_confirmed_since(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """On this page too. The list had only the answers of this window and those
    from before the page was opened (2026-12-24)."""
    db_path = seeded_db[0]
    page = await _open(new_page, live_server, seed_links(db_path, seeded_db[2]))
    listed = _question(page).get_by_role("listitem")
    _save(db_path, "map", "report", title="Yellow links")
    await _press(page, _repeat(page))
    await expect(listed).to_have_text(_choices("“Yellow links”"))
    await page.keyboard.press("Escape")

    # And one that is not a problem any more is not in it.
    _save(db_path, "map", "not_a_problem")
    _save(db_path, "contact", "report")
    await _press(page, _repeat(page))
    await expect(listed).to_have_text(_choices("“Contact”"))
    await _problem(page, "“Contact”").click()
    await expect(_said(page)).to_have_text(
        "Saved 2 elements as repeats of “Contact”. 4 checked, 1 to check."
    )
    await expect(element_status(page)).to_contain_text("Flagged element 5 of 5")

    # Repeats can go to such a problem before the list is open.
    _save(db_path, "partners", "report")
    await _step(page, "Previous element").click()
    await _press(page, _answer(page, NO))
    await expect(_said(page)).to_have_text(
        "Saved element 4 as not a problem. Its 1 repeat went to “Partners”. 4 checked, 1 to check."
    )


async def test_the_list_has_what_another_window_did_on_other_pages(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Until the next answer here, it had the problems there were when the page
    was opened, under the titles they had then (2026-12-24)."""
    db_path, _, scan_id = seeded_db
    page_id = seed_links(db_path, scan_id)
    seed_links(db_path, scan_id, MORE_LINKS, nth_page=1)
    page = await _open(new_page, live_server, page_id)
    listed = _question(page).get_by_role("listitem")

    async def the_list_has(*problems: str) -> None:
        await _press(page, _repeat(page))
        names = [f"“{name}”, on /about" for name in problems]
        await expect(listed).to_have_text(_choices(*names))
        await page.keyboard.press("Escape")

    await the_list_has()
    _save(db_path, "team", "report", title="Grey links")
    _save(db_path, "jobs", "report")
    await the_list_has("Grey links", "Jobs")
    _save(db_path, "team", "report", title="Menu links")
    _save(db_path, "jobs", "not_a_problem")
    await the_list_has("Menu links")


async def test_the_keyboard_keeps_its_place_in_a_list_that_changes(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The open list can lose the problem that has the focus, when another window
    took it back. A browser then leaves the focus on the page itself."""
    db_path, _, scan_id = seeded_db
    page_id = seed_links(db_path, scan_id)
    seed_links(db_path, scan_id, MORE_LINKS, nth_page=1)
    for name in ("team", "jobs"):
        _save(db_path, name, "report")
    page = await _open(new_page, live_server, page_id)
    heard = asyncio.Event()

    async def wait(route: Any) -> None:
        await heard.wait()
        await route.continue_()

    await page.route(re.compile("/confirmed-problems"), wait)
    # The next one has the focus then, and the button when there is no other.
    for gone, next_place in (("team", _problem(page, "“Jobs”")), ("jobs", _repeat(page))):
        heard.clear()
        _save(db_path, gone, "not_a_problem")
        await _repeat(page).press("ArrowDown")
        await expect(_problem(page, f"“{gone.capitalize()}”")).to_be_focused()
        heard.set()
        await expect(next_place).to_be_focused()
        await page.keyboard.press("Escape")
        await expect(_repeat(page)).to_be_focused()


async def test_the_arrow_key_waits_for_a_list_that_is_still_loading(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Down arrow opens the list on its first choice. When that one was still on its
    way, the focus stayed on the button (2026-12-24)."""
    db_path, _, scan_id = seeded_db
    page_id = seed_links(db_path, scan_id)
    seed_links(db_path, scan_id, MORE_LINKS, nth_page=1)
    page = await _open(new_page, live_server, page_id)
    _save(db_path, "team", "report")
    heard = asyncio.Event()

    async def wait(route: Any) -> None:
        await heard.wait()
        await route.continue_()

    await page.route(re.compile("/confirmed-problems"), wait)
    repeat, choice = _repeat(page), _problem(page, "“Team”")
    await _press(page, repeat)
    # Pressed again while the list is open, and empty.
    await repeat.press("ArrowDown")
    await expect(choice).to_have_count(0)
    await expect(repeat).to_be_focused()
    heard.set()
    await expect(choice).to_be_focused()
    await page.keyboard.press("Escape")
    await expect(repeat).to_be_focused()

    # Closed before the choices came. The next press is not by arrow key.
    _save(db_path, "team", "not_a_problem")
    await _press(page, repeat)
    await expect(choice).to_have_count(0)
    await page.keyboard.press("Escape")
    _save(db_path, "team", "report")
    heard.clear()
    await repeat.press("ArrowDown")
    await page.keyboard.press("Escape")
    await _press(page, repeat)
    heard.set()
    await expect(choice).to_be_visible()
    await expect(repeat).to_be_focused()


async def test_an_older_alfa_link_finds_the_pages_problems(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """It names the rule without an outcome, and each occurrence has one. So the
    list of problems was always empty on this page (2026-12-24)."""
    db_path, _, scan_id = seeded_db
    page_id = seed_links(db_path, scan_id)
    conn = connect(db_path)
    for name, words, _ in LINKS:
        recorded = json.dumps(
            {
                "type": "element",
                "path": f"//a[@id='{name}']",
                "name": "a",
                "attributes": [{"name": "id", "value": name}],
                "text": words,
            }
        )
        conn.execute(
            "UPDATE page_a11y_findings SET pipeline = 'alfa', rule_id = 'sia-r111', "
            "target_selector = ?, html_snippet = ? WHERE target_selector = ?",
            (recorded, recorded, f"#{name}"),
        )
    conn.commit()
    conn.close()
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(
        f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect?issue=alfa:sia-r111",
        wait_until="networkidle",
    )
    await open_manual_review(page)
    await _question(page).get_by_role("checkbox").uncheck()
    await _press(page, _answer(page, YES))
    await expect(element_status(page)).to_contain_text("Flagged element 2 of 5")
    await _mark_as_repeat(page, "“Partners”")
    await expect(_said(page)).to_have_text(
        "Saved element 2 as a repeat of “Partners”. 2 checked, 3 to check."
    )


async def _press_at_once(page: Any, name: str) -> None:
    """Press this button of the review as soon as it is there. From inside the
    page: on a slow computer the next element is open before Playwright is."""
    await _panel(page).evaluate(
        """(panel, name) => new Promise((done) => {
            const look = () => {
                const button = [...panel.querySelectorAll('button')].find(
                    (one) => one.textContent === name,
                );
                if (!button) return requestAnimationFrame(look);
                button.click();
                done();
            };
            look();
        })""",
        name,
    )


async def test_the_buttons_under_an_answer_work_at_once(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """For most of a second they were there and did nothing (2026-12-23). Whoever
    presses one stays where they are: the next element does not open."""
    db_path = seeded_db[0]
    page = await _open(new_page, live_server, seed_links(db_path, seeded_db[2]))
    await _answer(page, YES).click()
    await _press_at_once(page, "Undo answer")
    await expect(_said(page)).to_have_text("Answer undone. 5 to check.")
    assert _stored(db_path) == {}
    await _press(page, _answer(page, YES))
    await _press_at_once(page, "Change title")
    await expect(_title(page)).to_be_focused()
    # It would have opened by now, after either of them.
    await page.wait_for_timeout(1000)
    await expect(element_status(page)).to_contain_text("Flagged element 1 of 5")
    await expect(_title(page)).to_have_value("Partners")


@pytest.mark.parametrize(
    ("pipeline", "rule", "outcome", "issue"),
    [
        ("axe", CONTRAST, "cant_tell", f"axe:{CONTRAST}:cant_tell"),
        ("forms", RULE_UNCLEAR, "failed", f"forms:{RULE_UNCLEAR}"),
    ],
    ids=["contrast", "form"],
)
async def test_a_yes_includes_no_others_by_itself_where_the_check_could_not_tell(
    live_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    new_page: Any,
    pipeline: str,
    rule: str,
    outcome: str,
    issue: str,
) -> None:
    """Links over pictures have no measured colors, so all five are alike here,
    and that says little about whether each is hard to read. A person looks at
    them, or ticks the box, and then it stays ticked (2026-12-23). The form error
    check has a rule for what it could not tell, and there it was ticked (2026-12-24)."""
    db_path, _, scan_id = seeded_db
    page_id = seed_links(db_path, scan_id)
    conn = connect(db_path)
    conn.execute(
        "UPDATE page_a11y_findings SET pipeline = ?, rule_id = ?, engine_outcome = ?, "
        "failure_summary = ? WHERE rule_id = ?",
        (
            pipeline,
            rule,
            outcome,
            "Fix any of the following:\n  Element's background color could not be determined "
            "due to a background image",
            CONTRAST,
        ),
    )
    conn.commit()
    conn.close()
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(
        f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect?issue={issue}",
        wait_until="networkidle",
    )
    await open_manual_review(page)
    include, said = _question(page).get_by_role("checkbox"), _said(page)
    await expect(include).to_have_accessible_name("If yes, include 4 more like this one")
    await expect(include).to_have_accessible_description("Elements 2 to 5")
    await expect(include).not_to_be_checked()
    await rings_round(page)
    await _press(page, _answer(page, YES))
    await expect(said).to_have_text("Saved element 1 as “Partners”. 1 checked, 4 to check.")
    await expect(element_status(page)).to_contain_text("Flagged element 2 of 5")
    await expect(include).not_to_be_checked()

    await include.check()
    await rings_round(page, "map", "contact", "hours")
    await _press(page, _answer(page, YES))
    await expect(said).to_have_text("Saved 4 elements as “News”. All 5 checked.")


async def test_the_list_saves_nothing_until_one_is_pressed(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """A press saves and moves on, so looking must be safe (SC 3.2.2 On Input,
    Level A): a ``<select>`` changes with every arrow key."""
    db_path = seeded_db[0]
    page = await _open(new_page, live_server, seed_links(db_path, seeded_db[2]))
    question, repeat, place = _question(page), _repeat(page), element_status(page)

    # There before there is anything to choose, and it says what to do first.
    await repeat.focus()
    await page.keyboard.press("Enter")
    await expect(repeat).to_have_attribute("aria-expanded", "true")
    first = question.get_by_text("Confirm a problem first. Then you can choose it here.")
    await expect(first).to_be_visible()
    await page.keyboard.press("Escape")
    await expect(first).to_be_hidden()
    await expect(repeat).to_be_focused()

    # Two problems: the grey links and the yellow ones.
    await _press(page, _answer(page, YES))
    await expect(place).to_contain_text("Flagged element 3 of 5")
    await question.get_by_role("checkbox").uncheck()
    await _press(page, _answer(page, YES))
    await expect(place).to_contain_text("Flagged element 5 of 5")
    before = {
        "partners": "confirmed",
        "news": "repeats partners",
        "map": "confirmed",
        "contact": "repeats partners",
    }
    assert _stored(db_path) == before

    # On the last yellow link the yellow problem is first. The one that the
    # keyboard is on is ringed with its repeats, so a person sees what they add to.
    await page.wait_for_timeout(300)
    await repeat.focus()
    await page.keyboard.press("ArrowDown")
    items = question.get_by_role("listitem").get_by_role("button")
    await expect(items).to_have_text(_choices("“Map”", "“Partners”"))
    for key, link, ringed in (
        (None, "“Map”", ["map"]),
        ("ArrowDown", "“Partners”", ["partners", "news", "contact"]),
        ("ArrowDown", "“Partners”", ["partners", "news", "contact"]),
        ("Home", "“Map”", ["map"]),
        ("End", "“Partners”", ["partners", "news", "contact"]),
        ("ArrowUp", "“Map”", ["map"]),
    ):
        if key:
            await page.keyboard.press(key)
        await expect(_problem(page, link)).to_be_focused()
        await rings_round(page, *ringed)
    await page.keyboard.press("Escape")
    await expect(repeat).to_be_focused()
    await expect(repeat).to_have_attribute("aria-expanded", "false")
    await rings_round(page)
    # Tab goes through it in order, and out of it closes it.
    await page.keyboard.press("Enter")
    for link in ("“Map”", "“Partners”"):
        await page.keyboard.press("Tab")
        await expect(_problem(page, link)).to_be_focused()
    await page.keyboard.press("Tab")
    await expect(repeat).to_have_attribute("aria-expanded", "false")
    await expect(place).to_contain_text("Flagged element 5 of 5")
    assert _stored(db_path) == before

    await _mark_as_repeat(page, "“Map”")
    await expect(_said(page)).to_have_text("Saved element 5 as a repeat of “Map”. All 5 checked.")
    await expect(repeat).to_be_focused()
    await expect(repeat).to_have_attribute("aria-current", "true")
    assert _stored(db_path) == {**before, "hours": "repeats map"}
    # What it repeats is on the button once the message about it is gone.
    await _step(page, "Previous element").click()
    await _step(page, "Next element").click()
    await expect(repeat).to_have_accessible_name("Yes, but a repeat of “Map”")
    await expect(_said(page)).to_have_text(
        "Element 5, checked: a repeat of “Map”. Its only repeat."
    )
    await rings_round(page, "map")
    # The only problem of its kind cannot repeat itself.
    await _step(page, "Previous element").click()
    await _step(page, "Previous element").click()
    await _press(page, repeat)
    await expect(items).to_have_text(_choices("“Partners”"))


async def test_a_repeat_of_a_problem_on_another_page(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The same menu is on every page. A problem confirmed on one is in the list
    on the others, with that page's address, and its repeats count from all."""
    db_path, _, scan_id = seeded_db
    here = seed_links(db_path, scan_id)
    there = seed_links(db_path, scan_id, MORE_LINKS, nth_page=1)
    _save(db_path, "team", "report", title="Grey links in the menu")
    page = await _open(new_page, live_server, here)
    question = _question(page)

    await _press(page, _repeat(page))
    elsewhere = question.get_by_role("list", name="On other pages")
    await expect(elsewhere.get_by_role("listitem")).to_have_text(
        _choices("“Grey links in the menu”, on /about")
    )
    await _problem(page, "“Grey links in the menu”").click()
    # A repeat takes the others of its kind with it too.
    await expect(_said(page)).to_have_text(
        "Saved 3 elements as repeats of “Grey links in the menu”. 3 checked, 2 to check."
    )
    assert _stored(db_path) == {
        "partners": "repeats team",
        "news": "repeats team",
        "contact": "repeats team",
        "team": "confirmed as “Grey links in the menu”",
    }

    # With problems on both pages, each list has its heading.
    await expect(element_status(page)).to_contain_text("Flagged element 3 of 5")
    await question.get_by_role("checkbox").uncheck()
    await _press(page, _answer(page, YES))
    await expect(element_status(page)).to_contain_text("Flagged element 5 of 5")
    await _press(page, _repeat(page))
    on_this_page = question.get_by_role("list", name="On this page")
    await expect(on_this_page.get_by_role("listitem")).to_have_text(_choices("“Map”"))
    await expect(elsewhere.get_by_role("listitem")).to_have_count(1)

    base, _ = live_server
    await page.goto(
        f"{base}/app/scans/{scan_id}/pages/{there}/inspect?issue=axe:{CONTRAST}",
        wait_until="networkidle",
    )
    await open_manual_review(page)
    await expect(_said(page)).to_have_text(
        "Element 1, checked: “Grey links in the menu” and 3 repeats."
    )


async def test_two_problems_of_one_name_keep_their_numbers(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The likeliest one is first in the list, and they were numbered in that
    order. So "1 of 2" was the grey one on a grey link, and the yellow one on a
    yellow link (2026-12-23)."""
    db_path, _, scan_id = seeded_db
    page_id = seed_links(db_path, scan_id)
    menus = (("grey", "Menu", GREY), ("yellow", "Menu", YELLOW))
    seed_links(db_path, scan_id, menus, nth_page=1)
    for name, _, _ in menus:
        _save(db_path, name, "report")
    page = await _open(new_page, live_server, page_id)
    listed = _question(page).get_by_role("list", name="On other pages").get_by_role("listitem")
    grey, yellow = _choices("“Menu”, 1 of 2, on /about", "“Menu”, 2 of 2, on /about")
    await _press(page, _repeat(page))
    await expect(listed).to_have_text([grey, yellow])
    await page.keyboard.press("Escape")
    for _ in range(2):
        await _step(page, "Next element").click()
    await expect(element_status(page)).to_contain_text("Flagged element 3 of 5")
    await _press(page, _repeat(page))
    await expect(listed).to_have_text([yellow, grey])


async def test_a_very_long_list_starts_with_what_this_page_repeats(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The server lists 500 of them at most, here one. What this page has repeats of
    is always listed. When others are not, a line says so: the list ended without a
    word, and a person could not tell why one was not in it (2026-12-23)."""
    db_path, _, scan_id = seeded_db
    page_id = seed_links(db_path, scan_id)
    seed_links(db_path, scan_id, MORE_LINKS, nth_page=1)
    for link in ("team", "jobs"):
        _save(db_path, link, "report")
    page = await _open(new_page, live_server, page_id)
    question, repeat = _question(page), _repeat(page)
    listed = question.get_by_role("list", name="On other pages").get_by_role("listitem")
    left_out = question.get_by_text("Some older problems are not listed.", exact=True)
    await _press(page, repeat)
    await expect(listed).to_have_text(_choices("“Team”, on /about", "“Jobs”, on /about"))
    await expect(left_out).to_have_count(0)
    await page.keyboard.press("Escape")

    await page.route(
        re.compile("/confirmed-problems"),
        lambda route: route.continue_(url=f"{route.request.url}&limit=1"),
    )
    await _press(page, repeat)
    await expect(listed).to_have_text(_choices("“Jobs”, on /about"))
    await expect(left_out).to_be_visible()

    _save(db_path, "partners", "repeat", of="team")
    await page.reload(wait_until="networkidle")
    await open_manual_review(page)
    await expect(repeat).to_have_accessible_name("Yes, but a repeat of “Team”")
    await _press(page, repeat)
    await expect(listed).to_have_text(_choices("“Team”, on /about"))
    await expect(left_out).to_be_visible()


async def test_the_list_shows_500_at_most_and_the_one_that_is_chosen(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The server lists no more, and the page's own problems came on top of those, however
    many (2026-12-24). The oldest are left out, and a line says so. One that is chosen
    stays, and keeps its name where it is not listed."""
    db_path, _, scan_id = seeded_db
    page_id = seed_links(db_path, scan_id)
    seed_links(db_path, scan_id, MORE_LINKS, nth_page=1)
    _save(db_path, "team", "report", title="The oldest")
    for name in ("jobs", "partners", "map"):
        _save(db_path, name, "report")
    _save(db_path, "news", "repeat", of="team")

    async def with_498_more(route: Any) -> None:
        response = await route.fetch()
        there = [one for one in (await response.json())["confirmed"] if one["page_id"] != page_id]
        assert [one["words"] for one in there] == ["Team", "Jobs"]
        for number in range(1001, 1499):
            newer = {"review_id": number, "review_ids": [number], "title": f"Newer {number}"}
            there.append({**there[1], **newer, "repeats": {}})
        await route.fulfill(json={"confirmed": there, "total_confirmed": len(there)})

    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.route(re.compile("/confirmed-problems"), with_498_more)
    await page.goto(
        f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect?issue=axe:{CONTRAST}",
        wait_until="networkidle",
    )
    await open_manual_review(page)
    listed = _question(page).get_by_role("listitem")
    left_out = _question(page).get_by_text("Some older problems are not listed.", exact=True)

    # On the one that repeats the oldest: that one, and the 500 latest.
    await _step(page, "Next element").click()
    await expect(_repeat(page)).to_have_accessible_name("Yes, but a repeat of “The oldest”")
    await _press(page, _repeat(page))
    await expect(listed).to_have_count(501)
    await expect(_problem(page, "“The oldest”")).to_have_attribute("aria-current", "true")
    await expect(_problem(page, "“Jobs”")).to_have_count(0)
    await expect(left_out).to_be_visible()

    # On one that repeats nothing yet.
    await page.keyboard.press("Escape")
    for _ in range(2):
        await _step(page, "Next element").click()
    await _press(page, _repeat(page))
    await expect(listed).to_have_count(500)
    for name, here in (("Partners", 1), ("Newer 1001", 1), ("Jobs", 0), ("The oldest", 0)):
        await expect(_problem(page, f"“{name}”")).to_have_count(here)
    await expect(left_out).to_be_visible()


async def test_a_problem_that_is_not_listed_has_no_number(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The server says how many repeats a problem has on other pages, and a very long
    list leaves some out, here all but one. Of a problem on this page, "Its only
    repeat" was said then, while there was another one (2026-12-24)."""
    db_path, _, scan_id = seeded_db
    page_id = seed_links(db_path, scan_id)
    seed_links(db_path, scan_id, MORE_LINKS, nth_page=1)
    for problem, its_repeats in (("partners", ("news", "team")), ("map", ("jobs",))):
        _save(db_path, problem, "report")
        for link in its_repeats:
            _save(db_path, link, "repeat", of=problem)
    page = await _open(new_page, live_server, page_id)

    async def it_says(*lines: str) -> None:
        for place, line in enumerate(lines, start=1):
            await expect(_said(page)).to_have_text(f"Element {place}, checked: {line}")
            await _step(page, "Next element").click()

    await it_says(
        "“Partners” and 2 repeats.",
        "a repeat of “Partners”. One of its 2 repeats.",
        "“Map” and 1 repeat.",
    )
    await page.route(
        re.compile("/confirmed-problems"),
        lambda route: route.continue_(url=f"{route.request.url}&limit=1"),
    )
    await page.reload(wait_until="networkidle")
    await open_manual_review(page)
    await it_says(
        "“Partners”.",
        "a repeat of “Partners”. One of its repeats.",
        "“Map” and 1 repeat.",
    )


async def test_the_next_page_keeps_the_list_when_it_cannot_load_its_own(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Each page asks for its own list, as a long one starts with what is repeated
    there. What a repeat is of comes from it, so until it is here, and when it
    cannot be loaded, the page before lends its own."""
    base, _ = live_server
    db_path, _, scan_id = seeded_db
    seed_links(db_path, scan_id)
    seed_links(db_path, scan_id, MORE_LINKS, nth_page=1)
    _save(db_path, "partners", "report")
    _save(db_path, "team", "repeat", of="partners")
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(
        f"{base}/app/scans/{scan_id}/issues/axe:{CONTRAST}/pages", wait_until="networkidle"
    )

    async def open_copy_of(title: str) -> None:
        link = page.get_by_role("table").get_by_role("link", name=re.compile(f"^{title}"))
        await link.click()
        await open_manual_review(page)

    await open_copy_of("Home")
    # The repeat is on the other page, so this count is from the list.
    await expect(_said(page)).to_have_text("Element 1, checked: “Partners” and 1 repeat.")
    await page.go_back()
    await page.route(re.compile("/confirmed-problems"), lambda route: route.abort())
    await open_copy_of("About")
    repeat = _repeat(page)
    await expect(repeat).to_have_accessible_name("Yes, but a repeat of “Partners”")
    await _press(page, repeat)
    await expect(_question(page).get_by_text(NOT_LOADED)).to_be_visible(timeout=15000)
    await expect(repeat).to_have_accessible_name("Yes, but a repeat of “Partners”")
    await expect(_problem(page, "“Partners”")).to_be_visible()


async def test_a_title_is_used_everywhere_and_saves_by_itself(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The element's own words stand in until a person names the problem."""
    db_path = seeded_db[0]
    page = await _open(new_page, live_server, seed_links(db_path, seeded_db[2]))
    said, title, rename = _said(page), _title(page), _rename(page)
    await expect(rename).to_have_count(0)
    await _press(page, _answer(page, YES))
    await expect(element_status(page)).to_contain_text("Flagged element 3 of 5")

    # Right after the answer, about the problem that it was about. The words are
    # selected, so typing replaces them.
    await _press(page, rename)
    await expect(title).to_be_focused()
    await expect(title).to_have_value("Partners")
    await expect(title).to_have_accessible_description("It saves by itself.")
    await rings_round(page, "partners", "news", "contact")
    await page.keyboard.type("Grey links")
    for _ in range(60):
        if _stored(db_path)["partners"] == "confirmed as “Grey links”":
            break
        await page.wait_for_timeout(50)
    assert _stored(db_path)["partners"] == "confirmed as “Grey links”"
    # Enter closes it and keeps what was typed since.
    await page.keyboard.type(" in the menu")
    await page.keyboard.press("Enter")
    await expect(rename).to_be_focused()
    await expect(title).to_have_count(0)
    await expect(said).to_have_text(
        "Saved 3 elements as “Grey links in the menu”. 3 checked, 2 to check."
    )
    await expect(_title_said(page)).to_have_text("Title saved.")
    assert _stored(db_path)["partners"] == "confirmed as “Grey links in the menu”"

    # In the list, on a repeat's button, and in what is said about a repeat.
    await _press(page, _repeat(page))
    await expect(_problem(page, "“Grey links in the menu”")).to_be_visible()
    await page.keyboard.press("Escape")
    await _step(page, "Previous element").click()
    await expect(_repeat(page)).to_have_accessible_name(
        "Yes, but a repeat of “Grey links in the menu”"
    )
    await expect(said).to_have_text(
        "Element 2, checked: a repeat of “Grey links in the menu”. One of its 2 repeats."
    )

    # From a repeat it is the same title. Emptied, the element's words are back,
    # and they are not stored as a person's. Escape keeps what was typed too.
    await _press(page, rename)
    await expect(title).to_have_value("Grey links in the menu")
    await page.keyboard.press("Backspace")
    await expect(title).to_have_attribute("placeholder", "Partners")
    await page.keyboard.press("Escape")
    await expect(rename).to_be_focused()
    await expect(said).to_have_text(
        "Element 2, checked: a repeat of “Partners”. One of its 2 repeats."
    )
    await expect(_title_said(page)).to_have_text("Title saved.")
    assert _stored(db_path)["partners"] == "confirmed"

    # What may not be in a report is taken out, and that is said.
    await _press(page, rename)
    await page.keyboard.type("Ask pat@example.org")
    await page.keyboard.press("Enter")
    await expect(_title_said(page)).to_have_text(
        "Title saved. An email address, phone number or sign-in token was taken out."
    )
    assert "example.org" not in _stored(db_path)["partners"]


async def test_a_new_title_stays_when_an_older_list_comes_late(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Each answer asks for the list of problems again. In a large report a title can be
    saved before that is here, and the old one was back on screen then (2026-12-24)."""
    db_path, _, scan_id = seeded_db
    page_id = seed_links(db_path, scan_id)
    seed_links(db_path, scan_id, MORE_LINKS, nth_page=1)
    _save(db_path, "team", "report", title="Old title")
    page = await _open(new_page, live_server, page_id)
    await _question(page).get_by_role("checkbox").uncheck()
    await _press(page, _repeat(page))
    await expect(_problem(page, "“Old title”")).to_be_visible()

    read, send = asyncio.Event(), asyncio.Event()

    async def late(route: Any) -> None:
        response = await route.fetch()
        read.set()
        await send.wait()
        await route.fulfill(response=response)

    await page.route(re.compile("/confirmed-problems"), late, times=1)
    await _press(page, _problem(page, "“Old title”"))
    await asyncio.wait_for(read.wait(), timeout=10)
    await expect(element_status(page)).to_contain_text("Flagged element 2 of 5")
    await _press(page, _rename(page))
    await page.keyboard.type("New title")
    await page.keyboard.press("Enter")
    await expect(_title_said(page)).to_have_text("Title saved.")
    send.set()
    await _step(page, "Previous element").click()
    await expect(_said(page)).to_have_text(
        "Element 1, checked: a repeat of “New title”. Its only repeat."
    )
    assert _stored(db_path) == {
        "partners": "repeats team",
        "team": "confirmed as “New title”",
    }


async def test_a_title_that_could_not_be_saved_is_kept_and_asked_about(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    db_path, _, scan_id = seeded_db
    page = await _open(new_page, live_server, seed_links(db_path, scan_id))
    await _press(page, _answer(page, YES))
    await expect(element_status(page)).to_contain_text("Flagged element 3 of 5")

    await page.route("**/review", lambda route: route.abort())
    await _press(page, _rename(page))
    await page.keyboard.type("Grey links")
    failed = f"Axcess could not save the title “Grey links”. {NO_SERVER}"
    # Said while it is typed too: only the line under the field changed (2026-12-24).
    await expect(_title_said(page)).to_have_text(failed)
    await expect(_title(page)).to_be_focused()
    await page.keyboard.press("Enter")
    again = _panel(page).get_by_role("button", name="Save title again", exact=True)
    await expect(_panel(page).get_by_text(failed).first).to_be_visible()
    await expect(_title_said(page)).to_have_text(failed)
    await expect(again).to_be_visible()
    drawer = _drawer_button(page, "Manual review")
    await expect(drawer).to_have_accessible_name(NOT_SAVED)
    violations = await _axe(page, "#inspect-review-panel")
    assert not violations, _render_violations(violations)

    # Leaving asks first, in the words for a title.
    reports = page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "link", name="Reports", exact=True
    )
    await reports.click()
    dialog = page.get_by_role("dialog", name="Leave without saving your title?")
    await expect(dialog).to_be_visible()
    await expect(dialog).to_have_accessible_description(
        "Your title “Grey links” is not saved yet. If you leave, it is lost. "
        "To keep it, stay on this page."
    )
    await page.keyboard.press("Escape")
    await expect(dialog).to_be_hidden()
    assert _stored(db_path)["partners"] == "confirmed"

    await page.unroute("**/review")
    await again.click()
    await expect(again).to_have_count(0)
    await expect(drawer).to_have_accessible_name("Manual review")
    assert _stored(db_path)["partners"] == "confirmed as “Grey links”"


async def test_a_title_that_was_not_saved_waits_only_while_its_problem_is_one(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """After a "no" there is nothing left to name, but "Not saved yet" stayed on
    the drawer's button, with no way to be rid of it (2026-12-23). "Undo answer"
    brings the problem back, and what was typed with it."""
    db_path, _, scan_id = seeded_db
    page_id = seed_links(db_path, scan_id)
    _save(db_path, "partners", "report")
    page = await _open(new_page, live_server, page_id)
    drawer = _drawer_button(page, "Manual review")
    await page.route("**/review", lambda route: route.abort())
    await _press(page, _rename(page))
    await expect(_title(page)).to_be_focused()
    await page.keyboard.type("Grey links")
    await page.keyboard.press("Enter")
    await expect(drawer).to_have_accessible_name(NOT_SAVED)
    await page.unroute("**/review")

    await _press(page, _answer(page, NO))
    await expect(_said(page)).to_contain_text("Saved element 1 as not a problem.")
    await expect(drawer).to_have_accessible_name("Manual review")
    await _press(page, _undo(page))
    await expect(_said(page)).to_contain_text("Answer undone.")
    await expect(drawer).to_have_accessible_name(NOT_SAVED)
    await _panel(page).get_by_role("button", name="Save title again", exact=True).click()
    await expect(drawer).to_have_accessible_name("Manual review")
    assert _stored(db_path) == {"partners": "confirmed as “Grey links”"}


async def test_repeats_follow_their_problem_and_undo_puts_all_of_it_back(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """A repeat of what is no problem would be counted with nothing. They go to
    another problem of the same kind, or are to check again."""
    db_path = seeded_db[0]
    page_id = seed_links(db_path, seeded_db[2])
    _save(db_path, "partners", "report", title="Grey links")
    _save(db_path, "news", "repeat", of="partners")
    _save(db_path, "contact", "report")
    before = {
        "partners": "confirmed as “Grey links”",
        "news": "repeats partners",
        "contact": "confirmed",
    }
    assert _stored(db_path) == before
    page = await _open(new_page, live_server, page_id)
    said, place = _said(page), element_status(page)
    await expect(said).to_have_text("Element 1, checked: “Grey links” and 1 repeat.")

    async def undo() -> None:
        await _press(page, _undo(page))
        await expect(said).to_have_text("Answer undone. 3 checked, 2 to check.")
        await expect(place).to_contain_text("Flagged element 1 of 5")
        assert _stored(db_path) == before

    # Not a problem: its repeat goes to the other one in the same grey.
    await _press(page, _answer(page, NO))
    await expect(said).to_have_text(
        "Saved element 1 as not a problem. Its 1 repeat went to “Contact”. 3 checked, 2 to check."
    )
    assert _stored(db_path) == {
        "partners": "not a problem",
        "news": "repeats contact",
        "contact": "confirmed",
    }
    await undo()

    # A repeat itself: its repeat comes along.
    await _mark_as_repeat(page, "“Contact”")
    await expect(said).to_have_text(
        "Saved element 1 as a repeat of “Contact”. Its 1 repeat went with it. "
        "3 checked, 2 to check."
    )
    assert _stored(db_path) == {
        "partners": "repeats contact",
        "news": "repeats contact",
        "contact": "confirmed",
    }
    await undo()

    # The only one left in its grey, taken away: its repeat is to check again.
    _save(db_path, "contact", "not_a_problem")
    before["contact"] = "not a problem"
    await page.reload(wait_until="networkidle")
    await open_manual_review(page)
    await _press(page, _clear(page))
    await expect(said).to_have_text(
        "Answer cleared. Its 1 repeat is back to check. 1 checked, 4 to check."
    )
    assert _stored(db_path) == {"contact": "not a problem"}
    await undo()


# Buttons with one of two faults, and one with both: two results on one element.
# The Alfa check can give that deep in a page, where it cuts the elements' paths.
FAULTS = (
    ("one", "First fault"),
    ("one", "Second fault"),
    ("two", "First fault"),
    ("three", "Second fault"),
    ("four", "First fault"),
    ("five", "Second fault"),
)


async def test_an_element_can_be_two_problems(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Then its repeats can go to two places. Only the first was said, for all of
    them, and it was offered as a repeat of itself (both 2026-12-23)."""
    db_path, _, scan_id = seeded_db
    page_id = _seed_buttons(db_path, scan_id, FAULTS)
    for name in ("one", "four", "five"):
        _save(db_path, name, "report")
    _save(db_path, "two", "repeat", of="one")
    _save(db_path, "three", "repeat", of="five")
    # Its repeat goes to the other one with the second fault.
    _save(db_path, "five", "not_a_problem")
    before = {
        "one": "confirmed",
        "two": "repeats one",
        "three": "repeats one",
        "four": "confirmed",
        "five": "not a problem",
    }
    assert _stored(db_path) == before
    page = await _open(new_page, live_server, page_id, "fault-case")
    said = _said(page)
    await expect(said).to_have_text("Element 1, checked: “One” and 2 repeats.")
    await _press(page, _clear(page))
    await expect(said).to_have_text(
        "Answer cleared. Of its 2 repeats, 1 went to “Four” and 1 is back to check. "
        "3 checked, 2 to check."
    )
    await _press(page, _undo(page))
    await expect(said).to_have_text("Answer undone. All 5 checked.")
    assert _stored(db_path) == before

    # A list can take back one of its two. The other one is still its own.
    _no_in_a_list(db_path, "one", slice(1, None))
    await page.reload(wait_until="networkidle")
    await open_manual_review(page)
    await _press(page, _repeat(page))
    await expect(_question(page).get_by_role("listitem")).to_have_text(_choices("“Four”"))


async def test_a_repeat_of_an_element_with_two_problems_is_of_both(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Each of its results repeats the one with the same fault. Both were repeats of
    the first, so they went where that one went, and the other fault was left out of
    the report, though nobody had said so (2026-12-24)."""
    db_path, _, scan_id = seeded_db
    page_id = _seed_buttons(
        db_path,
        scan_id,
        [
            *(
                (name, fault)
                for name in ("one", "two")
                for fault in ("First fault", "Second fault")
            ),
            ("three", "First fault"),
        ],
    )
    _save(db_path, "one", "report")
    page = await _open(new_page, live_server, page_id, "fault-case")
    said = _said(page)

    def repeats() -> list[tuple[str, str, str]]:
        """Each repeat's fault, the element it is a repeat of, and the fault there."""
        conn = sqlite3.connect(db_path)
        try:
            return conn.execute(
                """
                SELECT f.failure_summary, substr(its.target_selector, 2), its.failure_summary
                  FROM occurrence_reviews r
                  JOIN page_a11y_findings f ON f.id = r.a11y_finding_id
                  JOIN occurrence_reviews problem ON problem.id = r.repeat_of
                  JOIN page_a11y_findings its ON its.id = problem.a11y_finding_id
                 ORDER BY f.id
                """
            ).fetchall()
        finally:
            conn.close()

    await _step(page, "Next element").click()
    await _mark_as_repeat(page, "“One”")
    await expect(said).to_have_text("Saved element 2 as a repeat of “One”. 2 checked, 1 to check.")
    assert repeats() == [
        ("First fault", "one", "First fault"),
        ("Second fault", "one", "Second fault"),
    ]

    # Only the first fault is confirmed somewhere else, so the element needs a look.
    _save(db_path, "three", "report")
    await page.reload(wait_until="networkidle")
    await open_manual_review(page)
    await expect(said).to_have_text("Element 1, checked: “One” and 1 repeat.")
    await _press(page, _answer(page, NO))
    await expect(said).to_have_text(
        "Saved element 1 as not a problem. Its 1 repeat is back to check. 2 checked, 1 to check."
    )
    assert repeats() == [("First fault", "three", "First fault")]


async def test_an_element_with_two_results_counts_once(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """One answer is for both. As a repeat it was two, here and in the report
    (2026-12-24)."""
    db_path, _, scan_id = seeded_db
    results = [(name, "First fault") for name in ("one", "two", "two", "three")]
    page_id = _seed_buttons(db_path, scan_id, results)
    page = await _open(new_page, live_server, page_id, "fault-case")
    said = _said(page)

    async def open_again() -> None:
        await page.reload(wait_until="networkidle")
        await open_manual_review(page)

    await _press(page, _answer(page, YES))
    await expect(said).to_have_text("Saved 3 elements as “One”. All 3 checked.")
    before = {"one": "confirmed", "two": "repeats one", "three": "repeats one"}
    assert _stored(db_path) == before
    await open_again()
    await expect(said).to_have_text("Element 1, checked: “One” and 2 repeats.")
    await _press(page, _answer(page, NO))
    await expect(said).to_have_text(
        "Saved element 1 as not a problem. Its 2 repeats are back to check. 1 checked, 2 to check."
    )
    await _press(page, _undo(page))
    await expect(said).to_have_text("Answer undone. All 3 checked.")
    assert _stored(db_path) == before

    # The server counts those on the other pages.
    _seed_buttons(db_path, scan_id, [("four", "First fault")] * 2, nth_page=1)
    _save(db_path, "four", "repeat", of="one")
    await open_again()
    await expect(said).to_have_text("Element 1, checked: “One” and 3 repeats.")
    await _press(page, _answer(page, NO))
    await expect(said).to_have_text(
        "Saved element 1 as not a problem. Its 3 repeats are back to check. 1 checked, 2 to check."
    )


async def test_a_problem_has_the_repeats_of_each_of_its_results(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Two results can lead to one element, as those of an image with several files
    do. On another page each is a problem to choose. The repeats of the second one
    were left out of the count (2026-12-24)."""
    base, _ = live_server
    db_path, _, scan_id = seeded_db
    button = '<button id="one">One</button>'
    here = seed(
        db_path,
        scan_id,
        f"<!doctype html><html><body><main>{button}</main></body></html>",
        "fault-case",
        [("#one", button), ("main > button", button)],
    )
    there = _seed_buttons(db_path, scan_id, [("two", "First fault")], nth_page=1)
    page = await _open(new_page, live_server, here, "fault-case")
    await _press(page, _answer(page, YES))
    await expect(_said(page)).to_have_text("Saved as “One”. 1 checked.")

    async def go_to(page_id: int) -> None:
        await page.goto(
            f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect?issue=axe:fault-case",
            wait_until="networkidle",
        )
        await open_manual_review(page)

    await go_to(there)
    await _mark_as_repeat(page, "“One”, 2 of 2")
    await expect(_said(page)).to_contain_text("Saved as a repeat of “One”, 2 of 2")
    await go_to(here)
    await expect(_said(page)).to_have_text("Element 1, checked: “One” and 1 repeat.")


async def test_a_yes_includes_only_elements_with_the_same_results(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Going by the first result of an element, a "yes" saved one with two faults as
    a repeat of one with the first. Nobody saw the other fault (2026-12-24)."""
    db_path, _, scan_id = seeded_db
    first, second = "First fault", "Second fault"
    results = [("one", first), ("two", first), ("two", second), ("three", first)]
    # A check can give the two in another order.
    results += [("four", second), ("four", first)]
    page_id = _seed_buttons(db_path, scan_id, results)
    page = await _open(new_page, live_server, page_id, "fault-case")
    include, said = _question(page).get_by_role("checkbox"), _said(page)
    await expect(include).to_have_accessible_name("If yes, include 1 more like this one")
    await expect(include).to_have_accessible_description("Element 3")
    await _press(page, _answer(page, YES))
    await expect(said).to_have_text("Saved 2 elements as “One”. 2 checked, 2 to check.")
    await expect(element_status(page)).to_contain_text("Flagged element 2 of 4")
    await expect(include).to_have_accessible_name("If yes, include 1 more like this one")
    await expect(include).to_have_accessible_description("Element 4")
    await _press(page, _answer(page, YES))
    await expect(said).to_have_text("Saved 2 elements as “Two”. All 4 checked.")
    assert _stored(db_path) == {
        "one": "confirmed",
        "two": "confirmed",
        "three": "repeats one",
        "four": "repeats two",
    }


async def test_a_yes_leaves_an_element_alone_that_has_an_answer_to_a_part_of_it(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """A list can answer for one of its two results. It was included all the same, so its
    other result was a repeat beside a "no" (2026-12-24). A person has to look at it."""
    db_path, _, scan_id = seeded_db
    names, faults = ("one", "two", "three", "four"), ("First fault", "Second fault")
    page_id = _seed_buttons(db_path, scan_id, [(name, fault) for name in names for fault in faults])
    _no_in_a_list(db_path, "two", slice(1, None))
    page = await _open(new_page, live_server, page_id, "fault-case")
    include = _question(page).get_by_role("checkbox")
    await expect(include).to_have_accessible_name("If yes, include 2 more like this one")
    await expect(include).to_have_accessible_description("Elements 3 and 4")

    # And one that gets such an answer while the page is open.
    _no_in_a_list(db_path, "three", slice(1, None))
    await _press(page, _answer(page, YES))
    await expect(_said(page)).to_have_text("Saved 2 elements as “One”. 2 checked, 2 to check.")
    await expect(element_status(page)).to_contain_text("Flagged element 2 of 4")
    assert [(link, decision) for link, decision, _ in _reviews(db_path)] == [
        *[("#one", "report")] * 2,
        ("#two", "not_a_problem"),
        ("#three", "not_a_problem"),
        *[("#four", "repeat")] * 2,
    ]


async def test_an_older_link_opens_the_review_of_one_rule(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """It does not say which row it is for. The review was for every rule that an
    element with this code breaks, and an answer was saved for the second one too,
    as a repeat of nothing. That left the reports, though nobody had looked at it
    (2026-12-24)."""
    base, _ = live_server
    db_path, _, scan_id = seeded_db
    code = "<button>More</button>"
    news, both, hours = (f"#{name} > button" for name in ("news", "both", "hours"))
    lines = "".join(f'<p id="{name}">{code}</p>' for name in ("news", "both", "hours"))
    capture = f"<!doctype html><html><body><main>{lines}</main></body></html>"
    flagged = [(selector, code) for selector in (news, both, hours)]
    page_id = seed(db_path, scan_id, capture, "fault-case", flagged)
    seed(db_path, scan_id, capture, "other-case", [(both, code)])
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(
        f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect"
        f"?selector={quote(news)}&snippet={quote(code)}",
        wait_until="networkidle",
    )
    await open_manual_review(page)
    include = _question(page).get_by_role("checkbox")
    await expect(include).to_have_accessible_name("If yes, include 2 more like this one")
    await expect(include).to_have_accessible_description("Elements 2 and 3")
    await _press(page, _answer(page, YES))
    await expect(_said(page)).to_have_text("Saved 3 elements as “More”. All 3 checked.")
    repeats = f"repeats {news[1:]}"
    assert _stored(db_path) == {
        news[1:]: "confirmed",
        both[1:]: repeats,
        hours[1:]: repeats,
    }
    conn = sqlite3.connect(db_path)
    try:
        reviewed = conn.execute(
            """
            SELECT DISTINCT f.rule_id FROM occurrence_reviews r
              JOIN page_a11y_findings f ON f.id = r.a11y_finding_id
            """
        ).fetchall()
    finally:
        conn.close()
    assert reviewed == [("fault-case",)]


async def test_a_row_of_one_rule_opens_the_review_of_that_rule(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Two rules failed on each link. From a list of results, the review was of
    both, and listed the problems of the first rule only. So a repeat of one of
    those was saved for the second rule too, of no problem at all (2026-12-23)."""
    db_path, _, scan_id = seeded_db
    seed_links(db_path, scan_id)
    second = "link-in-text-block"
    conn = connect(db_path)
    try:
        conn.execute(
            """
            INSERT INTO page_a11y_findings (
                page_id, scan_id, pipeline, rule_id, wcag_sc, wcag_level, impact, help,
                target_selector, failure_summary, html_snippet, target_hash
            )
            SELECT page_id, scan_id, pipeline, ?, wcag_sc, wcag_level, impact, help,
                   target_selector, 'The link has no underline', html_snippet, 'b' || target_hash
              FROM page_a11y_findings WHERE rule_id = ? AND target_selector LIKE '#%'
            """,
            (second, CONTRAST),
        )
        # The lists show nothing for a scan without a rule check.
        conn.execute("UPDATE scans SET axe_pages_scanned = 1 WHERE id = ?", (scan_id,))
        conn.commit()
        rows = {
            (str(rule), str(target)[1:]): int(number)
            for number, rule, target in conn.execute(
                "SELECT id, rule_id, target_selector FROM page_a11y_findings"
            )
        }
    finally:
        conn.close()
    page = await new_page(viewport={"width": 1280, "height": 900})

    def answers() -> dict[int, str]:
        conn = sqlite3.connect(db_path)
        try:
            return dict(
                conn.execute(
                    "SELECT r.a11y_finding_id, "
                    "r.decision || coalesce(' of ' || problem.a11y_finding_id, '') "
                    "FROM occurrence_reviews r "
                    "LEFT JOIN occurrence_reviews problem ON problem.id = r.repeat_of"
                )
            )
        finally:
            conn.close()

    await _open_row(page, live_server, "a11y?wcag_sc=4.1.2", second, rows[second, "partners"])
    await _press(page, _answer(page, YES))
    await expect(_said(page)).to_have_text("Saved as “Partners”. 1 checked.")
    first = rows[second, "partners"]
    assert answers() == {first: "report"}
    await _open_row(page, live_server, "a11y/by-rule", second, rows[second, "news"])
    await _mark_as_repeat(page, "“Partners”")
    await expect(_said(page)).to_have_text("Saved as a repeat of “Partners”. 1 checked.")
    assert answers() == {first: "report", rows[second, "news"]: f"repeat of {first}"}


async def test_a_row_opens_on_its_own_element_among_equal_ones(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Every row opened on the first element with its code, so its answer was saved
    for that one (2026-12-24). The others stay in reach, in other page states too.
    When its own element cannot be told from them, the inspector says so."""
    db_path, _, scan_id = seeded_db
    code, menu = "<button>More</button>", "https://x.test/|#menu|Menu"
    loaded = ("news", "both", "hours")

    def copy(*names: str) -> str:
        lines = "".join(f'<p id="{name}">{code}</p>' for name in names)
        return f"<!doctype html><html><body><main>{lines}</main></body></html>"

    flagged = [(f"#{name} > button", code) for name in (*loaded, "help", "gone")]
    page_id = seed(db_path, scan_id, copy(*loaded), "fault-case", flagged)
    conn = connect(db_path)
    try:
        conn.execute(
            "INSERT INTO page_dom_states (page_id, scan_id, state_key, revealed_by, "
            "path_labels, encoding, dom) VALUES (?, ?, ?, 'Menu', '[\"Menu\"]', 'gzip', ?)",
            (page_id, scan_id, menu, gzip.compress(copy(*loaded, "help").encode())),
        )
        conn.execute(
            "UPDATE page_a11y_findings SET revealed_by = 'Menu', revealed_state_key = ? "
            "WHERE target_selector = '#help > button'",
            (menu,),
        )
        # The lists show nothing for a scan without a rule check.
        conn.execute("UPDATE scans SET axe_pages_scanned = 1 WHERE id = ?", (scan_id,))
        conn.commit()
        rows = {
            name: _findings(conn, f"{name} > button")[1][0] for name in ("hours", "help", "gone")
        }
    finally:
        conn.close()
    page = await new_page(viewport={"width": 1280, "height": 900})
    place = element_status(page)
    not_outlined = page.get_by_text("The occurrence you opened is not outlined.")

    await _open_row(page, live_server, "a11y/by-rule", "fault-case", rows["hours"])
    third = "Flagged element 3 of 4: Button, “More”. Page state: At page load"
    await expect(place).to_have_text(third)
    await _press(page, _answer(page, NO))
    await expect(_said(page)).to_contain_text("Saved element 3 as not a problem.")
    assert _stored(db_path) == {"hours > button": "not a problem"}

    # After a click, with the same code at page load.
    await _open_row(page, live_server, "a11y/by-rule", "fault-case", rows["help"])
    fourth = "Flagged element 4 of 4: Button, “More”. Page state: After “Menu”"
    await expect(place).to_have_text(fourth)
    await expect(not_outlined).to_have_count(0)
    await _step(page, "Previous element").click()
    await expect(place).to_have_text(third, timeout=10000)
    await _step(page, "Next element").click()
    await expect(place).to_have_text(fourth, timeout=10000)
    await _press(page, _answer(page, NO))
    await expect(_said(page)).to_contain_text("Saved element 4 as not a problem.")
    answers = {"hours > button": "not a problem", "help > button": "not a problem"}
    assert _stored(db_path) == answers

    await _open_row(page, live_server, "a11y/by-rule", "fault-case", rows["gone"])
    await expect(not_outlined).to_be_visible()
    await expect(place).to_contain_text("Flagged element 1 of 4")

    # With the highlights hidden, HTML view finds it by itself.
    await _open_row(page, live_server, "a11y/by-rule", "fault-case", rows["hours"])
    await _step(page, "Hide highlights").click()
    await page.goto(f"{page.url}&view=dom", wait_until="networkidle")
    await expect(place).to_have_text("Flagged element 3 of 4")


async def test_a_slow_undo_says_that_it_is_saving(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """It can put back many answers: here the problem, its repeat on this page
    and the one on another. Nothing said that the press had been taken
    (2026-12-23)."""
    db_path, _, scan_id = seeded_db
    page_id = seed_links(db_path, scan_id)
    seed_links(db_path, scan_id, MORE_LINKS, nth_page=1)
    _save(db_path, "partners", "report")
    for link in ("news", "team"):
        _save(db_path, link, "repeat", of="partners", notes="Look again.")
    before = _stored(db_path)
    page = await _open(new_page, live_server, page_id)
    said = _said(page)
    await _press(page, _answer(page, NO))
    await expect(said).to_contain_text("Its 2 repeats are back to check.")
    assert _stored(db_path) == {"partners": "not a problem"}

    undos = []

    async def slow(route: Any) -> None:
        undos.append(route.request.post_data_json)
        await asyncio.sleep(0.9)
        await route.continue_()

    await page.route("**/reviews/undo", slow)
    await said.evaluate(
        """status => {
            window.__said = [];
            new MutationObserver(() => window.__said.push(status.textContent)).observe(
                status, { childList: true, characterData: true, subtree: true },
            );
        }"""
    )
    await _press(page, _undo(page))
    await expect(said).to_contain_text("Answer undone.")
    assert "Saving…" in await page.evaluate("window.__said")
    # One step on the server, so nobody finds half of it done.
    [sent] = undos
    # No more than it needs. With every note, 500 repeats came to 2 MB, and a proxy can
    # refuse that (2026-12-24).
    assert {tuple(one) for one in sent["changed"]} == {
        ("review_id", "answer_id", "status_change_id", "decision", "repeat_of", "notes")
    }
    assert [one["notes"] for one in sent["changed"]] == [None] * 3
    assert _stored(db_path) == before


async def test_a_repeat_from_before_says_nothing_of_what_until_someone_does(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Until 2026-12-23 a repeat named no problem, and those are still stored."""
    db_path = seeded_db[0]
    page_id = seed_links(db_path, seeded_db[2])
    _save(db_path, "partners", "report")
    _save(db_path, "news", "repeat")
    assert _stored(db_path) == {"partners": "confirmed", "news": "a repeat"}
    page = await _open(new_page, live_server, page_id)

    await _step(page, "Next element").click()
    repeat = _repeat(page)
    await expect(repeat).to_have_accessible_name("Yes, but a repeat")
    await expect(repeat).to_have_attribute("aria-current", "true")
    await expect(_panel(page).get_by_role("status").nth(1)).to_have_text(
        "Element 2, checked: a repeat."
    )
    await expect(_rename(page)).to_have_count(0)

    await _mark_as_repeat(page, "“Partners”")
    await expect(_said(page)).to_contain_text("Saved element 2 as a repeat of “Partners”.")
    assert _stored(db_path) == {"partners": "confirmed", "news": "repeats partners"}


async def test_the_same_image_placed_twice_is_one_kind(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """An image has no words of its own: its alternative text names the problem."""
    base, scan_id = live_server
    page_id = seed_images(seeded_db[0], scan_id)
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(
        f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect"
        f"?issue={quote('image:informational_adequate')}",
        wait_until="networkidle",
    )
    await open_manual_review(page)
    await expect(_question(page).get_by_role("checkbox")).to_have_accessible_name(
        "If yes, include 1 more with the same image"
    )
    # ``axcess issue show`` gives this address, with the image's place on the page.
    conn = connect(seeded_db[0])
    [_, second, *_] = conn.execute(
        "SELECT id FROM page_images WHERE page_id = ? AND src_url LIKE '%/sale.png' "
        "ORDER BY position",
        (page_id,),
    ).fetchall()
    conn.close()
    await page.goto(f"{page.url}&occurrence={second[0]}", wait_until="networkidle")
    await open_manual_review(page)
    await expect(element_status(page)).to_contain_text("Flagged element 2 of 2")
    await _press(page, _answer(page, YES))
    await expect(_said(page)).to_have_text("Saved 2 elements as “Sale ends Friday”. All 2 checked.")


async def test_the_section_keeps_its_height_with_the_longest_title(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The saved page is right under it. A title takes a second line in two
    places, never in both at once, and its field takes the place of two lines."""
    db_path = seeded_db[0]
    longest = "The grey words of every link in the menu at the top of pages"
    assert len(longest) == 60
    page = await _open(new_page, live_server, seed_links(db_path, seeded_db[2]))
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
    await expect(element_status(page)).to_contain_text("Flagged element 3 of 5")
    await _press(page, _rename(page))
    # The field takes no more than a title can hold.
    await page.keyboard.type(f"{longest} and more")
    await expect(_title(page)).to_have_value(longest)
    await page.keyboard.press("Enter")
    await expect(_said(page)).to_contain_text(f"Saved 3 elements as “{longest}”.")
    await _step(page, "Previous element").click()
    named = _repeat(page)
    await expect(named).to_have_accessible_name(f"Yes, but a repeat of “{longest}”")
    # All of it shows, on two lines (SC 1.4.10 Reflow, Level AA).
    assert await named.evaluate(
        "el => el.scrollWidth <= el.clientWidth && el.offsetHeight > 48 && el.offsetHeight < 72"
    )
    # At its tallest: under those two lines, the field for the title.
    await _press(page, _rename(page))
    await expect(_title(page)).to_be_focused()
    await page.keyboard.press("Escape")
    await expect(_title(page)).to_have_count(0)
    await _step(page, "Previous element").click()
    await expect(_said(page)).to_contain_text(f"“{longest}” and 2 repeats.")
    heights = await page.evaluate("window.__heights")
    assert max(heights) - min(heights) <= 2, heights


@pytest.mark.parametrize("width", [1280, 320])
async def test_every_part_passes_axe_and_is_easy_to_press(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any, width: int
) -> None:
    """With the tick box, with the list open, and with the title's field."""
    db_path, _, scan_id = seeded_db
    page_id = seed_links(db_path, scan_id)
    seed_links(db_path, scan_id, MORE_LINKS, nth_page=1)
    _save(db_path, "map", "report")
    _save(db_path, "team", "report", title="Grey links in the menu of every page of the site")
    page = await _open(new_page, live_server, page_id)
    await page.set_viewport_size({"width": width, "height": 800})

    async def check(what: str) -> None:
        violations = await _axe(page, "#inspect-review-panel")
        assert not violations, f"{what}\n{_render_violations(violations)}"
        assert await page.evaluate("document.documentElement.scrollWidth") <= width, what
        # Each is a 44 px target, and none is over another, but for the list,
        # which floats (SC 2.5.5 Target Size (Enhanced), Level AAA).
        problems = await _panel(page).evaluate(
            """group => {
                const list = group.querySelector('[popover]:popover-open');
                const all = [...(list ?? group).querySelectorAll('button, input, textarea')]
                    .filter(el => el.checkVisibility({ visibilityProperty: true }))
                    .map(el => el.type === 'checkbox' ? el.closest('label') : el);
                const at = el => el.getBoundingClientRect();
                const name = el => el.textContent.trim().slice(0, 30) || el.tagName;
                const small = all.filter(el => at(el).width < 43.5 || at(el).height < 43.5);
                const over = all.flatMap((one, i) => all.slice(i + 1).filter(two => {
                    const [a, b] = [at(one), at(two)];
                    return Math.min(a.right, b.right) - Math.max(a.left, b.left) > 0.5
                        && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 0.5;
                }).map(two => `${name(one)} / ${name(two)}`));
                return [...small.map(name), ...over];
            }"""
        )
        assert problems == [], what

    await expect(_question(page).get_by_role("checkbox")).to_be_visible()
    await check("the tick box")
    await _press(page, _repeat(page))
    await expect(_question(page).get_by_role("listitem")).to_have_count(2)
    # All of the list is in the window, below the app's own bar.
    inside = await page.evaluate(
        """() => {
            const at = document.querySelector('[popover]:popover-open').getBoundingClientRect();
            return at.left >= 0 && at.right <= innerWidth
                && at.top >= 72 && at.bottom <= innerHeight;
        }"""
    )
    assert inside
    await check("the open list")
    await page.keyboard.press("Escape")
    await _press(page, _answer(page, YES))
    await expect(element_status(page)).to_contain_text("Flagged element 5 of 5")
    await _press(page, _rename(page))
    await expect(_title(page)).to_be_focused()
    await check("the title's field")


async def test_a_list_that_could_not_load_other_pages_says_so(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The problems on other pages are a request of their own. Without them the
    list still works for this page, says what is missing, and tries again."""
    db_path, _, scan_id = seeded_db
    page_id = seed_links(db_path, scan_id)
    seed_links(db_path, scan_id, MORE_LINKS, nth_page=1)
    _save(db_path, "team", "report")
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    others = re.compile(rf"/api/scans/{scan_id}/confirmed-problems")
    await page.route(others, lambda route: route.abort())
    await page.goto(
        f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect?issue=axe:{CONTRAST}",
        wait_until="networkidle",
    )
    await open_manual_review(page)
    question, repeat = _question(page), _repeat(page)
    await _press(page, repeat)
    failed = question.get_by_text(NOT_LOADED)
    await expect(failed).to_be_visible(timeout=15000)
    await page.keyboard.press("Escape")
    await page.unroute(others)
    await _press(page, repeat)
    await expect(_problem(page, "“Team”")).to_be_visible()
    await expect(failed).to_have_count(0)
    # The ones from before stay when a later try fails. The list says that they
    # may not be the latest: it said nothing (2026-12-24).
    await page.keyboard.press("Escape")
    await page.route(others, lambda route: route.abort())
    await _press(page, repeat)
    await expect(failed).to_be_visible(timeout=15000)
    await expect(_problem(page, "“Team”")).to_be_visible()


@pytest.mark.parametrize("size", [(1280, 300), (320, 256)], ids=["low", "400-percent"])
async def test_the_list_stays_inside_a_low_window(
    live_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    new_page: Any,
    size: tuple[int, int],
) -> None:
    """It took at least 132px, so its last item, and the focus with it, could be
    outside the window (SC 2.4.7 Focus Visible, Level AA; 2026-12-24)."""
    db_path, _, scan_id = seeded_db
    page_id = seed_links(db_path, scan_id)
    for name in ("partners", "map", "contact"):
        _save(db_path, name, "report")
    page = await _open(new_page, live_server, page_id)
    await page.set_viewport_size({"width": size[0], "height": size[1]})
    repeat = _repeat(page)
    await repeat.evaluate("button => button.scrollIntoView({ block: 'center' })")
    await repeat.press("ArrowDown")
    items = _question(page).get_by_role("listitem").get_by_role("button")
    await expect(items.first).to_be_focused()
    await page.keyboard.press("End")
    await expect(items.last).to_be_focused()
    inside = await page.evaluate(
        """() => {
            const list = document.querySelector('[popover]:popover-open').getBoundingClientRect();
            const item = document.activeElement.getBoundingClientRect();
            const middle = (item.top + item.bottom) / 2;
            return list.top >= 0 && list.bottom <= innerHeight
                && middle > list.top && middle < list.bottom;
        }"""
    )
    assert inside
