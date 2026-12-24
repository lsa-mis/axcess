"""Back brings the reader to where they were (hooks/useScrollRestoration.ts).

A browser does this for ordinary pages. Axcess draws its pages after the
address changes, so it has to do it itself.
"""

from __future__ import annotations

from typing import Any

import pytest

from .test_accessibility_axe import _render_violations, _run_axe

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]
playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect


async def _scroll(page: Any, to: int) -> None:
    await page.evaluate("to => window.scrollTo(0, to)", to)
    await page.wait_for_function("to => window.scrollY === to", arg=to)


async def test_each_page_opened_by_its_address_has_its_own_place(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """All of them shared one place, so a page started where another was left."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 400})
    issues, images = (f"{base}/app/scans/{scan_id}/{view}" for view in ("issues", "images"))
    await page.goto(issues, wait_until="networkidle")
    await _scroll(page, 200)

    await page.goto(images, wait_until="networkidle")
    # It is long enough to be scrolled that far, and starts at its top.
    assert await page.evaluate("document.documentElement.scrollHeight - innerHeight") > 200
    assert await page.evaluate("window.scrollY") == 0
    await _scroll(page, 100)

    await page.go_back(wait_until="networkidle")
    await page.wait_for_function("window.scrollY === 200")
    await page.reload(wait_until="networkidle")
    await page.wait_for_function("window.scrollY === 200")

    # Opened anew, the same address starts at its top too.
    await page.goto(images, wait_until="networkidle")
    await page.goto(issues, wait_until="networkidle")
    await page.wait_for_timeout(300)
    assert await page.evaluate("window.scrollY") == 0


async def test_back_focuses_the_link_that_was_followed(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Focus went to the start of the page, and Tab had to be pressed row by row (SC 2.4.3)."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 500})
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    heading, main = page.get_by_role("heading", level=1), page.locator("#main")
    table = page.get_by_role("table", name="Accessibility issue types")
    link = table.get_by_role("rowheader").get_by_role("link").last
    await link.focus()
    left = await page.evaluate("window.scrollY")
    assert left > 0
    await page.keyboard.press("Enter")
    await expect(heading).not_to_have_text("Issues")
    await expect(main).to_be_focused()

    await page.go_back()
    await expect(link).to_be_focused()
    assert abs(await page.evaluate("window.scrollY") - left) <= 1
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)

    # No link was followed from the issue type's page: focus is on its content.
    await page.go_forward()
    await expect(heading).not_to_have_text("Issues")
    await expect(main).to_be_focused()


async def test_back_tells_two_links_to_one_address_apart(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Coverage names the page of what Axcess found more than once."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/coverage", wait_until="networkidle")
    links = page.locator("#main a[href='/app/coverage/found']")
    assert await links.count() > 1
    for link in (links.last, links.first):
        await link.focus()
        await page.keyboard.press("Enter")
        await page.wait_for_url("**/coverage/found")
        await expect(page.locator("#main")).to_be_focused()
        await page.go_back()
        await expect(link).to_be_focused()


async def test_back_forgets_a_link_the_reader_did_not_leave_by(
    live_server: tuple[str, int], new_page: Any
) -> None:
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    heading, main = page.get_by_role("heading", level=1), page.locator("#main")
    table = page.get_by_role("table", name="Accessibility issue types")
    link = table.get_by_role("rowheader").get_by_role("link").last

    async def leave_by_a_shortcut_and_go_back() -> None:
        await page.keyboard.press("Alt+1")
        await expect(heading).to_have_text("Reports")
        await page.go_back()
        await expect(heading).to_have_text("Issues")
        # Until the link has been looked for (every 50 ms).
        await page.wait_for_timeout(300)
        await expect(main).to_be_focused()

    # Pressed, but it opened nothing, as when the reader answers "Stay on this page".
    await link.evaluate("a => a.addEventListener('click', e => e.preventDefault(), {once: true})")
    await link.press("Enter")
    await leave_by_a_shortcut_and_go_back()

    # Followed once, and not the next time.
    await link.press("Enter")
    await expect(heading).not_to_have_text("Issues")
    await page.go_back()
    await expect(link).to_be_focused()
    await leave_by_a_shortcut_and_go_back()


async def test_back_forgets_a_link_opened_in_another_tab(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The reader stayed here, and left later by a shortcut to the same page."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/no-such-page", wait_until="networkidle")
    heading, main = page.get_by_role("heading", level=1), page.locator("#main")
    async with page.context.expect_page() as opened:
        link = main.get_by_role("link", name="reports", exact=True)
        await link.click(modifiers=["ControlOrMeta"])
    await (await opened.value).close()

    await page.keyboard.press("Alt+1")
    await expect(heading).to_have_text("Reports")
    await page.go_back()
    await expect(heading).to_have_text("Page not found")
    # Until the link has been looked for (every 50 ms).
    await page.wait_for_timeout(300)
    await expect(main).to_be_focused()


async def test_back_does_not_take_focus_from_a_reader_who_has_gone_on(
    live_server: tuple[str, int], new_page: Any
) -> None:
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    # The link is looked for every 50 ms. Here the reader is quicker.
    await page.add_init_script(
        "const every = window.setInterval;"
        "window.setInterval = (run, ms, ...rest) => every(run, ms === 50 ? 700 : ms, ...rest);"
    )
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    table = page.get_by_role("table", name="Accessibility issue types")
    await table.get_by_role("rowheader").get_by_role("link").last.focus()
    await page.keyboard.press("Enter")
    await expect(page.get_by_role("heading", level=1)).not_to_have_text("Issues")
    await page.go_back()
    await expect(page.locator("#main")).to_be_focused()
    await page.keyboard.press("Tab")
    first = page.get_by_role("navigation", name="Report views").get_by_role("link").first
    await expect(first).to_be_focused()
    await page.wait_for_timeout(1000)
    await expect(first).to_be_focused()
