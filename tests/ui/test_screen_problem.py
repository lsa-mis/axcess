"""When a screen cannot be drawn, a message stands in its place, and the menu stays.

Any change to the app gives the code of every screen a new file name. So a
window that is open while Axcess is updated cannot load a screen it has not
opened yet. The whole window then turned into "Unexpected Application Error!"
over a stack trace, with no menu and nothing to press.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from ._inspector_case import open_inspector, open_manual_review, seed
from .test_accessibility_axe import _render_violations, _run_axe
from .test_inspector_review import CAPTURE, FINDINGS, RULE, _notes

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]
playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect

TITLE = "This page did not open"


async def _code_is_gone(page: Any, screen: str) -> re.Pattern[str]:
    """The file with this screen's code has another name since the window was opened."""
    old_file = re.compile(rf"/assets/{screen}-[^/]+\.js$")
    await page.route(old_file, lambda route: route.fulfill(status=404, body=""))
    return old_file


async def test_after_an_update_a_new_screen_opens_with_one_reload(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """By keyboard alone. The error's own words are closed, and in reach."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    old_file = await _code_is_gone(page, "Images")
    main = page.get_by_role("main")
    await main.get_by_role("link", name="Images", exact=True).press("Enter")

    title = main.get_by_role("heading", level=1)
    await expect(title).to_have_text(TITLE)
    await expect(main).to_be_focused()
    # A screen reader hears it, though the shell says that the page has loaded.
    await expect(
        page.get_by_role("status").filter(has_text=f"{TITLE}. Reload the page")
    ).to_have_count(1)
    await expect(page.get_by_role("link", name="Reports", exact=True).first).to_be_visible()

    details = main.get_by_role("button", name="Details for developers", exact=True)
    await expect(details).to_have_attribute("aria-expanded", "false")
    await details.press("Enter")
    await expect(main.get_by_role("region", name="Details for developers")).to_contain_text(
        "/assets/Images-"
    )
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)

    await page.unroute(old_file)
    await main.get_by_role("button", name="Reload this page", exact=True).press("Enter")
    await expect(title).to_have_text("Images")


async def test_a_screen_that_fails_while_drawing_leaves_every_way_out(
    live_server: tuple[str, int], new_page: Any
) -> None:
    base, scan_id = live_server
    page = await new_page(viewport={"width": 320, "height": 640})
    await page.route(
        re.compile(r"/assets/Documents-[^/]+\.js$"),
        lambda route: route.fulfill(
            content_type="text/javascript",
            body="export default () => { throw new Error('Broken on purpose'); };",
        ),
    )
    await page.goto(f"{base}/app/scans/{scan_id}/images", wait_until="networkidle")
    main = page.get_by_role("main")
    title = main.get_by_role("heading", level=1)
    await main.get_by_role("link", name="Documents", exact=True).click()
    await expect(title).to_have_text(TITLE)
    # No sideways scrolling on a phone (SC 1.4.10 Reflow, Level AA).
    assert not await page.evaluate(
        "document.documentElement.scrollWidth > document.documentElement.clientWidth"
    )

    await page.go_back()
    await expect(title).to_have_text("Images")
    await page.go_forward()
    await expect(title).to_have_text(TITLE)
    await main.get_by_role("link", name="Go to Reports", exact=True).click()
    await expect(title).to_have_text("Reports")


async def test_notes_that_are_not_saved_are_asked_about_first(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The message takes the place of the page with the notes, so the question
    comes before it. Staying keeps them."""
    base, scan_id = live_server
    page_id = seed(seeded_db[0], scan_id, CAPTURE, RULE, FINDINGS)
    page = await open_inspector(new_page, base, scan_id, page_id, RULE)
    await open_manual_review(page)
    await page.route("**/review", lambda route: route.abort())
    await _code_is_gone(page, "Scans")
    notes = _notes(page)
    await notes.fill("Not saved anywhere.")

    reports = page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "link", name="Reports", exact=True
    )
    await reports.click()
    dialog = page.get_by_role("dialog", name="Leave without saving your notes?")
    await dialog.get_by_role("button", name="Stay on this page").click()
    await expect(notes).to_have_value("Not saved anywhere.")

    await reports.click()
    await dialog.get_by_role("button", name="Leave without saving").click()
    await expect(page.get_by_role("main").get_by_role("heading", level=1)).to_have_text(TITLE)
