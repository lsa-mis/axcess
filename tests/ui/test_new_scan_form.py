"""The New scan form: two tabs, one live form, errors that are announced.

Playwright against the built SPA. Every test here is about the behaviour the
rework introduced: the URL hero's states, the focused error alert, the live
default card and summary rail, 44 px targets, and axe with the AAA rules on.
"""

from __future__ import annotations

import re
from typing import Any

import pytest

from audit.coverage_matrix import load_matrix
from audit.scan_defaults import SCAN_DEFAULTS

from .test_accessibility_axe import _AXE_TEXT, _render_violations
from .test_accessibility_axe import _SCAN_GROUPS as _GROUPS
from .test_accessibility_axe import _open_scan_groups as _open_groups

# One browser per module (tests/ui/conftest.py), so the tests run on the
# module's event loop. Each ``new_page`` call still opens its own context.
pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]
playwright_async = pytest.importorskip("playwright.async_api")


async def _rail_items(summary: Any, term: str) -> list[str]:
    """The items listed, one per line, under one part of the summary rail."""
    texts = (
        await summary.locator("dt", has_text=re.compile(rf"^{term}$"))
        .locator("xpath=following-sibling::dd[1]")
        .locator("li")
        .all_text_contents()
    )
    return [text.strip() for text in texts]


async def _switch_label(switch: Any) -> str:
    """A switch's name: its label's title line, not its hint."""
    return str(
        await switch.evaluate(
            "el => el.closest('label').querySelector('span.font-semibold').textContent"
        )
    )


# Each check switch and the short name the rail lists it by.
_RAIL_NAME = {
    "Check for keyboard traps": "Keyboard check",
    "Check that keyboard focus is never hidden": "Focus check",
    "Check the page code for problems the rule check misses": "Page code check",
    "Check that forms describe their errors": "Form error check",
    "Check narrow screens and zoom": "Zoom and layout check",
    "Check the documents the pages link to": "Document check",
    "Read text inside images (OCR)": "Image text check",
    "Compare image text with alt text (vision model)": "Vision model review",
    "AI review of wording": "AI review",
    "Check motion and animation": "Motion and reading-order check",
}


# Switches in the Checks group that are not checks, so not on the rail's
# lists: "Sign in to Google for Google files" (2026-11-26) changes how the
# document check downloads Google files, and the rail lists that check.
# Switches in the Checks group that change how a check works, not whether
# one runs, so the rail does not list them.
_NOT_A_CHECK = {
    "Sign in to Google for Google files",
    "Download every document it finds",
}


# Interactive elements in the form that are shorter than 44 px. Native
# checkboxes are exempt: they are 22 px inside a 44 px label row, and the
# row is the target.
_SMALL_TARGETS = """() => {
    const selector = 'form a, form button, form input, form select';
    return [...document.querySelectorAll(selector)]
        .filter(el => el.getClientRects().length
                      && getComputedStyle(el).position !== 'absolute')
        .map(el => {
            const box = el.getBoundingClientRect();
            const name = el.innerText || el.getAttribute('aria-label') || el.type || '';
            return {tag: el.tagName, type: el.type, name: name.trim().slice(0, 40),
                    w: Math.round(box.width), h: Math.round(box.height)};
        })
        .filter(el => el.h > 0 && el.h < 44
                      && !(el.tag === 'INPUT' && el.type === 'checkbox'));
}"""


async def _run_axe_aaa(page) -> list[dict]:  # type: ignore[no-untyped-def]
    """axe with the AAA rules it ships disabled switched on."""
    await page.add_script_tag(content=_AXE_TEXT)
    return list(
        await page.evaluate(
            """async () => {
                const res = await window.axe.run(document, {
                    rules: {
                        'color-contrast-enhanced': {enabled: true},
                        'target-size': {enabled: true},
                        'identical-links-same-purpose': {enabled: true},
                    },
                });
                return res.violations;
            }"""
        )
    )


async def test_url_hero_names_the_field_and_describes_the_scope(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    url = page.get_by_role("textbox", name="Website address", exact=True)
    await playwright_async.expect(url).to_be_focused()
    # The name is the label alone; help and scope are descriptions.
    described = await url.get_attribute("aria-describedby")
    assert described == "scan-url-help scan-url-scope"
    scope = page.locator("#scan-url-scope")
    # Before anything is typed it says where the answer will appear.
    await playwright_async.expect(scope).to_have_text(
        "Enter a website address to see what will be scanned."
    )

    await url.fill("https://example.com/section")
    await playwright_async.expect(scope).to_contain_text("Will scan")
    await playwright_async.expect(scope).to_contain_text("example.com/section/")
    await playwright_async.expect(scope).to_contain_text("Axcess added a slash (/) at the end")
    assert await scope.get_attribute("role") == "status"


async def test_empty_submit_is_announced_focused_and_linked(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    start = page.get_by_role("button", name="Start scan")
    # Never disabled: pressing it is how you find out what is wrong.
    await playwright_async.expect(start).to_be_enabled()
    await start.click()
    alert = page.get_by_role("alert")
    await playwright_async.expect(alert).to_be_visible()
    await playwright_async.expect(alert).to_be_focused()
    url = page.get_by_role("textbox", name="Website address", exact=True)
    assert await url.get_attribute("aria-invalid") == "true"
    assert "scan-url-error" in (await url.get_attribute("aria-describedby") or "")
    await alert.get_by_role("link", name="Enter a website address to start from.").click()
    await playwright_async.expect(url).to_be_focused()
    # Typing clears that line; the alert goes with it.
    await url.fill("https://example.com/")
    await playwright_async.expect(alert).to_have_count(0)


async def test_enter_in_the_address_field_starts_the_scan(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Start is at the foot of the summary rail, and still the form's default button.

    It names the form it submits, so Enter in a field submits as before: an
    empty address shows the alert rather than doing nothing.
    """
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    url = page.get_by_role("textbox", name="Website address", exact=True)
    await url.focus()
    await page.keyboard.press("Enter")
    alert = page.get_by_role("alert")
    await playwright_async.expect(alert).to_be_focused()
    await playwright_async.expect(alert).to_contain_text("Enter a website address to start from.")


async def test_fast_scan_starts_with_any_rule_check_tool(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Since 2026-12-07 axe and Alfa behave alike in a Fast scan (each checks
    the pages it opens in the browser), so Fast scan no longer refuses axe,
    and choosing axe no longer turns Fast scan off."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    await page.get_by_role("textbox", name="Website address", exact=True).fill(
        "https://example.com/"
    )
    await _open_groups(page)
    fast = page.get_by_role("switch", name=re.compile(r"^Fast scan"))
    await fast.check()
    # The browser checks stay switchable: Fast scan still opens a page that
    # needs scripts in the browser, and runs them there (2026-12-07).
    keyboard = page.get_by_role("switch", name=re.compile(r"^Check for keyboard traps"))
    await playwright_async.expect(keyboard).to_be_enabled()
    await playwright_async.expect(keyboard).to_be_checked()
    await page.get_by_role("radio", name=re.compile(r"^axe")).check()
    await playwright_async.expect(fast).to_be_checked()
    assert await fast.get_attribute("aria-invalid") != "true"
    await playwright_async.expect(page.locator("#scan-static-only-error")).to_have_count(0)


async def test_a_failed_start_reopens_the_folded_group_with_the_error(
    live_server: tuple[str, int],
    new_page: Any,
    choose_option: Any,
) -> None:
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    await page.get_by_role("textbox", name="Website address", exact=True).fill(
        "https://example.com/"
    )
    await _open_groups(page)
    await choose_option(page, "Browser the site sees (user agent)", "custom")
    custom = page.get_by_role("textbox", name=re.compile(r"^Browser name to send"))
    await custom.fill("")
    # Folded again: a failed submit must reopen it so the alert's link
    # lands on a visible field.
    speed = page.get_by_role("button", name="Speed and browser window", exact=True)
    start = page.get_by_role("button", name="Start scan")
    await speed.click()
    await playwright_async.expect(speed).to_have_attribute("aria-expanded", "false")
    await start.click()
    await playwright_async.expect(speed).to_have_attribute("aria-expanded", "true")
    inline = page.locator("#scan-user-agent-error")
    await playwright_async.expect(inline).to_contain_text("Type the browser name (user agent)")
    assert await custom.get_attribute("aria-invalid") == "true"
    await playwright_async.expect(page.get_by_role("alert").first).to_be_focused()
    # And again on a second try with the same error.
    await speed.click()
    await playwright_async.expect(speed).to_have_attribute("aria-expanded", "false")
    await start.click()
    await playwright_async.expect(speed).to_have_attribute("aria-expanded", "true")
    await playwright_async.expect(inline).to_be_visible()


async def test_summary_rail_follows_the_switches_and_resets(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    summary = page.get_by_role("complementary", name="What this scan will do")
    await playwright_async.expect(
        summary.get_by_text("Default settings", exact=True)
    ).to_be_visible()
    assert "Keyboard check" in await _rail_items(summary, "Checks that run")
    # The spoken digest is outside the summary and silent until something
    # changes, so reading the rail never hears it twice.
    digest = page.get_by_role("status").filter(has_text="Summary updated")
    await playwright_async.expect(digest).to_have_count(0)
    assert await summary.get_by_role("status").count() == 0

    await _open_groups(page)
    pages = page.get_by_role("spinbutton", name="Maximum pages")
    await pages.fill("300")
    await playwright_async.expect(summary).to_contain_text("Up to 300 pages")
    await playwright_async.expect(summary.get_by_text("Customized", exact=True)).to_be_visible()
    await playwright_async.expect(digest).to_contain_text("Up to 300 pages, 10 clicks deep")

    keyboard = page.get_by_role("switch", name=re.compile(r"^Check for keyboard traps"))
    await keyboard.uncheck()
    # Off moves it from Checks that run to Not included.
    await playwright_async.expect(summary).to_contain_text("Customized")
    assert "Keyboard check" not in await _rail_items(summary, "Checks that run")
    assert "Keyboard check" in await _rail_items(summary, "Not included")

    # Reset sits at the top right of the summary, beside "Customized", and
    # only while something has changed. Pressed, it goes away, and focus
    # moves to the summary's heading instead of being lost.
    reset = summary.get_by_role("button", name="Reset to default settings")
    await reset.click()
    await playwright_async.expect(
        summary.get_by_text("Default settings", exact=True)
    ).to_be_visible()
    await playwright_async.expect(reset).to_have_count(0)
    await playwright_async.expect(
        summary.get_by_role("heading", name="What this scan will do")
    ).to_be_focused()
    await playwright_async.expect(pages).to_have_value(str(SCAN_DEFAULTS["max_pages"]))
    await playwright_async.expect(keyboard).to_be_checked()


@pytest.mark.parametrize("mode", ["public", "login"])
async def test_form_targets_are_44px_and_axe_aaa_clean(
    live_server: tuple[str, int], mode: str, new_page: Any
) -> None:
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new?mode={mode}", wait_until="networkidle")
    # A collapsed panel is hidden, so axe and the target check would skip
    # every control in it: open every group first.
    await _open_groups(page)
    small = await page.evaluate(_SMALL_TARGETS)
    # Native checkboxes are 22px inside a 44px label row, which is the
    # target; everything else must stand on its own.
    assert not small, small
    violations = await _run_axe_aaa(page)
    assert not violations, _render_violations(violations)

    await page.set_viewport_size({"width": 375, "height": 812})
    # The settled layout must fit. The Scan type tabs' sliding indicator
    # glides to its new place after a resize, so measure once it has landed.
    await page.wait_for_function(
        "document.documentElement.scrollWidth <= window.innerWidth", timeout=2000
    )


async def test_wcag_version_defaults_to_21_and_rides_in_the_payload(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """2.1 is the default; picking 2.2 customizes the scan and is what posts."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    posted: list[dict[str, Any]] = []

    async def capture(route: Any) -> None:
        posted.append(route.request.post_data_json)
        # Refuse politely so the form stays put and no crawl starts.
        await route.fulfill(status=409, json={"error": "A crawl is already running."})

    await page.route("**/api/scans", capture)
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    summary = page.get_by_role("complementary", name="What this scan will do")
    await _open_groups(page)
    versions = page.get_by_role("group", name="WCAG version")
    v21 = versions.get_by_role("radio", name="2.1", exact=True)
    v22 = versions.get_by_role("radio", name="2.2", exact=True)

    await playwright_async.expect(v21).to_be_checked()
    await playwright_async.expect(
        summary.get_by_text("Default settings", exact=True)
    ).to_be_visible()
    await playwright_async.expect(summary).to_contain_text(
        "WCAG 2.1 Level AA, checked with Rule check (axe)"
    )
    checks_before = await _rail_items(summary, "Checks that run")

    await v22.check()
    await playwright_async.expect(summary.get_by_text("Customized", exact=True)).to_be_visible()
    await playwright_async.expect(summary).to_contain_text(
        "WCAG 2.2 Level AA, checked with Rule check (axe)"
    )
    # The version is a standard, not a check: nothing else in the list moves.
    assert await _rail_items(summary, "Checks that run") == checks_before

    await page.get_by_role("textbox", name="Website address", exact=True).fill(
        "https://example.com/"
    )
    await page.get_by_role("button", name="Start scan").click()
    await playwright_async.expect(page.get_by_role("alert").first).to_be_visible()
    assert posted and posted[-1]["wcag_version"] == "2.2"

    await page.locator("form").get_by_role("button", name="Reset to default settings").click()
    await playwright_async.expect(v21).to_be_checked()
    await playwright_async.expect(
        summary.get_by_text("Default settings", exact=True)
    ).to_be_visible()


async def test_while_a_scan_runs_start_says_it_waits_and_reports_lists_it(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """A scan started while another runs waits in line (2026-12-19).

    Before Start, the sentence over it says so and is its description; after,
    Reports opens and says, in a status message that takes focus, that the
    scan was added and where it stands.
    """
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    waiting = {
        "id": 4,
        "address": "https://example.com/",
        "continues_report": None,
        "place": 1,
        "added_at": "2026-12-19T10:00:00+00:00",
        "kept_if_axcess_quits": True,
    }
    queue: dict[str, Any] = {
        "running_scan_id": 1,
        "running_address": "https://running.example/",
        "waiting": [],
        "max_waiting": 10,
    }

    async def line(route: Any) -> None:
        await route.fulfill(json=queue)

    async def add(route: Any) -> None:
        if route.request.method != "POST":
            await route.fallback()
            return
        queue["waiting"] = [waiting]
        await route.fulfill(status=202, json={"scan_id": None, "waiting": waiting})

    await page.route("**/api/scan-queue", line)
    await page.route("**/api/scans", add)
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")

    note = page.get_by_text("A scan of running.example is running.", exact=False)
    await playwright_async.expect(note).to_have_text(
        "A scan of running.example is running. This scan will wait in line and start by itself "
        "when that one ends. If you quit Axcess, it keeps the scans that are waiting and starts "
        "them when you open it again."
    )
    start = page.get_by_role("button", name="Start scan", exact=True)
    await playwright_async.expect(start).to_have_accessible_description(
        re.compile(r"^A scan of running\.example is running\. This scan will wait in line")
    )

    await page.get_by_role("textbox", name="Website address", exact=True).fill(
        "https://example.com/"
    )
    await start.click()

    await page.wait_for_url(f"{base}/app/scans")
    notice = page.get_by_role("status").filter(has_text="is waiting to start")
    await playwright_async.expect(notice).to_have_text(
        "The scan of example.com is waiting to start, because another scan is running. "
        "It starts next."
    )
    await playwright_async.expect(notice).to_be_focused()


@pytest.mark.parametrize(
    ("typed", "completed"),
    [
        ("example.edu/section/", "https://example.edu/section/"),
        ("localhost:8000", "http://localhost:8000"),
        ("192.168.1.10/app", "http://192.168.1.10/app"),
        ("http://example.edu/", "http://example.edu/"),
    ],
)
async def test_an_address_without_a_scheme_is_completed(
    live_server: tuple[str, int], new_page: Any, typed: str, completed: str
) -> None:
    """No "Add https://" error: New scan adds the scheme (lib/webAddress.ts),
    shows it in the box on leaving it, and sends it, even on Enter."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})

    async def refuse(route: Any) -> None:
        # Refuse politely so the form stays put and no crawl starts.
        await route.fulfill(status=409, json={"error": "A crawl is already running."})

    await page.route("**/api/scans", refuse)
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    field = page.get_by_role("textbox", name="Website address", exact=True)

    # Leaving the box shows the address as it will be scanned.
    await field.fill(typed)
    await page.keyboard.press("Tab")
    await playwright_async.expect(field).to_have_value(completed)
    await playwright_async.expect(field).not_to_have_attribute("aria-invalid", "true")

    # Enter submits without leaving the box; what is sent is still complete.
    await field.fill(typed)
    async with page.expect_request("**/api/scans") as sent:
        await field.press("Enter")
    assert (await sent.value).post_data_json["url"] == completed


@pytest.mark.parametrize("mode", ["public", "login"])
async def test_settings_are_closed_accordions_and_start_is_top_right(
    live_server: tuple[str, int], new_page: Any, mode: str
) -> None:
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new?mode={mode}", wait_until="networkidle")
    # Every group is an accordion row, closed on arrival: the first screen
    # is the address, the group names and the rail saying what will run.
    for name in _GROUPS:
        button = page.get_by_role("button", name=name, exact=True)
        await playwright_async.expect(button).to_have_attribute("aria-expanded", "false")
        panel = page.locator(f"#{await button.get_attribute('aria-controls')}")
        await playwright_async.expect(panel).to_be_hidden()
    await playwright_async.expect(
        page.get_by_role("spinbutton", name="Maximum pages")
    ).to_be_hidden()
    # No second summary to keep in step with the rail.
    await playwright_async.expect(
        page.get_by_role("heading", name="Advanced settings", exact=True)
    ).to_have_count(0)

    # One click opens a group; its fieldset keeps the group's name. The page
    # limits are under Pages to scan and the rule check tool under Checks
    # (2026-11-02); there is no "Limits and rule check tool" group.
    await playwright_async.expect(
        page.get_by_role("button", name="Limits and rule check tool", exact=True)
    ).to_have_count(0)
    limits = page.get_by_role("button", name="Pages to scan", exact=True)
    await limits.click()
    await playwright_async.expect(limits).to_have_attribute("aria-expanded", "true")
    coverage = page.get_by_role("group", name="Pages to scan", exact=True)
    await playwright_async.expect(coverage).to_be_visible()
    await playwright_async.expect(
        coverage.get_by_role("spinbutton", name="Maximum pages")
    ).to_be_visible()
    checks_button = page.get_by_role("button", name="Checks", exact=True)
    await checks_button.click()
    await playwright_async.expect(
        page.get_by_role("group", name="Checks", exact=True).get_by_role(
            "group", name="Rule check tool", exact=True
        )
    ).to_be_visible()
    await playwright_async.expect(
        page.get_by_role("spinbutton", name="Maximum pages")
    ).to_be_visible()

    # Start is at the foot of the summary rail, beside the form, not in the
    # page header; it comes after the fields in keyboard order, and it stays
    # in view as the page scrolls. Start still names the form.
    heading = await page.get_by_role("heading", name="New scan", level=1).bounding_box()
    start_button = page.get_by_role("button", name=re.compile(r"^(Start scan|Open browser)"))
    start = await start_button.bounding_box()
    url = await page.locator("#scan-url").bounding_box()
    assert heading and start and url
    assert start["x"] > url["x"] + url["width"], "Start sits in the rail, right of the form"
    assert start["y"] > heading["y"] + 40, "Start is not on the title's row"
    after_url = await page.evaluate(
        """() => {
          const url = document.getElementById('scan-url');
          const start = [...document.querySelectorAll('button')].find(
            (b) => /^(Start scan|Open browser)/.test(b.textContent.trim()));
          return !!(url.compareDocumentPosition(start) & Node.DOCUMENT_POSITION_FOLLOWING);
        }"""
    )
    assert after_url, "Start comes after the fields in keyboard order"
    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    await playwright_async.expect(start_button).to_be_in_viewport()
    await page.evaluate("window.scrollTo(0, 0)")
    await playwright_async.expect(start_button).to_be_in_viewport()
    await playwright_async.expect(start_button).to_have_attribute("form", "scan-form")
    # Start is the only button there: leaving is the sidebar's Reports link
    # or Back, not a Cancel beside Start (SubmitBar.tsx).
    await playwright_async.expect(
        page.get_by_role("button", name=re.compile(r"^Cancel"))
    ).to_have_count(0)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("Maximum pages", "", "Maximum pages is empty. Enter a whole number from 1 to 20,000."),
        ("Maximum pages", "0", "Maximum pages must be at least 1."),
        (
            "Maximum pages",
            "20001",
            "Maximum pages can be at most 20,000 for a public website scan.",
        ),
        ("Maximum pages", "2.5", "Maximum pages must be a whole number."),
        (
            "Maximum link depth",
            "",
            "Maximum link depth is empty. Enter a whole number from 1 to 20.",
        ),
        ("Maximum link depth", "0", "Maximum link depth must be at least 1."),
        (
            "Maximum link depth",
            "21",
            "Maximum link depth can be at most 20 for a public website scan.",
        ),
    ],
)
async def test_limits_are_validated_by_name_with_their_range(
    live_server: tuple[str, int], new_page: Any, field: str, value: str, message: str
) -> None:
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    posted: list[Any] = []

    async def refuse(route: Any) -> None:
        if route.request.method != "POST":
            await route.continue_()
            return
        posted.append(route.request.post_data_json)
        await route.abort()

    await page.route("**/api/scans", refuse)
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    await page.get_by_role("textbox", name="Website address", exact=True).fill(
        "https://example.com/"
    )
    await _open_groups(page)
    box = page.get_by_role("spinbutton", name=field, exact=True)
    # The range is in the field's description before anything goes wrong.
    hint_id = (await box.get_attribute("aria-describedby") or "").split()[0]
    await playwright_async.expect(page.locator(f"#{hint_id}")).to_contain_text(
        "Enter a whole number from 1 to"
    )
    await box.fill(value)
    # An emptied box stays empty; it does not snap back to 0.
    await playwright_async.expect(box).to_have_value(value)
    # Folded before Start: the failed submit opens the group again, so the
    # alert's link lands on a visible field.
    limits = page.get_by_role("button", name="Pages to scan", exact=True)
    await limits.click()
    await playwright_async.expect(box).to_be_hidden()

    await page.get_by_role("button", name="Start scan").click()
    await playwright_async.expect(limits).to_have_attribute("aria-expanded", "true")
    alert = page.get_by_role("alert").first
    await playwright_async.expect(alert).to_be_focused()
    assert await box.get_attribute("aria-invalid") == "true"
    await alert.get_by_role("link", name=message).click()
    await playwright_async.expect(box).to_be_focused()
    assert not posted, "an invalid limit must never be posted"

    # Fixing the value clears its line.
    await box.fill("5")
    await playwright_async.expect(alert.get_by_role("link", name=message)).to_have_count(0)


async def test_scan_every_page_it_finds(live_server: tuple[str, int], new_page: Any) -> None:
    """No page limit: Maximum pages goes off, the rail says so, and it is what posts.

    A sign-in scan offers the switch too since 2026-11-16 (the two forms
    offer the same settings), and posts it to the sign-in API.
    """
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    posted: list[dict[str, Any]] = []

    async def capture(route: Any) -> None:
        posted.append(route.request.post_data_json)
        await route.fulfill(status=409, json={"error": "A crawl is already running."})

    await page.route("**/api/scans", capture)
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    await _open_groups(page)
    summary = page.get_by_role("complementary", name="What this scan will do")
    every = page.get_by_role("switch", name=re.compile(r"^Scan every page it finds"))
    pages = page.get_by_role("spinbutton", name="Maximum pages")
    await playwright_async.expect(every).not_to_be_checked()
    await playwright_async.expect(pages).to_be_enabled()

    await every.check()
    await playwright_async.expect(pages).to_be_disabled()
    hint_id = (await pages.get_attribute("aria-describedby") or "").split()[0]
    await playwright_async.expect(page.locator(f"#{hint_id}")).to_have_text(
        "Off while the scan visits every page it finds."
    )
    await playwright_async.expect(summary).to_contain_text("Every page it finds, 10 clicks deep")
    await playwright_async.expect(summary.get_by_text("Customized", exact=True)).to_be_visible()

    await page.get_by_role("textbox", name="Website address", exact=True).fill(
        "https://example.com/"
    )
    await page.get_by_role("button", name="Start scan").click()
    # The refused request shows its alert once it has been sent.
    await playwright_async.expect(page.get_by_role("alert").first).to_be_visible()
    assert posted and posted[-1]["all_pages"] is True

    await page.goto(f"{base}/app/scans/new?mode=login", wait_until="networkidle")
    await _open_groups(page)
    await playwright_async.expect(
        page.get_by_role("spinbutton", name="Maximum pages")
    ).to_be_visible()
    await playwright_async.expect(
        page.get_by_role("switch", name=re.compile(r"^Scan every page it finds"))
    ).not_to_be_checked()


async def test_download_every_document_it_finds(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The document check's limit (2026-12-18): "Maximum documents to
    download" (200 unless changed) and "Download every document it finds",
    the same pair as the page limit. Both show only while the document check
    is on, the rail says what the scan will download, an out-of-range number
    is named in the alert, and the sign-in form offers them too."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    posted: list[dict[str, Any]] = []

    async def capture(route: Any) -> None:
        posted.append(route.request.post_data_json)
        await route.fulfill(status=409, json={"error": "A crawl is already running."})

    await page.route("**/api/scans", capture)
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    await _open_groups(page)
    expect = playwright_async.expect
    summary = page.get_by_role("complementary", name="What this scan will do")
    check = page.get_by_role("switch", name=re.compile(r"^Check the documents the pages link to"))
    every = page.get_by_role("switch", name=re.compile(r"^Download every document it finds"))
    box = page.get_by_role("spinbutton", name="Maximum documents to download")
    await expect(check).to_be_checked()
    await expect(every).not_to_be_checked()
    await expect(box).to_have_value("200")
    await expect(summary).to_contain_text("Downloads up to 200 documents")

    await every.check()
    await expect(box).to_be_disabled()
    hint_id = (await box.get_attribute("aria-describedby") or "").split()[0]
    await expect(page.locator(f"#{hint_id}")).to_have_text(
        "Off while the scan downloads every document it finds."
    )
    await expect(summary).to_contain_text("Downloads every document it finds")

    # Without the document check nothing is downloaded, so neither shows.
    await check.uncheck()
    await expect(every).to_have_count(0)
    await expect(box).to_have_count(0)
    await expect(summary).not_to_contain_text("Downloads")
    await check.check()

    # A number out of range is named, and nothing is posted.
    await every.uncheck()
    await box.fill("0")
    await page.get_by_role("textbox", name="Website address", exact=True).fill(
        "https://example.com/"
    )
    await page.get_by_role("button", name="Start scan").click()
    alert = page.get_by_role("alert").first
    await expect(alert).to_be_focused()
    await expect(
        alert.get_by_role("link", name="Maximum documents to download must be at least 1.")
    ).to_be_visible()
    assert await box.get_attribute("aria-invalid") == "true"
    assert not posted

    await box.fill("50")
    await expect(summary).to_contain_text("Downloads up to 50 documents")
    await page.get_by_role("button", name="Start scan").click()
    await expect(page.get_by_role("alert").first).to_be_visible()
    assert posted and (posted[-1]["max_documents"], posted[-1]["all_documents"]) == (50, False)

    await page.goto(f"{base}/app/scans/new?mode=login", wait_until="networkidle")
    await _open_groups(page)
    await expect(
        page.get_by_role("spinbutton", name="Maximum documents to download")
    ).to_have_value("200")
    await expect(
        page.get_by_role("switch", name=re.compile(r"^Download every document it finds"))
    ).not_to_be_checked()


async def test_depth_dots_are_gone(live_server: tuple[str, int], new_page: Any) -> None:
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    await _open_groups(page)
    limits = page.get_by_role("group", name="Pages to scan", exact=True)
    await playwright_async.expect(
        limits.get_by_role("spinbutton", name="Maximum link depth")
    ).to_be_visible()
    await playwright_async.expect(
        limits.locator("span.rounded-full[class*='h-3.5']")
    ).to_have_count(0)


@pytest.mark.parametrize(
    ("mode", "included", "left_out"),
    [
        (
            "public",
            [
                "Keyboard check",
                "Focus check",
                # On by default: it only reads the page code.
                "Page code check",
                # On by default for public websites (2026-11-02).
                "Form error check",
                "Zoom and layout check",
                "Document check",
                "Image text check",
            ],
            [
                "Pages behind a sign-in",
                "Whole website",
                "Subdomains",
                "Vision model review",
                "AI review",
                "Motion and reading-order check",
            ],
        ),
        (
            "login",
            # Every check the public form has (2026-11-16); the form error
            # check starts off in a sign-in scan.
            [
                "Keyboard check",
                "Focus check",
                "Page code check",
                "Zoom and layout check",
                # On by default in a sign-in scan too, through the sign-in.
                "Document check",
            ],
            [
                "Pages on any other website",
                "Whole signed-in website",
                "Subdomains",
                "Form error check",
                "Image text check",
                "Vision model review",
                "AI review",
                "Motion and reading-order check",
            ],
        ),
    ],
)
async def test_rail_names_every_switch_on_the_side_its_state_says(
    live_server: tuple[str, int],
    new_page: Any,
    mode: str,
    included: list[str],
    left_out: list[str],
) -> None:
    """What is on is listed under Checks that run, what is off under Not
    included, each by its short rail name, and a check that cannot run is
    off. Click-Through finds pages and page states, so it is listed under
    Pages to scan (2026-12-25), and under Not included when it is off."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new?mode={mode}", wait_until="networkidle")
    summary = page.get_by_role("complementary", name="What this scan will do")

    await playwright_async.expect(summary).to_contain_text(
        "WCAG 2.1 Level AA, checked with Rule check (axe)"
    )
    assert await _rail_items(summary, "Checks that run") == included
    assert await _rail_items(summary, "Not included") == left_out
    click_through = "Opens menus and pop-up windows (Click-Through)"
    pages = summary.locator("dt", has_text=re.compile("^Pages to scan$")).locator("xpath=..")
    await playwright_async.expect(pages).to_contain_text(click_through)
    await _open_groups(page)

    async def agrees() -> None:
        """Every check switch sits on the rail's side its state says."""
        on = set(await _rail_items(summary, "Checks that run"))
        off = set(await _rail_items(summary, "Not included"))
        for group in ("Checks", "Local AI checks"):
            switches = page.get_by_role("group", name=group, exact=True).get_by_role("switch")
            for index in range(await switches.count()):
                switch = switches.nth(index)
                name = await _switch_label(switch)
                if name in _NOT_A_CHECK:
                    continue
                label = _RAIL_NAME[name]
                runs = await switch.is_checked() and await switch.is_enabled()
                assert (label in on, label in off) == (runs, not runs), (label, runs)
        # The form error check is a question with three answers, not a
        # switch; it runs when a checking answer is chosen and can be.
        forms = page.get_by_role("group", name="Check that forms describe their errors")
        if await forms.count():
            chosen = forms.get_by_role("radio", checked=True)
            runs = (
                await chosen.count() == 1
                and await chosen.get_attribute("value") != "off"
                and await chosen.is_enabled()
            )
            label = "Form error check"
            assert (label in on, label in off) == (runs, not runs), (label, runs)

    await agrees()
    if mode == "public":
        # Fast scan keeps the browser checks: it still opens a page that
        # needs scripts in the browser and runs them there (2026-12-07).
        # Only Click-Through is really off.
        await _open_groups(page)
        await page.get_by_role("switch", name=re.compile(r"^Fast scan")).check()
        await playwright_async.expect(summary).to_contain_text(
            "Fast scan: the browser opens only pages that need scripts"
        )
        assert "Keyboard check" not in await _rail_items(summary, "Not included")
        assert click_through in await _rail_items(summary, "Not included")
        await playwright_async.expect(pages).not_to_contain_text(click_through)
        await agrees()


def _insert_scan(db_path: Any, *, seed_url: str, config: Any, status: str = "failed") -> int:
    from audit.crawler.orchestrator import config_json_for_scan
    from audit.db.schema import connect

    with connect(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO scans (seed_url, status, config_json) VALUES (?, ?, ?)",
            (seed_url, status, config_json_for_scan(config)),
        )
        return int(cursor.lastrowid or 0)


async def test_a_stopped_scan_is_restarted_with_its_settings_and_no_credentials(
    live_server: tuple[str, int],
    seeded_db: tuple[Any, Any, int],
    new_page: Any,
) -> None:
    from audit.crawler.orchestrator import CrawlConfig

    base, _ = live_server
    scan_id = _insert_scan(
        seeded_db[0],
        seed_url="https://reviewer:hunter2@recover.example.test/docs/",
        config=CrawlConfig(
            seed_url="https://recover.example.test/docs/",
            max_pages=321,
            max_depth=4,
            whole_host=True,
            keyboard_probe_enabled=False,
            axe_level="AAA",
            wcag_version="2.2",
        ),
        status="interrupted",
    )
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}", wait_until="networkidle")
    edit = page.get_by_role("link", name="Change settings first")
    await playwright_async.expect(edit).to_have_attribute("href", re.compile(rf"from={scan_id}$"))
    await edit.click()

    await playwright_async.expect(
        page.get_by_role("status").filter(
            has_text=re.compile(rf"Axcess copied the settings from scan #?{scan_id}\b")
        )
    ).to_be_visible()
    url = page.get_by_role("textbox", name="Website address", exact=True)
    await playwright_async.expect(url).to_have_value("https://recover.example.test/docs/")
    summary = page.get_by_role("complementary", name="What this scan will do")
    await playwright_async.expect(summary.get_by_text("Customized", exact=True)).to_be_visible()
    await playwright_async.expect(summary).to_contain_text("Up to 321 pages, 4 clicks deep")
    assert "Keyboard check" in await _rail_items(summary, "Not included")
    await _open_groups(page)
    await playwright_async.expect(
        page.get_by_role("spinbutton", name="Maximum pages")
    ).to_have_value("321")
    await playwright_async.expect(
        page.get_by_role("switch", name=re.compile(r"^Scan the whole website"))
    ).to_be_checked()
    await playwright_async.expect(
        page.get_by_role("group", name="WCAG version").get_by_role("radio", name="2.2", exact=True)
    ).to_be_checked()

    # Nothing about the scan, least of all a credential, was put in the
    # browser's storage or the page.
    stored = await page.evaluate(
        "JSON.stringify(Object.assign({}, localStorage))"
        " + JSON.stringify(Object.assign({}, sessionStorage))"
    )
    assert "hunter2" not in stored and "recover.example.test" not in stored
    assert "hunter2" not in await page.content()


async def test_a_login_scan_restarts_on_its_tab_with_confirmations_unticked(
    live_server: tuple[str, int],
    seeded_db: tuple[Any, Any, int],
    new_page: Any,
) -> None:
    from audit.crawler.orchestrator import CrawlConfig

    base, _ = live_server
    scan_id = _insert_scan(
        seeded_db[0],
        seed_url="https://portal.example.test/courses/",
        config=CrawlConfig(
            seed_url="https://portal.example.test/courses/",
            start_url="https://portal.example.test/courses/?ticket=sso-ticket-value",
            browser_only=True,
            resumable=False,
            ignore_robots=True,
            workers=3,
            max_pages=40,
        ),
    )
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}", wait_until="networkidle")
    # A login scan cannot be retried without someone signing in.
    await playwright_async.expect(
        page.get_by_role("button", name="Scan again with faster settings")
    ).to_have_count(0)
    edit = page.get_by_role("link", name="Change settings first")
    await playwright_async.expect(edit).to_have_attribute("href", re.compile(r"mode=login"))

    # Even a link that names the wrong tab lands on the scan's own.
    await page.goto(f"{base}/app/scans/new?from={scan_id}", wait_until="networkidle")
    await page.wait_for_url("**mode=login**")
    await playwright_async.expect(
        page.get_by_role("status").filter(has_text="Axcess never saves your sign-in")
    ).to_be_visible()
    await playwright_async.expect(
        page.get_by_role("textbox", name="Website address to scan after you sign in")
    ).to_have_value("https://portal.example.test/courses/")
    await playwright_async.expect(
        page.get_by_role("checkbox", name=re.compile(r"^The site owner allows this scan"))
    ).not_to_be_checked()
    await _open_groups(page)
    await playwright_async.expect(
        page.get_by_role("spinbutton", name="Maximum pages")
    ).to_have_value("40")
    await playwright_async.expect(
        page.get_by_role("spinbutton", name="Pages at once (workers)")
    ).to_have_value("3")
    assert "sso-ticket-value" not in await page.content()


async def test_failed_scan_explains_both_retries(
    live_server: tuple[str, int],
    seeded_db: tuple[Any, Any, int],
    new_page: Any,
) -> None:
    from audit.crawler.orchestrator import CrawlConfig

    base, _ = live_server
    scan_id = _insert_scan(
        seeded_db[0],
        seed_url="https://retry.example.test/",
        config=CrawlConfig(seed_url="https://retry.example.test/"),
    )
    page = await new_page(viewport={"width": 1280, "height": 900})
    posted: list[dict[str, Any]] = []

    async def capture(route: Any) -> None:
        if route.request.method != "POST":
            await route.continue_()
            return
        posted.append(route.request.post_data_json)
        await route.fulfill(status=409, json={"error": "A crawl is already running."})

    await page.route("**/api/scans", capture)
    await page.goto(f"{base}/app/scans/{scan_id}", wait_until="networkidle")
    assert "balanced" not in (await page.content()).lower()
    quick = page.get_by_role("button", name="Scan again with faster settings")
    hint = page.locator(f"#{await quick.get_attribute('aria-describedby')}")
    await playwright_async.expect(hint).to_contain_text(
        "It keeps only this scan\u2019s address and its Web Content Accessibility"
        " Guidelines (WCAG) version."
    )
    edit = page.get_by_role("link", name="Change settings first")
    edit_hint = page.locator(f"#{await edit.get_attribute('aria-describedby')}")
    await playwright_async.expect(edit_hint).to_contain_text("this scan\u2019s settings filled in")

    await quick.click()
    await playwright_async.expect(
        page.get_by_role("alert").filter(has_text="Axcess could not start this scan again")
    ).to_be_visible()
    # "Scan again with faster settings" is the defaults with Click-Through
    # and the form error check off, on the same address.
    assert posted[-1]["url"] == "https://retry.example.test/"
    assert posted[-1]["skip_interaction"] is True
    assert posted[-1]["skip_forms"] is True
    assert posted[-1]["send_empty_forms"] is False
    assert posted[-1]["max_pages"] == 2500


async def test_letting_buttons_send_is_off_and_only_offered_with_click_through(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    posted: list[dict[str, Any]] = []

    async def capture(route: Any) -> None:
        posted.append(route.request.post_data_json)
        await route.fulfill(status=409, json={"error": "A crawl is already running."})

    await page.route("**/api/scans", capture)
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    await _open_groups(page)
    # Both are under Pages to scan: they decide what the scan reaches.
    group = page.get_by_role("group", name="Pages to scan", exact=True)
    await playwright_async.expect(
        group.get_by_role("switch", name=re.compile("^Open menus, tabs, and pop-up"))
    ).to_have_accessible_description(re.compile("also visits the pages they lead to"))
    send = group.get_by_role("switch", name="Let the buttons it presses send anything")
    await playwright_async.expect(send).not_to_be_checked()
    await playwright_async.expect(send).to_have_accessible_description(
        re.compile("blocks nothing a button sends.*it can start, change, or delete things")
    )
    await send.click()
    summary = page.get_by_role("complementary", name="What this scan will do")
    await playwright_async.expect(summary).to_contain_text("lets buttons send anything")
    await page.get_by_role("textbox", name="Website address", exact=True).fill(
        "https://example.com/"
    )
    await page.get_by_role("button", name="Start scan").click()
    await playwright_async.expect(page.get_by_role("alert").first).to_be_visible()
    assert posted[-1]["let_buttons_send"] is True

    await page.get_by_role("switch", name=re.compile("Open menus, tabs, and pop-up")).click()
    await playwright_async.expect(send).to_have_count(0)


async def test_the_form_error_check_is_on_for_public_websites_and_absent_when_signed_in(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """On by default for a public website (2026-11-02), without sending
    anything; sending empty forms is a choice of its own (2026-11-04). A
    sign-in scan asks the same question since 2026-11-16, off by default,
    and says a form is pressed as the person signed in."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    posted: list[dict[str, Any]] = []

    async def capture(route: Any) -> None:
        posted.append(route.request.post_data_json)
        await route.fulfill(status=409, json={"error": "A crawl is already running."})

    await page.route("**/api/scans", capture)
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    await _open_groups(page)
    forms = page.get_by_role("group", name="Check that forms describe their errors")
    await playwright_async.expect(
        forms.get_by_role("radio", name="Check forms, and stop them from being sent")
    ).to_be_checked()
    send = forms.get_by_role("radio", name="Check forms, and send empty ones to this site")
    await playwright_async.expect(send).not_to_be_checked()
    # Its risk is read with it, as its description.
    await playwright_async.expect(send).to_have_accessible_description(
        re.compile("Use only on a site you own or a test site")
    )
    summary = page.get_by_role("complementary", name="What this scan will do")
    assert "Form error check" in await _rail_items(summary, "Checks that run")
    await page.get_by_role("textbox", name="Website address", exact=True).fill(
        "https://example.com/"
    )
    await page.get_by_role("button", name="Start scan").click()
    await playwright_async.expect(page.get_by_role("alert").first).to_be_visible()
    assert posted and posted[-1]["skip_forms"] is False
    assert posted[-1]["send_empty_forms"] is False

    await send.check()
    await page.get_by_role("button", name="Start scan").click()
    for _ in range(50):
        if len(posted) >= 2:
            break
        await page.wait_for_timeout(100)
    assert posted[-1]["skip_forms"] is False and posted[-1]["send_empty_forms"] is True

    await forms.get_by_role("radio", name="Don\u2019t check forms").check()
    assert "Form error check" in await _rail_items(summary, "Not included")

    await page.goto(f"{base}/app/scans/new?mode=login", wait_until="networkidle")
    await _open_groups(page)
    forms = page.get_by_role("group", name="Check that forms describe their errors")
    await playwright_async.expect(
        forms.get_by_role("radio", name="Don\u2019t check forms")
    ).to_be_checked()
    await playwright_async.expect(forms).to_contain_text(
        "In a sign-in scan, Axcess presses each form as you, the person signed in."
    )
    await playwright_async.expect(
        forms.get_by_role("radio", name="Check forms, and send empty ones to this site")
    ).to_have_accessible_description(re.compile("from your account"))


async def test_the_document_check_is_on_by_default_and_says_what_it_keeps(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """On for a public website (2026-11-14), named in the summary and sent
    as skip_documents. Offered for a sign-in scan too (2026-11-16), with its
    own hint: there it downloads with the person's sign-in and does not
    download files on other sites."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    posted: list[dict[str, Any]] = []

    async def capture(route: Any) -> None:
        posted.append(route.request.post_data_json)
        await route.fulfill(status=409, json={"error": "A crawl is already running."})

    await page.route("**/api/scans", capture)
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    await _open_groups(page)
    switch = page.get_by_role("switch", name="Check the documents the pages link to")
    if not await switch.count():
        switch = page.get_by_role("checkbox", name="Check the documents the pages link to")
    await playwright_async.expect(switch).to_be_checked()
    await playwright_async.expect(switch).to_be_enabled()
    # The privacy facts are read with it, as its description.
    await playwright_async.expect(switch).to_have_accessible_description(
        re.compile(
            r"Checks each PDF, Word \(\.docx\) and PowerPoint \(\.pptx\) file, Google Doc and "
            r"Google Slides file.*"
            "downloads each of them once to this computer.*also from other sites.*"
            "keeps the result and a picture of a PDF.s first page, not the file"
        )
    )
    # Following robots.txt (the public default), it says Google Drive files
    # will not be downloaded; set to ignore robots.txt, it does not
    # (2026-11-16: Google's robots.txt asks scanners not to download them).
    drive_note = re.compile("does not download files kept in Google Drive")
    await playwright_async.expect(switch).to_have_accessible_description(drive_note)
    robots = page.get_by_role("switch", name=re.compile("^Ignore the site\u2019s robots.txt rules"))
    await robots.check()
    await playwright_async.expect(switch).not_to_have_accessible_description(drive_note)
    await robots.uncheck()
    summary = page.get_by_role("complementary", name="What this scan will do")
    assert "Document check" in await _rail_items(summary, "Checks that run")
    await page.get_by_role("textbox", name="Website address", exact=True).fill(
        "https://example.com/"
    )
    await page.get_by_role("button", name="Start scan").click()
    await playwright_async.expect(page.get_by_role("alert").first).to_be_visible()
    assert posted and posted[-1]["skip_documents"] is False

    await switch.click()
    assert "Document check" in await _rail_items(summary, "Not included")
    await page.get_by_role("button", name="Start scan").click()
    for _ in range(50):
        if len(posted) >= 2:
            break
        await page.wait_for_timeout(100)
    assert posted[-1]["skip_documents"] is True

    await page.goto(f"{base}/app/scans/new?mode=login", wait_until="networkidle")
    await _open_groups(page)
    signed_in = page.get_by_role("switch", name="Check the documents the pages link to")
    await playwright_async.expect(signed_in).to_be_checked()
    await playwright_async.expect(signed_in).to_have_accessible_description(
        re.compile(
            r"Checks each PDF, Word \(\.docx\) and PowerPoint \(\.pptx\) file, Google Doc and "
            r"Google Slides file during the scan.*"
            "downloads each of them once through your signed-in browser, as you, also from "
            "other sites.*Another site you are also signed in to sees the download as you"
        )
    )


_CHROME_WINDOWS = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36"
)
_BROWSER_NAME = "Browser the site sees (user agent)"
_TYPED_NAME = "Browser name to send (user agent)"


async def test_a_browser_name_is_chosen_typed_checked_and_posted(
    live_server: tuple[str, int],
    new_page: Any,
    choose_option: Any,
) -> None:
    """The site sees the chosen browser's exact string; a typed one is checked first."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    posted: list[dict[str, Any]] = []

    async def capture(route: Any) -> None:
        posted.append(route.request.post_data_json)
        await route.fulfill(status=409, json={"error": "A crawl is already running."})

    await page.route("**/api/scans", capture)
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    await page.get_by_role("textbox", name="Website address", exact=True).fill(
        "https://example.com/"
    )
    summary = page.get_by_role("complementary", name="What this scan will do")
    await _open_groups(page)
    speed = page.locator("#speed")
    # Chrome on this computer by default (2026-11-16), and the form says
    # what that means; Axcess's own name is the next choice.
    browser = page.get_by_role("combobox", name=_BROWSER_NAME, exact=True)
    await playwright_async.expect(browser).to_contain_text("Chrome on this computer (default)")
    await playwright_async.expect(speed).to_contain_text("the Chrome version Axcess runs")
    await choose_option(page, _BROWSER_NAME, "axcess")
    await playwright_async.expect(speed).to_contain_text("so the site can see that a scanner")
    await playwright_async.expect(summary).to_contain_text("Tells the site it is Axcess, a scanner")
    await choose_option(page, _BROWSER_NAME, "chrome")
    # Both limits are stated beside the choice.
    await playwright_async.expect(speed).to_contain_text("Every page still opens in Chromium")
    await playwright_async.expect(speed).to_contain_text("robots.txt rules for Axcess still apply")

    await choose_option(page, _BROWSER_NAME, "chrome_windows")
    await playwright_async.expect(speed).to_contain_text(f"Sends: {_CHROME_WINDOWS}")
    await playwright_async.expect(summary).to_contain_text("Tells the site it is Chrome on Windows")
    await playwright_async.expect(summary.get_by_text("Customized", exact=True)).to_be_visible()
    await page.get_by_role("button", name="Start scan").click()
    await playwright_async.expect(page.get_by_role("alert").first).to_be_visible()
    assert posted[-1]["user_agent_choice"] == "chrome_windows"
    assert posted[-1]["user_agent"] == _CHROME_WINDOWS

    # A phone browser says the window does not change size.
    await choose_option(page, _BROWSER_NAME, "safari_iphone")
    await playwright_async.expect(speed).to_contain_text("iPhone OS 18_7")
    await playwright_async.expect(speed).to_contain_text("The scanning window stays computer-sized")

    # Typed: an empty box is named in the alert and on the field.
    await choose_option(page, _BROWSER_NAME, "custom")
    typed = page.get_by_role("textbox", name=_TYPED_NAME, exact=True)
    await playwright_async.expect(typed).to_be_visible()
    count = len(posted)
    speed_button = page.get_by_role("button", name="Speed and browser window", exact=True)
    await speed_button.click()
    await page.get_by_role("button", name="Start scan").click()
    await playwright_async.expect(speed_button).to_have_attribute("aria-expanded", "true")
    alert = page.get_by_role("alert").first
    await playwright_async.expect(alert).to_be_focused()
    await playwright_async.expect(alert).to_contain_text("Type the browser name (user agent)")
    assert await typed.get_attribute("aria-invalid") == "true"
    assert len(posted) == count  # nothing was sent
    violations = await _run_axe_aaa(page)
    assert not violations, _render_violations(violations)

    await typed.fill("Navigateur/1 é")
    await page.get_by_role("button", name="Start scan").click()
    await playwright_async.expect(page.locator("#scan-user-agent-error")).to_contain_text(
        "only English letters"
    )
    await typed.fill("  PartnerScanner/2  ")
    await playwright_async.expect(page.locator("#scan-user-agent-error")).to_have_count(0)
    async with page.expect_request("**/api/scans"):
        await page.get_by_role("button", name="Start scan").click()
    await playwright_async.expect(alert).to_contain_text("A crawl is already running")
    assert len(posted) == count + 1
    assert posted[-1]["user_agent_choice"] == "custom"
    assert posted[-1]["user_agent"] == "PartnerScanner/2"
    await playwright_async.expect(summary).to_contain_text(
        "Tells the site it is the browser you typed"
    )

    await page.locator("form").get_by_role("button", name="Reset to default settings").click()
    await playwright_async.expect(
        page.get_by_role("combobox", name=_BROWSER_NAME, exact=True)
    ).to_contain_text("Chrome on this computer (default)")


async def test_a_sign_in_scan_offers_the_browser_name(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Offered since 2026-11-16; the sign-in window sends the same name."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new?mode=login", wait_until="networkidle")
    await _open_groups(page)
    name = page.get_by_role("combobox", name=_BROWSER_NAME, exact=True)
    await playwright_async.expect(name).to_contain_text("Chrome on this computer (default)")
    await playwright_async.expect(name).to_have_accessible_description(
        re.compile("the sign-in window sends this name too")
    )


# Names a setting has only in the sign-in form, for the same setting.
_SIGN_IN_NAME = {
    "Website address": "Website address to scan after you sign in",
    "Scan the whole website": "Scan the whole signed-in website",
}
# Each field's own name: its label's title line, without the hint under it
# (a hint may differ between the two forms, and should), and each question
# by its legend.
_SETTING_NAMES = r"""
() => {
  const form = document.querySelector('form#scan-form');
  const firstLine = (text) => (text || '').split('\n')[0].trim();
  const out = [];
  for (const el of form.querySelectorAll('input, select, textarea, [role=combobox]')) {
    if (el.type === 'hidden') continue;
    const label = el.labels && el.labels[0];
    const title = label && label.querySelector('.font-semibold');
    const name = title ? title.textContent.trim() : firstLine(label ? label.innerText : '')
      || el.getAttribute('aria-label') || '';
    if (name) out.push(name);
  }
  for (const legend of form.querySelectorAll('legend')) out.push(firstLine(legend.innerText));
  return out;
}
"""


async def _settings(page: Any) -> set[str]:
    """Every setting's name and every question in the scan form."""
    await _open_groups(page)
    return set(await page.evaluate(_SETTING_NAMES))


async def test_the_sign_in_form_offers_every_setting_the_public_form_does(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """The two forms offer the same settings, 1:1 (2026-11-16, the developer's
    rule). A sign-in scan may add its own (the permission and image boxes),
    may start from other defaults, and may say more in a hint, but no public
    setting may be missing from it. A setting renamed for a sign-in scan is
    listed in ``_SIGN_IN_NAME``."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    public = await _settings(page)
    await page.goto(f"{base}/app/scans/new?mode=login", wait_until="networkidle")
    sign_in = await _settings(page)
    # The check reads enough of the form to mean something.
    assert len(public) >= 25, sorted(public)
    missing = sorted(
        setting for setting in public if _SIGN_IN_NAME.get(setting, setting) not in sign_in
    )
    assert not missing, f"The sign-in form is missing: {missing}"


@pytest.mark.parametrize("choice", ["chrome_windows", "custom"])
async def test_a_restarted_scan_keeps_its_browser_choice_but_not_typed_text(
    live_server: tuple[str, int],
    seeded_db: tuple[Any, Any, int],
    new_page: Any,
    choice: str,
) -> None:
    from audit.crawler.orchestrator import CrawlConfig

    base, _ = live_server
    sent = _CHROME_WINDOWS.replace("157", "150") if choice != "custom" else "Partner/1 secret-77"
    scan_id = _insert_scan(
        seeded_db[0],
        seed_url="https://agent.example.test/",
        config=CrawlConfig(
            seed_url="https://agent.example.test/",
            user_agent=sent,
            user_agent_choice=choice,
        ),
        status="interrupted",
    )
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new?from={scan_id}", wait_until="networkidle")
    notice = page.get_by_role("status").filter(has_text="Axcess copied the settings")
    await playwright_async.expect(notice).to_be_visible()
    await _open_groups(page)
    box = page.get_by_role("combobox", name=_BROWSER_NAME, exact=True)
    if choice == "custom":
        await playwright_async.expect(box).to_contain_text("Type your own")
        await playwright_async.expect(
            page.get_by_role("textbox", name=_TYPED_NAME, exact=True)
        ).to_have_value("")
        await playwright_async.expect(notice).to_contain_text(
            "Axcess does not keep a browser name you typed"
        )
    else:
        # The listed browser as it is now, not the version the old scan sent.
        await playwright_async.expect(box).to_contain_text("Chrome on Windows")
        await playwright_async.expect(page.locator("#speed")).to_contain_text(_CHROME_WINDOWS)
    assert "secret-77" not in await page.content()
    assert "Chrome/150" not in await page.content()


async def test_no_saved_copies_says_page_states_are_not_kept_either(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """With "Don't keep a saved copy of each page" on, Click-Through still
    runs but keeps none of the page states it opens. The summary says so
    under Not included, and only while Click-Through is on (report 96,
    2026-11-30: its after-click occurrences had no page state to show)."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    summary = page.get_by_role("complementary", name="What this scan will do")
    await _open_groups(page)

    no_copies = re.compile(r"^Don.t keep a saved copy of each page")
    await page.get_by_role("switch", name=no_copies).check()
    await playwright_async.expect(summary).to_contain_text("Customized")
    left_out = await _rail_items(summary, "Not included")
    assert "Saved copy of each page" in left_out
    assert "Saved copies of page states opened by clicking" in left_out

    click_through = re.compile(r"^Open menus, tabs, and pop-up windows")
    await page.get_by_role("switch", name=click_through).uncheck()
    await playwright_async.expect(summary).not_to_contain_text(
        "Saved copies of page states opened by clicking"
    )


@pytest.mark.parametrize("mode", ["public", "login"])
async def test_a_check_says_what_its_name_suggests_but_it_does_not_look_for(
    live_server: tuple[str, int], new_page: Any, mode: str
) -> None:
    """The motion switch said "Finds flashing", which can cause seizures, and
    nothing in Axcess looks for it: a person who read it had no reason to
    look. Where a switch's name suggests something that the coverage table
    leaves to a person, its hint says so, and nothing on the form says
    otherwise. The day a check covers one of these criteria, this fails, and
    the hint is due a change."""
    left_to_a_person = {c.sc for c in load_matrix() if c.method == "manual"}
    assert {"2.3.1", "2.4.7"} <= left_to_a_person  # flashing; the focus outline
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new?mode={mode}", wait_until="networkidle")
    await _open_groups(page)
    flashing = "It does not look for flashing, which can cause seizures."
    for switch, words in (
        (r"^Check motion and animation", flashing),
        (r"^Check that keyboard focus is never hidden", "It does not check for a focus outline"),
    ):
        await playwright_async.expect(
            page.get_by_role("switch", name=re.compile(switch))
        ).to_have_accessible_description(re.compile(words))
    sentences = re.split(r"(?<=[.?!])\s+", await page.locator("#main").inner_text())
    assert [s for s in sentences if "flash" in s.lower()] == [flashing]


# A computer with the local models installed: what New scan is told then.
_LOCAL_AI_READY = {
    "ocr": {
        "available": True,
        "engine": "Tesseract 5",
        "language": "eng",
        "bundled_in_desktop": True,
    },
    "ollama": {"reachable": True},
    "vision": {
        "available": True,
        "model": "qwen3-vl:2b-instruct",
        "installed_size_bytes": 1_900_000_000,
        "reason": None,
    },
    "semantic": {
        "available": True,
        "models": ["text-model"],
        "ready_models": ["text-model"],
        "missing_models": [],
        "checks_per_page": 4,
        "reason": None,
    },
}


async def test_the_reading_order_part_is_promised_only_with_the_vision_model(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The scan gives the motion check a model for the reading order only
    while the vision model is on. With it off, the switch promised "one
    vision model review per page" and the summary said AI models run. Now the
    summary names the part that will not run, and what it needs."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.route(
        "**/api/capabilities/local-analysis", lambda route: route.fulfill(json=_LOCAL_AI_READY)
    )
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    summary = page.get_by_role("complementary", name="What this scan will do")
    await _open_groups(page)
    motion = page.get_by_role("switch", name=re.compile(r"^Check motion and animation"))
    vision = page.get_by_role("switch", name=re.compile(r"^Compare image text with alt text"))
    part = "Reading-order check (needs the vision model review)"
    models = "Uses only AI models already on this computer"
    cost = re.compile(r"Adds one vision model review per page\.$")

    # Off: the check's own line under Not included says enough.
    await playwright_async.expect(vision).to_be_enabled()
    assert part not in await _rail_items(summary, "Not included")

    await motion.check()
    await playwright_async.expect(summary).to_contain_text(part)
    assert part in await _rail_items(summary, "Not included")
    assert "Motion and reading-order check" in await _rail_items(summary, "Checks that run")
    await playwright_async.expect(summary).not_to_contain_text(models)
    await playwright_async.expect(motion).not_to_have_accessible_description(cost)

    await vision.check()
    await playwright_async.expect(summary).not_to_contain_text(part)
    await playwright_async.expect(summary).to_contain_text(models)
    await playwright_async.expect(motion).to_have_accessible_description(cost)


async def test_alfa_not_available_shows_the_reason_as_the_server_wrote_it(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The reason is whole sentences and ends with a step that works where the
    person is (tests/unit/test_alfa_scan_engine.py). The form used to add a
    full stop of its own, so it ended in two."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    reason = "The code packages Alfa needs are missing. Install Axcess again."
    await page.route(
        "**/api/capabilities/alfa",
        lambda route: route.fulfill(json={"available": False, "reason": reason}),
    )
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    await _open_groups(page)
    tools = page.get_by_role("group", name="Rule check tool", exact=True)
    await playwright_async.expect(tools).to_have_accessible_description(
        f"Rule check (Alfa) is not available. {reason}"
    )
    await playwright_async.expect(
        tools.get_by_role("radio", name="axe", exact=True)
    ).to_be_checked()
    for tool in ("Alfa", "Both"):
        await playwright_async.expect(
            tools.get_by_role("radio", name=tool, exact=True)
        ).to_be_disabled()


async def test_workers_hint_warns_about_alfa_memory_only_with_alfa(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Each worker runs its own Alfa process, up to about 0.9 GB each
    (2026-11-30: 8 workers peaked at 5.4 GB). The Workers hint says so while
    Alfa is a chosen rule check tool, and not otherwise."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    await _open_groups(page)
    workers = page.get_by_role("spinbutton", name="Pages at once (workers)")
    note = re.compile(r"With Alfa, each worker also runs its own Alfa")
    engines = page.get_by_role("group", name="Rule check tool", exact=True)

    await engines.get_by_role("radio", name=re.compile(r"^axe")).check()
    await playwright_async.expect(workers).not_to_have_accessible_description(note)
    alfa = engines.get_by_role("radio", name=re.compile(r"^Alfa"))
    if await alfa.is_disabled():
        pytest.skip("Alfa is not installed here")
    await alfa.check()
    await playwright_async.expect(workers).to_have_accessible_description(note)


async def test_an_address_with_wildcards_says_what_it_scans_and_where_it_starts(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """*.bus.umich.edu, bus*.umich.edu and *.bus.umich.* (2026-12-10).

    The scope line names the pattern and the start; a leading "*." turns
    "Follow links to subdomains" on, and turning it off takes the "*."
    away; a pattern that names no one site asks for a site to start at,
    with an example that fits; a ".*" ending carries a warning in words.
    """
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    url = page.get_by_role("textbox", name="Website address", exact=True)
    scope = page.locator("#scan-url-scope")
    summary = page.get_by_role("complementary", name="What this scan will do")

    await url.fill("*.bus.umich.edu")
    await playwright_async.expect(scope).to_contain_text("every site that matches *.bus.umich.edu")
    await playwright_async.expect(scope).to_contain_text(
        "It starts at bus.umich.edu, or at www.bus.umich.edu if bus.umich.edu has no website."
    )
    await playwright_async.expect(summary).to_contain_text(
        "Every site that matches *.bus.umich.edu"
    )
    await _open_groups(page)
    subdomains = page.get_by_role("switch", name=re.compile(r"^Follow links to subdomains"))
    await playwright_async.expect(subdomains).to_be_checked()
    start_at = page.get_by_role("textbox", name="Site to start at")
    await playwright_async.expect(start_at).to_have_count(0)
    await subdomains.uncheck()
    # Leaving the box completed the address (https://) before the switch.
    await playwright_async.expect(url).to_have_value("https://bus.umich.edu")

    await url.fill("bus*.umich.edu")
    await playwright_async.expect(scope).to_contain_text("It starts at the site you enter below.")
    await playwright_async.expect(start_at).to_be_visible()
    await playwright_async.expect(page.locator("form")).to_contain_text(
        "It must match bus*.umich.edu, such as busweb.umich.edu."
    )
    await start_at.fill("lsa.umich.edu")
    await playwright_async.expect(start_at).to_have_attribute("aria-invalid", "true")
    await playwright_async.expect(page.locator("form")).to_contain_text(
        "lsa.umich.edu does not match bus*.umich.edu."
    )
    await start_at.fill("")
    await page.get_by_role("button", name="Start scan").click()
    alert = page.get_by_role("alert")
    await playwright_async.expect(alert).to_be_focused()
    await alert.get_by_role("link", name=re.compile("^Enter a site to start at")).click()
    await playwright_async.expect(start_at).to_be_focused()

    await url.fill("*.bus.umich.*")
    await playwright_async.expect(scope).to_contain_text(
        "Warning: .* at the end matches every ending"
    )
    await url.fill("*.edu")
    await playwright_async.expect(scope).to_contain_text("Write out the organization's name")


async def test_a_corrected_start_site_is_not_stopped_by_the_answer_before(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """The site to start at is checked after a pause. Enter pressed in that
    pause, right after correcting the site, starts the scan: the answer on
    screen ("does not match") is about the text before (PR #92 review)."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    posted: list[dict[str, Any]] = []

    async def capture(route: Any) -> None:
        posted.append(route.request.post_data_json)
        # Refuse politely so the form stays put and no crawl starts.
        await route.fulfill(status=409, json={"error": "A crawl is already running."})

    async def never(_route: Any) -> None:
        return None

    await page.route("**/api/scans", capture)
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    await page.get_by_role("textbox", name="Website address", exact=True).fill("bus*.umich.edu")
    start_at = page.get_by_role("textbox", name="Site to start at")
    await start_at.fill("lsa.umich.edu")
    await playwright_async.expect(start_at).to_have_attribute("aria-invalid", "true")

    # From here on no answer comes, however slow this computer is.
    await page.route("**/api/scope-preview?*", never)
    await start_at.fill("busweb.umich.edu")
    await start_at.press("Enter")
    await playwright_async.expect(page.get_by_role("alert").first).to_contain_text(
        "A crawl is already running."
    )
    assert [(sent["url"], sent["start_at"]) for sent in posted] == [
        ("https://bus*.umich.edu", "busweb.umich.edu")
    ]
