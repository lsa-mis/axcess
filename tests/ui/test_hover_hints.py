"""Words that need explaining say what they mean on hover.

The Issues table's How sure and Where it shows tags carry the glossary's own sentences,
the column headers say what their column counts, the priority band says what
it ranks, a level badge names its level, and a status chip says whose
decision it is. The glossary, where each meaning is printed beside its tag,
adds no hint of its own.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from .conftest import ALL_HOW_SURE

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")

LANE_HELP = {
    "Mostly sure": (
        "A rule check (axe or Alfa) failed. These checks follow fixed rules, so they give the "
        "same result every time. Look at each occurrence on the page, fix it, test the fix, then "
        "scan again to see if it is still found."
    ),
    "Measured": (
        "The browser measured this on the page. No AI was used. A measurement can still miss "
        "how a person uses the page, so check each occurrence before you report it."
    ),
    "Not sure": (
        "Axcess found a possible problem, but it cannot be certain. This happens with checks "
        "such as the AI review, the image text check, or a rule check that cannot decide. A "
        "person must decide whether it is a real problem before you report it."
    ),
    "For information": (
        "Recorded for context. This is not a problem to fix. For example, an image whose text "
        "description (alt text) already matches the words in the image."
    ),
}
FOUND_BY_HELP = {
    "At page load": (
        "Found when the page first loads. It can come from a rule check, a browser check "
        "(such as the keyboard check), or the AI review."
    ),
    "After clicking": (
        "Found only after Axcess clicked something that opens more of the page, such as a "
        "menu, a tab, or a pop-up window (dialog). To see the problem yourself, click the "
        "same thing. Axcess never clicks links."
    ),
    "In an image": (
        "Found by the image text check. It looks at words inside an image and compares them "
        "to the image's text description (alt text), which a screen reader reads aloud."
    ),
}


async def _hints(scope: Any, words: dict[str, str]) -> list[tuple[str, str | None]]:
    """``(word, title)`` for every span in ``scope`` whose text is one of ``words``."""
    return [
        (word, title)
        for word, title in await scope.evaluate(
            """(root, words) => [...root.querySelectorAll('span')]
                .filter((el) => words.includes(el.textContent.trim()) && !el.querySelector('span'))
                .map((el) => [el.textContent.trim(), el.getAttribute('title')])""",
            list(words),
        )
    ]


async def test_issue_tags_headers_and_bands_explain_themselves(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any
) -> None:
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        await page.goto(
            f"{base}/app/scans/{scan_id}/issues?{ALL_HOW_SURE}", wait_until="networkidle"
        )
        table = page.get_by_role("table", name="Accessibility issue types")
        body = table.locator("tbody")

        lanes = await _hints(body, LANE_HELP)
        found_by = await _hints(body, FOUND_BY_HELP)
        assert lanes and found_by
        assert all(title == LANE_HELP[word] for word, title in lanes), lanes
        assert all(title == FOUND_BY_HELP[word] for word, title in found_by), found_by

        headers = {
            "How sure": (
                "How sure Axcess is that this issue type is a real problem: "
                "Mostly sure, Measured, Not sure, or For information."
            ),
            "Where it shows": (
                "Where this issue type shows up: at page load, after clicking, or in an image."
            ),
            # Names who makes each rule check: testers asked "axe or Siteimprove?".
            "Check": (
                "Which check found this issue type. Rule check (axe) uses axe-core, made by "
                "Deque. Rule check (Alfa) uses Alfa, made by Siteimprove."
            ),
        }
        # On the sort button, the header's focusable part, so a screen reader
        # reads it as the button's description.
        for name, hint in headers.items():
            # The sort button by its own name: How sure's header also holds a "?".
            button = table.get_by_role("columnheader", name=name, exact=False).get_by_role(
                "button", name=name, exact=True
            )
            await playwright_async.expect(button).to_have_attribute("title", hint)
            # The description says what the button does, then the hint: a
            # sort button read only as "Page title, button" did not say it
            # sorts (SortHeader, 2026-12-02).
            await playwright_async.expect(button).to_have_accessible_description(
                f"Sorts the table by this column. {hint}"
            )
            # The column header's name stays the column's own words.
            header = table.get_by_role("columnheader", name=name, exact=False)
            await playwright_async.expect(header).not_to_have_accessible_name(
                re.compile("Sorts the table")
            )
        await playwright_async.expect(
            table.get_by_role("columnheader", name="Priority", exact=False).get_by_role(
                "button", name="Priority", exact=True
            )
        ).to_have_attribute(
            "title",
            re.compile(r"^High, Medium, or Low, from the impact rating of this issue type"),
        )

        bands = await _hints(body, {"High": "", "Medium": "", "Low": ""})
        assert bands, "no priority band in the seeded issues"
        assert all(title and title.startswith("Look at these") for _, title in bands), bands

        levels = await body.evaluate(
            """(root) => [...root.querySelectorAll('span[title^="Level "]')]
                .map((el) => [el.textContent.replace('Level', '').trim(), el.title])"""
        )
        assert levels, "no level badge in the seeded issues"
        for level, title in levels:
            assert title.startswith(f"Level {level}: "), (level, title)
            assert "Web Content Accessibility Guidelines (WCAG)" in title

        # The glossary prints each meaning beside its tag, so its tags add none,
        # and it spells out the priority bands for those who cannot hover.
        await page.get_by_role(
            "button", name='What "Mostly sure", "Not sure" and the other labels mean', exact=True
        ).click()
        terms = page.get_by_role("term")
        await playwright_async.expect(terms.filter(has_text="Not sure")).to_be_visible()
        assert await terms.locator("[title]").count() == 0
        await playwright_async.expect(
            page.get_by_role(
                "heading", name="Priority: which issue types to look at first", level=3
            )
        ).to_be_visible()
        await playwright_async.expect(
            page.get_by_role("definition").filter(has_text="a critical problem, even on 1 page")
        ).to_be_visible()
    finally:
        await page.context.close()


async def test_a_status_chip_says_whose_decision_it_is(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any
) -> None:
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        await page.goto(f"{base}/app/scans/{scan_id}/findings", wait_until="networkidle")
        chip = page.locator("span[title]", has_text=re.compile(r"^New$")).first
        await playwright_async.expect(chip).to_have_attribute(
            "title", "No one has set a status for it in this report yet."
        )
    finally:
        await page.context.close()


async def test_keyboard_focus_keeps_the_hint_as_the_description(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any
) -> None:
    """In the "Always" setting a focused control shows its hint and keeps its title.

    The visible hint used to take the title away while it showed, so a screen
    reader lost the description exactly when the control had focus.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.add_init_script(
        "localStorage.setItem('axcess.preferences', JSON.stringify({hints: 'always'}))"
    )
    try:
        await page.goto(
            f"{base}/app/scans/{scan_id}/issues?{ALL_HOW_SURE}", wait_until="networkidle"
        )
        table = page.get_by_role("table", name="Accessibility issue types")
        # The sort button; the header also holds the "?" (HelpTip) since 2026-11-16.
        button = table.get_by_role("columnheader", name="How sure", exact=False).get_by_role(
            "button", name="How sure", exact=True
        )
        hint = (
            "How sure Axcess is that this issue type is a real problem: "
            "Mostly sure, Measured, Not sure, or For information."
        )
        await button.focus()
        await playwright_async.expect(page.get_by_text(hint, exact=True)).to_be_visible()
        await playwright_async.expect(button).to_have_attribute("title", hint)
        await playwright_async.expect(button).to_have_accessible_description(
            f"Sorts the table by this column. {hint}"
        )
    finally:
        await page.context.close()


async def test_hovering_keeps_the_hint_as_the_description(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any
) -> None:
    """Under a pointer the title is parked (no double tooltip), but not the description.

    A screen reader user may also use a pointer: while the visible hint shows,
    the words stay the control's description, and the title comes back after.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.add_init_script(
        "localStorage.setItem('axcess.preferences', JSON.stringify({hints: 'always'}))"
    )
    try:
        await page.goto(
            f"{base}/app/scans/{scan_id}/issues?{ALL_HOW_SURE}", wait_until="networkidle"
        )
        table = page.get_by_role("table", name="Accessibility issue types")
        # The sort button; the header also holds the "?" (HelpTip) since 2026-11-16.
        button = table.get_by_role("columnheader", name="How sure", exact=False).get_by_role(
            "button", name="How sure", exact=True
        )
        hint = (
            "How sure Axcess is that this issue type is a real problem: "
            "Mostly sure, Measured, Not sure, or For information."
        )
        await button.hover()
        await playwright_async.expect(page.get_by_text(hint, exact=True)).to_be_visible()
        await playwright_async.expect(button).not_to_have_attribute("title", hint)
        await playwright_async.expect(button).to_have_accessible_description(
            f"Sorts the table by this column. {hint}"
        )
        # Moving away puts the title back and removes the description it added.
        await page.mouse.move(5, 5)
        await playwright_async.expect(button).to_have_attribute("title", hint)
        assert await button.get_attribute("aria-description") is None
    finally:
        await page.context.close()
