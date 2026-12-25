"""Playwright + axe-core a11y tests against the React SPA.

Launches a live uvicorn server against a seeded DB, drives the React
bundle under ``/app/`` in a real chromium instance, injects the vendored
axe-core build, runs a scan, and fails on any violations.

Gated on three things, each skipped cleanly when missing: Playwright, the
vendored axe build, and a built SPA bundle (``npm run build``). The legacy
Jinja pages these tests used to cover are gone — the SPA is the only UI.

The rule pack is WCAG 2.2 **AAA** (the product target), so AAA contrast
and target-size regressions fail here, not just AA.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from audit.exports.audit_report import load_report_rules

from ._paging import all_pages_text
from ._seed_evidence import (
    FORM_ERROR_ISSUE_KEY,
    LANDMARK_ISSUE_KEY,
    SCREENSHOT_ISSUE_KEY,
    add_form_error_finding,
    add_landmark_finding,
    add_screenshot_finding,
)
from .conftest import ALL_HOW_SURE

# One browser per module (tests/ui/conftest.py), so the tests run on the
# module's event loop. Each ``new_page`` call still opens its own context.
pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")

_WEB = Path(__file__).resolve().parents[2] / "src" / "audit" / "web"
_AXE_SCRIPT_PATH = _WEB / "static" / "axe.min.js"
_DIST_INDEX = _WEB / "frontend" / "dist" / "index.html"

if not _AXE_SCRIPT_PATH.exists():  # pragma: no cover - gated
    pytest.skip("axe-core bundle not vendored", allow_module_level=True)
if not _DIST_INDEX.exists():  # pragma: no cover - gated
    pytest.skip("SPA bundle not built (run `npm run build`)", allow_module_level=True)

_AXE_TEXT = _AXE_SCRIPT_PATH.read_text(encoding="utf-8")

# Tags scanned. Mirrors the broader set used by the baseline scanner so the
# in-tree gate and the baseline stay in sync.
_AXE_TAGS = [
    "wcag2a",
    "wcag2aa",
    "wcag2aaa",
    "wcag21a",
    "wcag21aa",
    "wcag22aa",
    "best-practice",
]


# WCAG 2.2 Level A and AA only: the gate for the sweeps that cover every
# screen (test_accessibility_sweep.py, test_accessibility_static_pages.py).
_AXE_TAGS_AA = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22a", "wcag22aa"]


async def _run_axe(page: Any, tags: list[str] | None = None) -> list[dict[str, Any]]:
    """Return the list of axe violations for the current page.

    ``tags`` defaults to ``_AXE_TAGS``, the AAA pack.

    It waits for running CSS transitions first. axe measures the colours on
    screen, and a tab or button still fading between two states (Tailwind's
    ``transition-colors``, 150 ms) is neither: a test that clicks and then
    checks quickly read a half-faded tab as a contrast failure. Endless
    animations, such as a spinner, are not transitions and are not waited on.
    """
    await page.wait_for_function(
        "() => document.getAnimations().every("
        "(a) => !(a instanceof CSSTransition) || a.playState !== 'running')"
    )
    await page.add_script_tag(content=_AXE_TEXT)
    result = await page.evaluate(
        """async (tags) => {
            const res = await window.axe.run(document, {
                runOnly: { type: 'tag', values: tags }
            });
            return res.violations;
        }""",
        tags or _AXE_TAGS,
    )
    return list(result)


# The New scan form's settings groups: accordion rows, closed on arrival.
_SCAN_GROUPS = (
    "Pages to scan",
    "Checks",
    "Local AI checks",
    "Speed and browser window",
)


async def _open_scan_groups(page: Any) -> None:
    """Expand every New scan settings group, so the controls in them can be used."""
    for name in _SCAN_GROUPS:
        button = page.get_by_role("button", name=name, exact=True)
        if await button.get_attribute("aria-expanded") != "true":
            await button.click()


def _render_violations(violations: list[dict[str, Any]]) -> str:
    lines = []
    for v in violations:
        lines.append(f"{v.get('id')} ({v.get('impact')}): {v.get('help')}")
        for node in v.get("nodes", [])[:3]:
            target = node.get("target", ["?"])
            lines.append(f"  target: {target}")
    return "\n".join(lines) or "(no details)"


async def _axe_clean(new_page: Any, base: str, path: str) -> None:
    """Open a SPA route, wait for React to settle, assert no axe violations."""
    page = await new_page()
    try:
        await page.goto(f"{base}{path}", wait_until="networkidle")
        # The SPA renders into #main; wait for it to have content so axe
        # doesn't scan an empty shell.
        await page.wait_for_selector("main#main *", timeout=5000)
        violations = await _run_axe(page)
        assert not violations, f"{path}:\n{_render_violations(violations)}"
    finally:
        # One page at a time: close it now rather than at teardown.
        await page.context.close()


async def test_root_opens_reports_with_the_last_scanned_site(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The Dashboard is hidden: ``/app/`` lands on Reports, the latest site first.

    The "Last scanned" card above the table was removed (2026-10-30): the
    table's first row is that site, with the same way in.
    """
    base, scan_id = live_server
    page = await new_page()
    try:
        await page.goto(f"{base}/app/", wait_until="networkidle")
        await page.wait_for_url("**/app/scans")
        await playwright_async.expect(
            page.get_by_role("region", name="Last scanned site")
        ).to_have_count(0)
        first = (
            page.get_by_role("table", name="Public reports by site", exact=False)
            .locator(":scope > tbody > tr")
            .first
        )
        await playwright_async.expect(first.get_by_role("rowheader")).to_contain_text("example.com")
        await playwright_async.expect(
            first.get_by_role(
                "link", name=re.compile(r"^Open latest scan of http:\/\/example\.com")
            )
        ).to_have_attribute("href", f"/app/scans/{scan_id}")
        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)
    finally:
        await page.context.close()


async def test_scans_list_has_no_axe_violations(
    live_server: tuple[str, int], new_page: Any
) -> None:
    base, _ = live_server
    await _axe_clean(new_page, base, "/app/scans")


async def test_tracking_page_has_no_axe_violations(
    live_server: tuple[str, int], new_page: Any
) -> None:
    # The tool's own coverage page must clear axe — status badges carry
    # text labels (not colour alone) and the tables are properly headed.
    base, _ = live_server
    await _axe_clean(new_page, base, "/app/tracking")


async def test_coverage_pages_have_no_axe_violations(
    live_server: tuple[str, int], new_page: Any
) -> None:
    base, _ = live_server
    await _axe_clean(new_page, base, "/app/coverage")
    await _axe_clean(new_page, base, "/app/coverage?type=partial&criterion=1.4.3")
    await _axe_clean(new_page, base, "/app/coverage/found")


async def test_coverage_works_by_keyboard_alone(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Tab reaches a filter button, Enter filters the map, and a square opens its details."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/coverage", wait_until="networkidle")
    partly = page.get_by_role("button", name=re.compile(r"^Show only Axcess partly checks"))
    for _ in range(60):
        await page.keyboard.press("Tab")
        if await partly.evaluate("(button) => button === document.activeElement"):
            break
    else:
        pytest.fail("Tab never reached the Axcess partly checks filter button")
    await page.keyboard.press("Enter")
    await playwright_async.expect(partly).to_have_attribute("aria-pressed", "true")
    await playwright_async.expect(
        page.get_by_role("status").filter(has_text="Showing 15 of 50: Axcess partly checks")
    ).to_be_visible()

    square = page.get_by_role("button", name=re.compile(r"^1\.4\.3\b.*Contrast \(Minimum\)"))
    await square.focus()
    await page.keyboard.press("Enter")
    await playwright_async.expect(square).to_have_attribute("aria-pressed", "true")
    await playwright_async.expect(
        page.get_by_role("heading", name="1.4.3 Contrast (Minimum)")
    ).to_be_visible()
    # Focus stays on the square; the status line names what opened.
    assert await square.evaluate("(button) => button === document.activeElement")

    details = page.get_by_role("button", name="Details for developers")
    await details.focus()
    await page.keyboard.press("Enter")
    await playwright_async.expect(details).to_have_attribute("aria-expanded", "true")
    await playwright_async.expect(page.get_by_text("color-contrast", exact=True)).to_be_visible()


async def test_about_page_has_no_axe_violations(
    live_server: tuple[str, int], new_page: Any
) -> None:
    base, _ = live_server
    await _axe_clean(new_page, base, "/app/about")


async def test_about_is_reachable_from_the_sidebar_foot(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """About sits below the nav, beside feedback, and marks itself current."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/", wait_until="networkidle")
    sidebar = page.get_by_role("complementary", name="Primary")
    await sidebar.get_by_role("link", name="About", exact=True).click()
    await page.wait_for_url(f"{base}/app/about")
    await playwright_async.expect(
        page.get_by_role("heading", level=1, name="About Axcess")
    ).to_be_visible()
    await playwright_async.expect(
        sidebar.get_by_role("link", name="About", exact=True)
    ).to_have_attribute("aria-current", "page")
    # Every resource leaves the app, and says so in its name.
    links = page.get_by_role("main").get_by_role("link")
    assert await links.count() == 8
    for index in range(8):
        link = links.nth(index)
        assert (await link.get_attribute("target")) == "_blank"
        assert (await link.inner_text()).endswith("(opens in a new tab)")


@pytest.mark.parametrize("theme", ["light", "dark"])
async def test_settings_page_has_no_axe_violations(
    live_server: tuple[str, int], new_page: Any, theme: str
) -> None:
    """Both themes hold the AAA rule pack, contrast included."""
    base, _ = live_server
    page = await new_page()
    try:
        await page.add_init_script(
            f"localStorage.setItem('axcess.preferences', JSON.stringify({{theme: '{theme}'}}))"
        )
        await page.goto(f"{base}/app/settings", wait_until="networkidle")
        await page.wait_for_selector("main#main [role=radiogroup]", timeout=5000)
        assert await page.evaluate("document.documentElement.dataset.theme") == theme
        violations = await _run_axe(page)
        assert not violations, f"/app/settings ({theme}):\n{_render_violations(violations)}"
    finally:
        await page.context.close()


async def test_settings_work_by_keyboard_alone(live_server: tuple[str, int], new_page: Any) -> None:
    """Tab reaches a setting, arrows change it, it applies and survives a reload."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/settings", wait_until="networkidle")
    text_size = page.get_by_role("radiogroup", name="Text size")
    for _ in range(40):
        await page.keyboard.press("Tab")
        if await text_size.evaluate("(group) => group.contains(document.activeElement)"):
            break
    else:
        pytest.fail("Tab never reached the Text size setting")
    await page.keyboard.press("ArrowRight")
    await playwright_async.expect(
        text_size.get_by_role("radio", name="Large", exact=True)
    ).to_be_checked()
    root_size = "document.documentElement.style.fontSize"
    assert await page.evaluate(root_size) == "112.5%"

    await page.reload(wait_until="networkidle")
    assert await page.evaluate(root_size) == "112.5%"

    await page.get_by_role("button", name="Reset to defaults").focus()
    await page.keyboard.press("Enter")
    await playwright_async.expect(
        page.get_by_role("status").filter(has_text="Settings reset to defaults.")
    ).to_be_visible()
    assert await page.evaluate(root_size) == ""


async def test_quick_presets_turn_off_again(live_server: tuple[str, int], new_page: Any) -> None:
    """A preset is a toggle: selecting it again undoes it, sparing another's keys."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/settings", wait_until="networkidle")
    presets = page.get_by_role("list", name="Quick presets")
    low_vision = presets.get_by_role("button", name="Low vision")
    motor = presets.get_by_role("button", name="Motor / tremor")
    prefs = "JSON.parse(localStorage.getItem('axcess.preferences'))"

    await playwright_async.expect(low_vision).to_have_attribute("aria-pressed", "false")
    await low_vision.click()
    await motor.click()
    await playwright_async.expect(low_vision).to_have_attribute("aria-pressed", "true")
    await playwright_async.expect(motor).to_have_attribute("aria-pressed", "true")

    await low_vision.click()
    await playwright_async.expect(low_vision).to_have_attribute("aria-pressed", "false")
    await playwright_async.expect(
        page.get_by_role("status").filter(has_text="Low vision preset turned off.")
    ).to_be_visible()
    stored = await page.evaluate(prefs)
    assert stored["textSize"] == "100" and stored["contrast"] == "standard", stored
    # Motor is still on, so the keys it shares keep its values.
    assert stored["focusIndicator"] == "strong" and stored["tableDensity"] == "spacious", stored
    await playwright_async.expect(motor).to_have_attribute("aria-pressed", "true")

    # Changing one of its settings by hand turns a preset off.
    await (
        page.get_by_role("radiogroup", name="Button size")
        .get_by_role("radio", name="Default")
        .check()
    )
    await playwright_async.expect(motor).to_have_attribute("aria-pressed", "false")


async def test_findings_list_has_no_axe_violations(
    live_server: tuple[str, int], new_page: Any
) -> None:
    base, scan_id = live_server
    await _axe_clean(new_page, base, f"/app/scans/{scan_id}/findings")


async def test_new_scan_form_has_no_axe_violations(
    live_server: tuple[str, int], new_page: Any
) -> None:
    base, _ = live_server
    await _axe_clean(new_page, base, "/app/scans/new")


async def test_simple_scan_path_shows_settings_and_folds_only_speed(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """The default flow is URL -> standard profile -> start, without losing controls."""
    base, _ = live_server
    page = await new_page()
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    await playwright_async.expect(
        page.get_by_role("textbox", name="Website address", exact=True)
    ).to_be_visible()
    # The summary rail says what will run, and every settings group is a
    # closed accordion row that one click opens, controls intact.
    await playwright_async.expect(
        page.get_by_role("complementary", name="What this scan will do")
    ).to_be_visible()
    await playwright_async.expect(page.get_by_role("button", name="Start scan")).to_be_visible()
    for name in _SCAN_GROUPS:
        await playwright_async.expect(
            page.get_by_role("button", name=name, exact=True)
        ).to_have_attribute("aria-expanded", "false")
    await _open_scan_groups(page)
    for name in _SCAN_GROUPS:
        await playwright_async.expect(
            page.get_by_role("group", name=name, exact=True)
        ).to_be_visible()
    await playwright_async.expect(page.get_by_label("Maximum pages")).to_be_visible()
    await playwright_async.expect(
        page.get_by_role("group", name="Rule check tool", exact=True)
    ).to_be_visible()
    dom_discovery = page.get_by_role("switch", name=re.compile(r"^Open menus, tabs"))
    await playwright_async.expect(dom_discovery).to_be_checked()
    await dom_discovery.uncheck()
    await playwright_async.expect(dom_discovery).not_to_be_checked()
    # ...and the summary rail says so, and lists it under Not included.
    await playwright_async.expect(page.get_by_text("Customized", exact=True)).to_be_visible()


async def test_protected_scan_form_has_no_axe_violations(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """The manual-authentication form must be usable before any sign-in happens."""
    base, _ = live_server
    await _axe_clean(new_page, base, "/app/scans/protected/new")


async def test_protected_companion_route_has_no_axe_violations(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """The protected companion route remains accessible when access is denied."""
    base, scan_id = live_server
    await _axe_clean(new_page, base, f"/app/scans/{scan_id}/protected")


@pytest.mark.parametrize(
    "suffix",
    ["", "/review", "/manual-checks", "/handoff"],
    ids=["report", "review", "manual", "handoff"],
)
async def test_expert_workspace_routes_have_no_axe_violations(
    live_server: tuple[str, int], suffix: str, new_page: Any
) -> None:
    """The four core expert stages are part of the release accessibility gate."""
    base, scan_id = live_server
    await _axe_clean(new_page, base, f"/app/scans/{scan_id}{suffix}")


async def test_expert_workspace_reflows_without_document_overflow(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Core workbench routes fit a 320 CSS-pixel viewport.

    Wide evidence tables may scroll inside their own named container; the
    document itself must never force two-dimensional page scrolling.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 320, "height": 800})
    for suffix in ("", "/issues", "/review", "/manual-checks", "/handoff"):
        path = f"/app/scans/{scan_id}{suffix}"
        await page.goto(f"{base}{path}", wait_until="networkidle")
        await page.wait_for_selector("main#main h1", timeout=5000)
        widths = await page.evaluate(
            """() => ({
                client: document.documentElement.clientWidth,
                scroll: document.documentElement.scrollWidth,
                body: document.body.scrollWidth,
                overflowX: getComputedStyle(document.documentElement).overflowX
            })"""
        )
        assert widths["body"] <= widths["client"], f"{path}: {widths}"
        # All of these land on the issue table ("" redirects there, as the
        # legacy stage routes do), whose wide table scrolls inside its own
        # region, never the document.
        assert widths["overflowX"] == "hidden", f"{path}: {widths}"


async def test_issue_card_answers_what_why_fix_and_where(
    live_server: tuple[str, int],
    new_page: Any,
    choose_filter: Any,
) -> None:
    """The report still answers what, why, fix, and location, one issue at a time.

    The four answers used to be four columns, then the four sections of a
    side pane, then an "About" column whose button opened them under the
    row. That column repeated what the issue name opens and is gone; the
    issue name is the one way to them.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    await choose_filter(page, "How sure", "expert_review")
    await page.wait_for_url("**type=expert_review*")
    issues = page.get_by_role("table", name="Accessibility issue types")
    # Contains, not equals: the sorted header also carries its direction chip.
    await playwright_async.expect(issues.get_by_role("columnheader")).to_contain_text(
        [
            "Issue type",
            "How sure",
            "Priority",
            "Issue occurrences",
            "Affected pages",
            "WCAG criterion",
        ]
    )
    # Hidden for now (HIDDEN_ISSUE_FIELDS in the SPA); the data still exports.
    # Responsibility's column is headed "Who fixes it" when it is shown.
    for hidden in ("Difficulty", "Who fixes it", "Responsibility"):
        assert await issues.get_by_role("columnheader", name=hidden, exact=False).count() == 0
    assert await issues.get_by_role("button", name="About", exact=False).count() == 0

    first = issues.get_by_role("rowheader").get_by_role("link").first
    title = (await first.inner_text()).splitlines()[0].strip()
    await first.click()
    await page.wait_for_url("**/issues/**")
    await playwright_async.expect(page.get_by_role("heading", name=title, level=1)).to_be_visible()
    # The header names the type in the Issues table's word, the same one the
    # guidance dialog uses.
    await playwright_async.expect(page.locator("main h1 + p")).to_contain_text("Not sure")
    # The guidance opens from the top right, every section expanded at once;
    # the Not sure caution (a person checks it first) sits under What it is.
    guidance = page.get_by_role("button", name="Issue guidance", exact=True)
    await guidance.click()
    dialog = page.get_by_role("dialog", name="Issue guidance")
    await playwright_async.expect(dialog).to_be_visible()
    await playwright_async.expect(
        dialog.get_by_role("heading", name="What it is", exact=True, level=3)
    ).to_be_visible()
    await playwright_async.expect(
        dialog.get_by_role("heading", name=re.compile("^Why it matters"), level=3)
    ).to_be_visible()
    caution = dialog.get_by_text("a person checks it", exact=False)
    await playwright_async.expect(caution).to_be_visible()
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)
    # Escape closes it and focus goes back to the button that opened it.
    await page.keyboard.press("Escape")
    await playwright_async.expect(dialog).to_be_hidden()
    await playwright_async.expect(guidance).to_be_focused()


async def test_issue_table_fits_the_default_desktop_width(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """At 1280 px beside the expanded sidebar, no column is cut off.

    Whichever column is sorted (the sorted header carries a wider chip), the
    table is no wider than the region that holds it, so it never scrolls
    sideways at desktop width.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    # Every "How sure" value shown, so the table has its widest rows.
    await page.goto(f"{base}/app/scans/{scan_id}/issues?{ALL_HOW_SURE}", wait_until="networkidle")
    issues = page.get_by_role("table", name="Accessibility issue types")
    scroller = page.get_by_role("region", name="Issues table")
    # Who fixes it is hidden for now (HIDDEN_ISSUE_FIELDS), so Pages stands in.
    for column in (None, "Issue type", "Issue occurrences", "Affected pages"):
        if column:
            await issues.get_by_role("button", name=column, exact=False).first.click()
        widths = await scroller.evaluate("el => ({scroll: el.scrollWidth, client: el.clientWidth})")
        assert widths["scroll"] <= widths["client"], (column, widths)


async def test_issue_list_reaches_exact_locations_without_sideways_scrolling(
    live_server: tuple[str, int],
    new_page: Any,
    choose_filter: Any,
) -> None:
    """At 320px the page itself never scrolls sideways.

    The issues table is wider than a phone, so it overflows inside its own
    keyboard-focusable region (SC 2.1.1) instead of pushing the page wider
    (SC 1.4.10), and there is no custom scrollbar widget to operate.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 320, "height": 800})
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    await choose_filter(page, "How sure", "expert_review")
    await page.wait_for_url("**type=expert_review*")
    issues = page.get_by_role("table", name="Accessibility issue types")
    await playwright_async.expect(issues).to_be_visible()

    widths = await page.evaluate(
        """() => ({
            client: document.documentElement.clientWidth,
            body: document.body.scrollWidth
        })"""
    )
    assert widths["body"] <= widths["client"], widths
    assert await page.get_by_role("scrollbar").count() == 0
    scroller = page.get_by_role("region", name="Issues table")
    await playwright_async.expect(scroller).to_have_attribute("tabindex", "0")
    assert await scroller.evaluate("el => el.scrollWidth > el.clientWidth")

    # Each row's title carries the reader to that issue's own
    # evidence route.
    first_row = issues.get_by_role("rowheader").get_by_role("link").first
    href = await first_row.get_attribute("href")
    assert href is not None and "/issues/" in href
    await first_row.click()
    await page.wait_for_url("**/issues/**")
    await playwright_async.expect(
        page.get_by_role(
            "link", name="opens the saved copy with this issue type marked", exact=False
        ).first
    ).to_be_attached()
    # The protected-identity context refreshes every 15 seconds even
    # on public report routes. That security check must not unmount a
    # known-public table and reset the reader to the top. A short viewport
    # keeps the page scrollable now that the guidance is in a dialog.
    await page.set_viewport_size({"width": 320, "height": 240})
    await page.evaluate("window.scrollTo(0, 500)")
    scroll_position = await page.evaluate("window.scrollY")
    assert scroll_position > 0
    await page.wait_for_timeout(16_000)
    assert await page.evaluate("window.scrollY") == scroll_position


async def test_informational_evidence_is_read_only_and_not_barrier_language(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Adequate-alt evidence never inherits triage or remediation controls."""
    base, scan_id = live_server
    page = await new_page()
    page_errors: list[str] = []
    failed_responses: list[str] = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.on(
        "response",
        lambda response: (
            failed_responses.append(f"{response.status}: {response.url}")
            if response.status >= 400
            else None
        ),
    )
    # For information rows are held back when the table opens; show them.
    await page.goto(f"{base}/app/scans/{scan_id}/issues?{ALL_HOW_SURE}", wait_until="networkidle")
    issues = page.get_by_role("table", name="Accessibility issue types")
    logo_title = load_report_rules()["image_findings"]["logo_adequate"]["title"]
    row_link = issues.get_by_role("rowheader").get_by_role("link", name=logo_title, exact=False)
    informational_row = row_link.locator("xpath=ancestor::tr[1]")
    await playwright_async.expect(
        informational_row.get_by_text("For information", exact=True)
    ).to_be_visible()
    # Informational evidence never inherits triage or remediation
    # controls: the row has no buttons at all, only its links.
    assert await informational_row.get_by_role("button").count() == 0

    await page.goto(
        f"{base}/app/scans/{scan_id}/issues/image:logo_adequate",
        wait_until="networkidle",
    )
    # The verdict leads the guidance dialog, under What Axcess found.
    await page.get_by_role("button", name="Issue guidance", exact=True).click()
    await playwright_async.expect(
        page.get_by_role("dialog", name="Issue guidance").get_by_role(
            "heading", name="What Axcess found", exact=True
        )
    ).to_be_visible()
    await playwright_async.expect(
        page.get_by_role("heading", name="For information", exact=True)
    ).to_be_visible()
    await playwright_async.expect(
        page.get_by_text("This check found no problem.", exact=False)
    ).to_be_visible()
    assert await page.get_by_role("link", name="Audit report").count() == 0
    assert await page.get_by_role("heading", name="Fix (do this)").count() == 0

    response = await page.goto(
        f"{base}/app/scans/{scan_id}/issues",
        wait_until="networkidle",
    )
    assert response is not None and response.ok
    try:
        await playwright_async.expect(
            page.get_by_role("heading", name="Issues", exact=True, level=1)
        ).to_be_visible()
    except AssertionError as error:
        body = await page.locator("body").inner_text()
        pytest.fail(
            f"{error}\nURL: {page.url}\nBrowser errors: {page_errors}\n"
            f"Failed responses: {failed_responses}\nRendered page: {body}"
        )
    assert not page_errors, page_errors
    assert await page.get_by_role("link", name="Audit report").count() == 0


async def test_spa_navigation_sets_title_and_focuses_main(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Client-side route changes announce context instead of dropping focus."""
    base, scan_id = live_server
    page = await new_page()
    await page.goto(f"{base}/app/scans/{scan_id}/compare", wait_until="networkidle")
    workspace = page.get_by_role("navigation", name="Report views")
    await workspace.get_by_role("link", name="Issues").click()
    await page.wait_for_url(f"**/app/scans/{scan_id}/issues")
    await page.wait_for_function("document.activeElement?.id === 'main'")
    assert await page.title() == "Accessibility issues · Axcess"


async def test_completed_scan_opens_as_report_output_not_pipeline_dashboard(
    seeded_db: tuple[Path, Path, int],
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """A settled scan lands on its issue table, with the overview folded in.

    There is no Overview tab any more: the report's URL redirects to Issues,
    and the stat cards and scan coverage the overview carried sit above the
    table, the coverage as one line that opens the full ledger.
    """
    # Compare reports is a tab only once the site has an earlier report.
    with sqlite3.connect(seeded_db[0]) as conn:
        conn.execute(
            "INSERT INTO scans(seed_url,status,started_at,config_json) "
            "VALUES('http://example.com/','completed','2000-01-01 00:00:00','{}')"
        )
    base, scan_id = live_server
    page = await new_page()
    await page.goto(f"{base}/app/scans/{scan_id}", wait_until="networkidle")
    await page.wait_for_url(f"**/app/scans/{scan_id}/issues")
    await playwright_async.expect(
        page.get_by_role("heading", name="Issues", exact=True, level=1)
    ).to_be_visible()
    workspace = page.get_by_role("navigation", name="Report views")
    await playwright_async.expect(workspace.get_by_role("link")).to_have_text(
        ["Issues", "Images", "Documents", "Compare reports"]
    )
    await playwright_async.expect(
        workspace.get_by_role("link", name="Issues", exact=True)
    ).to_have_attribute("aria-current", "page")
    await playwright_async.expect(page.get_by_role("link", name="Overview")).to_have_count(0)
    # The summary leads with what was found: the issue types, then the
    # occurrences (each place a problem appears), then the pages visited
    # (the developer's order and words, 2026-10-30). Pages that could not
    # be loaded are said in words, never as "errors", which readers took for
    # accessibility errors, and only when there are some.
    summary = page.locator("dl").filter(has_text="Pages visited").first
    # No "?" after the counts' names since 2026-11-27: each term is its name.
    await playwright_async.expect(summary.get_by_role("term")).to_have_text(
        [
            re.compile(r"^Issue types?$"),
            re.compile(r"^Issue occurrences?$"),
            "Pages visited",
        ]
    )
    await playwright_async.expect(summary.get_by_text(re.compile(r"error", re.I))).to_have_count(0)
    # No line of facts under the numbers since 2026-11-27: how the scan
    # ended is on the closed "How this scan ran" row, and nowhere by the
    # numbers. "List the pages visited" sits under "Pages visited", in its dl.
    ended = re.compile(r"^Visited every page it was allowed to$")
    await playwright_async.expect(summary.get_by_text(ended)).to_have_count(0)
    await playwright_async.expect(page.get_by_text(ended)).to_have_count(1)
    await playwright_async.expect(
        page.get_by_role("button", name="How this scan ran", exact=True)
        .locator("xpath=ancestor::div[1]")
        .get_by_text(ended)
    ).to_be_visible()
    await playwright_async.expect(
        summary.get_by_role("link", name="List the pages visited", exact=True)
    ).to_be_visible()
    failed = summary.get_by_text(re.compile(r"pages? could not be loaded$"))
    await playwright_async.expect(failed).to_have_count(0)
    with sqlite3.connect(seeded_db[0]) as conn:
        conn.execute("UPDATE scans SET error_count = 3 WHERE id = ?", (scan_id,))
    await page.reload(wait_until="networkidle")
    await playwright_async.expect(failed).to_have_text("3 pages could not be loaded")
    # Pages found but not visited are not a line here: "of N found" beside
    # Pages visited shows the gap, and "How this scan ran" says why
    # (test_how_this_scan_ran_is_a_closed_row_with_coverage_and_note).
    await playwright_async.expect(summary.get_by_text(re.compile(r"not visited"))).to_have_count(0)
    # Nothing under the title (2026-10-30): no "Based on the report
    # generated" line, no site name, no disclaimer line, and no ACT rule
    # note among the notes. Scan again is on Reports only; Export report
    # stays at the top right, level with the heading (it was tried centred
    # on the numbers' row and moved back).
    await playwright_async.expect(
        page.get_by_text(re.compile(r"^Based on the (report generated|scan started) "))
    ).to_have_count(0)
    await playwright_async.expect(
        page.get_by_role("link", name=re.compile(r"^Scan again"))
    ).to_have_count(0)
    export_box = await page.get_by_role("button", name=re.compile(r"^Export report")).bounding_box()
    numbers_box = await summary.bounding_box()
    assert export_box and numbers_box
    assert export_box["y"] + export_box["height"] <= numbers_box["y"], (export_box, numbers_box)
    await playwright_async.expect(
        page.get_by_text("Evidence for expert review, not a conformance verdict.", exact=True)
    ).to_have_count(0)
    await playwright_async.expect(
        page.get_by_role("button", name=re.compile(r"What is an ACT rule"))
    ).to_have_count(0)

    # The coverage row counts the methods the scan recorded as run, and the
    # count stays on screen while the row is closed.
    response = await page.request.get(f"{base}/api/scans/{scan_id}")
    methods = (await response.json())["methods_used"]
    ran = sum(method["state"] in {"checked", "partial"} for method in methods)
    # The seeded report is one from before Axcess counted every check's pages.
    # Those checks are counted apart, not as checks that did not run.
    unrecorded = sum(method["state"] == "coverage_unknown" for method in methods)
    assert unrecorded, methods
    coverage = page.get_by_role("button", name="What was checked", exact=True)
    await playwright_async.expect(coverage).to_have_attribute("aria-expanded", "false")
    await playwright_async.expect(
        page.get_by_text(
            f"{ran} of {len(methods)} checks ran, {unrecorded} not recorded", exact=True
        )
    ).to_be_visible()
    ledger = page.get_by_role("region", name="What was checked")
    await playwright_async.expect(ledger).to_be_hidden()
    # Under the table since user testing (2026-10-28), not between it and
    # the numbers. The seeded report has only Not sure and For information
    # issue types; the table opens on every issue type (2026-11-13), so it
    # shows both. What they mean opens from the "?" beside the How sure
    # header (2026-11-16); the note that said it over the rows is gone.
    table = page.get_by_role("table", name="Accessibility issue types")
    await playwright_async.expect(table.locator("tbody tr")).to_have_count(2)
    await playwright_async.expect(table.locator("tbody")).to_contain_text("Not sure")
    await playwright_async.expect(table.locator("tbody")).to_contain_text("For information")
    await playwright_async.expect(summary.get_by_text("hidden", exact=False)).to_have_count(0)
    await playwright_async.expect(page.get_by_role("note", name="Issue types shown")).to_have_count(
        0
    )
    await playwright_async.expect(
        table.get_by_role("button", name="What does \u201cHow sure\u201d mean?", exact=True)
    ).to_have_attribute("aria-expanded", "false")
    table_box = await page.get_by_role("region", name="Issues table").bounding_box()
    coverage_box = await coverage.bounding_box()
    assert table_box and coverage_box and coverage_box["y"] > table_box["y"], (
        table_box,
        coverage_box,
    )
    await playwright_async.expect(
        page.get_by_text("Each one is an element on a page")
    ).to_have_count(0)
    await playwright_async.expect(page.get_by_text("One per row in the table below")).to_have_count(
        0
    )
    await coverage.focus()
    await page.keyboard.press("Enter")
    await playwright_async.expect(ledger).to_be_visible()
    # Scoped to the ledger panel: "Click-Through" may appear elsewhere on the
    # report, and exact text must match one element.
    await playwright_async.expect(ledger.get_by_text("Click-Through", exact=True)).to_be_visible()

    # No subtitle at all under the heading (2026-10-30), so nothing there
    # can repeat a count.
    await playwright_async.expect(page.locator("main h1 + p")).to_have_count(0)


async def test_running_scan_shows_factual_pipeline_progress(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """A running scan shows one bar, three steps, and a table of pages by checks.

    The details (each check's totals, live updates) sit behind Show details,
    and a background refresh must not move the reader's place or focus.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    response = await page.request.get(f"{base}/api/scans/{scan_id}")
    assert response.ok
    payload = await response.json()
    payload.update(
        {
            # The pages below are on this site, so the table names them by path.
            "seed_url": "https://example.test/",
            "status": "running",
            "page_count": 7,
            "axe_pages_scanned": 6,
            "alfa_pages_scanned": 5,
            # No page limit: the total is the pages found. The page-limit
            # case is checked at the end.
            "coverage": {**payload["coverage"], "page_limit": None},
            "progress": {
                "stage": "scanning",
                "discovered": 12,
                "completed": 7,
                "pending": 4,
                "leased": 1,
                "failed": 0,
                "images_seen": 9,
                "rendered_pages": 7,
                "static_pages": 0,
                "eta": {
                    "state": "range",
                    "min_seconds": 40,
                    "max_seconds": 95,
                    "based_on_pages": 7,
                },
                "in_flight_pages": [
                    {
                        "url": "https://example.test/admissions/apply/",
                        "depth": 2,
                        "attempts": 1,
                        "lease_until": None,
                    }
                ],
                "recent_pages": [
                    {
                        "url_normalized": "https://example.test/admissions/",
                        "status_code": 200,
                        "render_mode": "js",
                        "fetched_at": "2026-08-11T12:00:00Z",
                    }
                ],
                "page_checks": [
                    {
                        "url": "https://example.test/admissions/apply/",
                        "state": "checking",
                        "checks": {
                            "axe": "done",
                            "alfa": "waiting",
                            "keyboard": "running",
                            "documents": "waiting",
                        },
                    },
                    {
                        "url": "https://example.test/admissions/",
                        "state": "checked",
                        "checks": {
                            "axe": "done",
                            "alfa": "done",
                            "keyboard": "not_run",
                            "documents": "done",
                        },
                    },
                    {
                        "url": "https://example.test/admissions/visit/",
                        "state": "waiting",
                        "checks": {},
                    },
                ],
            },
        }
    )
    results = {
        "axe": "6 pages checked so far",
        "alfa": "5 pages checked so far",
        "keyboard": "4 pages checked so far",
        "documents": "3 documents checked so far",
    }
    for method in payload["methods_used"]:
        method["enabled"] = method["key"] in results
        if method["key"] in results:
            method["state"] = "running"
            method["result"] = results[method["key"]]

    async def serve_running_scan(route: Any) -> None:
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    await page.route(f"**/api/scans/{scan_id}", serve_running_scan)
    try:
        await page.goto(f"{base}/app/scans/{scan_id}", wait_until="networkidle")
        await playwright_async.expect(
            page.get_by_role("heading", name="Scan in progress", level=1)
        ).to_be_visible()
        # The percent leads (7 of 12 is 58%, rounded down), with the counts
        # it comes from beside it.
        await playwright_async.expect(page.get_by_text("58%", exact=True)).to_be_visible()
        await playwright_async.expect(
            page.get_by_text("checked · 7 of 12 pages found so far", exact=True)
        ).to_be_visible()
        await playwright_async.expect(page.get_by_text(re.compile(r"^Time left: \d"))).to_have_text(
            "Time left: 40 seconds to 2 minutes for the pages found so far"
        )
        steps = page.get_by_role("list", name="Scan steps").get_by_role("listitem")
        await playwright_async.expect(steps).to_have_count(3)
        # One current step, and it says so in words as well.
        current = page.locator('[aria-current="step"]')
        await playwright_async.expect(current).to_have_count(1)
        await playwright_async.expect(current).to_contain_text("Check pages: In progress")
        await playwright_async.expect(steps.nth(2)).to_contain_text("Prepare report: Waiting")
        await playwright_async.expect(
            page.get_by_role("button", name="Stop scan", exact=True)
        ).to_be_visible()

        table = page.get_by_role("table", name="Each page and where each check stands on it")
        await playwright_async.expect(table.get_by_role("columnheader")).to_have_text(
            [
                "Page",
                "Status",
                "Rule check (axe)",
                "Rule check (Alfa)",
                "Keyboard check",
                "Document check",
            ]
        )
        # The document check's column finds links; the line over the table
        # says each PDF is checked once, and that pages do not wait for them.
        await playwright_async.expect(
            page.get_by_text(
                "Document check finds the documents each page links to and checks "
                "its PDFs, each PDF once. The next page starts while a page\u2019s "
                "PDFs download, so a page marked Checked can still show Checking "
                "under Document check.",
                exact=False,
            )
        ).to_be_visible()

        def row(path: str) -> Any:
            return table.get_by_role("row").filter(
                has=page.get_by_role("rowheader", name=path, exact=True)
            )

        await playwright_async.expect(row("/admissions/apply/").get_by_role("cell")).to_have_text(
            ["Being checked", "Done", "Waiting", "Checking", "Waiting"]
        )
        await playwright_async.expect(row("/admissions/").get_by_role("cell")).to_have_text(
            ["Checked", "Done", "Done", "Not run", "Done"]
        )
        # A waiting page has started no check.
        await playwright_async.expect(row("/admissions/visit/").get_by_role("cell")).to_have_text(
            ["Waiting", "Waiting", "Waiting", "Waiting", "Waiting"]
        )

        # On a phone the Page column keeps at least 160px (2026-11-20), as
        # wide as Status and the check columns, instead of being squeezed to
        # a letter or two a line while the table scrolls sideways.
        await page.set_viewport_size({"width": 320, "height": 900})
        page_header = table.get_by_role("columnheader", name="Page", exact=True)
        page_box = await page_header.bounding_box()
        assert page_box and page_box["width"] >= 159, page_box
        await page.set_viewport_size({"width": 1280, "height": 900})

        # Each check's totals are details: closed at first, then one click away.
        show = page.get_by_role("button", name="Show details", exact=True)
        await playwright_async.expect(show).to_have_attribute("aria-expanded", "false")
        await playwright_async.expect(page.get_by_text("6 pages checked so far")).to_have_count(0)
        await show.click()
        hide = page.get_by_role("button", name="Hide details", exact=True)
        await playwright_async.expect(hide).to_have_attribute("aria-expanded", "true")
        for text in results.values():
            await playwright_async.expect(page.get_by_text(text, exact=True)).to_be_visible()
        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)

        # A background data refresh must not reload, move the viewport, or
        # steal focus from the operator's current control.
        pause = page.get_by_role("button", name="Pause live updates")
        await pause.focus()
        await page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        scroll_before = await page.evaluate("window.scrollY")
        navigations_before = await page.evaluate(
            "performance.getEntriesByType('navigation').length"
        )
        await page.wait_for_timeout(2200)
        assert await page.evaluate("window.scrollY") == scroll_before
        assert await page.evaluate("document.activeElement?.textContent") == ("Pause live updates")
        assert (
            await page.evaluate("performance.getEntriesByType('navigation').length")
            == navigations_before
        )
        await pause.click()
        await playwright_async.expect(
            page.get_by_text(
                "Live updates paused. The scan continues in the background.",
                exact=True,
            )
        ).to_be_visible()
        # Both are in the address (plan step 11), so a reload or a link
        # keeps the details open and the updates paused.
        assert re.search(r"[?&]details=shown(&|$)", page.url), page.url
        assert re.search(r"[?&]updates=paused(&|$)", page.url), page.url

        # A page limit smaller than the pages found is the total: 7 of a
        # 10-page limit is 70%, not 7 of 12 found (58%) (2026-11-25).
        payload["coverage"]["page_limit"] = 10
        await page.reload(wait_until="networkidle")
        await playwright_async.expect(
            page.get_by_role("button", name="Hide details", exact=True)
        ).to_be_visible()
        await playwright_async.expect(
            page.get_by_text(
                "Live updates paused. The scan continues in the background.",
                exact=True,
            )
        ).to_be_visible()
        await playwright_async.expect(page.get_by_text("70%", exact=True)).to_be_visible()
        await playwright_async.expect(
            page.get_by_text(
                "checked · 7 of 10 pages (the page limit), 12 found so far", exact=True
            )
        ).to_be_visible()
    finally:
        await page.context.close()


async def test_a_scan_waiting_for_its_connection_says_why_and_what_next(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """A scan held because its site stopped answering says so, not "Scanning".

    The heading, a note with the site, how often it is checked and that no
    page is lost, the time left, and both steps "Paused" (report 25,
    2026-12-10, lost its Wi-Fi and failed 508 pages before this existed).
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    response = await page.request.get(f"{base}/api/scans/{scan_id}")
    assert response.ok
    payload = await response.json()
    payload.update(
        {
            "seed_url": "https://bus.umich.edu/",
            "status": "running",
            "waiting_for_connection": True,
            "coverage": {**payload["coverage"], "page_limit": None},
            "progress": {
                "stage": "waiting_for_connection",
                "discovered": 40,
                "completed": 10,
                "pending": 30,
                "leased": 0,
                "failed": 0,
                "images_seen": 0,
                "rendered_pages": 10,
                "static_pages": 0,
                "eta": {
                    "state": "waiting",
                    "min_seconds": None,
                    "max_seconds": None,
                    "based_on_pages": 10,
                },
                "connection": {
                    "host": "bus.umich.edu",
                    "since": "2026-12-10T21:00:58+00:00",
                    "check_every_seconds": 10,
                },
                "in_flight_pages": [],
                "recent_pages": [],
                "page_checks": [],
            },
        }
    )

    async def serve_waiting_scan(route: Any) -> None:
        await route.fulfill(status=200, content_type="application/json", body=json.dumps(payload))

    await page.route(f"**/api/scans/{scan_id}", serve_waiting_scan)
    try:
        await page.goto(f"{base}/app/scans/{scan_id}", wait_until="networkidle")
        await playwright_async.expect(
            page.get_by_role("heading", name="Waiting for the connection", level=2)
        ).to_be_visible()
        await playwright_async.expect(
            page.get_by_text(
                "Axcess cannot reach bus.umich.edu, so the scan is paused. "
                "The internet connection may be lost.",
                exact=True,
            )
        ).to_be_visible()
        await playwright_async.expect(
            page.get_by_text(re.compile(r"^Axcess checks every 10 seconds and goes on by itself"))
        ).to_contain_text("Pages, images and documents that did not load will be tried again.")
        await playwright_async.expect(
            page.get_by_text(re.compile(r"^Time left: Not"))
        ).to_have_text("Time left: Not known while the scan waits for the connection")
        steps = page.get_by_role("list", name="Scan steps").get_by_role("listitem")
        await playwright_async.expect(steps.nth(0)).to_contain_text("Find pages: Paused")
        current = page.locator('[aria-current="step"]')
        await playwright_async.expect(current).to_have_count(1)
        await playwright_async.expect(current).to_contain_text("Check pages: Paused")
        await playwright_async.expect(current).to_contain_text(
            "10 checked · paused until the connection is back"
        )
        # Stop scan stays the one way to end it.
        await playwright_async.expect(
            page.get_by_role("button", name="Stop scan", exact=True)
        ).to_be_visible()
        # The visually hidden status says it once, in the same words.
        await playwright_async.expect(
            page.locator('[role="status"][aria-atomic="true"]')
        ).to_contain_text("Scan paused: Axcess cannot reach bus.umich.edu.")
        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)
        # No sideways scrolling on a phone (SC 1.4.10 Reflow, Level AA).
        await page.set_viewport_size({"width": 320, "height": 900})
        overflow = await page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth"
        )
        assert overflow <= 0, overflow
    finally:
        await page.context.close()


async def test_a_scan_waiting_at_a_bot_check_asks_the_person_and_can_skip_it(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """A scan with a browser window pauses at a bot check and says what to do.

    It names where to go, does not promise that every check can be passed, and
    "Skip bot checks" works from the keyboard and leaves focus on the heading.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    response = await page.request.get(f"{base}/api/scans/{scan_id}")
    assert response.ok
    payload = await response.json()
    progress: dict[str, Any] = {
        "stage": "waiting_for_bot_check",
        "discovered": 40,
        "completed": 10,
        "pending": 27,
        "leased": 3,
        "failed": 0,
        "images_seen": 0,
        "rendered_pages": 10,
        "static_pages": 0,
        "eta": {
            "state": "waiting",
            "min_seconds": None,
            "max_seconds": None,
            "based_on_pages": 10,
        },
        "connection": None,
        "bot_check": {
            "url": "https://www.example.edu/departments/history/faculty-and-staff/",
            "service": "cloudflare",
            "since": "2026-12-22T21:00:58+00:00",
        },
        "in_flight_pages": [],
        "recent_pages": [],
        "page_checks": [],
    }
    payload.update(
        {
            "seed_url": "https://www.example.edu/",
            "status": "running",
            "waiting_for_bot_check": True,
            "coverage": {**payload["coverage"], "page_limit": None},
            "progress": progress,
        }
    )
    skips: list[str] = []

    async def serve_waiting_scan(route: Any) -> None:
        await route.fulfill(status=200, content_type="application/json", body=json.dumps(payload))

    async def skip_bot_checks(route: Any) -> None:
        skips.append(route.request.method)
        progress.update({"stage": "scanning", "bot_check": None})
        payload["waiting_for_bot_check"] = False
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"ok": True, "skipped": True}),
        )

    await page.route(f"**/api/scans/{scan_id}", serve_waiting_scan)
    await page.route(f"**/api/scans/{scan_id}/bot-check/skip", skip_bot_checks)
    try:
        await page.goto(f"{base}/app/scans/{scan_id}", wait_until="networkidle")
        await playwright_async.expect(
            page.get_by_role("heading", name="Waiting for you at a bot check", level=2)
        ).to_be_visible()
        await playwright_async.expect(
            page.get_by_text(re.compile(r"^Go to the scan.s browser window and pass the bot check"))
        ).to_be_visible()
        await playwright_async.expect(
            page.get_by_text(re.compile(r"^Some checks do not accept a browser"))
        ).to_be_visible()
        await playwright_async.expect(
            page.locator('[role="status"][aria-atomic="true"]')
        ).to_contain_text("Scan paused: a bot check needs you.")
        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)
        # No sideways scrolling on a phone (SC 1.4.10 Reflow, Level AA).
        await page.set_viewport_size({"width": 320, "height": 900})
        overflow = await page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth"
        )
        assert overflow <= 0, overflow

        await page.get_by_role("button", name="Skip bot checks", exact=True).press("Enter")
        await playwright_async.expect(
            page.get_by_role("heading", name="Waiting for you at a bot check")
        ).to_have_count(0)
        assert skips == ["POST"]
        # The pressed button is gone, so focus is on the card's heading (SC 2.4.3).
        assert await page.evaluate("document.activeElement.tagName") == "H2"
    finally:
        await page.context.close()


async def test_a_scan_without_per_check_records_shows_page_status_only(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """No check columns when no page has a record of its checks.

    A scan run in another process, or one that was running when Axcess
    restarted, has none; the columns then said "No record" on every row.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    payload = await (await page.request.get(f"{base}/api/scans/{scan_id}")).json()
    payload.update(
        {
            "seed_url": "https://example.test/",
            "status": "running",
            "progress": {
                "stage": "scanning",
                "discovered": 3,
                "completed": 1,
                "pending": 1,
                "leased": 1,
                "failed": 0,
                "images_seen": 0,
                "rendered_pages": 1,
                "static_pages": 0,
                "eta": {
                    "state": "estimating",
                    "min_seconds": None,
                    "max_seconds": None,
                    "based_on_pages": 1,
                },
                "in_flight_pages": [],
                "recent_pages": [],
                "page_checks": [
                    {"url": "https://example.test/#/about", "state": "checking", "checks": {}},
                    {"url": "https://example.test/#/", "state": "checked", "checks": {}},
                ],
            },
        }
    )
    for method in payload["methods_used"]:
        method["enabled"] = method["key"] == "axe"

    async def serve(route: Any) -> None:
        await route.fulfill(status=200, content_type="application/json", body=json.dumps(payload))

    await page.route(f"**/api/scans/{scan_id}", serve)
    try:
        await page.goto(f"{base}/app/scans/{scan_id}", wait_until="networkidle")
        await playwright_async.expect(
            page.get_by_role("heading", name="Pages", exact=True)
        ).to_be_visible()
        await playwright_async.expect(
            page.get_by_text(
                re.compile(r"not available for this scan, so each page shows its status only")
            )
        ).to_be_visible()
        table = page.get_by_role("table", name="Each page and its status")
        await playwright_async.expect(table.get_by_role("columnheader")).to_have_text(
            ["Page", "Status"]
        )
        # A single-page app's pages keep their route.
        await playwright_async.expect(table.get_by_role("rowheader")).to_have_text(
            ["/#/about", "/#/"]
        )
        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)
    finally:
        await page.context.close()


async def test_every_spa_route_has_an_accurate_document_title(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Every route declared in App.tsx has a non-generic title announcement."""
    base, scan_id = live_server
    cases = [
        ("/app/", "Reports"),
        ("/app/scans", "Reports"),
        ("/app/scans/new", "New scan"),
        ("/app/scans/protected/new", "New scan"),
        (f"/app/scans/{scan_id}/protected", "Sign-in scan"),
        (f"/app/scans/{scan_id}/protected/manual-checks", "Manual checks for the sign-in scan"),
        (f"/app/scans/{scan_id}/protected/issues", "Sign-in scan issues"),
        # A completed report's URL redirects to its issue table.
        (f"/app/scans/{scan_id}", "Accessibility issues"),
        (f"/app/scans/{scan_id}/review", "Accessibility issues"),
        (f"/app/scans/{scan_id}/manual-checks", "Accessibility issues"),
        (f"/app/scans/{scan_id}/handoff", "Accessibility issues"),
        (f"/app/scans/{scan_id}/pages/1", "Page details"),
        (f"/app/scans/{scan_id}/pages", "Pages visited"),
        (f"/app/scans/{scan_id}/issues", "Accessibility issues"),
        (f"/app/scans/{scan_id}/issues/image:logo_adequate", "Issue evidence"),
        (f"/app/scans/{scan_id}/findings", "Images"),
        (f"/app/scans/{scan_id}/findings/grouped", "Images, grouped by issue type"),
        (f"/app/scans/{scan_id}/a11y", "Rule check issues by WCAG criterion"),
        (f"/app/scans/{scan_id}/a11y/by-rule", "Rule check issues by rule"),
        (f"/app/scans/{scan_id}/compare", "Compare reports"),
        (f"/app/scans/{scan_id}/compare/changes", "What changed"),
        (f"/app/scans/{scan_id}/documents", "Documents"),
        ("/app/findings/1", "Image details"),
        ("/app/tracking", "Product roadmap"),
        ("/app/coverage", "What Axcess checks"),
        ("/app/coverage/found", "What Axcess found"),
        ("/app/about", "About"),
        ("/app/not-a-real-route", "Page not found"),
    ]
    page = await new_page()
    for path, expected in cases:
        await page.goto(f"{base}{path}", wait_until="domcontentloaded")
        await page.wait_for_function(
            "expected => document.title === `${expected} · Axcess`",
            arg=expected,
        )
        assert await page.title() == f"{expected} · Axcess", path


async def test_sidebar_leads_with_one_mode_neutral_new_scan_action(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """The global CTA defers the public/login choice to the new-scan page.

    On a desktop it is the first action in the sidebar and the top bar has
    none; on a phone, where the sidebar is hidden, the top bar keeps it.
    """
    base, _scan_id = live_server
    phone = await new_page(viewport={"width": 390, "height": 800})
    await phone.goto(f"{base}/app/", wait_until="networkidle")
    await playwright_async.expect(
        phone.get_by_role("banner").get_by_role("link", name="Start a new scan", exact=True)
    ).to_be_visible()

    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/", wait_until="networkidle")
    await playwright_async.expect(
        page.get_by_role("link", name="Start a new scan", exact=True).filter(visible=True)
    ).to_have_count(1)
    await playwright_async.expect(
        page.get_by_role("banner").get_by_role("link", name="Start a new scan").filter(visible=True)
    ).to_have_count(0)
    sidebar = page.get_by_role("complementary", name="Primary")
    first_action = sidebar.locator("a, button").filter(visible=True).nth(1)
    await playwright_async.expect(first_action).to_have_accessible_name("Start a new scan")

    action = sidebar.get_by_role("link", name="Start a new scan", exact=True)
    await playwright_async.expect(action).to_have_count(1)
    href = await action.get_attribute("href")
    assert href is not None
    assert href.endswith("/app/scans/new")
    assert "mode=" not in href

    await action.click()
    assert page.url.endswith("/app/scans/new")
    await playwright_async.expect(page.get_by_role("tablist", name="Scan type")).to_be_visible()


async def test_sidebar_offers_search_and_one_external_feedback_link(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Search and feedback live in the sidebar, reachable from every screen.

    They used to sit in the top bar, which now carries only the breadcrumb.
    """
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/", wait_until="networkidle")

    banner = page.get_by_role("banner")
    await playwright_async.expect(
        banner.get_by_role("button", name="Search everything")
    ).to_have_count(0)
    await playwright_async.expect(banner.get_by_role("link", name="Give feedback")).to_have_count(0)

    sidebar = page.get_by_role("complementary", name="Primary")
    search = sidebar.get_by_role("button", name="Search everything (Cmd+K)", exact=True)
    await playwright_async.expect(search).to_be_visible()
    await search.click()
    await playwright_async.expect(page.get_by_role("dialog")).to_be_visible()
    await page.keyboard.press("Escape")

    feedback = sidebar.get_by_role("link", name="Give feedback (opens in a new tab)", exact=True)
    await playwright_async.expect(feedback).to_have_count(1)
    assert await feedback.get_attribute("href") == (
        "https://form.asana.com/?k=nRyyF2UKBYMXEj3v8CKCCA&d=939514425027676"
    )
    # A new tab is a change of context, and the opened page must not
    # be able to reach back into this one.
    assert await feedback.get_attribute("target") == "_blank"
    rel = await feedback.get_attribute("rel") or ""
    assert "noopener" in rel and "noreferrer" in rel


async def test_search_finds_every_sidebar_place(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Every place in the sidebar can be found and opened from Cmd+K.

    About and Settings were added to the sidebar but not to the palette,
    so searching for them found nothing.
    """
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans", wait_until="networkidle")
    sidebar = page.get_by_role("complementary", name="Primary")
    search = sidebar.get_by_role("button", name="Search everything (Cmd+K)", exact=True)
    dialog = page.get_by_role("dialog", name="Search everything")
    box = dialog.get_by_role("textbox", name="Search")

    for query, name, path in [
        ("about", "About Axcess", "/app/about"),
        ("settings", "Settings", "/app/settings"),
        # A setting's own name finds the page that holds it, and says why.
        ("dark", "Settings", "/app/settings"),
        ("new scan", "New scan", "/app/scans/new"),
        ("reports", "Reports", "/app/scans"),
    ]:
        await search.click()
        await box.fill(query)
        option = dialog.get_by_role("option").first
        await playwright_async.expect(option).to_have_attribute("aria-selected", "true")
        await playwright_async.expect(option.locator("span").first).to_have_text(name)
        if query == "dark":
            await playwright_async.expect(option).to_contain_text("Dark mode")
        await page.keyboard.press("Enter")
        await playwright_async.expect(dialog).to_have_count(0)
        await playwright_async.expect(page).to_have_url(re.compile(re.escape(path) + r"$"))


@pytest.mark.parametrize(
    ("query", "label", "url"),
    [
        ("1.4.3", "1.4.3 Contrast (Minimum)", r"version=2\.1&criterion=1\.4\.3"),
        # Only in WCAG 2.2: it opens the 2.2 map, the one that holds it.
        ("2.5.8", "2.5.8 Target Size (Minimum)", r"version=2\.2&criterion=2\.5\.8"),
    ],
)
async def test_search_opens_a_wcag_criterion_on_its_own_version(
    live_server: tuple[str, int],
    new_page: Any,
    query: str,
    label: str,
    url: str,
) -> None:
    """A criterion from either WCAG version can be found with Search."""
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans", wait_until="networkidle")
    sidebar = page.get_by_role("complementary", name="Primary")
    await sidebar.get_by_role("button", name="Search everything (Cmd+K)", exact=True).click()
    dialog = page.get_by_role("dialog", name="Search everything")
    await dialog.get_by_role("textbox", name="Search").fill(query)
    option = dialog.get_by_role("option").filter(has_text=label).first
    await playwright_async.expect(option).to_be_visible()
    await option.click()
    await playwright_async.expect(page).to_have_url(re.compile(url))
    await playwright_async.expect(page.get_by_role("heading", name=label)).to_be_visible()


@pytest.mark.parametrize(
    ("chunk", "query", "heading"),
    [
        # The shell moves focus to <main> when the page changes.
        ("About", "about", "About Axcess"),
        # New scan also puts focus in its web address box; Enter there
        # submitted the scan form instead of choosing the Search result.
        ("NewScan", "new scan", "New scan"),
    ],
)
async def test_a_late_page_change_leaves_focus_in_search(
    live_server: tuple[str, int],
    new_page: Any,
    chunk: str,
    query: str,
    heading: str,
) -> None:
    """A page that finishes loading while Search is open does not take its focus.

    Each page's code loads on first visit, so on a slow machine the page
    change finishes after Search has closed and been opened again. The page
    then took focus out of the open Search, and Enter did nothing (the CI
    failure of the test above). Holding back the page's code makes that order
    certain.
    """
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    release = asyncio.Event()

    async def hold(route: Any) -> None:
        await release.wait()
        await route.continue_()

    await page.route(re.compile(rf"/assets/{chunk}-[^/]*\.js$"), hold)
    await page.goto(f"{base}/app/scans", wait_until="networkidle")
    search = page.get_by_role("complementary", name="Primary").get_by_role(
        "button", name="Search everything (Cmd+K)", exact=True
    )
    dialog = page.get_by_role("dialog", name="Search everything")
    box = dialog.get_by_role("textbox", name="Search")

    await search.click()
    await box.fill(query)
    await page.keyboard.press("Enter")
    await playwright_async.expect(dialog).to_have_count(0)

    await search.click()
    await box.fill("settings")
    release.set()
    # Behind the open Search the page is inert, out of the accessibility tree,
    # so find its heading by tag, not by role.
    await playwright_async.expect(page.locator("main h1")).to_have_text(heading)
    # The shell moves focus a frame after the page changes: let two pass.
    await page.evaluate("new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")
    await playwright_async.expect(box).to_be_focused()
    await page.keyboard.press("Enter")
    await playwright_async.expect(dialog).to_have_count(0)
    await playwright_async.expect(page).to_have_url(re.compile(r"/app/settings$"))


async def test_search_changes_a_setting_from_its_results(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """A setting's choices are results of their own, applied without leaving Search.

    Searching "dark" used to lead only to the Settings page. Its Theme
    choices now follow it in the list: Enter applies one, Search stays open
    on the same list, and a status message says what changed.
    """
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        await page.goto(f"{base}/app/scans", wait_until="networkidle")
        await (
            page.get_by_role("complementary", name="Primary")
            .get_by_role("button", name="Search everything (Cmd+K)", exact=True)
            .click()
        )
        dialog = page.get_by_role("dialog", name="Search everything")
        await dialog.get_by_role("textbox", name="Search").fill("dark")

        dark = dialog.get_by_role("option", name=re.compile(r"^Theme: Dark"))
        light = dialog.get_by_role("option", name=re.compile(r"^Theme: Light"))
        device = dialog.get_by_role("option", name=re.compile(r"^Theme: Match device"))
        # Axcess starts on Match device (DEFAULT_PREFERENCES).
        await playwright_async.expect(device).to_contain_text("Current setting")
        await playwright_async.expect(light).not_to_contain_text("Current setting")
        await playwright_async.expect(dark).not_to_contain_text("Current setting")

        # Arrow down from the first result (the Settings page) to Dark.
        options = dialog.get_by_role("option")
        names = await options.all_inner_texts()
        target = next(i for i, text in enumerate(names) if text.startswith("Theme: Dark"))
        for _ in range(target):
            await page.keyboard.press("ArrowDown")
        await playwright_async.expect(dark).to_have_attribute("aria-selected", "true")
        # Groups of options, each named by its heading, in light mode as the
        # other axe checks run.
        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)
        await playwright_async.expect(
            dialog.get_by_role("group", name="Change a setting")
        ).to_contain_text("Theme: Dark")
        await page.keyboard.press("Enter")

        await playwright_async.expect(dialog).to_be_visible()
        await playwright_async.expect(dialog.get_by_role("status")).to_have_text(
            "Theme is now Dark."
        )
        await playwright_async.expect(page.locator("html")).to_have_attribute("data-theme", "dark")
        await playwright_async.expect(dark).to_contain_text("Current setting")
        await playwright_async.expect(device).not_to_contain_text("Current setting")
        await playwright_async.expect(light).not_to_contain_text("Current setting")
    finally:
        await page.context.close()


async def test_scan_mode_choice_is_a_radio_group_that_keeps_other_params(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Switching scan type must not lose a pre-filled rescan URL."""
    base, _scan_id = live_server
    page = await new_page()
    await page.goto(
        f"{base}/app/scans/new?url=https%3A%2F%2Fexample.com%2F",
        wait_until="networkidle",
    )
    public = page.get_by_role("tab", name="Public website", exact=True)
    login = page.get_by_role(
        "tab", name="Site with a sign-in or two-step sign-in (2FA)", exact=True
    )
    await playwright_async.expect(public).to_have_attribute("aria-selected", "true")

    await login.click()
    await playwright_async.expect(login).to_have_attribute("aria-selected", "true")
    assert "mode=login" in page.url
    assert "url=https%3A%2F%2Fexample.com%2F" in page.url
    # The address survives the switch inside the form as well.
    await playwright_async.expect(
        page.get_by_role("textbox", name="Website address to scan after you sign in")
    ).to_have_value("https://example.com/")

    await public.click()
    await playwright_async.expect(public).to_have_attribute("aria-selected", "true")
    assert "mode=" not in page.url
    assert "url=https%3A%2F%2Fexample.com%2F" in page.url


async def test_tracking_coverage_table_filters_and_sorts(
    live_server: tuple[str, int],
    new_page: Any,
    choose_filter: Any,
) -> None:
    """The coverage matrix can be narrowed and reordered, and says so.

    The tracker is one table with a Section filter: "Checked now" (what
    Axcess checks, with a second "Kind of check" group), "Not checked yet"
    (the manual-only long tail), and "AI reviews" (the roadmap). "Manual
    only" is therefore a section, not one of the kinds of check — filtering the
    covered rows by it would always be empty. Expectations are derived from
    /api/tracking so this cannot drift again when a criterion changes method.
    """
    base, _scan_id = live_server
    page = await new_page()
    tracking = await (await page.request.get(f"{base}/api/tracking")).json()
    criteria = tracking["coverage"]["criteria"]
    covered = [c for c in criteria if c["method"] != "manual"]
    manual = [c for c in criteria if c["method"] == "manual"]
    assert covered and manual, "fixture needs both covered and manual criteria"
    labels = tracking["coverage"]["method_labels"]

    await page.goto(f"{base}/app/tracking", wait_until="networkidle")
    matrix = page.get_by_role(
        "table",
        name=(
            "What Axcess checks for each WCAG 2.2 Level A and AA criterion, and planned AI reviews"
        ),
    )
    await choose_filter(page, "Section", "current")

    # Narrowing to one method leaves only that method's rows.
    await choose_filter(page, "Kind of check", "automated")
    await playwright_async.expect(page).to_have_url(re.compile(r"method=automated"))
    status_cells = matrix.locator("tbody tr td:nth-child(5)")
    shown_labels = set(await all_pages_text(page, status_cells, "Criteria"))
    assert shown_labels == {labels["automated"]}, shown_labels

    await choose_filter(page, "Kind of check", "")
    sc_cells = matrix.locator("tbody tr th[scope='row']")
    # Ten rows a page; the pages together hold every covered criterion.
    await playwright_async.expect(sc_cells).to_have_count(min(len(covered), 10))
    assert len(await all_pages_text(page, sc_cells, "Criteria")) == len(covered)

    # Success criteria sort as numbers: 1.4.4 before 1.4.10.
    sc_header = matrix.get_by_role("columnheader", name="Number")
    await playwright_async.expect(sc_header).to_have_attribute("aria-sort", "ascending")
    ascending = await all_pages_text(page, sc_cells, "Criteria")
    assert ascending == sorted(ascending, key=lambda sc: tuple(int(part) for part in sc.split(".")))

    await sc_header.get_by_role("button").click()
    await playwright_async.expect(sc_header).to_have_attribute("aria-sort", "descending")
    descending = await all_pages_text(page, sc_cells, "Criteria")
    assert descending == list(reversed(ascending))

    # The manual-only long tail is its own group, and it is the rest of
    # the criteria — the two groups together account for all of them.
    await choose_filter(page, "Section", "future")
    assert len(await all_pages_text(page, sc_cells, "Criteria")) == len(manual)


async def test_tracking_page_stays_clean_while_filtered(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """The new filter and sort controls must hold the AAA bar too."""
    base, _scan_id = live_server
    await _axe_clean(
        new_page, base, "/app/tracking?view=current&method=ai-assisted&sort=method&dir=desc"
    )


async def test_login_scan_is_visible_and_explains_login_before_crawl(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Loopback Axcess exposes the direct headed-browser login workflow."""
    base, _scan_id = live_server
    page = await new_page(viewport={"width": 320, "height": 800})
    await page.route(
        "**/api/capabilities/alfa",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body='{"available":true,"reason":null}',
        ),
    )
    await page.route(
        "**/api/capabilities/local-analysis",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=(
                '{"ocr":{"available":true,"engine":"Tesseract 5",'
                '"language":"eng","bundled_in_desktop":true},'
                '"ollama":{"reachable":true},'
                '"vision":{"available":true,"model":"qwen3-vl:2b-instruct",'
                '"installed_size_bytes":1900000000,"reason":null},'
                '"semantic":{"available":false,"models":[],"ready_models":[],'
                '"missing_models":[],"checks_per_page":0,"reason":"Not configured"}}'
            ),
        ),
    )
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    login_tab = page.get_by_role(
        "tab", name="Site with a sign-in or two-step sign-in (2FA)", exact=True
    )
    await playwright_async.expect(login_tab).to_be_visible()
    await login_tab.click()
    await playwright_async.expect(login_tab).to_have_attribute("aria-selected", "true")
    assert "mode=login" in page.url
    await playwright_async.expect(
        page.get_by_role("heading", name="New scan", exact=True)
    ).to_be_visible()
    await playwright_async.expect(
        page.get_by_role("textbox", name="Website address to scan after you sign in")
    ).to_be_visible()
    # Authorization sits with the URL, before any setting.
    await playwright_async.expect(
        page.get_by_role("checkbox", name=re.compile(r"^The site owner allows this scan"))
    ).to_be_visible()
    # Every setting the public form has, nothing pinned (2026-11-16): no
    # note about fixed settings, and the switches it used to leave out are
    # there, off by default.
    await _open_scan_groups(page)
    await playwright_async.expect(
        page.get_by_role("note").filter(has_text="Sign-in scans always work this way")
    ).to_have_count(0)
    for name in (r"^Follow links to subdomains", r"^Fast scan"):
        await playwright_async.expect(
            page.get_by_role("switch", name=re.compile(name))
        ).not_to_be_checked()
    # A disabled switch is a dependency, never a sign-in rule: the vision
    # model waits for image text reading, which a sign-in scan starts with
    # off, and the AI review waits for a local model, as in a public scan.
    await playwright_async.expect(
        page.get_by_role(
            "switch", name=re.compile(r"^Compare image text with alt text"), disabled=True
        )
    ).to_have_count(1)
    disabled = page.get_by_role("switch", disabled=True)
    for switch in await disabled.all():
        name = await switch.evaluate("el => el.closest('label').innerText")
        assert name.startswith(("Compare image text with alt text", "AI review of wording")), name
    dom_discovery = page.get_by_role("switch", name=re.compile(r"^Open menus, tabs"))
    await playwright_async.expect(dom_discovery).to_be_checked()

    workers = page.get_by_role("spinbutton", name="Pages at once (workers)")
    await playwright_async.expect(workers).to_be_enabled()
    await playwright_async.expect(workers).to_have_value("4")
    await playwright_async.expect(workers).to_have_attribute("max", "8")
    await workers.fill("8")
    await playwright_async.expect(workers).to_have_value("8")

    both_engines = page.get_by_role("radio", name="Both", exact=True)
    axe_only = page.get_by_role("radio", name="axe", exact=True)
    alfa_only = page.get_by_role("radio", name="Alfa", exact=True)
    await playwright_async.expect(both_engines).to_be_enabled()
    await playwright_async.expect(axe_only).to_be_checked()
    await both_engines.check()
    await playwright_async.expect(both_engines).to_be_checked()
    await alfa_only.check()
    await playwright_async.expect(alfa_only).to_be_checked()
    # Since 2026-11-23 Alfa checks the crawler's own tab, so it sees the page
    # states Click-Through opens, and choosing it no longer turns
    # Click-Through off (ChecksGroup's rationale; "make Alfa the same logic
    # as axe"). This test still expected the old behaviour.
    await playwright_async.expect(dom_discovery).to_be_checked()
    await playwright_async.expect(dom_discovery).to_be_enabled()

    use_ocr = page.get_by_role("switch", name=re.compile(r"^Read text inside images"))
    use_vlm = page.get_by_role("switch", name=re.compile(r"^Compare image text with alt text"))
    await playwright_async.expect(use_ocr).to_be_enabled()
    await playwright_async.expect(use_ocr).not_to_be_checked()
    await playwright_async.expect(use_vlm).to_be_disabled()
    await use_ocr.check()
    await playwright_async.expect(use_vlm).to_be_enabled()
    await use_vlm.check()
    # The no-downloads promise moved into the summary rail.
    await playwright_async.expect(
        page.get_by_text(re.compile(r"Uses only AI models already on this computer"))
    ).to_be_visible()
    await playwright_async.expect(
        page.get_by_role("checkbox", name=re.compile(r"^Save images from signed-in pages"))
    ).to_be_visible()
    await playwright_async.expect(
        page.get_by_role("button", name="Open browser to sign in")
    ).to_be_visible()
    await playwright_async.expect(
        page.get_by_role("textbox", name="Website address", exact=True)
    ).to_have_count(0)
    assert await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


async def test_skip_link_reachable_by_tab(live_server: tuple[str, int], new_page: Any) -> None:
    """The SPA's skip-link must be the first Tab stop and point at #main."""
    base, _ = live_server
    page = await new_page()
    await page.goto(f"{base}/app/scans", wait_until="networkidle")
    await page.keyboard.press("Tab")
    href = await page.evaluate(
        "() => document.activeElement && document.activeElement.getAttribute('href')"
    )
    assert href == "#main"


@pytest.mark.parametrize("login", [False, True])
async def test_search_settings_keyboard_and_axe(
    live_server: tuple[str, int],
    login: bool,
    new_page: Any,
    choose_option: Any,
) -> None:
    base, _ = live_server
    page = await new_page()
    await page.goto(f"{base}/app/scans/new", wait_until="networkidle")
    if login:
        login_tab = page.get_by_role(
            "tab", name="Site with a sign-in or two-step sign-in (2FA)", exact=True
        )
        await login_tab.focus()
        await page.keyboard.press("Enter")
        await page.wait_for_url("**mode=login**")
        # The URL changes before the router's transition re-keys the form
        # for the new mode; wait for that render, or the controls below can
        # be filled in the public form just before it is replaced.
        await playwright_async.expect(login_tab).to_have_attribute("aria-selected", "true")
    # Search discovery lives in the Pages to scan group.
    await page.get_by_role("button", name="Pages to scan", exact=True).click()
    toggle = page.get_by_role("checkbox", name=re.compile("^Use a search box to find more pages"))
    await toggle.focus()
    await playwright_async.expect(toggle).to_be_focused()
    await page.keyboard.press("Space")
    await playwright_async.expect(toggle).to_be_checked()
    await page.get_by_label("Field 1 label", exact=True).fill("Search reports")
    value = page.get_by_label("Field 1 value", exact=True)
    await value.focus()
    await page.keyboard.type("sample")
    await playwright_async.expect(value).to_have_value("sample")
    for label in ("Press a search button", "Open more pages of results"):
        await page.get_by_role("checkbox", name=re.compile("^" + label)).focus()
        await page.keyboard.press("Space")
    await page.get_by_role("button", name="Add search field", exact=True).click()
    await page.get_by_label("Field 2 label", exact=True).fill("Category")
    await choose_option(page, "Field 2 type", "select")
    await page.get_by_label("Field 2 value", exact=True).fill("All reports")
    await page.get_by_role(
        "checkbox", name=re.compile("^I allow Axcess to type these searches")
    ).check()
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)


async def test_a_form_error_occurrence_shows_its_form_before_and_after_the_press(
    live_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    new_page: Any,
) -> None:
    """The form error check's occurrence shows both pictures, each named in words.

    "Before" and "After" are text above each picture, not told by position or
    colour, and each picture's alt text says which it is (migration 0035).
    """
    base, scan_id = live_server
    db_path, blob_dir, _ = seeded_db
    page_id, before_hash, after_hash = add_form_error_finding(db_path, blob_dir, scan_id)
    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        await page.goto(
            f"{base}/app/scans/{scan_id}/issues/{FORM_ERROR_ISSUE_KEY}/pages/{page_id}/screenshots",
            wait_until="networkidle",
        )
        before = page.get_by_role("img", name=re.compile(r"^Occurrence 1 on .+: the form before"))
        after = page.get_by_role(
            "img", name=re.compile(r"^Occurrence 1 on .+: the form after its button was pressed")
        )
        await playwright_async.expect(before).to_be_visible()
        await playwright_async.expect(after).to_be_visible()
        assert before_hash in (await before.get_attribute("src") or "")
        assert after_hash in (await after.get_attribute("src") or "")
        # Both load: the image route serves the before picture too.
        for image in (before, after):
            assert await image.evaluate("img => img.complete && img.naturalWidth > 0")
        figure = page.locator("figure").first
        await playwright_async.expect(figure).to_contain_text("Before")
        await playwright_async.expect(figure).to_contain_text("After")
        # In reading order: Before, its picture, After, its picture.
        before_box, after_box = await before.bounding_box(), await after.bounding_box()
        assert before_box and after_box and before_box["y"] < after_box["y"]
        await playwright_async.expect(figure).to_contain_text("stopped the form from being sent")
        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)
    finally:
        await page.context.close()


async def test_instance_screenshots_describe_the_outline_and_pass_axe(
    live_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    new_page: Any,
) -> None:
    """An issue's screenshots page says what the marker is, in text and alt text.

    The marker is drawn into the stored PNG, so the caption and alt text are
    the only way a reader who cannot see the image learns what it marks.
    """
    base, scan_id = live_server
    db_path, blob_dir, _ = seeded_db
    page_id = add_screenshot_finding(db_path, blob_dir, scan_id)
    page = await new_page()
    try:
        await page.goto(
            f"{base}/app/scans/{scan_id}/issues/{SCREENSHOT_ISSUE_KEY}/pages/{page_id}/screenshots",
            wait_until="networkidle",
        )
        await playwright_async.expect(
            page.get_by_text(re.compile(r"^Occurrence 1 of \d+\."))
        ).to_have_text(re.compile(r"The outline marks where it was found\.$"))
        await playwright_async.expect(
            page.get_by_role(
                "img",
                name=re.compile(r"^Occurrence 1 on .+\. An outline marks where it was found\.$"),
            )
        ).to_be_visible()
        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)
    finally:
        await page.context.close()


@pytest.mark.parametrize("width", [1280, 320])
async def test_landmark_guidance_gives_mac_and_windows_steps(
    live_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    new_page: Any,
    width: int,
) -> None:
    """A landmark issue's guidance shows numbered VoiceOver and NVDA steps.

    Both computers' steps are visible at once, each under its own heading as
    a numbered list, keys spelled out; the dialog passes axe and, at 320 px,
    nothing in it scrolls sideways (SC 1.4.10).
    """
    base, scan_id = live_server
    db_path, _, _ = seeded_db
    add_landmark_finding(db_path, scan_id)
    page = await new_page(viewport={"width": width, "height": 900})
    await page.goto(
        f"{base}/app/scans/{scan_id}/issues/{LANDMARK_ISSUE_KEY.replace(':', '%3A')}",
        wait_until="networkidle",
    )
    # Keyboard only: Tab to the guidance button and open it with Enter.
    guidance = page.get_by_role("button", name="Issue guidance", exact=True)
    await guidance.focus()
    await page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog", name="Issue guidance")
    await playwright_async.expect(dialog).to_be_visible()
    await playwright_async.expect(
        dialog.get_by_role("heading", name="Check the landmarks with a screen reader")
    ).to_be_visible()
    mac = dialog.get_by_role("region", name="Mac, with VoiceOver")
    windows = dialog.get_by_role("region", name="Windows, with NVDA")
    await playwright_async.expect(mac.get_by_role("listitem")).to_have_count(5)
    await playwright_async.expect(windows.get_by_role("listitem")).to_have_count(5)
    await playwright_async.expect(mac.get_by_role("listitem").first).to_contain_text(
        "Turn VoiceOver on: press Command + F5."
    )
    await playwright_async.expect(mac.get_by_role("listitem").nth(2)).to_contain_text(
        'Press Right Arrow until you hear "Landmarks".'
    )
    await playwright_async.expect(windows.get_by_role("listitem").nth(1)).to_contain_text(
        "press NVDA key + F7"
    )
    await playwright_async.expect(
        windows.get_by_role(
            "link", name=re.compile(r"^Get NVDA from NV Access\s*, opens in a new tab$")
        )
    ).to_have_attribute("href", "https://www.nvaccess.org/download/")
    # No raw {Key} markup reaches the screen.
    assert "{" not in await dialog.inner_text()
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)
    if width == 320:
        overflow = await dialog.evaluate(
            "el => [...el.querySelectorAll('section')].filter("
            "s => s.scrollWidth > s.clientWidth + 1).length"
        )
        assert overflow == 0
    # The open guidance is in the address (plan step 11): that address
    # opens it, and closing it takes it out.
    assert re.search(r"[?&]guidance=open(&|$)", page.url), page.url
    await page.keyboard.press("Escape")
    await playwright_async.expect(guidance).to_be_focused()
    assert "guidance=open" not in page.url
    if width == 1280:
        await page.goto(
            f"{base}/app/scans/{scan_id}/issues/"
            f"{LANDMARK_ISSUE_KEY.replace(':', '%3A')}?guidance=open",
            wait_until="networkidle",
        )
        await playwright_async.expect(dialog).to_be_visible()


async def test_pages_visited_list_says_which_pages_failed_and_passes_axe(
    live_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    new_page: Any,
) -> None:
    """The summary's "Pages visited" leads, by keyboard, to every page and how it loaded.

    A page that could not be loaded says so in words and reads "Not checked",
    never "0", so a gap in coverage is not mistaken for a clean page.
    """
    base, scan_id = live_server
    db_path, blob_dir, _ = seeded_db
    add_screenshot_finding(db_path, blob_dir, scan_id)
    with sqlite3.connect(db_path) as conn:
        conn.executemany(
            "INSERT INTO pages (scan_id, url_normalized, status_code, title, render_mode) "
            "VALUES (?, ?, ?, NULL, 'static')",
            [
                (scan_id, "http://example.com/down", None),
                (scan_id, "http://example.com/gone", 404),
            ],
        )
        conn.execute("UPDATE scans SET page_count = 4, error_count = 1 WHERE id = ?", (scan_id,))
    page = await new_page()
    try:
        await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
        link = page.get_by_role("link", name="List the pages visited", exact=True)
        await link.focus()
        await page.keyboard.press("Enter")
        await page.wait_for_url(f"**/app/scans/{scan_id}/pages")
        await playwright_async.expect(
            page.get_by_role("heading", name="Pages visited", level=1)
        ).to_be_visible()
        await playwright_async.expect(
            page.get_by_text("4 pages · 1 could not be loaded · 1 answered with an error")
        ).to_be_visible()

        table = page.get_by_role("table", name=re.compile(r"^Pages visited by report"))
        rows = table.locator("tbody tr")
        await playwright_async.expect(rows).to_have_count(4)
        # Problems first: the page that could not be loaded, then the 404.
        down = rows.nth(0)
        await playwright_async.expect(down.get_by_role("rowheader")).to_contain_text(
            "http://example.com/down"
        )
        await playwright_async.expect(down).to_contain_text("Could not be loaded")
        await playwright_async.expect(down.get_by_text("Not checked")).to_have_count(3)
        await playwright_async.expect(rows.nth(1)).to_contain_text("Page not found (HTTP 404)")
        await playwright_async.expect(
            page.get_by_text("Sorted by Page load result, problems first.")
        ).to_be_visible()
        await playwright_async.expect(
            down.get_by_role("link", name="Page details for http://example.com/down")
        ).to_have_attribute("href", re.compile(rf"/app/scans/{scan_id}/pages/\d+\?origin="))

        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)

        # Sorting works by keyboard, and the line under the bar says so.
        # Found by its column, not its name: the name gains the sort chip.
        header = table.get_by_role("columnheader", name=re.compile(r"^Issue occurrences"))
        sort = header.get_by_role("button")
        await sort.focus()
        await page.keyboard.press("Enter")
        await playwright_async.expect(
            page.get_by_text("Sorted by Issue occurrences, highest first.")
        ).to_be_visible()
        await playwright_async.expect(sort).to_be_focused()
        await playwright_async.expect(rows.nth(0).get_by_role("rowheader")).to_contain_text("Home")
    finally:
        await page.context.close()


async def test_pages_visited_list_fits_a_phone_screen(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """At 320 px only the table's own region scrolls sideways (SC 1.4.10 Reflow)."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 320, "height": 800})
    try:
        await page.goto(f"{base}/app/scans/{scan_id}/pages", wait_until="networkidle")
        await page.wait_for_selector("main#main h1", timeout=5000)
        widths = await page.evaluate(
            """() => ({
                client: document.documentElement.clientWidth,
                body: document.body.scrollWidth,
            })"""
        )
        assert widths["body"] <= widths["client"], widths
    finally:
        await page.context.close()


async def test_how_this_scan_ran_is_a_closed_row_with_coverage_and_note(
    seeded_db: tuple[Path, Path, int],
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """ "How this scan ran" sits with the report's other notes on every
    report, says on the closed row how the scan ended, opens by keyboard,
    and lists the coverage facts and Axcess's own note when there is one."""
    from audit.web.server import tab_fallback_note

    base, scan_id = live_server
    note = tab_fallback_note(4)
    with sqlite3.connect(seeded_db[0]) as conn:
        conn.execute("UPDATE scans SET scan_note = ? WHERE id = ?", (note, scan_id))
    page = await new_page()
    try:
        await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
        row = page.get_by_role("button", name=re.compile(r"^How this scan ran"))
        await playwright_async.expect(row).to_have_attribute("aria-expanded", "false")
        await row.focus()
        await page.keyboard.press("Enter")
        panel = page.locator("#report-scan-note-panel")
        for term in ("How it ended", "Pages found", "Pages visited", "Maximum pages"):
            await playwright_async.expect(panel.get_by_text(term, exact=True)).to_be_visible()
        await playwright_async.expect(panel.get_by_text(note)).to_be_visible()
        # Pages found but not visited, by reason. A report from before they
        # were counted says so, never zero.
        unvisited = panel.get_by_role("term").filter(
            has_text=re.compile(r"^Found but not visited$")
        )
        value = unvisited.locator("xpath=following-sibling::dd")
        await playwright_async.expect(value).to_have_text(": Not recorded")
        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)
        with sqlite3.connect(seeded_db[0]) as conn:
            conn.execute(
                "UPDATE scans SET unvisited_page_limit = 9, unvisited_depth_limit = 1, "
                "unvisited_blocked = 2, unvisited_stopped = 0 WHERE id = ?",
                (scan_id,),
            )
        await page.reload(wait_until="networkidle")
        await page.get_by_role("button", name=re.compile(r"^How this scan ran")).click()
        await playwright_async.expect(value).to_have_text(
            ": 12 pages: 9 over the page limit, 1 beyond the link depth, "
            "2 blocked by robots.txt or by links a scan never follows, such as Sign out"
        )
        # One reason carries the total itself.
        with sqlite3.connect(seeded_db[0]) as conn:
            conn.execute(
                "UPDATE scans SET unvisited_depth_limit = 0, unvisited_blocked = 0 WHERE id = ?",
                (scan_id,),
            )
        await page.reload(wait_until="networkidle")
        await page.get_by_role("button", name=re.compile(r"^How this scan ran")).click()
        await playwright_async.expect(value).to_have_text(": 9 over the page limit")
        # Every page found was visited: the row says nothing, so it is not shown.
        with sqlite3.connect(seeded_db[0]) as conn:
            conn.execute(
                "UPDATE scans SET unvisited_page_limit = 0, unvisited_depth_limit = 0, "
                "unvisited_blocked = 0 WHERE id = ?",
                (scan_id,),
            )
        await page.reload(wait_until="networkidle")
        await page.get_by_role("button", name=re.compile(r"^How this scan ran")).click()
        await playwright_async.expect(panel.get_by_text("How it ended", exact=True)).to_be_visible()
        await playwright_async.expect(unvisited).to_have_count(0)
    finally:
        await page.context.close()
