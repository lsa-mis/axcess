"""What a screen reader gets from the screens, one test for each fault found.

The faults were heard with Orca in a hidden desktop
(docs/internal/screen-reader-pass-findings.md, which has the exact words
before and after). These tests hold the cause in place: the name, the state,
the focus or the live region the words came from. They do not replace
listening.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect


async def _browser_names(page: Any, role: str) -> list[str]:
    """The names Chromium itself gives to screen readers for one role.

    Playwright works names out by its own rules, which leave out a space that
    Chromium puts at each ``<wbr>``.
    """
    session = await page.context.new_cdp_session(page)
    tree = await session.send("Accessibility.getFullAXTree")
    return [
        node.get("name", {}).get("value", "")
        for node in tree["nodes"]
        if not node.get("ignored") and node.get("role", {}).get("value") == role
    ]


async def test_the_page_name_is_said_after_focus_moves_and_does_not_stay(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Focus moving to the page cut off the message that named it (F3, F5)."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans", wait_until="networkidle")
    # The first page is named by the window title.
    await expect(page.get_by_text("page loaded", exact=False)).to_have_count(0)
    await page.evaluate(
        """() => {
            window.order = [];
            document.getElementById("main").addEventListener("focus", () => order.push("focus"));
            new MutationObserver(() => {
                const said = [...document.querySelectorAll("[role=status]")]
                    .map((el) => el.textContent.trim())
                    .find((text) => text.endsWith("page loaded"));
                if (said && order.at(-1) !== said) order.push(said);
            }).observe(document.body, { subtree: true, childList: true, characterData: true });
        }"""
    )
    await (
        page.get_by_role("complementary", name="Primary")
        .get_by_role("link", name="About", exact=True)
        .click()
    )
    await expect(page.get_by_role("status").filter(has_text="page loaded")).to_have_text(
        "About page loaded"
    )
    assert await page.evaluate("window.order") == ["focus", "About page loaded"]
    # Gone again, so closing Search or a dialog cannot repeat it.
    await expect(page.get_by_text("page loaded", exact=False)).to_have_count(0, timeout=8_000)


async def test_search_is_a_combobox_that_keeps_focus(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """After one press of Down, letters went to Orca and not to the box (F4)."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans", wait_until="networkidle")
    opener = page.get_by_role("button", name="Search everything (Cmd/Ctrl+K)", exact=True)
    await opener.focus()
    await page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog", name="Search everything")
    box = dialog.get_by_role("combobox", name="Search", exact=True)
    await expect(box).to_be_focused()
    await expect(box).to_have_attribute("aria-expanded", "true")
    listbox = dialog.get_by_role("listbox", name="Results")
    assert await box.get_attribute("aria-controls") == await listbox.get_attribute("id")

    # The box points at a result once an arrow key goes into the list, and
    # stops at the next letter, when the results change under it.
    assert await box.get_attribute("aria-activedescendant") is None
    options = dialog.get_by_role("option")
    await page.keyboard.press("ArrowDown")
    await expect(options.nth(1)).to_have_attribute("aria-selected", "true")
    assert await box.get_attribute("aria-activedescendant") == await options.nth(1).get_attribute(
        "id"
    )
    await page.keyboard.type("about")
    await expect(box).to_have_value("about")
    assert await box.get_attribute("aria-activedescendant") is None
    await expect(dialog.get_by_role("status").filter(has_text="result")).to_have_text(
        re.compile(r"^(1 result: |\d+ results\. First: )About Axcess$")
    )

    await box.fill("zzzz")
    await expect(dialog.get_by_role("status").filter(has_text="Nothing")).to_have_text(
        "Nothing matches “zzzz”."
    )
    await expect(box).to_have_attribute("aria-expanded", "false")
    assert await box.get_attribute("aria-controls") is None
    assert await box.get_attribute("aria-activedescendant") is None

    # The results are one control: Tab goes past them, and Escape closes
    # Search from anywhere in it. Focus goes back to what opened it.
    await box.fill("")
    await page.keyboard.press("Tab")
    await expect(dialog.get_by_role("button", name="Close search")).to_be_focused()
    await page.keyboard.press("Escape")
    await expect(dialog).to_have_count(0)
    await expect(opener).to_be_focused()


async def test_a_search_result_moves_focus_before_the_page_changes(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Focus went back to a control the next page removed (F4)."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans", wait_until="networkidle")
    await page.evaluate(
        """() => {
            const push = history.pushState;
            history.pushState = function (...args) {
                window.focusAtChange = document.activeElement?.id;
                return push.apply(this, args);
            };
        }"""
    )
    await page.get_by_role("searchbox", name="Search sites").focus()
    await page.keyboard.press("Control+k")
    box = page.get_by_role("combobox", name="Search", exact=True)
    await box.fill("about")
    await box.press("Enter")
    await page.wait_for_url(re.compile(r"/app/about$"))
    assert await page.evaluate("window.focusAtChange") == "main"
    await expect(page.locator("#main")).to_be_focused()


async def test_the_navigation_marks_one_current_page(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Reports was "current page" on New scan and on every report (F8)."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    reports = page.get_by_role("complementary", name="Primary").get_by_role(
        "link", name="Reports", exact=True
    )
    await page.goto(f"{base}/app/scans", wait_until="networkidle")
    await expect(reports).to_have_attribute("aria-current", "page")
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    await expect(reports).to_have_attribute("aria-current", "true")


async def test_the_shortcuts_list_names_the_command_key(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Speech leaves out the Command sign and said "slash Control plus K" (F9)."""
    base, _ = live_server
    page = await new_page()
    await page.goto(f"{base}/app/scans", wait_until="networkidle")
    await page.keyboard.press("Shift+?")
    dialog = page.get_by_role("dialog", name="Keyboard shortcuts")
    await expect(dialog.get_by_text("Command or Ctrl + K", exact=True)).to_have_count(1)
    await expect(dialog.get_by_text("⌘/Ctrl + K", exact=True)).to_have_attribute(
        "aria-hidden", "true"
    )


async def test_a_site_row_names_its_address_whole(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """A button's name had a space after each dot: "site47. example" (F2)."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans", wait_until="networkidle")
    rows = [name for name in await _browser_names(page, "button") if name.startswith("Show all")]
    assert rows
    for name in rows:
        assert not re.search(r"[./] \S*[./]|/ /|\. \w", name), name


async def test_the_sign_in_check_is_said_once(live_server: tuple[str, int], new_page: Any) -> None:
    """ "Checking access to sign-in scans" was said every 15 seconds (F1)."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.clock.install()
    checks = 0

    async def refuse(route: Any) -> None:
        nonlocal checks
        checks += 1
        await route.fulfill(status=503, json={"detail": "Not set up"})

    await page.route("**/api/protected-scans/identity-context", refuse)
    await page.add_init_script(
        """
        window.shown = 0;
        new MutationObserver((changes) => {
            for (const change of changes) for (const node of change.addedNodes)
                if (node.textContent?.startsWith("Checking access to sign-in")) window.shown += 1;
        }).observe(document, { subtree: true, childList: true });
        """
    )
    await page.goto(f"{base}/app/scans")
    await expect(
        page.get_by_role("table", name="Public reports by site", exact=False)
    ).to_be_visible()
    first = checks
    shown = await page.evaluate("window.shown")
    assert shown <= 1
    await page.clock.run_for(16_000)
    await page.wait_for_load_state("networkidle")
    assert checks > first, "the check must still repeat: it is the privacy rule"
    assert await page.evaluate("window.shown") == shown


async def test_switches_and_checkboxes_are_named_by_their_label_only(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The help under a setting was part of its name, up to 100 words (F7)."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    await page.get_by_role("button", name="Pages to scan", exact=True).click()
    whole = page.get_by_role("switch", name="Scan the whole website", exact=True)
    await expect(whole).to_have_accessible_description(
        re.compile(r"^Ignores the path in the address above")
    )
    # The help is still part of the target.
    await page.get_by_text("Ignores the path in the address above", exact=False).click()
    await expect(whole).to_be_checked()
    await expect(
        page.get_by_role("checkbox", name="Use a search box to find more pages", exact=True)
    ).to_have_count(1)


async def test_the_address_box_says_invalid_only_when_axcess_does(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The browser called "example.edu" invalid, which Axcess accepts (F11)."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    url = page.get_by_role("textbox", name="Website address", exact=True)
    await url.fill("example.edu")
    await expect(url).to_have_attribute("aria-invalid", "false")


async def test_changing_tab_leaves_focus_on_the_tab(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Right on a New scan tab put focus in the new form's address box (F10)."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    public = page.get_by_role("tab", name="Public website", exact=True)
    login = page.get_by_role("tab", name=re.compile(r"^Site with a sign-in"))
    await public.focus()
    await page.keyboard.press("ArrowRight")
    await expect(login).to_have_attribute("aria-selected", "true")
    await expect(
        page.get_by_role("textbox", name="Website address to scan after you sign in")
    ).to_be_visible()
    await expect(login).to_be_focused()
    await page.keyboard.press("ArrowLeft")
    await expect(page.get_by_role("textbox", name="Website address", exact=True)).to_be_visible()
    await expect(public).to_be_focused()


async def test_pausing_live_updates_stops_them(live_server: tuple[str, int], new_page: Any) -> None:
    """A paused scan page kept changing, and said so, every 15 seconds (F12)."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.clock.install()
    response = await page.request.get(f"{base}/api/scans/{scan_id}")
    payload = await response.json()
    payload["status"] = "running"
    asked = 0

    async def serve(route: Any) -> None:
        nonlocal asked
        asked += 1
        await route.fulfill(status=200, content_type="application/json", body=json.dumps(payload))

    await page.route(f"**/api/scans/{scan_id}", serve)
    await page.goto(f"{base}/app/scans/{scan_id}")
    await page.get_by_role("button", name="Show details", exact=True).click()
    # The line that changes with every check is shown and is not a live region.
    line = page.get_by_text(re.compile(r"^(On\. This page checks|Checking for new scan activity)"))
    await expect(line).to_be_visible()
    assert await line.evaluate("el => el.closest('[role=status], [aria-live]') === null")

    await page.get_by_role("button", name="Pause live updates").click()
    await expect(page.get_by_role("status").filter(has_text="paused")).to_have_text(
        "Live updates are paused. The scan continues in the background."
    )
    await page.wait_for_load_state("networkidle")
    paused_at = asked
    for _ in range(3):
        await page.clock.run_for(16_000)
        await page.wait_for_load_state("networkidle")
    assert asked == paused_at
    await page.get_by_role("button", name="Resume live updates").click()
    await page.clock.run_for(3_000)
    await page.wait_for_load_state("networkidle")
    assert asked > paused_at


async def test_adding_and_removing_a_search_field_keeps_focus(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Adding a field was silent, and removing one lost focus (F18)."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    await page.get_by_role("button", name="Pages to scan", exact=True).click()
    await page.get_by_role("checkbox", name="Use a search box to find more pages").check()
    add = page.get_by_role("button", name="Add search field", exact=True)
    for number in range(2, 7):
        await add.focus()
        await page.keyboard.press("Enter")
        await expect(
            page.get_by_role("combobox", name=f"Field {number}: find it by")
        ).to_be_focused()
    # Six is the most; removing one turns the button on again and focuses it.
    await expect(add).to_be_disabled()
    for number in (6, 2):
        remove = page.get_by_role("button", name=f"Remove search field {number}", exact=True)
        await remove.focus()
        await page.keyboard.press("Enter")
        await expect(add).to_be_focused()
        await expect(
            page.get_by_role("status").filter(has_text=f"Search field {number} removed.")
        ).to_have_count(1)
    # The help under the result locator is said with its box (F18).
    await expect(
        page.get_by_role("textbox", name="Search result locator (CSS selector)")
    ).to_have_accessible_description(re.compile("^Match only result links"))
