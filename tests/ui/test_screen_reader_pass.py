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
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from ._seed_evidence import add_rule_check_findings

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
    rows = [
        name for name in await _browser_names(page, "button") if name.startswith("Show scans for")
    ]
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
    # Paused is in the address (``?updates=paused``, useAddressFlag), and the
    # router applies an address change after the click returns, and the
    # polling timer starts after that render. Running all 3 s at once before
    # then jumped past the timer, so the clock runs in steps, after the
    # button says live updates are on again.
    await expect(page.get_by_role("button", name="Pause live updates")).to_be_visible()
    for _ in range(6):
        await page.clock.run_for(500)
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


async def test_putting_one_problem_right_leaves_focus_where_it_is(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The first letter typed moved focus from the address to the error box (F19)."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    await page.get_by_role("button", name="Pages to scan", exact=True).click()
    await page.get_by_role("spinbutton", name="Maximum link depth").fill("")
    # An empty box is named, not shown as "?".
    await expect(page.get_by_role("complementary", name="What this scan will do")).to_contain_text(
        "Up to 2,500 pages, maximum link depth is empty"
    )
    start = page.get_by_role("button", name="Start scan")
    await start.click()
    box = page.get_by_role("group", name="The scan could not start")
    await expect(box).to_be_focused()
    # Focused, so not a live region as well: it was read twice.
    await expect(page.get_by_role("alert")).to_have_count(0)
    await expect(box).to_contain_text("Enter a website address to start from")
    # Nor described by its own contents, for the same reason.
    await expect(box).to_have_accessible_description("")
    await expect(box.get_by_role("link")).to_have_count(2)

    url = page.get_by_role("textbox", name="Website address", exact=True)
    await url.focus()
    await page.keyboard.type("https://example.com/")
    await expect(url).to_be_focused()
    await expect(url).to_have_value("https://example.com/")
    await expect(box.get_by_role("link")).to_have_count(1)
    # Two more submits with the same problem: each is said.
    for _ in range(2):
        await start.click()
        await expect(box).to_be_focused()


async def _running_scan(page: Any, base: str, scan_id: int, progress: dict[str, Any]) -> None:
    """Show ``scan_id`` as a running scan, with ``progress`` as its numbers."""
    response = await page.request.get(f"{base}/api/scans/{scan_id}")
    payload = await response.json()
    payload["status"] = "running"

    async def serve(route: Any) -> None:
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload | {"progress": progress}),
        )

    await page.route(f"**/api/scans/{scan_id}", serve)


def _progress(completed: int) -> dict[str, Any]:
    return {
        "stage": "scanning",
        "discovered": 100,
        "completed": completed,
        "pending": 99 - completed,
        "leased": 1,
        "failed": 0,
        "images_seen": 0,
        "rendered_pages": completed,
        "static_pages": 0,
        "eta": {
            "state": "estimating",
            "min_seconds": None,
            "max_seconds": None,
            "based_on_pages": 0,
        },
        "recent_pages": [],
        "in_flight_pages": [],
        "page_checks": [],
    }


async def test_progress_is_said_every_ten_percent(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Progress was spoken after almost every page."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.clock.install()
    progress = _progress(3)
    await _running_scan(page, base, scan_id, progress)
    await page.goto(f"{base}/app/scans/{scan_id}")
    shown = page.get_by_text("checked", exact=True).locator("xpath=ancestor::p")
    said = page.get_by_role("status").filter(has_text="% checked")
    await expect(shown).to_contain_text("3%")
    progress.update(_progress(12))
    await page.clock.run_for(2_500)
    await expect(shown).to_contain_text("12%")
    await expect(said).to_have_count(0)
    progress.update(_progress(13))
    await page.clock.run_for(2_500)
    await expect(said).to_contain_text("13% checked")


async def test_a_scan_that_cannot_be_stopped_says_so(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """A refused stop showed nothing and said nothing."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await _running_scan(page, base, scan_id, _progress(3))

    async def refuse(route: Any) -> None:
        await route.fulfill(status=500, json={"error": "The scan could not be stopped."})

    await page.route(f"**/api/scans/{scan_id}/cancel", refuse)
    page.on("dialog", lambda dialog: dialog.accept())
    await page.goto(f"{base}/app/scans/{scan_id}")
    stop = page.get_by_role("button", name="Stop scan")
    await stop.press("Enter")
    await expect(page.get_by_role("alert")).to_have_text(
        "Axcess could not stop this scan. Try again. Details: The scan could not be stopped."
    )
    await expect(stop).to_be_focused()


async def test_a_missing_report_has_a_heading_and_a_way_on(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """ "Scan not found" was one red sentence: no heading, nothing to press."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    for path in ("", "/issues", "/pages", "/documents"):
        await page.goto(f"{base}/app/scans/999999{path}", wait_until="networkidle")
        await expect(page.get_by_role("heading", level=1)).to_have_text("Report not found")
        await expect(
            page.get_by_role("main").get_by_role("link", name="Go to Reports")
        ).to_be_visible()


async def test_a_missing_report_stays_put_while_access_is_checked(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The card was swapped for "Loading report…" and back every 15 seconds (F20)."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.clock.install()
    checks = 0

    async def refuse(route: Any) -> None:
        nonlocal checks
        checks += 1
        await route.fulfill(status=404, json={"detail": "Protected scans are not enabled."})

    await page.route("**/api/protected-scans/identity-context", refuse)
    await page.goto(f"{base}/app/scans/999999")
    link = page.get_by_role("main").get_by_role("link", name="Go to Reports")
    # The lookup is tried twice, a second apart, before the card appears.
    await page.clock.run_for(3_000)
    await expect(link).to_be_visible()
    await link.focus()
    for _ in range(2):
        before = checks
        await page.clock.run_for(16_000)
        assert checks > before
        # The same link, not a new one that took its place.
        await expect(link).to_be_focused()


async def test_the_image_consent_is_under_its_switch(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """It was after the last section, far from the switch that brings it."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})

    async def ready(route: Any) -> None:
        response = await route.fetch()
        payload = await response.json()
        payload["ocr"]["available"] = True
        await route.fulfill(json=payload)

    await page.route("**/api/capabilities/local-analysis", ready)
    await page.goto(f"{base}/app/scans/new?mode=login", wait_until="networkidle")
    await page.get_by_role("button", name="Local AI checks", exact=True).click()
    await page.get_by_role("switch", name="Read text inside images (OCR)").press("Space")
    await page.keyboard.press("Tab")
    await expect(
        page.get_by_role("checkbox", name=re.compile("^Save images from signed-in pages"))
    ).to_be_focused()


# Round 2: working through issues.


async def _hold_then_refuse(page: Any, address: str) -> None:
    """Refuse the request, late enough for a button to show that it waits."""

    async def refuse(route: Any) -> None:
        await page.wait_for_timeout(300)
        await route.fulfill(status=500, json={"detail": "Made-up failure."})

    await page.route(address, refuse)


async def test_one_status_for_a_group_keeps_focus_when_refused_and_when_saved(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any
) -> None:
    """The pressed button was disabled while it waited, so focus was lost (F21)."""
    add_rule_check_findings(seeded_db[0], seeded_db[2])
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    for path, api in (
        ("findings/grouped", "**/api/findings/bulk-status"),
        ("a11y/by-rule", "**/api/a11y-findings/bulk-status"),
    ):
        await page.goto(f"{base}/app/scans/{scan_id}/{path}", wait_until="networkidle")
        button = page.get_by_role("button", name=re.compile("^Change status of")).first
        await _hold_then_refuse(page, api)
        await button.focus()
        await page.keyboard.press("Enter")
        await expect(page.get_by_text("Made-up failure.")).to_be_visible()
        await expect(button).to_be_focused()
        await page.unroute(api)
        await page.keyboard.press("Enter")
        await expect(page.get_by_text(re.compile("^Status changed for"))).to_be_visible()
        await expect(button).to_be_focused()


async def test_saving_an_images_status_keeps_focus_on_the_button(
    live_server: tuple[str, int], new_page: Any, choose_option: Any
) -> None:
    """Save became unavailable as it did its work, and lost focus (F22)."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/findings/1", wait_until="networkidle")
    save = page.get_by_role("button", name="Save status", exact=True)
    await expect(save).to_be_disabled()
    await choose_option(page, "Change status to:", "in_progress")
    page.once("dialog", lambda dialog: dialog.dismiss())
    await save.press("Enter")
    await expect(page.get_by_role("status").filter(has_text="Status")).to_have_text(
        "Status not changed"
    )
    await expect(save).to_be_focused()
    await choose_option(page, "Change status to:", "reviewing")
    await save.press("Enter")
    await expect(
        page.get_by_role("status").filter(has_text="Status changed to Reviewing")
    ).to_be_visible()
    await expect(save).to_be_focused()
    await expect(save).to_be_disabled()


async def test_an_images_page_does_not_scroll_sideways_when_narrow(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The status menu and its label needed 361 px side by side (F32)."""
    base, _ = live_server
    page = await new_page(viewport={"width": 320, "height": 800})
    await page.goto(f"{base}/app/findings/1", wait_until="networkidle")
    await expect(page.get_by_role("button", name="Save status", exact=True)).to_be_visible()
    wide, shown = await page.locator("#main").evaluate("el => [el.scrollWidth, el.clientWidth]")
    assert wide <= shown


async def test_a_criterion_takes_focus_and_gives_it_back(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any
) -> None:
    """Opening a criterion, and going back, left the reader on nothing (F25)."""
    add_rule_check_findings(seeded_db[0], seeded_db[2])
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/a11y", wait_until="networkidle")
    criterion = page.get_by_role("link", name="WCAG 1.1.1", exact=True)
    await criterion.press("Enter")
    await expect(
        page.get_by_role("heading", name=re.compile(r"^WCAG 1\.1\.1"), level=2)
    ).to_be_focused()
    back = page.get_by_role("link", name="Back to all WCAG criteria", exact=True)
    await back.press("Enter")
    await expect(criterion).to_be_focused()


async def test_a_rows_status_is_saved_without_losing_focus(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any
) -> None:
    """The row's menu lost focus as it saved, and showed the old status (F23)."""
    add_rule_check_findings(seeded_db[0], seeded_db[2])
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})

    async def slow(route: Any) -> None:
        await page.wait_for_timeout(300)
        await route.continue_()

    await page.route("**/api/a11y-findings/*/status", slow)
    await page.goto(f"{base}/app/scans/{scan_id}/a11y?wcag_sc=1.1.1", wait_until="networkidle")
    menu = page.get_by_role("combobox", name=re.compile("^Status for occurrence")).first
    await menu.press("ArrowDown")
    await menu.press("ArrowDown")
    await menu.press("Enter")
    await expect(menu).to_have_attribute("aria-disabled", "true")
    await expect(menu).to_have_attribute("data-value", "reviewing")
    await expect(page.get_by_text("Status saved")).to_be_visible()
    await expect(menu).to_be_focused()
    await expect(menu).to_have_attribute("data-value", "reviewing")


async def test_clearing_the_filters_goes_back_to_the_filter_button(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The pressed button went with the line it was in (F24)."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    for path, name in (
        (f"scans/{scan_id}/issues?conformance=A", "Filter issues"),
        ("tracking?view=ai", "Filter criteria"),
        (f"scans/{scan_id}/findings?severity=critical", "Filter images"),
    ):
        await page.goto(f"{base}/app/{path}", wait_until="networkidle")
        await page.get_by_role("button", name="Clear filters", exact=True).press("Enter")
        await expect(page.get_by_role("button", name=name, exact=True)).to_be_focused()


async def test_a_table_speaks_when_it_changes_and_not_on_arrival(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Its order and range were said as the page opened, some of them twice (F26)."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    spoken = page.get_by_role("status").filter(has_text=re.compile("Showing|Sorted by|shown"))
    await page.goto(f"{base}/app/scans/{scan_id}/issues?sort=score_desc", wait_until="networkidle")
    await expect(page.get_by_role("table", name="Accessibility issue types")).to_be_visible()
    await expect(spoken).to_have_count(0)
    await page.goto(f"{base}/app/tracking?sort=name", wait_until="networkidle")
    await expect(page.get_by_text("Sorted by WCAG criterion, A to Z.")).to_be_visible()
    await expect(page.get_by_text(re.compile("^Showing 1\\u201310 of"))).to_have_count(2)
    await page.evaluate("new Promise((done) => setTimeout(done, 6000))")
    await expect(spoken).to_have_count(0)
    await page.get_by_role("button", name="Next page of criteria", exact=True).first.press("Enter")
    await expect(page.get_by_role("status").filter(has_text="Page 2 of")).to_have_count(1)
    await expect(spoken).to_have_count(0, timeout=8_000)


async def test_a_page_that_cannot_load_says_so_and_nothing_else(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """They said "Loading…" for ever, "Issue type not found" or "0 rows" (F27)."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    report = "This report could not load"
    for path, api, title in (
        (f"scans/{scan_id}/issues", f"**/api/scans/{scan_id}/issues?*", report),
        (f"scans/{scan_id}/issues/axe:x", f"**/api/scans/{scan_id}/issues/**", report),
        (f"scans/{scan_id}/a11y", f"**/api/scans/{scan_id}/a11y", report),
        (f"scans/{scan_id}/a11y/by-rule", f"**/api/scans/{scan_id}/a11y/by-rule?*", report),
        (f"scans/{scan_id}/findings", f"**/api/scans/{scan_id}/findings?*", report),
        (f"scans/{scan_id}/findings/grouped", f"**/api/scans/{scan_id}/findings/grouped?*", report),
        ("findings/1", "**/api/findings/1", report),
        ("tracking", "**/api/tracking", "The product roadmap could not load"),
    ):
        await page.route(
            api, lambda route: route.fulfill(status=500, json={"detail": "Made-up failure."})
        )
        await page.goto(f"{base}/app/{path}", wait_until="networkidle")
        main = page.get_by_role("main")
        await expect(main.get_by_role("heading", level=1)).to_have_text(title)
        # Said once as it appears, and the card itself is not a live region.
        await expect(main.get_by_role("status").filter(has_text=title)).to_contain_text(
            "Made-up failure."
        )
        await expect(page.get_by_role("alert")).to_have_count(0)
        await expect(page.get_by_role("table")).to_have_count(0)
        await page.unroute(api)
    for path, title in (
        (f"scans/{scan_id}/issues/axe:not-a-rule", "Issue type not found"),
        ("findings/999999", "Image not found"),
    ):
        await page.goto(f"{base}/app/{path}", wait_until="networkidle")
        await expect(page.get_by_role("heading", level=1)).to_have_text(title)


async def test_rows_groups_and_columns_are_named_for_what_they_hold(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any
) -> None:
    """A row was named by its number or by nothing, a group had no heading, and
    a column's name held its "?" button's words (F28, F29, F30)."""
    add_rule_check_findings(seeded_db[0], seeded_db[2])
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})

    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    await expect(page.get_by_role("columnheader", name="How sure", exact=True)).to_have_count(1)

    await page.goto(f"{base}/app/scans/{scan_id}/issues/axe:image-alt", wait_until="networkidle")
    for name in await page.get_by_role("rowheader").all_inner_texts():
        assert not name.strip().isdigit(), name

    for path, row in (
        ("findings", r"^Image #\d+$"),
        ("findings/grouped", r"Image #\d+$"),
        ("a11y/by-rule", r"occurrence \d+$"),
        ("a11y?wcag_sc=1.1.1", r"occurrence \d+$"),
    ):
        await page.goto(f"{base}/app/scans/{scan_id}/{path}", wait_until="networkidle")
        await expect(page.get_by_role("rowheader").first).to_be_visible()
        names = await _browser_names(page, "rowheader")
        assert names, path
        assert all(re.search(row, name) for name in names), names

    for path in ("findings/grouped", "a11y/by-rule"):
        await page.goto(f"{base}/app/scans/{scan_id}/{path}", wait_until="networkidle")
        groups = page.get_by_role("heading", level=2).get_by_role("button", expanded=True)
        await expect(groups.first).to_be_visible()


# Round 2's questions, as the developer answered them (2026-12-09).


async def test_a_group_status_says_what_happened_and_drops_an_old_message(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any
) -> None:
    """Questions 1 and 2: the server's words alone; a message left from the change before."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/findings/grouped", wait_until="networkidle")
    button = page.get_by_role("button", name=re.compile("^Change status of")).first
    await button.press("Enter")
    done = page.get_by_text(re.compile("^Status changed for"))
    await expect(done).to_be_visible()
    menu = page.get_by_role("combobox", name="New status for all:").first
    await menu.press("ArrowDown")
    await menu.press("ArrowDown")
    await menu.press("Enter")
    page.once("dialog", lambda dialog: dialog.dismiss())
    await button.press("Enter")
    await expect(done).to_have_count(0)
    await _hold_then_refuse(page, "**/api/findings/bulk-status")
    page.once("dialog", lambda dialog: dialog.accept("Seen again"))
    await button.press("Enter")
    await expect(page.get_by_role("alert").filter(has_text="Made-up failure.")).to_have_text(
        "The status was not changed. Try again. Details: Made-up failure."
    )


async def test_a_grouped_list_names_the_status_it_is_filtered_by(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any
) -> None:
    """Question 3: the same number before and after a filter was not said."""
    add_rule_check_findings(seeded_db[0], seeded_db[2])
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    for path in ("findings/grouped", "a11y/by-rule"):
        await page.goto(
            f"{base}/app/scans/{scan_id}/{path}?status=reviewing", wait_until="networkidle"
        )
        await expect(
            page.get_by_text(re.compile(r"^\d+ issue types? with the status Reviewing\.$"))
        ).to_be_visible()


def test_a_criterions_status_counts_are_its_own(
    seeded_db: tuple[Path, Path, int], client: Any
) -> None:
    """Question 4: the counts were the whole report's ("Reviewing 30" led to 8)."""
    add_rule_check_findings(seeded_db[0], seeded_db[2])
    scan_id = seeded_db[2]
    # One occurrence of another criterion, so the report holds more than 1.1.1.
    with sqlite3.connect(seeded_db[0]) as conn:
        conn.execute(
            "UPDATE page_a11y_findings SET wcag_sc = '2.4.4', wcag_scs = '2.4.4' "
            "WHERE id = (SELECT MIN(id) FROM page_a11y_findings WHERE scan_id = ?)",
            (scan_id,),
        )
    whole = client.get(f"/api/scans/{scan_id}/a11y").json()["by_status"]
    one = client.get(f"/api/scans/{scan_id}/a11y/findings?wcag_sc=1.1.1").json()
    assert sum(one["by_status"].values()) == len(one["findings"]) > 0
    assert sum(one["by_status"].values()) < sum(whole.values())
    filtered = client.get(f"/api/scans/{scan_id}/a11y/findings?wcag_sc=1.1.1&status=new").json()
    assert filtered["by_status"] == one["by_status"]


async def test_deleting_a_report_from_its_page_is_said_on_reports(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Question 5: Reports opened, and nothing said which report had gone."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    await page.get_by_role("button", name="Delete this report", exact=True).click()
    page.once("dialog", lambda dialog: dialog.accept())
    await page.get_by_role("button", name="Delete report", exact=True).click()
    note = page.get_by_role("status").filter(has_text=f"Report #{scan_id} deleted.")
    await expect(note).to_be_visible()
    box = await note.bounding_box()
    assert box and box["height"] > 10, "the message should be shown, not only said"
    await page.reload(wait_until="networkidle")
    await page.evaluate("new Promise((done) => setTimeout(done, 1500))")
    await expect(note).to_have_count(0)


async def test_the_empty_deleted_message_leaves_no_gap_over_the_reports(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Its empty line and margin left 37 px more under the title (2026-12-17)."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans", wait_until="networkidle")
    title = await page.get_by_role("heading", name="Reports", level=1).bounding_box()
    search = await page.get_by_role("searchbox", name="Search sites").bounding_box()
    assert title and search
    assert search["y"] - (title["y"] + title["height"]) < 45


async def test_an_issue_types_pages_put_its_name_in_the_window_title(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Question 6: every issue type's window was "Issue evidence"."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    link = page.get_by_role("table").get_by_role("link").first
    # The link's shown words, without ", full details" for screen readers.
    name = (await link.evaluate("el => el.firstChild.textContent")).strip()
    assert name
    await link.click()
    await expect(page).to_have_title(f"{name}, Issue evidence · Axcess")


async def test_the_number_keys_say_what_a_screen_reader_uses(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Question 7: in Browse mode a digit goes to a heading, not to the page."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/findings/1", wait_until="networkidle")
    await expect(page.get_by_text(re.compile("^Or press a number key:"))).to_contain_text(
        "With a screen reader, use the menu."
    )


async def test_a_group_cards_focus_ring_is_drawn_inside_it(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Question 8: the card cut the ring off."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/findings/grouped", wait_until="networkidle")
    card = page.get_by_role("heading", level=2).get_by_role("button").first
    await card.focus()
    await page.keyboard.press("Shift+Tab")
    await page.keyboard.press("Tab")
    assert await card.evaluate("el => getComputedStyle(el).outlineOffset") == "-3px"


async def test_a_page_with_no_title_is_named_by_its_address(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Question 9: every page with no title was a link called "Untitled"."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    href = await page.get_by_role("table").get_by_role("link").first.get_attribute("href")
    assert href
    issue = href.split("?")[0].rstrip("/")

    async def untitled(route: Any) -> None:
        answer = await route.fetch()
        body = await answer.json()
        body["pages"][0]["page_title"] = None
        await route.fulfill(response=answer, json=body)

    await page.route(re.compile(r"/api/scans/\d+/issues/[^/?]+(\?|$)"), untitled)
    await page.goto(f"{base}{issue}/pages", wait_until="networkidle")
    # The row's first cell after its header is the page's address.
    url = await page.locator("tbody tr").first.locator("th + td").inner_text()
    address = await page.evaluate("u => new URL(u).pathname + new URL(u).search", url)
    await expect(page.get_by_role("link", name=f"Untitled, {address}")).to_be_visible()


async def test_a_loading_issue_type_has_no_code_name_for_a_heading(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Question 10: the heading was "axe:image-alt" until the type loaded."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.route("**/api/scans/*/issues/*", lambda route: None)
    await page.goto(f"{base}/app/scans/{scan_id}/issues/axe:image-alt")
    await expect(page.get_by_role("heading", level=1)).to_have_text("Loading this issue type…")


# Round 3 (2026-12-09): the report's Pages visited, Images and Documents, and
# one page, image or document of them.


async def test_a_list_or_item_that_cannot_load_has_a_heading_and_a_way_back(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """They were one red sentence in an alert, no heading, read as "invalid, grayed"."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    for path, api, title, back in (
        (
            f"scans/{scan_id}/documents",
            f"**/api/scans/{scan_id}/documents?*",
            "The list of documents could not load",
            "Go to Reports",
        ),
        (
            f"scans/{scan_id}/documents/1",
            f"**/api/scans/{scan_id}/documents/1",
            "This document could not load",
            "Go to Documents",
        ),
        (
            f"scans/{scan_id}/images",
            f"**/api/scans/{scan_id}/images?*",
            "The images could not load",
            "Go to Reports",
        ),
        (
            f"scans/{scan_id}/images/1",
            f"**/api/scans/{scan_id}/images/1",
            "This image could not load",
            "Go to Images",
        ),
        (
            f"scans/{scan_id}/pages/1",
            f"**/api/scans/{scan_id}/pages/1",
            "This scanned page could not load",
            "Go to Pages visited",
        ),
        (
            f"scans/{scan_id}/pages",
            f"**/api/scans/{scan_id}/pages?*",
            "The list of pages visited could not load",
            "Go to Reports",
        ),
    ):
        await page.route(
            api, lambda route: route.fulfill(status=500, json={"detail": "Made-up failure."})
        )
        await page.goto(f"{base}/app/{path}", wait_until="networkidle")
        main = page.get_by_role("main")
        await expect(main.get_by_role("heading", level=1)).to_have_text(title)
        await expect(main.get_by_role("status").filter(has_text=title)).to_contain_text(
            "Made-up failure."
        )
        await expect(main.get_by_role("link", name=back, exact=True)).to_be_visible()
        await expect(page.get_by_role("alert")).to_have_count(0)
        await page.unroute(api)
    for path, title in (
        (f"scans/{scan_id}/documents/999999", "Document not found"),
        (f"scans/{scan_id}/images/999999", "Image not found"),
        (f"scans/{scan_id}/pages/999999", "Scanned page not found"),
    ):
        await page.goto(f"{base}/app/{path}", wait_until="networkidle")
        await expect(page.get_by_role("heading", level=1)).to_have_text(title)


async def test_images_and_documents_say_their_count_only_when_it_changes(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Images said its count, and Documents its order, as each page opened."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    spoken = page.get_by_role("status").filter(has_text=re.compile("Sorted by| shown|images"))
    for path in (f"scans/{scan_id}/images", f"scans/{scan_id}/documents"):
        await page.goto(f"{base}/app/{path}", wait_until="networkidle")
        await page.evaluate("new Promise((done) => setTimeout(done, 1500))")
        await expect(spoken).to_have_count(0)


async def test_an_images_pages_are_rows_named_by_page(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Each row's header was its number: "2 row header" down the column."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/images", wait_until="networkidle")
    await page.get_by_role("table").get_by_role("link").first.click()
    # The image's own name first, the words of its heading (round 3's question 2).
    title = page.get_by_role("heading", level=1)
    await expect(title).not_to_have_text("Images")
    heading = (await title.inner_text()).strip()
    await expect(page).to_have_title(f"{heading}, Image · Axcess")
    table = page.get_by_role("table", name=re.compile("^Pages .* appears on$"))
    header = table.get_by_role("rowheader").first
    await expect(header.get_by_role("link")).to_be_visible()
    assert not re.fullmatch(r"\d+", (await header.inner_text()).strip())


# --- Round 3's questions, answered "as recommended" (2026-12-09) ------------


async def _first_page_id(page: Any, base: str, scan_id: int) -> int:
    answer = await page.request.get(f"{base}/api/scans/{scan_id}/pages?limit=1")
    return int((await answer.json())["pages"][0]["page_id"])


@pytest.mark.parametrize(
    ("status", "reason"), [(404, "Page not found, HTTP 404"), (None, "no answer")]
)
async def test_a_page_that_did_not_load_says_it_was_not_checked(
    live_server: tuple[str, int], new_page: Any, status: int | None, reason: str
) -> None:
    """Question 1: it said "No accessibility problems found on this page"."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    page_id = await _first_page_id(page, base, scan_id)

    async def did_not_load(route: Any) -> None:
        answer = await route.fetch()
        body = await answer.json()
        body["page"]["status_code"] = status
        body["a11y_findings"] = []
        await route.fulfill(response=answer, json=body)

    await page.route(re.compile(rf"/api/scans/{scan_id}/pages/{page_id}$"), did_not_load)
    await page.goto(f"{base}/app/scans/{scan_id}/pages/{page_id}", wait_until="networkidle")
    main = page.locator("main")
    await expect(
        main.get_by_text(f"This page did not load ({reason}), so it was not checked")
    ).to_be_visible()
    await expect(main.get_by_text("No accessibility problems found")).to_have_count(0)
    await expect(main.get_by_text("No check found a problem")).to_have_count(0)


async def test_page_details_and_the_inspector_put_the_page_in_the_window_title(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Question 2: every page's window was "Page details · Axcess"."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    page_id = await _first_page_id(page, base, scan_id)
    answer = await page.request.get(f"{base}/api/scans/{scan_id}/pages/{page_id}")
    title = (await answer.json())["page"]["title"]
    await page.goto(f"{base}/app/scans/{scan_id}/pages/{page_id}", wait_until="networkidle")
    await expect(page).to_have_title(f"{title}, Page details · Axcess")


async def test_the_narrow_back_link_shows_the_report_number_whole(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Question 3: at 320 px it showed "< _ Report #", the site cut to a stub."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 320, "height": 800})
    page_id = await _first_page_id(page, base, scan_id)
    await page.goto(f"{base}/app/scans/{scan_id}/pages/{page_id}", wait_until="networkidle")
    back = page.get_by_role("navigation", name="Breadcrumb").get_by_role("link")
    # The number first, then the site (2026-12-15), as in the full trail.
    await expect(back).to_have_accessible_name(re.compile(rf"^Back to Report #{scan_id}\b"))
    tag = back.get_by_text(f"Report #{scan_id}", exact=True)
    link_box = await back.bounding_box()
    tag_box = await tag.bounding_box()
    assert link_box and tag_box
    # The number is drawn whole, inside the link, on its one line.
    assert tag_box["x"] + tag_box["width"] <= link_box["x"] + link_box["width"] + 0.5
    assert link_box["y"] <= tag_box["y"] <= link_box["y"] + link_box["height"]
    # The site is shown whole or not at all: never cut to a stub.
    site = back.get_by_text("example.com", exact=True)
    site_box = await site.bounding_box()
    if site_box and site_box["y"] < tag_box["y"] + tag_box["height"] / 2:
        assert await site.evaluate("e => e.scrollWidth <= e.clientWidth")


async def test_loaded_at_is_in_the_readers_own_date_form(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Question 4: "Loaded at 2026-12-08T16:42:43", read out as the server wrote it."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    page_id = await _first_page_id(page, base, scan_id)
    await page.goto(f"{base}/app/scans/{scan_id}/pages/{page_id}", wait_until="networkidle")
    await page.get_by_text("How Axcess loaded this page").click()
    when = page.locator("dt", has_text="Loaded at").locator("xpath=following-sibling::dd")
    await expect(when).to_be_visible()
    assert not re.search(r"\d{4}-\d{2}-\d{2}", await when.inner_text())


async def test_the_database_note_says_whose_job_the_command_is(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Question 5: "(run make migrate)" was the whole explanation."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    page_id = await _first_page_id(page, base, scan_id)
    status = {
        "enabled": False, "reason": "database_update_needed", "service": "private",
        "text_model": "t", "vision_model": "v", "missing_models": [], "queue_length": 0,
        "scan_running": False,
    }  # fmt: skip
    await page.route("**/api/suggestions/status*", lambda route: route.fulfill(json=status))
    await page.goto(f"{base}/app/scans/{scan_id}/pages/{page_id}", wait_until="networkidle")
    await expect(
        page.get_by_text(
            "Axcess must update its database first. Whoever runs Axcess can do this with the "
            "command make migrate.",
            exact=False,
        )
    ).to_be_visible()
    await expect(page.get_by_text("(run make migrate)")).to_have_count(0)


# Round 4 (2026-12-09): the sign-in report pages.


async def test_sign_in_pages_that_cannot_open_have_a_heading_and_a_way_back(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """They said one red sentence in an alert, with no heading and nothing to press."""
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    pages = ("protected", "protected/issues", "protected/manual-checks")
    for path in pages:
        await page.goto(f"{base}/app/scans/0/{path}", wait_until="networkidle")
        await expect(page.get_by_role("heading", level=1)).to_have_text("Report not found")
        await expect(page.get_by_role("link", name="Go to Reports", exact=True)).to_be_visible()
        await expect(page.get_by_role("alert")).to_have_count(0)
    identity = "**/api/protected-scans/identity-context"
    await page.route(
        identity, lambda route: route.fulfill(status=403, json={"detail": "Made-up refusal."})
    )
    for path in pages:
        await page.goto(f"{base}/app/scans/70/{path}", wait_until="networkidle")
        await expect(page.get_by_role("heading", level=1)).to_have_text(
            "Axcess could not confirm your access"
        )
        await expect(page.get_by_role("alert")).to_have_count(0)
    await page.unroute(identity)
    await page.route(identity, lambda route: route.fulfill(json={"subject_fingerprint": "x"}))
    await page.route(
        "**/api/protected-scans/70**",
        lambda route: route.fulfill(status=500, json={"detail": "Made-up failure."}),
    )
    for path in pages:
        await page.goto(f"{base}/app/scans/70/{path}", wait_until="networkidle")
        await expect(page.get_by_role("heading", level=1)).to_have_text(
            "This report could not load"
        )
        await expect(page.get_by_role("main").get_by_role("status")).to_contain_text(
            "Made-up failure."
        )


# Round 4 (2026-12-09): Coverage.


async def test_a_criterion_square_says_not_in_your_filter_only_outside_it(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Every square said "Not in your filter." with no filter on, and none outside one."""
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/coverage", wait_until="networkidle")
    squares = page.get_by_role("button", name=re.compile(r"^\d\.\d+\.\d+ (A|AA|AAA) "))
    await expect(squares.first).to_be_visible()
    await expect(squares.filter(has_text="Not in your filter")).to_have_count(0)
    await page.get_by_role("button", name=re.compile("^Show only You check")).click()
    outside = squares.filter(has_text="Not in your filter")
    await expect(outside.first).to_be_attached()
    for name in await _browser_names(page, "button"):
        if re.match(r"^\d\.\d+\.\d+ ", name):
            assert ("You check." in name) != name.endswith("Not in your filter."), name


async def test_reports_to_count_keeps_focus_when_the_counts_change(
    live_server: tuple[str, int], new_page: Any, choose_option: Any
) -> None:
    """A new choice put the page back to "Counting your reports" and took the menu away."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/coverage/found", wait_until="networkidle")
    menu = page.get_by_role("combobox", name="Reports to count")
    await choose_option(page, "Reports to count", str(scan_id))
    await expect(page.get_by_role("status").filter(has_text="Counting 1 report")).to_be_visible()
    await expect(menu).to_be_focused()


_SIGN_IN_SCAN = {
    "scan_id": 70, "protection_status": "completed", "target_owner": "Made-up team",
    "environment": "staging", "data_classification": "sensitive",
    "authorized_by": "made-up-approval", "authorization_acknowledged": True,
    "least_privilege_account_acknowledged": True, "target_origin_count": 1,
    "auth_origin_count": 1, "cdn_origin_count": 0, "target_scope_fingerprint": "abc123",
    "auth_scope_fingerprint": "def456", "cdn_scope_fingerprint": None, "allow_local_ai": False,
    "local_ai_acknowledged": False, "cleanup_at": "2026-12-23 14:05:00",
    "evidence_purged_at": None, "key_destroyed_at": None, "is_evidence_available": True,
    "created_at": "2026-12-09 14:05:00", "updated_at": "2026-12-09 14:09:30",
    "progress": {
        "pages_indexed": 12, "issue_occurrences": 31, "axe_occurrences": 20,
        "alfa_failed_occurrences": 6, "alfa_review_occurrences": 3, "probe_occurrences": 2,
    },
}  # fmt: skip


_SIGN_IN_CHECKS = {
    "scan_id": 70,
    "checks": [
        {
            "criterion": {
                "sc": "2.1.1", "name": "Keyboard", "level": "A", "method": "manual",
                "manual_check": "Use every control.",
            },
            "outcome": "pass", "tested_at": "2026-12-09 14:20:00",
            "updated_at": "2026-12-09 14:20:00",
        }
    ],
}  # fmt: skip


async def _sign_in_answers(page: Any) -> None:
    """Stand-in answers for the sign-in scan API: the test server has no sign-in proxy."""
    await page.route(
        "**/api/protected-scans/identity-context",
        lambda route: route.fulfill(json={"subject_fingerprint": "x"}),
    )
    await page.route(
        "**/api/protected-scans/70/companion",
        lambda route: route.fulfill(json={"companion": None}),
    )
    await page.route(
        "**/api/protected-scans/70/manual-checks",
        lambda route: route.fulfill(json=_SIGN_IN_CHECKS),
    )
    await page.route("**/api/protected-scans/70", lambda route: route.fulfill(json=_SIGN_IN_SCAN))


async def test_sign_in_pages_say_only_news(live_server: tuple[str, int], new_page: Any) -> None:
    """Said every few seconds: "Refreshing counts…"; and each check's "Last saved" on opening."""
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await _sign_in_answers(page)
    await page.goto(f"{base}/app/scans/70/protected", wait_until="networkidle")
    await expect(page.get_by_role("heading", name="Sign-in scan", level=1)).to_be_visible()
    await expect(page.get_by_role("status").filter(has_text="Refreshing counts")).to_have_count(0)
    await page.goto(f"{base}/app/scans/70/protected/manual-checks", wait_until="networkidle")
    saved = page.get_by_text(re.compile(r"^Last saved "))
    await expect(saved).to_be_visible()
    assert not re.search(r"\d{4}-\d{2}-\d{2}", await saved.inner_text())
    live = page.locator("[aria-live], [role=status], [role=alert]")
    for region in await live.all():
        assert "Last saved" not in await region.inner_text()


async def test_a_sign_in_action_that_fails_says_what_failed(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Only the server's reason was shown and said: "Made-up failure."."""
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await _sign_in_answers(page)
    await page.route(
        "**/api/protected-scans/70/exports/redacted",
        lambda route: route.fulfill(status=500, json={"detail": "Made-up failure."}),
    )
    await page.goto(f"{base}/app/scans/70/protected", wait_until="networkidle")
    await page.get_by_role("button", name="Download redacted summary").click()
    await expect(page.get_by_role("alert")).to_have_text(
        "Axcess could not download the redacted summary. Made-up failure."
    )


async def test_the_current_view_fill_covers_only_its_own_tab_at_320_px(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Round 4: with the tabs on two lines, the fill covered a tab on each line."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 320, "height": 800})
    await page.goto(f"{base}/app/scans/{scan_id}/compare", wait_until="networkidle")
    views = page.get_by_role("navigation", name="Report views")
    current = await views.get_by_role("link", name="Compare reports").bounding_box()
    first = await views.get_by_role("link", name="Issues").bounding_box()
    fill = await views.locator("li[aria-hidden]").bounding_box()
    assert current and first and fill
    assert first["y"] < current["y"], "the tabs should be on two lines at 320 px"
    assert abs(fill["y"] - current["y"]) < 2 and abs(fill["height"] - current["height"]) < 2


async def test_the_pairing_code_stays_when_the_identity_check_repeats(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Round 4: the 15-second identity check wiped the code and the certificate ID."""
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await _sign_in_answers(page)
    # A code can be made only while the report waits for a sign-in.
    waiting = {**_SIGN_IN_SCAN, "protection_status": "awaiting_authentication"}
    await page.route("**/api/protected-scans/70", lambda route: route.fulfill(json=waiting))
    await page.route(
        "**/api/protected-scans/70/agent-enrollments",
        lambda route: route.fulfill(
            json={
                "enrollment_id": "e1",
                "pairing_code": "MADE-UP-CODE-1234",
                "expires_at": "2099-01-01 15:05:00",
                "companion_command": "axcess-helper pair --report 70",
                "companion_run_command": "axcess-helper scan --report 70",
            }
        ),
    )
    await page.goto(f"{base}/app/scans/70/protected", wait_until="networkidle")
    await page.get_by_label("Helper app certificate ID (SHA-256 fingerprint)").fill("AA:BB:CC")
    await page.get_by_role("button", name="Create pairing code").click()
    code = page.get_by_text("MADE-UP-CODE-1234")
    await expect(code).to_be_visible()
    # A tab that becomes visible asks for the identity check again, as the
    # 15-second repeat does.
    await page.evaluate("document.dispatchEvent(new Event('visibilitychange', { bubbles: true }))")
    await page.wait_for_load_state("networkidle")
    await expect(page.get_by_role("heading", name="Sign-in scan", level=1)).to_be_visible()
    await expect(code).to_be_visible()


async def test_the_progress_card_is_not_said_again_at_each_refresh(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Round 4: while a sign-in scan ran, the whole progress card was a live region."""
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await _sign_in_answers(page)
    running = {**_SIGN_IN_SCAN, "protection_status": "running"}
    await page.route("**/api/protected-scans/70", lambda route: route.fulfill(json=running))
    await page.goto(f"{base}/app/scans/70/protected", wait_until="networkidle")
    card = page.locator('[aria-labelledby="protected-scan-progress-title"]')
    await expect(card).to_be_visible()
    await expect(card).not_to_have_attribute("aria-live", re.compile(".+"))
    await expect(card.locator("[aria-live], [role=status], [role=alert]")).to_have_count(0)


# --- Round 4's questions, answered "all as recommended" (2026-12-10) ---


async def test_a_sign_in_page_stays_on_view_while_the_same_person_is_checked_again(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Question 1: every repeat of the check hid the page behind "Checking…"."""
    import asyncio

    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await _sign_in_answers(page)
    held: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
    asked = 0

    async def identity(route: Any) -> None:
        nonlocal asked
        asked += 1
        if asked == 1:
            await route.fulfill(json={"subject_fingerprint": "x"})
            return
        held.set_result(route)

    await page.route("**/api/protected-scans/identity-context", identity)
    await page.clock.install()
    await page.goto(f"{base}/app/scans/70/protected/manual-checks", wait_until="networkidle")
    heading = page.get_by_role("heading", level=1)
    await expect(heading).to_be_visible()
    save = page.get_by_role("button", name=re.compile("^Save"))
    await save.first.focus()
    # The check repeats every 15 seconds: move the page's clock on, not wait.
    await page.clock.fast_forward(15_000)
    pending = await asyncio.wait_for(held, timeout=10)
    await expect(page.get_by_text("Checking that you can open this sign-in scan")).to_have_count(0)
    await expect(heading).to_be_visible()
    await expect(save.first).to_be_focused()
    # A check that fails still hides the page at once.
    await pending.fulfill(status=403, json={"detail": "No."})
    await expect(
        page.get_by_role("heading", name="Axcess could not confirm your access", level=1)
    ).to_be_visible()


@pytest.mark.parametrize("asked_again_by", ["saving another result", "coming back to the tab"])
async def test_a_result_chosen_but_not_saved_stays_when_the_results_are_asked_for_again(
    live_server: tuple[str, int], new_page: Any, asked_again_by: str
) -> None:
    """ "Loading manual checks…" took the page's place: the choice, the focus and
    the words "saved as Fail" were lost (found 2026-12-16)."""
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await _sign_in_answers(page)
    keyboard = _SIGN_IN_CHECKS["checks"][0]
    focus_visible = {
        "criterion": {**keyboard["criterion"], "sc": "2.4.7", "name": "Focus Visible"},
        "outcome": "not_started",
        "tested_at": None,
        "updated_at": None,
    }
    saved = {"outcome": keyboard["outcome"]}
    asked = 0

    async def results(route: Any) -> None:
        nonlocal asked
        asked += 1
        await route.fulfill(json={"scan_id": 70, "checks": [{**keyboard, **saved}, focus_visible]})

    async def save_result(route: Any) -> None:
        saved.update(route.request.post_data_json)
        await route.fulfill(json={**keyboard, **saved})

    await page.route("**/api/protected-scans/70/manual-checks", results)
    await page.route("**/api/protected-scans/70/manual-checks/2.1.1", save_result)
    await page.goto(f"{base}/app/scans/70/protected/manual-checks", wait_until="networkidle")
    boxes = page.get_by_role("combobox", name="Result")
    for index, choice in enumerate(("Fail", "Needs follow-up")):
        await boxes.nth(index).click()
        await page.get_by_role("option", name=choice, exact=True).click()
    button = page.get_by_role("button", name="Save result").first
    await button.focus()
    before = asked
    if asked_again_by == "saving another result":
        await page.keyboard.press("Enter")
        await expect(
            page.get_by_role("status").filter(has_text="WCAG 2.1.1 saved as Fail.")
        ).to_have_count(1)
    else:
        await page.evaluate(
            "document.dispatchEvent(new Event('visibilitychange', { bubbles: true }))"
        )
    for _ in range(50):
        if asked > before:
            break
        await page.wait_for_timeout(100)
    assert asked > before, "the results were not asked for again"
    await page.wait_for_load_state("networkidle")
    # The chosen value: the box's text also holds its other choices, hidden.
    await expect(boxes.nth(0)).to_have_attribute("data-value", "fail")
    await expect(boxes.nth(1)).to_have_attribute("data-value", "needs_follow_up")
    await expect(button).to_be_focused()


async def test_the_sign_in_issues_name_each_rule_in_plain_words(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Question 2: the rule column showed only code names, such as "image-alt"."""
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await _sign_in_answers(page)
    group = {
        "source_layer": "axe", "rule_id": "image-alt",
        "title": "Images have no alt text for screen readers", "wcag_sc": "1.1.1",
        "wcag_level": "A", "impact": "critical", "engine_outcome": "failed",
        "occurrence_count": 12, "page_count": 5,
    }  # fmt: skip
    unnamed = {**group, "source_layer": "alfa", "rule_id": "sia-r62", "title": None}
    await page.route(
        "**/api/protected-scans/70/issue-index",
        lambda route: route.fulfill(
            json={
                "scan_id": 70,
                "groups": [group, unnamed],
                "manual_verification_required": True,
                "evidence_available": True,
            }
        ),
    )
    await page.goto(f"{base}/app/scans/70/protected/issues", wait_until="networkidle")
    rows = page.get_by_role("table").get_by_role("row")
    await expect(rows.nth(1).get_by_role("cell").nth(1)).to_have_text(
        "Images have no alt text for screen readers (image-alt)"
    )
    await expect(rows.nth(2).get_by_role("cell").nth(1)).to_have_text("sia-r62")


async def test_the_sign_in_issues_stay_on_view_while_they_are_asked_for_again(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Coming back to the browser tab put "Loading…" in the table's place, and
    focus fell to nothing (2026-12-17)."""
    import asyncio

    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await _sign_in_answers(page)
    group = {
        "source_layer": "axe", "rule_id": "image-alt",
        "title": "Images have no alt text for screen readers", "wcag_sc": "1.1.1",
        "wcag_level": "A", "impact": "critical", "engine_outcome": "failed",
        "occurrence_count": 12, "page_count": 5,
    }  # fmt: skip
    again: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
    asked = 0

    def answer(count: int) -> dict[str, Any]:
        return {
            "scan_id": 70,
            "groups": [{**group, "occurrence_count": count}],
            "manual_verification_required": True,
            "evidence_available": True,
        }

    async def issues(route: Any) -> None:
        nonlocal asked
        asked += 1
        if asked == 1:
            await route.fulfill(json=answer(12))
        elif not again.done():
            again.set_result(route)

    await page.route("**/api/protected-scans/70/issue-index", issues)
    await page.goto(f"{base}/app/scans/70/protected/issues", wait_until="networkidle")
    count = page.get_by_role("table").get_by_role("row").nth(1).get_by_role("cell").nth(4)
    await expect(count).to_have_text("12")
    link = page.get_by_role("link", name="Record manual WCAG checks")
    await link.focus()
    await page.evaluate("document.dispatchEvent(new Event('visibilitychange', { bubbles: true }))")
    held = await asyncio.wait_for(again, timeout=10)
    # The second answer has not come: the first stays, and so does the focus.
    await page.wait_for_timeout(300)
    await expect(count).to_have_text("12")
    await expect(page.get_by_text("Loading sign-in scan issues")).to_have_count(0)
    await expect(link).to_be_focused()
    await held.fulfill(json=answer(13))
    await expect(count).to_have_text("13")
    await expect(link).to_be_focused()


@pytest.mark.parametrize("width", [320, 400])
async def test_new_scan_gives_the_top_bar_room_below_360_px(
    live_server: tuple[str, int], new_page: Any, width: int
) -> None:
    """Question 3: at 320 px "New scan" covered the end of the "axcess" logo."""
    base, _scan_id = live_server
    page = await new_page(viewport={"width": width, "height": 800})
    await page.goto(f"{base}/app/scans", wait_until="networkidle")
    bar = page.get_by_role("banner")
    new_scan = bar.get_by_role("link", name="Start a new scan")
    await expect(new_scan).to_be_visible()
    word = new_scan.get_by_text("New scan", exact=True)
    word_box = await word.bounding_box()
    assert word_box
    # Hidden from sight only below 360 px; still the link's text.
    assert (word_box["width"] <= 1) == (width < 360)
    link_box = await new_scan.bounding_box()
    logo_box = await bar.get_by_text("axcess", exact=True).bounding_box()
    assert link_box and logo_box
    assert link_box["height"] >= 44 and link_box["width"] >= 44
    assert logo_box["x"] + logo_box["width"] <= link_box["x"]


async def test_a_page_that_answered_with_an_error_is_not_checked_in_pages_visited(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Question 4: a 404 page showed 0 occurrences, as if it was checked and passed."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})

    async def first_is_404(route: Any) -> None:
        answer = await route.fetch()
        body = await answer.json()
        body["pages"][0].update(status_code=404, load_result="error_status")
        await route.fulfill(response=answer, json=body)

    await page.route(re.compile(rf"/api/scans/{scan_id}/pages\?"), first_is_404)
    await page.goto(f"{base}/app/scans/{scan_id}/pages", wait_until="networkidle")
    row = page.get_by_role("table").get_by_role("row").nth(1)
    await expect(row).to_contain_text("Page not found (HTTP 404)")
    await expect(row.get_by_text("Not checked", exact=True)).to_have_count(3)


async def test_the_estimate_says_which_occurrences_it_counts(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Question 5: "Rule check (axe): 46 occurrences" beside "These reports have 3"."""
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})

    async def too_few(route: Any) -> None:
        answer = await route.fetch()
        body = await answer.json()
        body["estimate"].update(available=False, axe_sample=3, rate_floor=0.1)
        await route.fulfill(response=answer, json=body)

    await page.route(re.compile(r"/api/coverage/found"), too_few)
    await page.goto(f"{base}/app/coverage/found", wait_until="networkidle")
    heading = page.get_by_role("heading", name=re.compile("Estimated share"))
    estimate = page.locator("section", has=heading)
    await expect(estimate).to_contain_text(
        "under the WCAG criteria it is built on: those where the rule check (axe) found at "
        "least 10% of the problems"
    )
    await expect(estimate).to_contain_text("3 of them. Other rule check occurrences do not count")


async def test_open_every_group_keeps_its_name_and_says_its_state(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Question 6: it renamed itself "Close every group", and the first press said nothing."""
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    rules = [
        {"rule_id": "image-alt", "help": "Images must have alternate text",
         "category": "text-alternatives", "criteria": ["1.1.1"], "loaded": 3, "click_through": 0},
        {"rule_id": "label", "help": "Form elements must have labels", "category": "forms",
         "criteria": ["4.1.2"], "loaded": 2, "click_through": 1},
    ]  # fmt: skip

    async def with_rules(route: Any) -> None:
        answer = await route.fetch()
        body = await answer.json()
        body["axe_rules"] = rules
        await route.fulfill(response=answer, json=body)

    await page.route(re.compile(r"/api/coverage/found"), with_rules)
    await page.goto(f"{base}/app/coverage/found", wait_until="networkidle")
    button = page.get_by_role("button", name="Open every group", exact=True)
    await expect(button).to_have_attribute("aria-expanded", "false")
    await button.click()
    await expect(button).to_have_attribute("aria-expanded", "true")
    await expect(page.get_by_role("button", name="Close every group")).to_have_count(0)
    await button.click()
    await expect(button).to_have_attribute("aria-expanded", "false")


async def test_each_principles_squares_are_one_tab_stop_moved_by_arrow_keys(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Question 7: each of the 49 squares was a Tab stop."""
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/coverage", wait_until="networkidle")
    grids = page.get_by_role("grid")
    await expect(grids).to_have_count(4)
    await expect(grids.first).to_have_accessible_name(re.compile("^Perceivable"))
    await expect(page.locator('[role=grid] button[tabindex="0"]')).to_have_count(4)
    first = grids.first
    squares = first.get_by_role("button")
    names = [await s.get_attribute("data-sc") for s in await squares.all()]
    across = await first.get_by_role("row").first.get_by_role("gridcell").count()
    await squares.first.focus()
    await page.keyboard.press("ArrowRight")
    await expect(first.locator(f'[data-sc="{names[1]}"]')).to_be_focused()
    await page.keyboard.press("ArrowDown")
    below = names[min(1 + across, len(names) - 1)]
    await expect(first.locator(f'[data-sc="{below}"]')).to_be_focused()
    await page.keyboard.press("Control+Home")
    await expect(squares.first).to_be_focused()
    # Return still chooses; Tab then leaves for the next principle's grid.
    await page.keyboard.press("Enter")
    await expect(squares.first).to_have_attribute("aria-pressed", "true")
    await page.keyboard.press("Tab")
    await expect(grids.nth(1).locator('button[tabindex="0"]')).to_be_focused()


# --- Step 8, the task by ear (2026-12-10) ---


async def test_new_scans_line_is_one_status_read_whole(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Orca said only "Will scan" when the line changed from "Checking the address…"."""
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    line = page.get_by_role("status").filter(has_text="Enter a website address")
    await expect(line).to_have_attribute("aria-atomic", "true")
    # The inner line is a flex box in every state, so the first address
    # changes its text and does not make a new object of it.
    inner = line.locator('[role="paragraph"]')
    assert await inner.evaluate("e => getComputedStyle(e).display") == "flex"
    await page.get_by_label("Website address").fill("localhost:8794/")
    ready = page.get_by_role("status").filter(has_text="Will scan")
    await expect(ready).to_contain_text("and every page under it")
    await expect(ready).to_have_attribute("aria-atomic", "true")
    assert (
        await ready.locator('[role="paragraph"]').evaluate("e => getComputedStyle(e).display")
        == "flex"
    )
