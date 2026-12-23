"""The outlines in the page inspector's saved copy: what each says, and pressing one.

A flagged element that nobody has checked has a dashed red line, and a checked
one a solid green line with a check mark, so a reviewer who comes back sees what
is left (the developer's request, 2026-12-23). While Manual review is open, a
yellow ring marks what goes with the element the reader is on. An outline can be
pressed, or Enter on it: Manual review opens on that element, with focus on its
question. The saved copy is evidence, so nothing in it works as on the live page:
a pressed link is not followed, and a list box stays closed.

Which elements belong together is in test_inspector_repeats. How a screen
reader finds the current one is in test_inspector_screen_reader.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from ._inspector_case import (
    CONTRAST,
    DOC,
    element_status,
    highlight_key,
    open_inspector,
    open_manual_review,
    rings_round,
    seed,
    seed_links,
    settled,
)
from .test_accessibility_axe import _render_violations
from .test_inspector_review import (
    NO,
    YES,
    _answer,
    _axe,
    _drawer_button,
    _panel,
    _press,
    _question,
    _repeat,
    _reviews,
    _step,
)
from .test_inspector_screen_reader import _tab_into_copy

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect

RED, GREEN, NAVY = "rgb(190, 0, 30)", "rgb(0, 121, 107)", "rgb(0, 39, 76)"

# A press on an outline right after another one is left out, for half a second.
QUIET_MS = 600


def _copy(page: Any) -> Any:
    return page.frame_locator('iframe[title^="Saved copy"]')


async def _looks(page: Any, element: str, line: str, color: str) -> None:
    """The element's own line: "dashed" or "solid", and its color."""
    await expect(_copy(page).locator(f"#{element}")).to_have_css("outline-style", line)
    await expect(_copy(page).locator(f"#{element}")).to_have_css("outline-color", color)


def _asked(page: Any) -> Any:
    """The question itself, which takes focus when an outline is pressed."""
    return _question(page).get_by_text("Is this a real problem?", exact=True)


async def _is_at(page: Any, number: int, total: int = 5) -> None:
    """The reader is on this element, with its question open and focused."""
    await expect(element_status(page)).to_contain_text(f"Flagged element {number} of {total}")
    await expect(_drawer_button(page, "Manual review")).to_have_attribute("aria-expanded", "true")
    await expect(_asked(page)).to_be_focused()


async def test_each_outline_says_what_was_answered(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """By the line and a check mark as well as by color (SC 1.4.1 Use of Color,
    Level A). The numbered one the reader is on says it too."""
    base, scan_id = live_server
    page_id = seed_links(seeded_db[0], scan_id)
    page = await open_inspector(new_page, base, scan_id, page_id, CONTRAST)
    await open_manual_review(page)
    copy = _copy(page)
    marks = copy.locator("#axcess-marks [data-axcess-check]")
    in_box = copy.locator("#axcess-spotlight [data-axcess-check]")
    await _looks(page, "partners", "solid", NAVY)
    for left in ("news", "map", "contact", "hours"):
        await _looks(page, left, "dashed", RED)
    await expect(marks).to_have_count(0)
    await expect(in_box).to_have_count(0)

    # Any answer is one: this is what is left, not what is wrong.
    await _press(page, _answer(page, NO))
    await expect(element_status(page)).to_contain_text("Flagged element 2 of 5")
    await _looks(page, "partners", "solid", GREEN)
    await _looks(page, "news", "solid", NAVY)
    await expect(marks).to_have_count(1)
    await _press(page, _answer(page, YES))
    await expect(element_status(page)).to_contain_text("Flagged element 3 of 5")
    for done in ("partners", "news", "contact"):
        await _looks(page, done, "solid", GREEN)
    await _looks(page, "hours", "dashed", RED)
    await expect(marks).to_have_count(3)

    # Back on a checked one, its number stays and its box is green too.
    await _step(page, "Previous element").click()
    await _looks(page, "news", "solid", GREEN)
    await expect(in_box).to_have_count(1)
    await expect(copy.locator("#axcess-spotlight")).to_have_css("border-top-color", GREEN)
    await expect(copy.locator("#axcess-spotlight")).to_have_text("2 of 5")
    await expect(marks).to_have_count(2)

    # The copy opens with them: a checked one is never shown as still to do.
    await page.reload(wait_until="networkidle")
    for done in ("news", "contact"):
        await _looks(page, done, "solid", GREEN)
    await expect(marks).to_have_count(2)
    # An answer that is taken away takes them with it.
    await _press(page, _panel(page).get_by_role("button", name="Clear answer", exact=True))
    await _looks(page, "partners", "solid", NAVY)
    await expect(in_box).to_have_count(0)


async def test_the_rings_show_what_goes_together_while_reviewing(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    base, scan_id = live_server
    page_id = seed_links(seeded_db[0], scan_id)
    page = await open_inspector(new_page, base, scan_id, page_id, CONTRAST)
    # Only while Manual review is open, which is where the words for it are.
    await rings_round(page)
    await open_manual_review(page)
    await rings_round(page, "news", "contact")
    await _drawer_button(page, "Element information").click()
    await rings_round(page)
    await _drawer_button(page, "Manual review").click()
    await rings_round(page, "news", "contact")

    # Before an answer: what a "yes" will include. After it: the same problem,
    # from any of its elements.
    await _press(page, _answer(page, YES))
    await expect(element_status(page)).to_contain_text("Flagged element 3 of 5")
    await rings_round(page, "hours")
    await _step(page, "Previous element").click()
    await rings_round(page, "partners", "contact")
    # One color for "goes with this", never the only sign: a navy edge round it
    # (SC 1.4.11 Non-text Contrast, Level AA), and the line stays on top.
    ring = _copy(page).locator("#axcess-marks > div:first-child > div").first
    await expect(ring).to_have_css("border-top-color", "rgb(255, 203, 5)")
    await expect(ring).to_have_css("outline-color", NAVY)
    line = _copy(page).locator("#axcess-marks > div:last-child > :not([data-axcess-check])").first
    await expect(line).to_have_css("border-top-color", GREEN)


RIGHT_EDGE = [
    '<a id="home" href="/home">Home</a>',
    '<a id="help" href="/help" style="position:absolute;right:0;top:80px">Help</a>',
]


def _right_edge(width: str) -> str:
    return (
        "<!doctype html><html><body style='margin:0;position:relative;"
        f"height:300px;width:{width}'>{''.join(RIGHT_EDGE)}</body></html>"
    )


@pytest.mark.parametrize("width", ["auto", "1600px"], ids=["fits", "wider than the frame"])
async def test_the_marks_fit_an_element_at_the_right_edge(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any, width: str
) -> None:
    """The ring made the page 3px wider, so a scroll bar came at the bottom
    whenever Manual review was opened. On a page that scrolls sideways, the check
    mark was at the edge of the view, with nothing under it (both 2026-12-23)."""
    base, scan_id = live_server
    findings = [("#home", RIGHT_EDGE[0]), ("#help", RIGHT_EDGE[1])]
    page_id = seed(seeded_db[0], scan_id, _right_edge(width), "edge-case", findings)
    page = await open_inspector(new_page, base, scan_id, page_id, "edge-case")
    await settled(page)
    root = f"{DOC}.documentElement"
    hidden = f"() => {root}.scrollWidth - {root}.clientWidth"
    before = await page.evaluate(hidden)

    await open_manual_review(page)
    await rings_round(page, "help")
    assert await page.evaluate(hidden) == before
    await _press(page, _answer(page, YES))
    check = _copy(page).locator("#axcess-marks [data-axcess-check]")
    await expect(check).to_have_count(1)
    assert await page.evaluate(hidden) == before
    link = await _copy(page).locator("#help").bounding_box()
    mark = await check.bounding_box()
    assert link and mark
    assert link["x"] < mark["x"] < link["x"] + link["width"], (link, mark)


async def test_pressing_an_outline_opens_its_review(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The way to an element that a person sees on the page (the developer's
    request, 2026-12-23). These are links: none is followed."""
    base, scan_id = live_server
    db_path = seeded_db[0]
    # Longer than the frame, so that the copy can scroll.
    page_id = seed_links(db_path, scan_id, style="margin:0 0 130px")
    page = await open_inspector(new_page, base, scan_id, page_id, CONTRAST)
    await settled(page)
    await page.evaluate(f"() => {{ {DOC}.defaultView.__sameCopy = true; }}")
    copy = _copy(page)

    # Every drawer is closed: Manual review opens, on that element. It pushes
    # the copy down, so the copy scrolls to show the element.
    await copy.locator("#map").click()
    await _is_at(page, 3)
    await _looks(page, "map", "solid", NAVY)
    await settled(page)
    at = f"() => {DOC}.defaultView.scrollY"
    before = await page.evaluate(at)
    assert before > 0
    # From here the copy stays where it is, so the next one is where the reader
    # saw it. The stepper brings its element to the middle.
    await copy.locator("#news").click()
    await _is_at(page, 2)
    await settled(page)
    assert await page.evaluate(at) == before
    await _step(page, "Previous element").click()
    await settled(page)
    assert await page.evaluate(at) != before

    # Tab goes on from the question to its answers.
    await copy.locator("#news").click()
    await _is_at(page, 2)
    for control in (_question(page).get_by_role("checkbox"), _answer(page, YES)):
        await page.keyboard.press("Tab")
        await expect(control).to_be_focused()

    # Pressing one answers nothing, and the copy is the same one.
    assert _reviews(db_path) == []
    assert await page.evaluate(f"() => {DOC}.defaultView.__sameCopy === true")


# A paragraph, a list box and a link that takes two lines are flagged. The other
# link is not.
MIXED = [
    '<p id="hours" style="width:420px">We are open from nine to five every day of the week.</p>',
    '<select id="topic"><option>Any topic</option><option>Jobs</option></select>',
    '<a id="long" href="/long">Read the whole list of opening hours for all our branches</a>',
]
MIXED_CAPTURE = (
    "<!doctype html><html><body style='margin:40px;font:16px/24px sans-serif'><main>"
    f"{MIXED[0]}<p style='margin:80px 0'>{MIXED[1]}</p>"
    f"<p style='width:320px;margin:80px 0'>{MIXED[2]}</p>"
    "<p style='margin:120px 0'><a id='plain' href='#main'>Nobody flagged this link</a></p>"
    "</main></body></html>"
)
MIXED_FINDINGS = [("#hours", MIXED[0]), ("#topic", MIXED[1]), ("#long", MIXED[2])]

# The two lines of the link in the window: left, top, right and bottom of each.
LINES = f"""() => {{
    const frame = document.querySelector('iframe[title^="Saved copy"]').getBoundingClientRect();
    return [...{DOC}.getElementById('long').getClientRects()].map((r) => [
        frame.left + r.left, frame.top + r.top, frame.left + r.right, frame.top + r.bottom,
    ]);
}}"""


async def _mixed(
    new_page: Any, live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], at: int = 1
) -> Any:
    """That page in the inspector, with the reader on this element."""
    base, scan_id = live_server
    page_id = seed(seeded_db[0], scan_id, MIXED_CAPTURE, "mixed-case", MIXED_FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, "mixed-case")
    for _ in range(1, at):
        await _step(page, "Next element").click()
    await expect(element_status(page)).to_contain_text(f"Flagged element {at} of 3")
    await settled(page)
    return page


async def _select_words(page: Any) -> None:
    """Drag over the first words of the paragraph, as to copy them."""
    box = await _copy(page).locator("#hours").bounding_box()
    assert box
    await page.mouse.move(box["x"] + 4, box["y"] + 12)
    await page.mouse.down()
    await page.mouse.move(box["x"] + 160, box["y"] + 12, steps=5)
    await page.mouse.up()
    assert await page.evaluate(f"() => {DOC}.getSelection().toString().length > 5")


async def test_enter_on_a_flagged_element_opens_its_review(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The keyboard's way to do what a press does (SC 2.1.1 Keyboard, Level A)."""
    page = await _mixed(new_page, live_server, seeded_db)
    copy = _copy(page)
    # Focus that comes in from the app goes to the flagged element, also to one
    # that is no link or button.
    await _tab_into_copy(page)
    await expect(copy.locator("#hours")).to_be_focused()
    await page.keyboard.press("Enter")
    await _is_at(page, 1, 3)
    # On from there in the page's own order: a list box, which stays closed, and
    # a link, which is not followed.
    for number, name in ((2, "topic"), (3, "long")):
        await page.wait_for_timeout(QUIET_MS)
        await _tab_into_copy(page)
        await page.keyboard.press("Tab")
        await expect(copy.locator(f"#{name}")).to_be_focused()
        await page.keyboard.press("Enter")
        await _is_at(page, number, 3)
    await expect(copy.locator("#plain")).to_have_count(1)


async def test_what_does_not_count_as_pressing_an_outline(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    page = await _mixed(new_page, live_server, seeded_db, at=3)
    review = _drawer_button(page, "Manual review")
    place = element_status(page)

    # Selecting its words: a reviewer copies them into the notes.
    await _select_words(page)
    # Letting go somewhere else takes a press back (SC 2.5.2 Pointer
    # Cancellation, Level A).
    away = await _copy(page).locator("#plain").bounding_box()
    topic = await _copy(page).locator("#topic").bounding_box()
    assert away and topic
    await page.mouse.move(topic["x"] + 20, topic["y"] + 10)
    await page.mouse.down()
    await page.mouse.move(away["x"] + 200, away["y"] - 30, steps=5)
    await page.mouse.up()
    # What is not flagged: another link, and the empty space where the last line
    # of a flagged one ends.
    await _copy(page).locator("#plain").click()
    await _step(page, "Previous element").click()
    await expect(place).to_contain_text("Flagged element 2 of 3")
    [first, last] = await page.evaluate(LINES)
    await page.mouse.click(first[2] - 20, last[3] - 2)
    await page.wait_for_timeout(500)
    await expect(place).to_contain_text("Flagged element 2 of 3")
    await expect(review).to_have_attribute("aria-expanded", "false")


async def test_a_double_press_on_an_outline_is_one_press(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Manual review opens above the copy and pushes it down, so the second
    press lands on another outline, or on an answer that nobody has read."""
    page = await _mixed(new_page, live_server, seeded_db)
    for name, number in (("topic", 2), ("hours", 1)):
        await _copy(page).locator(f"#{name}").dblclick()
        await page.wait_for_timeout(QUIET_MS)
        await expect(element_status(page)).to_contain_text(f"Flagged element {number} of 3")
        await expect(_repeat(page)).to_have_attribute("aria-expanded", "false")
    assert _reviews(seeded_db[0]) == []


async def test_a_flagged_list_box_stays_closed(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """It would open on the press down, over the page that is being judged."""
    page = await _mixed(new_page, live_server, seeded_db)
    await page.evaluate(
        f"""() => {{
            {DOC}.addEventListener('mousedown', (event) => {{
                window.__staysClosed = event.defaultPrevented;
            }});
        }}"""
    )
    # Words selected before stay selected there. Pressing it looked like the end
    # of selecting them, and did nothing.
    await _select_words(page)
    await _copy(page).locator("#topic").click()
    await _is_at(page, 2, 3)
    assert await page.evaluate("window.__staysClosed") is True


async def test_an_element_on_two_lines_is_marked_and_pressed_on_both(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Its one big rectangle also covers words that are not in it."""
    page = await _mixed(new_page, live_server, seeded_db, at=3)
    await open_manual_review(page)
    await _press(page, _answer(page, NO))
    await expect(element_status(page)).to_contain_text("Flagged element 1 of 3")
    # One check mark for both.
    await expect(_copy(page).locator("#axcess-marks [data-axcess-check]")).to_have_count(1)
    for line in (0, 1):
        await _copy(page).locator("#long").scroll_into_view_if_needed()
        lines = await page.evaluate(LINES)
        assert len(lines) == 2, lines
        _, top, right, bottom = lines[line]
        await page.mouse.click(right - 6, (top + bottom) / 2)
        await _is_at(page, 3, 3)
        await _step(page, "Previous element").click()
        await expect(element_status(page)).to_contain_text("Flagged element 2 of 3")
        await page.wait_for_timeout(QUIET_MS)


async def test_the_question_mark_shows_what_each_outline_means(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """In the "?" beside Hide highlights: a picture of each, and its words."""
    base, scan_id = live_server
    page_id = seed_links(seeded_db[0], scan_id)
    page = await open_inspector(new_page, base, scan_id, page_id, CONTRAST)
    key = await highlight_key(page)
    await expect(key).to_contain_text(
        "Outlines mark the 5 flagged elements on this page. Press one to review that element."
    )
    await expect(key.get_by_role("listitem")).to_have_text(
        [
            "Not checked yet",
            "Checked",
            "The one you are on. It has a number, and the rest of the page is dimmed.",
            "Goes with the one you are on: the same problem, or what a “yes” will include. "
            "It shows while Manual review is open.",
        ]
    )
    violations = await _axe(page, "[popover]:popover-open")
    assert not violations, _render_violations(violations)
