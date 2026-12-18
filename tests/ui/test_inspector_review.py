"""A person's review in the page inspector, driven by keyboard alone.

"Manual review", one of the drawers above the page, is the review form
itself (2026-12-15): the element it is for, "Checked by a person" (three
radios), Issue notes and "Save review", which saves and keeps the form open.
Previous / Next change which element it is for. An unsaved edit is kept
while the reader steps between elements or opens another drawer, and the
drawer's button then says "Not saved yet". Leaving the page with one asks
first: the app's own dialog for a link or Back, the browser's question for a
reload. Leaving anyway discards it.
"""

from __future__ import annotations

import gzip
import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from ._inspector_case import open_inspector, open_manual_review, seed
from .test_accessibility_axe import _AXE_TAGS, _AXE_TEXT, _render_violations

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


def _reviews(db_path: Path) -> list[tuple[str, str | None, str]]:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            "SELECT f.target_selector, r.decision, r.notes FROM occurrence_reviews r "
            "JOIN page_a11y_findings f ON f.id = r.a11y_finding_id ORDER BY f.id"
        ).fetchall()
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


# The Manual review button's name while the element on screen has an unsaved
# review. Chromium puts a space around the hidden comma (the button lays out
# its parts as flex items), which a screen reader does not say.
UNSAVED = re.compile(r"^Manual review\s*, Not saved yet\s*$")


def _drawer_button(page: Any, name: str) -> Any:
    """One of the Analysis bar's drawer buttons, by the start of its name."""
    bar = page.get_by_role("group", name="Issue and element details", exact=True)
    return bar.get_by_role("button", name=re.compile(rf"^{re.escape(name)}"))


async def test_review_by_keyboard_alone(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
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

    panel = page.get_by_role("group", name="The flagged element you are on")
    checked = panel.get_by_role("group", name="Checked by a person")
    not_yet = checked.get_by_role("radio", name="Not checked yet")
    report = checked.get_by_role("radio", name="Checked: a problem to report")
    repeat = checked.get_by_role("radio", name="Checked: a repeat of one already reported")
    notes = panel.get_by_role("textbox", name="Issue notes")
    save = panel.get_by_role("button", name="Save review")
    status = panel.get_by_role("status")

    # The form shows at once: no "Review this element" button, no dialog.
    await expect(panel).to_contain_text("Element: Button")
    await expect(panel.get_by_role("button", name="Review this element")).to_have_count(0)
    await expect(page.get_by_role("dialog")).to_have_count(0)
    await expect(not_yet).to_be_checked()
    # The notes start as a suggestion from the scan, said so in the hint.
    await expect(notes).to_have_value("The button: Edge case.")
    await expect(notes).to_have_accessible_description(
        re.compile(r"^Suggested from the scan\. Read and edit it before you save\.")
    )
    # An unedited suggestion is not an unsaved change.
    await expect(panel).not_to_contain_text("Not saved yet")

    # Tab reaches the chosen radio; choose with the arrow keys, write over the
    # suggestion, save.
    await _tab_to(page, not_yet, limit=10)
    await page.keyboard.press("ArrowDown")
    await expect(report).to_be_checked()
    await expect(panel).to_contain_text("Not saved yet")
    await expect(drawer).to_have_accessible_name(UNSAVED)
    await page.keyboard.press("Tab")
    await expect(notes).to_be_focused()
    await page.keyboard.press("ControlOrMeta+a")
    await page.keyboard.type("The first button has no accessible name.")
    await _tab_to(page, save, limit=3)
    await page.keyboard.press("Enter")

    # Saving keeps the form and focus where they are, and says so.
    await expect(status).to_have_text("Saved.")
    await expect(save).to_be_focused()
    await expect(report).to_be_checked()
    await expect(notes).to_have_value("The first button has no accessible name.")
    await expect(panel).not_to_contain_text("Not saved yet")
    await expect(drawer).to_have_accessible_name("Manual review")
    assert _reviews(db_path) == [("#one", "report", "The first button has no accessible name.")]

    # Next: the second element, with no review yet.
    await page.get_by_role("button", name="Next element").click()
    await expect(not_yet).to_be_checked()
    await expect(notes).to_have_value("The button: Edge case.")
    await expect(status).to_have_text("")

    # An unsaved edit is kept when another drawer is opened and while
    # stepping, and the drawer's button says it is not saved.
    await repeat.check()
    await notes.fill("Draft for the second button.")
    await expect(drawer).to_have_accessible_name(UNSAVED)
    await expect(drawer.get_by_text("Not saved yet")).to_be_visible()
    await _drawer_button(page, "Element information").click()
    await expect(drawer).to_have_attribute("aria-expanded", "false")
    await expect(panel).to_be_hidden()
    await expect(drawer).to_have_accessible_name(UNSAVED)
    await drawer.click()
    await expect(repeat).to_be_checked()
    await expect(notes).to_have_value("Draft for the second button.")
    await page.get_by_role("button", name="Previous element").click()
    await expect(report).to_be_checked()
    await expect(drawer).to_have_accessible_name("Manual review")
    await page.get_by_role("button", name="Next element").click()
    await expect(repeat).to_be_checked()
    await expect(notes).to_have_value("Draft for the second button.")
    assert len(_reviews(db_path)) == 1  # the draft was never saved

    # A reload asks first, with the browser's own question. Leaving anyway
    # discards the unsaved edit; the saved review stays, and the drawer left
    # open is open again.
    asked: list[str] = []

    async def leave(dialog: Any) -> None:
        asked.append(dialog.type)
        await dialog.accept()

    page.once("dialog", leave)
    await page.reload(wait_until="networkidle")
    assert asked == ["beforeunload"]
    await expect(drawer).to_have_attribute("aria-expanded", "true")
    await open_manual_review(page)
    await expect(report).to_be_checked()
    await page.get_by_role("button", name="Next element").click()
    await expect(not_yet).to_be_checked()
    await expect(drawer).to_have_accessible_name("Manual review")


async def test_leaving_with_an_unsaved_review_asks_first(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """A link out of the inspector stops and asks while a review is unsaved.

    The dialog is modal, starts on "Stay on this page", and Escape stays.
    A new view of the same page is not leaving it, and once the review is
    saved, nothing asks.
    """
    base, scan_id = live_server
    page_id = seed(seeded_db[0], scan_id, CAPTURE, RULE, FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await open_manual_review(page)
    panel = page.get_by_role("group", name="The flagged element you are on")
    report = panel.get_by_role("radio", name="Checked: a problem to report")
    notes = panel.get_by_role("textbox", name="Issue notes")
    await report.check()
    await notes.fill("Unsaved notes.")
    reports = page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "link", name="Reports", exact=True
    )
    dialog = page.get_by_role("dialog", name="Leave without saving your review?")
    stay = dialog.get_by_role("button", name="Stay on this page")
    leave = dialog.get_by_role("button", name="Leave without saving")
    inspector = re.compile(rf"/scans/{scan_id}/pages/{page_id}/inspect")

    await reports.click()
    await expect(dialog).to_be_visible()
    await expect(dialog).to_have_accessible_description(
        "A review on this page is not saved yet. If you leave, it is lost. "
        "To keep it, stay and select Save review."
    )
    await expect(stay).to_be_focused()
    await page.keyboard.press("Escape")
    await expect(dialog).to_be_hidden()
    await expect(page).to_have_url(inspector)
    await expect(notes).to_have_value("Unsaved notes.")

    await reports.click()
    await stay.click()
    await expect(dialog).to_be_hidden()
    await expect(page).to_have_url(inspector)
    await expect(report).to_be_checked()

    # HTML view is another view of this page, not leaving it.
    await page.get_by_role("link", name="HTML view", exact=True).click()
    await expect(page).to_have_url(re.compile(r"view=dom"))
    await expect(dialog).to_be_hidden()
    await page.get_by_role("link", name="Page view", exact=True).click()
    # The drawer is still open, and the button still says it is not saved.
    await expect(_drawer_button(page, "Manual review")).to_have_accessible_name(UNSAVED)
    await expect(notes).to_have_value("Unsaved notes.")

    await reports.click()
    await leave.click()
    await expect(page).not_to_have_url(inspector)
    await expect(page.get_by_role("heading", level=1, name="Reports")).to_be_visible()

    # Saved, nothing to lose: the link goes straight there.
    await page.goto(
        f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect?issue=axe:{RULE}",
        wait_until="networkidle",
    )
    await open_manual_review(page)
    await report.check()
    await panel.get_by_role("button", name="Save review").click()
    await expect(panel.get_by_role("status")).to_have_text("Saved.")
    await reports.click()
    await expect(page).not_to_have_url(inspector)
    await expect(dialog).to_have_count(0)


async def test_review_passes_axe_and_fits_narrow_screens(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    base, scan_id = live_server
    page_id = seed(seeded_db[0], scan_id, CAPTURE, RULE, FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await open_manual_review(page)
    panel = page.get_by_role("group", name="The flagged element you are on")
    await expect(panel.get_by_role("button", name="Save review")).to_be_visible()

    violations = await _axe(page, '[aria-label="The flagged element you are on"]')
    assert not violations, _render_violations(violations)

    await page.set_viewport_size({"width": 320, "height": 640})
    assert await page.evaluate("document.documentElement.scrollWidth") <= 320
    box = await panel.bounding_box()
    assert box is not None and box["x"] >= 0 and box["x"] + box["width"] <= 320
    save = panel.get_by_role("button", name="Save review")
    await save.scroll_into_view_if_needed()
    await expect(save).to_be_in_viewport()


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
    await expect(occurrences.nth(0)).to_contain_text('<button id="one"></button>')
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
    information and Manual review are about the element the code shows. An
    unsaved review is kept when the view changes. Page view's copy stays
    laid out behind HTML view (so Element information can measure it), out
    of reach: no region, nothing to focus.
    """
    base, scan_id = live_server
    capture = (
        "<!doctype html><html><body><main>"
        '<button id="one">First</button><p>Some text between.</p><button id="two">Second</button>'
        "</main></body></html>"
    )
    findings = [
        ("#one", '<button id="one">First</button>'),
        ("#two", '<button id="two">Second</button>'),
    ]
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

    # An unsaved review is kept when the view changes.
    await open_manual_review(page)
    await (
        page.locator("#inspect-review-panel")
        .get_by_role("textbox", name="Issue notes")
        .fill("Checked by hand")
    )
    await page.get_by_role("link", name="HTML view", exact=True).click()
    await expect(_drawer_button(page, "Manual review")).to_have_accessible_name(UNSAVED)
    await expect(
        page.locator("#inspect-review-panel").get_by_role("textbox", name="Issue notes")
    ).to_have_value("Checked by hand")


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
    panel = page.get_by_role("group", name="The flagged element you are on")
    notes = panel.get_by_role("textbox", name="Issue notes")
    await expect(notes).not_to_have_value("")
    value: str = await notes.input_value()
    await page.context.close()
    return value


async def test_suggested_notes_use_the_checks_own_contrast_sentence(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The ITS team's contrast notes are this sentence, with the element as its subject."""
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
        "“Low text” <p> element has insufficient color contrast of 2.81 (foreground color: "
        "#555555, background color: #000000, font size: 13.2pt (17.6px), font weight: "
        "normal). Expected contrast ratio of 4.5:1."
    )


async def test_suggested_notes_start_with_the_page_state(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """An element found after a click: the click, the element, the problem, the detail."""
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
        "After clicking “Bonus Points”, “Bonus Points” <div> element has an ARIA attribute "
        'its role does not support. ARIA attribute is not allowed: aria-expanded="true".'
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
        "The link: Links have no name for screen readers."
    )


async def test_mark_not_checked_as_repeats_in_one_press(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Report the first, step through the rest, mark them all as repeats; undo."""
    base, scan_id = live_server
    db_path = seeded_db[0]
    capture = (
        "<!doctype html><html><body><main>"
        '<button id="one"></button><p>A</p><button id="two"></button>'
        '<p>B</p><button id="three"></button></main></body></html>'
    )
    findings = [*FINDINGS, ("#three", '<button id="three"></button>')]
    page_id = seed(db_path, scan_id, capture, RULE, findings)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await open_manual_review(page)
    panel = page.get_by_role("group", name="The flagged element you are on")
    save = panel.get_by_role("button", name="Save review")
    report = panel.get_by_role("radio", name="Checked: a problem to report")
    repeat = panel.get_by_role("radio", name="Checked: a repeat of one already reported")
    notes = panel.get_by_role("textbox", name="Issue notes")
    bulk = panel.get_by_role("button", name=re.compile(r"^Mark \d+ elements? not checked yet as"))

    # Nothing reported in this issue yet: a repeat would be a repeat of
    # nothing, so the bulk button is not offered.
    await expect(save).to_be_visible()
    await expect(bulk).to_have_count(0)
    # It says how to get it, in words where it will appear (2026-11-30).
    hint = panel.get_by_text(
        "Report one element first. Then you can mark the rest as repeats in one press."
    )
    await expect(hint).to_be_visible()

    # Report the first element; then the other two can be marked.
    await report.check()
    await notes.fill("No name on the button.")
    await save.click()
    await expect(panel.get_by_role("status")).to_have_text("Saved.")
    # A note on the second, with no decision, must survive the bulk save.
    await page.get_by_role("button", name="Next element").click()
    await notes.fill("Looked at it.")
    await save.click()

    await expect(bulk).to_have_text("Mark 2 elements not checked yet as repeats")
    await expect(hint).to_have_count(0)
    await expect(bulk).to_have_accessible_description(
        re.compile(r"^Every flagged element in this page state with no review yet")
    )
    # Its own row, under "Save review": saving one element and marking many
    # are different jobs, and the label names exactly what it changes.
    save_box, bulk_box = await save.bounding_box(), await bulk.bounding_box()
    assert save_box and bulk_box and bulk_box["y"] > save_box["y"]

    # By keyboard: one press, said in words, focus on its undo.
    await _tab_to(page, bulk)
    await page.keyboard.press("Enter")
    undo = panel.get_by_role("button", name="Undo 2 repeats")
    await expect(undo).to_be_focused()
    await expect(panel).to_contain_text("2 elements marked as repeats.")
    await expect(repeat).to_be_checked()
    assert _reviews(db_path) == [
        ("#one", "report", "No name on the button."),
        ("#two", "repeat", "Looked at it."),
        ("#three", "repeat", ""),
    ]

    # Undo puts exactly those back, notes kept, and focus returns.
    await page.keyboard.press("Enter")
    await expect(panel).to_contain_text("2 elements set back to not checked yet.")
    await expect(bulk).to_be_focused()
    assert _reviews(db_path) == [
        ("#one", "report", "No name on the button."),
        ("#two", None, "Looked at it."),
        ("#three", None, ""),
    ]
    await expect(page.get_by_role("button", name="Mark as repeat")).to_have_count(0)
