"""The outlines in the page inspector's saved copy: what each says, and pressing one.

A flagged element that nobody has checked has a dashed red line, and a checked
one a solid green line with a check mark, so a reviewer who comes back sees what
is left (the developer's request, 2026-12-23). While Manual review is open, a
yellow ring marks what goes with the element the reader is on. An outline can be
pressed, or Enter on it: Manual review opens on that element, with focus on its
question. So a flagged link is not followed, and a flagged list box stays closed.
What is only in a flagged part of the page, such as a field in a form, still works.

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
    RINGED,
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


async def test_an_outline_shows_on_every_color(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """A red button had no outline that anyone could see, and on a dark page it was
    faint (SC 1.4.11 Non-text Contrast, Level AA; 2026-12-24). White goes beside the
    line. What the page itself draws round an element stays."""
    base, scan_id = live_server
    parts = {
        "apply": '<button id="apply" class="red">Apply</button>',
        "menu": '<a id="menu" href="/menu" style="display:block">Menu</a>',
        "tag": '<span id="tag" class="red">New</span>',
        "home": '<a id="home" href="/home">Home</a>',
    }
    capture = (
        "<!doctype html><html><head><style>.red { background: #be001e; color: white; "
        "box-shadow: 0 4px 12px rgba(0, 0, 0, 0.4) }</style></head><body>"
        f"{''.join(f'<p>{part}</p>' for part in parts.values())}</body></html>"
    )
    findings = [(f"#{name}", part) for name, part in parts.items()]
    page_id = seed(seeded_db[0], scan_id, capture, "color-case", findings)
    page = await open_inspector(new_page, base, scan_id, page_id, "color-case")
    white, own = "rgb(255, 255, 255) 0px 0px 0px", "rgba(0, 0, 0, 0.4) 0px 4px 12px 0px"
    for name, shadow in {
        "apply": f"{white} 1px, {white} 2px inset, {own}",
        "menu": f"{white} 1px, {white} 2px inset",
        "tag": f"{white} 1px, {white} 2px inset, {own}",
        # Its first letter is at the very edge, where white would hide white.
        "home": f"{white} 1px",
    }.items():
        await expect(_copy(page).locator(f"#{name}")).to_have_css("box-shadow", shadow)
    await _looks(page, "menu", "dashed", RED)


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


# Two of one kind, each larger than the 44px that a press may miss by.
WIDE = [
    f'<p id="{name}" class="note" style="width:300px;height:60px;margin:0 0 60px">Open daily.</p>'
    for name in ("first", "second")
]


async def test_the_pages_own_rules_do_not_reach_the_marks(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Some sites have a rule for every ``div``. A white background in one hid the
    words of each element that had a ring, and of the one with the number. A
    largest width of 100% left nothing of a ring (2026-12-23)."""
    base, scan_id = live_server
    capture = (
        "<!doctype html><html><head><style>div { background: white; max-width: 100% }</style>"
        f"</head><body style='margin:40px'>{''.join(WIDE)}</body></html>"
    )
    findings = [("#first", WIDE[0]), ("#second", WIDE[1])]
    page_id = seed(seeded_db[0], scan_id, capture, "wide-case", findings)
    page = await open_inspector(new_page, base, scan_id, page_id, "wide-case")
    await open_manual_review(page)
    await rings_round(page, "second")
    drawn = _copy(page).locator("#axcess-marks div")
    # The rings, the lines, and one of each.
    await expect(drawn).to_have_count(4)
    for part in (*(drawn.nth(at) for at in range(4)), _copy(page).locator("#axcess-spotlight")):
        await expect(part).to_have_css("background-color", "rgba(0, 0, 0, 0)")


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


# Whether all of an element of the saved copy, by id, is on the reader's screen,
# below the sticky top bar, with room for the numbered label over it.
ON_SCREEN = f"""(id) => {{
    const copy = document.querySelector('iframe[title^="Saved copy"]').getBoundingClientRect();
    const at = {DOC}.getElementById(id).getBoundingClientRect();
    const bar = parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop);
    return copy.top + at.top - 30 >= Math.max(bar, copy.top)
        && copy.top + at.bottom <= Math.min(innerHeight, copy.bottom);
}}"""


async def test_the_element_stays_on_the_screen_as_manual_review_opens(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Manual review opens above the copy and pushes it down. The element it asks
    about must not end up below the screen (SC 2.4.11 Focus Not Obscured
    (Minimum), Level AA, is the nearest criterion)."""
    base, scan_id = live_server
    page_id = seed_links(
        seeded_db[0], scan_id, style="margin:0 0 24px", around="padding:200px 0 900px"
    )
    page = await open_inspector(new_page, base, scan_id, page_id, CONTRAST)
    await settled(page)
    assert await page.evaluate(ON_SCREEN, "partners")
    await open_manual_review(page)
    await settled(page)
    assert await page.evaluate(ON_SCREEN, "partners")
    assert await page.evaluate("scrollY") == 0


async def test_pressing_an_outline_opens_its_review(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The way to an element that a person sees on the page (the developer's
    request, 2026-12-23). These are links: none is followed."""
    base, scan_id = live_server
    db_path = seeded_db[0]
    # Room over the links and under them, so that the copy can scroll to each.
    page_id = seed_links(db_path, scan_id, style="margin:0 0 24px", around="padding:200px 0 900px")
    page = await open_inspector(new_page, base, scan_id, page_id, CONTRAST)
    await settled(page)
    await page.evaluate(f"() => {{ {DOC}.defaultView.__sameCopy = true; }}")
    copy = _copy(page)

    # Every drawer is closed: Manual review opens, on that element. It pushes
    # the copy down, so the copy scrolls to keep the element on the screen, also
    # where little of the copy is left on it, as in this window.
    await copy.locator("#map").click()
    await _is_at(page, 3)
    await _looks(page, "map", "solid", NAVY)
    await settled(page)
    assert await page.evaluate(ON_SCREEN, "map")
    at = f"() => {DOC}.defaultView.scrollY"
    before = await page.evaluate(at)
    assert before > 0
    # From here the copy stays where it is, so the next one is where the reader
    # saw it. The stepper brings its element to the middle.
    await copy.locator("#contact").click()
    await _is_at(page, 4)
    await settled(page)
    assert await page.evaluate(at) == before
    await _step(page, "Next element").click()
    await settled(page)
    assert await page.evaluate(at) != before
    assert await page.evaluate(ON_SCREEN, "hours")

    # Tab goes on from the question to its answers.
    await copy.locator("#contact").click()
    await _is_at(page, 4)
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


async def _drag(page: Any, start: tuple[float, float], end: tuple[float, float]) -> None:
    """Press the pointer down at one place in the window, and let it go at another.

    Not with ``page.mouse``. When the button is held, its ``move`` first waits for
    a timer in every frame, in case the page starts to drag something, and no
    timer runs in the saved copy. It never came back, and the whole run was
    stopped at its time limit (2026-12-23).
    """
    client = await page.context.new_cdp_session(page)

    async def mouse(kind: str, x: float, y: float, *, held: bool, clicks: int = 0) -> None:
        await client.send(
            "Input.dispatchMouseEvent",
            {
                "type": kind,
                "x": x,
                "y": y,
                "button": "left",
                "buttons": int(held),
                "clickCount": clicks,
            },
        )

    (left, top), (right, bottom) = start, end
    await mouse("mouseMoved", left, top, held=False)
    await mouse("mousePressed", left, top, held=True, clicks=1)
    for step in range(1, 6):
        x, y = left + (right - left) * step / 5, top + (bottom - top) * step / 5
        await mouse("mouseMoved", x, y, held=True)
    await mouse("mouseReleased", right, bottom, held=False, clicks=1)
    await client.detach()


async def _select_words(page: Any) -> None:
    """Drag over the first words of the paragraph, as to copy them."""
    box = await _copy(page).locator("#hours").bounding_box()
    assert box
    await _drag(page, (box["x"] + 4, box["y"] + 12), (box["x"] + 160, box["y"] + 12))
    assert await page.evaluate(f"() => {DOC}.getSelection().toString().length > 5")


async def _watch_presses(page: Any) -> None:
    """From now on, note each press that is left to the saved page (``_left``).

    It ends there: a link that is followed takes the saved copy away, with the
    live site in its place.
    """
    await page.evaluate(
        f"""() => {{
            window.__left = [];
            {DOC}.defaultView.addEventListener('click', (event) => {{
                if (!event.defaultPrevented) window.__left.push(event.target.id);
                event.preventDefault();
            }});
        }}"""
    )


async def _left(page: Any) -> list[str]:
    """What was pressed there and left to the page, by id."""
    left: list[str] = await page.evaluate("window.__left")
    return left


async def _opens(page: Any, name: str) -> bool:
    """Whether a press near the lower edge of this list box is left to it. It
    opens on the press down, before the click."""
    left_alone: bool = await page.evaluate(
        f"""(name) => {{
            const box = {DOC}.getElementById(name);
            const at = box.getBoundingClientRect();
            return box.dispatchEvent(new MouseEvent('mousedown', {{
                bubbles: true, cancelable: true, clientX: at.left + 12, clientY: at.bottom - 2,
            }}));
        }}""",
        name,
    )
    return left_alone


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
    await _drag(page, (topic["x"] + 20, topic["y"] + 10), (away["x"] + 200, away["y"] - 30))
    # What is not flagged: another link, and the empty space where the last line
    # of a flagged one ends.
    await _watch_presses(page)
    await _copy(page).locator("#plain").click()
    assert await _left(page) == ["plain"]
    await _step(page, "Previous element").click()
    await expect(place).to_contain_text("Flagged element 2 of 3")
    [first, last] = await page.evaluate(LINES)
    await page.mouse.click(first[2] - 20, last[3] - 2)
    await page.wait_for_timeout(500)
    await expect(place).to_contain_text("Flagged element 2 of 3")
    await expect(review).to_have_attribute("aria-expanded", "false")


async def test_what_is_drawn_round_an_element_takes_a_press_too(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The box round the current one is outside its edge, and so is a ring. A
    press on them did nothing, and showed no hand (2026-12-23)."""
    base, scan_id = live_server
    capture = f"<!doctype html><html><body style='margin:40px'>{''.join(WIDE)}</body></html>"
    findings = [("#first", WIDE[0]), ("#second", WIDE[1])]
    page_id = seed(seeded_db[0], scan_id, capture, "wide-case", findings)
    page = await open_inspector(new_page, base, scan_id, page_id, "wide-case")
    await settled(page)
    first = await _copy(page).locator("#first").bounding_box()
    assert first
    middle = first["y"] + first["height"] / 2
    # Past the box is the page.
    await page.mouse.click(first["x"] - 12, middle)
    await page.wait_for_timeout(500)
    await expect(_drawer_button(page, "Manual review")).to_have_attribute("aria-expanded", "false")
    await page.mouse.click(first["x"] - 6, middle)
    await _is_at(page, 1, 2)

    # A "yes" would include the other one, so it has a ring now.
    await rings_round(page, "second")
    await settled(page)
    await _copy(page).locator("#second").scroll_into_view_if_needed()
    second = await _copy(page).locator("#second").bounding_box()
    assert second
    await page.mouse.click(second["x"] + 100, second["y"] + second["height"] + 3)
    await _is_at(page, 2, 2)


# A flagged link of 24px with other things 4px from each of its sides: a link,
# one that has no address, a list box, and plain words.
def _box(left: int, top: int) -> str:
    return f'style="position:absolute;left:{left}px;top:{top}px;width:24px;height:24px"'


SMALL = [
    '<a id="home" href="/home">Home</a>',
    f'<a id="map" href="/map" {_box(200, 100)}>M</a>',
]
CROWDED_CAPTURE = (
    f"<!doctype html><html><body style='margin:0;height:300px'>{''.join(SMALL)}"
    f'<a id="site" href="/site" {_box(228, 100)}>S</a><a id="old" {_box(172, 100)}>O</a>'
    f'<select id="topic" {_box(200, 72)}><option>All</option></select>'
    f'<span id="words" {_box(200, 128)}>words</span></body></html>'
)


async def test_a_small_one_takes_no_press_meant_for_what_is_beside_it(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """It takes presses round it, up to 44px across, so that it is easy to hit
    (SC 2.5.5 Target Size (Enhanced), Level AAA). It took those on the next link
    too, so that link's own place opened the review of this one (2026-12-23)."""
    base, scan_id = live_server
    findings = [("#home", SMALL[0]), ("#map", SMALL[1])]
    page_id = seed(seeded_db[0], scan_id, CROWDED_CAPTURE, "small-case", findings)
    page = await open_inspector(new_page, base, scan_id, page_id, "small-case")
    await settled(page)
    await _watch_presses(page)
    # Each of these is 6px from the flagged link.
    await _copy(page).locator("#site").click(position={"x": 2, "y": 12})
    await _copy(page).locator("#old").click(position={"x": 22, "y": 12})
    assert await _left(page) == ["site", "old"]
    assert await _opens(page, "topic")
    await expect(element_status(page)).to_contain_text("Flagged element 1 of 2")
    review = _drawer_button(page, "Manual review")
    await expect(review).to_have_attribute("aria-expanded", "false")

    # Nothing there to press but the flagged link.
    await _copy(page).locator("#words").click(position={"x": 12, "y": 2})
    await _is_at(page, 2, 2)
    assert await _left(page) == ["site", "old"]


# A heading, and a form with what still works in a copy that runs no scripts, and
# with a link and a button, which do not.
FORM = [
    '<h1 id="title">Ask us</h1>',
    '<form id="form" action="/send"><p><label id="agree"><input id="yes" type="checkbox"> '
    'I agree</label></p><p><textarea id="message" rows="3"></textarea></p>'
    '<p><select id="topic"><option>Any topic</option><option>Jobs</option></select></p>'
    '<details id="hours"><summary id="more">Hours</summary><p>From nine to five</p></details>'
    '<p><a id="terms" href="/terms">Terms</a> <button id="send">Send</button></p></form>',
]
FORM_CAPTURE = f"<!doctype html><html><body style='margin:40px'>{''.join(FORM)}</body></html>"


async def test_a_control_in_a_flagged_part_keeps_its_press(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """A press on a field in a flagged form opened the form's review, and so did
    Enter in its text box (2026-12-23). A link would replace the copy with the
    live site, and a button does nothing there, so those two do open it."""
    base, scan_id = live_server
    findings = [("#title", FORM[0]), ("#form", FORM[1])]
    page_id = seed(seeded_db[0], scan_id, FORM_CAPTURE, "form-case", findings)
    page = await open_inspector(new_page, base, scan_id, page_id, "form-case")
    await settled(page)
    copy, message = _copy(page), _copy(page).locator("#message")
    await message.click()
    await page.keyboard.type("One")
    await page.keyboard.press("Enter")
    await page.keyboard.type("Two")
    await expect(message).to_have_value("One\nTwo")
    # By its words, and by keyboard.
    await copy.locator("#agree").click(position={"x": 40, "y": 8})
    await expect(copy.locator("#yes")).to_be_checked()
    await copy.locator("#yes").press("Space")
    await expect(copy.locator("#yes")).not_to_be_checked()
    await copy.locator("#more").click()
    await expect(copy.locator("#hours")).to_have_attribute("open", "")
    await copy.locator("#more").press("Enter")
    await expect(copy.locator("#hours")).not_to_have_attribute("open", "")
    assert await _opens(page, "topic")
    await page.wait_for_timeout(QUIET_MS)
    await expect(_drawer_button(page, "Manual review")).to_have_attribute("aria-expanded", "false")
    await expect(element_status(page)).to_contain_text("Flagged element 1 of 2")

    await copy.locator("#terms").click()
    await _is_at(page, 2, 2)
    await _step(page, "Previous element").click()
    await page.wait_for_timeout(QUIET_MS)
    await copy.locator("#send").press("Enter")
    await _is_at(page, 2, 2)
    await expect(message).to_have_value("One\nTwo")


# A picture with a field on it, and a field with its own name on it, as many
# pages lay them out. The picture and the name are flagged.
def _over(left: int, top: int, width: int, height: int, more: str = "") -> str:
    return (
        f'style="position:absolute;left:{left}px;top:{top}px;width:{width}px;'
        f'height:{height}px;{more}"'
    )


OVER = [
    f'<div id="picture" {_over(0, 0, 600, 200, "background:#345")}></div>',
    f'<label id="name" for="who" {_over(12, 310, 80, 20, "pointer-events:none")}>Your name</label>',
]
OVER_CAPTURE = (
    f"<!doctype html><html><body style='margin:0;height:600px'>{OVER[0]}"
    f'<input id="find" {_over(100, 80, 300, 40)}><input id="who" {_over(0, 300, 300, 40)}>'
    f"{OVER[1]}</body></html>"
)


async def test_the_smaller_of_two_that_overlap_takes_the_press(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """A press on the field over a flagged picture opened the picture's review
    (2026-12-23). One on a flagged name that lies on its field is for the name."""
    base, scan_id = live_server
    findings = [("#picture", OVER[0]), ("#name", OVER[1])]
    page_id = seed(seeded_db[0], scan_id, OVER_CAPTURE, "over-case", findings)
    page = await open_inspector(new_page, base, scan_id, page_id, "over-case")
    await settled(page)
    copy = _copy(page)
    await copy.locator("#find").click()
    await page.keyboard.type("jobs")
    await expect(copy.locator("#find")).to_have_value("jobs")
    await expect(_drawer_button(page, "Manual review")).to_have_attribute("aria-expanded", "false")
    # At the name's own place, where the press lands on the field under it.
    await copy.locator("#who").click(position={"x": 40, "y": 20})
    await _is_at(page, 2, 2)
    await page.wait_for_timeout(QUIET_MS)
    await copy.locator("#who").click(position={"x": 250, "y": 20})
    await page.keyboard.type("Ada")
    await expect(copy.locator("#who")).to_have_value("Ada")
    await copy.locator("#picture").click(position={"x": 20, "y": 20})
    await _is_at(page, 1, 2)


async def test_a_page_that_is_flagged_as_a_whole_takes_no_press(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Everything is in it, and it has no outline. So Enter on any control, or a
    screen reader's press on any words, opened the review (2026-12-23)."""
    base, scan_id = live_server
    capture = (
        "<!doctype html><html><head><title>Whole page</title></head><body>"
        "<h1 id='top'>Opening hours</h1><button id='more'>Show more</button></body></html>"
    )
    page_id = seed(seeded_db[0], scan_id, capture, "whole-case", [("html", "<html>")])
    page = await open_inspector(new_page, base, scan_id, page_id, "whole-case")
    await settled(page)
    await _watch_presses(page)
    await _tab_into_copy(page)
    await expect(_copy(page).locator("#more")).to_be_focused()
    await page.keyboard.press("Enter")
    # A screen reader's press has no place, as one made by a script has none.
    await page.evaluate(f"() => {DOC}.getElementById('top').click()")
    assert await _left(page) == ["more", "top"]
    await expect(_drawer_button(page, "Manual review")).to_have_attribute("aria-expanded", "false")


# Two of one kind in a panel that scrolls, the second of them far below.
IN_PANEL = [f'<button id="{name}" class="save">Save</button>' for name in ("near", "far")]
PANEL_CAPTURE = (
    "<!doctype html><html><body style='margin:0'>"
    "<div id='panel' style='height:200px;overflow:auto;position:relative'>"
    f"{IN_PANEL[0]}<p style='margin:6000px 0 0'>{IN_PANEL[1]}</p></div></body></html>"
)


async def test_the_marks_follow_what_a_panel_scrolls_into_view(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """One that is far from the view is not measured in every frame, so that
    hundreds of them cost little. So when a panel inside the page brings it into
    view, that has to be noticed at once (2026-12-23)."""
    base, scan_id = live_server
    findings = [("#near", IN_PANEL[0]), ("#far", IN_PANEL[1])]
    page_id = seed(seeded_db[0], scan_id, PANEL_CAPTURE, "panel-case", findings)
    page = await open_inspector(new_page, base, scan_id, page_id, "panel-case")
    await open_manual_review(page)
    await settled(page)
    # A "yes" would include it, but the panel hides it, and its ring.
    await expect(_question(page).get_by_role("checkbox")).to_be_checked()
    await rings_round(page)

    frames = await page.evaluate(
        f"""async () => {{
            const far = {DOC}.getElementById('far');
            let [measured, frames] = [false, 0];
            far.getBoundingClientRect = () => {{
                measured = true;
                return Element.prototype.getBoundingClientRect.call(far);
            }};
            for (let i = 0; i < 30; i += 1) {{
                await new Promise(requestAnimationFrame);
                frames += measured;
                measured = false;
            }}
            delete far.getBoundingClientRect;
            return frames;
        }}"""
    )
    # Its full look comes once in 60 frames.
    assert frames <= 1

    ringed = await page.evaluate(
        f"""async () => {{
            {DOC}.getElementById('panel').scrollTop = 6000;
            await new Promise(requestAnimationFrame);
            await new Promise(requestAnimationFrame);
            return ({RINGED})();
        }}"""
    )
    assert ringed == ["far"]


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
