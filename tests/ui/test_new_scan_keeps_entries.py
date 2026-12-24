"""New scan: Back returns to what was entered, without what can be a secret.

The rules, and why, are beside the code: ``entries`` in ``routes/NewScan.tsx``
and ``groupsLeftOpen`` in ``components/newScan/ScanForm.tsx``.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

import pytest

from audit.scan_defaults import SCAN_DEFAULTS

from .test_accessibility_axe import _open_scan_groups, _render_violations, _run_axe
from .test_new_scan_form import _BROWSER_NAME, _TYPED_NAME, _insert_scan
from .test_new_scan_sign_in import _open_sign_in_through_the_api

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]
playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect

_SITE = "https://example.com/courses/"


def _address(page: Any) -> Any:
    """The address box, on either tab."""
    return page.get_by_role("textbox", name=re.compile("^Website address"))


def _depth(page: Any) -> Any:
    return page.get_by_role("spinbutton", name="Maximum link depth", exact=True)


async def _leave(page: Any) -> None:
    """For Reports, by the menu: focus is often in a text box, where a shortcut may not work."""
    await page.get_by_role("link", name="Reports", exact=True).first.click()
    await expect(page.get_by_role("heading", level=1)).to_have_text("Reports")


async def _back(page: Any) -> None:
    await page.go_back()
    await expect(page.get_by_role("heading", level=1)).to_have_text("New scan")
    await expect(_address(page)).to_be_visible()


def _report(db: Path, site: str, **settings: Any) -> int:
    """A stopped report to scan again. Its own setting: 4 clicks deep."""
    from audit.crawler.orchestrator import CrawlConfig

    config = CrawlConfig(seed_url=site, max_depth=4, **settings)
    return _insert_scan(db, seed_url=site, config=config, status="interrupted")


async def _waiting_sign_in_comes_late(page: Any) -> None:
    """New scan asks for it before it shows a form. The page has focus, and a report's
    settings are there, by the time of the answer."""

    async def late(route: Any) -> None:
        await asyncio.sleep(0.2)
        await route.continue_()

    await page.route("**/api/local-sign-ins/current", late)


async def test_back_returns_to_the_form_as_it_was_left(
    live_server: tuple[str, int], new_page: Any
) -> None:
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 800})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    keyboard = page.get_by_role("switch", name=re.compile("^Check for keyboard traps"))
    checks = page.get_by_role("button", name="Checks", exact=True)

    await _address(page).fill(_SITE)
    await page.get_by_role("button", name="Pages to scan", exact=True).press("Enter")
    await checks.press("Enter")
    await _depth(page).fill("3")
    await keyboard.uncheck()
    place = await page.evaluate("window.scrollY")
    assert place > 0

    await _leave(page)
    await _back(page)
    await expect(_address(page)).to_have_value(_SITE)
    await expect(_depth(page)).to_have_value("3")
    await expect(keyboard).not_to_be_checked()
    await page.wait_for_function("place => window.scrollY === place", arg=place)
    # The address box is out of sight here, so it must not take the next key.
    await expect(page.locator("#main")).to_be_focused()
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)

    # "Reset to default settings" clears what is kept too. The address is not a setting.
    await page.get_by_role("button", name="Reset to default settings").click()
    await _leave(page)
    await _back(page)
    await expect(_address(page)).to_have_value(_SITE)
    await expect(_depth(page)).to_have_value(str(SCAN_DEFAULTS["max_depth"]))
    await expect(keyboard).to_be_checked()

    # New scan, opened from another page, is a new form.
    await _leave(page)
    await page.get_by_role("link", name="Start a new scan").first.click()
    await expect(_address(page)).to_have_value("")
    await expect(checks).to_have_attribute("aria-expanded", "false")
    # Back to it, with no group open: in a small window the box is out of sight here too.
    await _waiting_sign_in_comes_late(page)
    await _leave(page)
    await _back(page)
    await expect(page.locator("#main")).to_be_focused()


async def test_back_from_the_scan_it_started_returns_to_the_form(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """To correct a setting and start again. The Start request is answered here."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})

    async def start(route: Any) -> None:
        if route.request.method == "POST":
            await route.fulfill(status=201, json={"scan_id": scan_id})
        else:
            await route.continue_()

    await page.route("**/api/scans", start)
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    await _address(page).fill(_SITE)
    await page.get_by_role("button", name="Pages to scan", exact=True).click()
    await _depth(page).fill("3")
    await page.get_by_role("button", name="Start scan").click()
    await expect(page.get_by_role("heading", level=1)).not_to_have_text("New scan")

    await _back(page)
    await expect(_address(page)).to_have_value(_SITE)
    await expect(_depth(page)).to_have_value("3")


async def test_what_can_be_a_secret_is_not_kept(
    live_server: tuple[str, int], new_page: Any, choose_option: Any
) -> None:
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    typed = page.get_by_role("textbox", name=_TYPED_NAME, exact=True)
    await _address(page).fill("https://reviewer:hunter2@example.com/")
    await _open_scan_groups(page)
    await _depth(page).fill("3")
    await choose_option(page, _BROWSER_NAME, "custom")
    await typed.fill("Partner/1 secret-77")

    await _leave(page)
    kept = await page.evaluate(
        "JSON.stringify([{...localStorage}, {...sessionStorage}, history.state])"
    )
    assert "example.com" not in kept and "secret-77" not in kept

    await _back(page)
    await expect(_depth(page)).to_have_value("3")
    await expect(_address(page)).to_have_value("")
    await expect(typed).to_have_value("")
    # So Start asks for both.
    await page.get_by_role("button", name="Start scan").click()
    await expect(page.get_by_role("link", name="Enter a website address")).to_be_visible()
    await expect(page.get_by_role("link", name="Type the browser name")).to_be_visible()


async def test_back_between_the_tabs_returns_to_what_was_entered_in_each(
    live_server: tuple[str, int], new_page: Any
) -> None:
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    public = page.get_by_role("tab", name="Public website")
    sign_in = page.get_by_role("tab", name=re.compile("^Site with a sign-in"))
    pages = page.get_by_role("button", name="Pages to scan", exact=True)
    owner_allows = page.get_by_role("checkbox", name=re.compile("^The site owner allows this"))
    await _address(page).fill(_SITE)
    await pages.click()
    await _depth(page).fill("3")

    # The chosen tab, pressed: the form stays as it is, with no step to go Back through.
    steps = await page.evaluate("history.length")
    await public.click()
    assert await page.evaluate("history.length") == steps
    await expect(public).to_be_focused()
    await expect(_depth(page)).to_have_value("3")

    # Chosen anew, a tab has its own defaults, and the address.
    await sign_in.click()
    await expect(owner_allows).to_be_visible()
    await expect(_address(page)).to_have_value(_SITE)
    await pages.click()
    await expect(_depth(page)).to_have_value(str(SCAN_DEFAULTS["max_depth"]))
    await _depth(page).fill("4")
    await owner_allows.check()

    await page.go_back()
    await expect(public).to_have_attribute("aria-selected", "true")
    await expect(_address(page)).to_have_value(_SITE)
    await expect(_depth(page)).to_have_value("3")
    # The box that had focus is gone, so focus goes to the tab.
    await expect(public).to_be_focused()
    await page.go_forward()
    await expect(_depth(page)).to_have_value("4")
    await expect(sign_in).to_be_focused()

    # Left for another page: the confirmation has to be given again.
    await _leave(page)
    await _back(page)
    await expect(sign_in).to_have_attribute("aria-selected", "true")
    await expect(_depth(page)).to_have_value("4")
    await expect(owner_allows).not_to_be_checked()


async def test_back_to_a_tab_does_not_bring_the_other_ones_address(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The box is as it was left: empty after a password, or when it was emptied."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    public = page.get_by_role("tab", name="Public website")
    sign_in = page.get_by_role("tab", name=re.compile("^Site with a sign-in"))

    async def shows(tab: Any, address: str) -> None:
        await expect(tab).to_have_attribute("aria-selected", "true")
        await expect(_address(page)).to_have_value(address)

    private = "https://reviewer:hunter2@example.com/"
    await _address(page).fill(private)
    await sign_in.click()
    await shows(sign_in, private)
    await page.go_back()
    await shows(public, "")

    await _address(page).fill(_SITE)
    await sign_in.click()
    await shows(sign_in, _SITE)
    await page.go_back()
    await shows(public, _SITE)
    await _address(page).fill("")
    await page.go_forward()
    await shows(sign_in, _SITE)
    await page.go_back()
    await shows(public, "")


async def test_the_settings_of_a_report_to_scan_again_come_first(
    live_server: tuple[str, int], seeded_db: tuple[Any, Any, int], new_page: Any
) -> None:
    base, _ = live_server
    site = "https://recover.example.test/docs/"
    scan_id = _report(seeded_db[0], site)
    page = await new_page(viewport={"width": 1280, "height": 900})
    arrived = asyncio.Event()

    async def slowly(route: Any) -> None:
        await arrived.wait()
        await route.continue_()

    await page.route("**/api/scans/*/settings", slowly)
    await page.goto(f"{base}/app/scans/new?from={scan_id}", wait_until="load")
    await expect(page.get_by_text(f"Loading the settings from scan {scan_id}")).to_be_visible()
    # The other tab and this one again, and another page, before they arrived.
    sign_in = page.get_by_role("tab", name=re.compile("^Site with a sign-in"))
    await sign_in.click()
    await page.get_by_role("tab", name="Public website").click()
    await _leave(page)
    await _back(page)
    arrived.set()
    copied = page.get_by_text(f"Axcess copied the settings from scan {scan_id}")
    await expect(copied).to_be_visible()
    await expect(_address(page)).to_have_value(site)
    await page.get_by_role("button", name="Pages to scan", exact=True).click()
    await expect(_depth(page)).to_have_value("4")

    # The other tab has its own defaults, so nothing there is about the report's.
    await _depth(page).fill("6")
    await sign_in.click()
    await expect(sign_in).to_have_attribute("aria-selected", "true")
    await expect(page.get_by_text(re.compile("settings from scan"))).to_have_count(0)
    # Back: as the text above the form says, with what the reader changed.
    await page.go_back()
    await expect(copied).to_be_visible()
    await expect(_depth(page)).to_have_value("6")

    # "Reset to default settings" stays too.
    await page.get_by_role("button", name="Reset to default settings").click()
    await _leave(page)
    await _back(page)
    await expect(_depth(page)).to_have_value(str(SCAN_DEFAULTS["max_depth"]))
    await _depth(page).fill("5")
    await _leave(page)
    await _back(page)
    await expect(copied).to_be_visible()
    await expect(_address(page)).to_have_value(site)
    await expect(_depth(page)).to_have_value("5")

    # Nothing to copy: the reader fills the form in, and it is kept like any other.
    await page.goto(f"{base}/app/scans/new?from=999999", wait_until="networkidle")
    not_loaded = page.get_by_text("Axcess could not load the settings")
    await expect(not_loaded).to_be_visible()
    await _address(page).fill(_SITE)
    await _leave(page)
    await _back(page)
    await expect(_address(page)).to_have_value(_SITE)

    # They could not be loaded, and after Back they can: "copied" is said, so they are.
    failed = "**/api/scans/*/settings"
    await page.route(failed, lambda route: route.fulfill(status=500, json={}))
    await page.goto(f"{base}/app/scans/new?from={scan_id}", wait_until="networkidle")
    await expect(not_loaded).to_be_visible()
    await _address(page).fill(_SITE)
    await _leave(page)
    await page.unroute(failed)
    await _back(page)
    await expect(copied).to_be_visible()
    await expect(_address(page)).to_have_value(site)


async def test_the_link_to_set_up_sign_in_scans_leaves_the_report_behind(
    live_server: tuple[str, int], seeded_db: tuple[Any, Any, int], new_page: Any
) -> None:
    """Where sign-in scans are not set up, this link opens the other tab, in place of a press."""
    base, _ = live_server
    site = "https://recover.example.test/docs/"
    scan_id = _report(seeded_db[0], site)
    page = await new_page(viewport={"width": 1280, "height": 900})

    async def not_set_up(route: Any) -> None:
        await route.fulfill(json={"available": False, "local_available": False, "reason": "No."})

    await page.route("**/api/capabilities/protected-scans", not_set_up)
    await page.goto(f"{base}/app/scans/new?from={scan_id}", wait_until="networkidle")
    about_the_report = page.get_by_text(re.compile("settings from scan"))
    await expect(about_the_report).to_have_count(1)
    await page.get_by_role("link", name="See how to set up sign-in scans").click()
    sign_in = page.get_by_role("tab", name=re.compile("^Site with a sign-in"))
    await expect(sign_in).to_have_attribute("aria-selected", "true")
    await expect(about_the_report).to_have_count(0)


async def test_back_from_scan_again_on_a_sign_in_report_returns_to_reports(
    live_server: tuple[str, int], seeded_db: tuple[Any, Any, int], new_page: Any
) -> None:
    """The link names no tab, so New scan moves to the sign-in tab. That is not a step
    of the reader's: Back came to the other tab, on "Loading the settings" for ever."""
    base, _ = live_server
    site = "https://portal.example.test/courses/"
    scan_id = _report(seeded_db[0], site, browser_only=True, resumable=False)
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans", wait_until="networkidle")
    await page.get_by_role("link", name=re.compile(rf"^Scan again.*#{scan_id}$")).click()
    copied = page.get_by_text(f"Axcess copied the settings from scan {scan_id}")
    await expect(copied).to_be_visible()
    await expect(_address(page)).to_have_value(site)

    await page.go_back()
    await expect(page.get_by_role("heading", level=1)).to_have_text("Reports")
    await page.go_forward()
    await expect(copied).to_be_visible()
    await expect(_address(page)).to_have_value(site)


@pytest.mark.parametrize("leave_by", ["Cancel sign-in", "Public website"])
async def test_scan_again_gets_its_settings_after_the_card_of_a_waiting_sign_in(
    leave_by: str,
    fake_sign_in: type,
    live_server: tuple[str, int],
    seeded_db: tuple[Any, Any, int],
    new_page: Any,
) -> None:
    """The card comes first, on the other tab. Its address still names the report."""
    base, _ = live_server
    site = "https://recover.example.test/docs/"
    scan_id = _report(seeded_db[0], site)
    page = await new_page(viewport={"width": 1280, "height": 900})
    await _open_sign_in_through_the_api(page, base)
    await _waiting_sign_in_comes_late(page)
    await page.goto(f"{base}/app/scans/new?from={scan_id}", wait_until="networkidle")
    cancel = page.get_by_role("button", name="Cancel sign-in")
    public = page.get_by_role("tab", name="Public website")
    await expect(cancel).to_be_visible()

    if leave_by == "Cancel sign-in":
        await cancel.click()
        # What happened is heard first, though this tab's form came after it.
        await expect(public).to_have_attribute("aria-selected", "true")
        await expect(page.locator(":focus")).to_contain_text("You cancelled the sign-in")
    else:
        await public.click()
    await expect(
        page.get_by_text(f"Axcess copied the settings from scan {scan_id}")
    ).to_be_visible()
    await expect(_address(page)).to_have_value(site)
    await page.get_by_role("button", name="Pages to scan", exact=True).click()
    await expect(_depth(page)).to_have_value("4")
