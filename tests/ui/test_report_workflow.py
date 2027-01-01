"""Keyboard and accessibility coverage for report review and comparison."""

from __future__ import annotations

import asyncio
import re
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import pytest

from ._seed_evidence import SCREENSHOT_ISSUE_KEY, add_screenshot_finding
from .conftest import ALL_HOW_SURE
from .test_accessibility_axe import _render_violations, _run_axe

# One browser per module (tests/ui/conftest.py), so the tests run on the
# module's event loop. Each ``new_page`` call still opens its own context.
pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]
playwright_async = pytest.importorskip("playwright.async_api")


@pytest.mark.parametrize("width", [1280, 320])
async def test_report_links_and_review_lanes(
    live_server: tuple[str, int],
    width: int,
    new_page: Any,
    choose_filter: Any,
) -> None:
    base, scan_id = live_server
    page = await new_page(viewport={"width": width, "height": 900})
    response = await page.request.get(f"{base}/api/scans/{scan_id}/issues")
    payload = await response.json()
    template = payload["rows"][0]
    rows = [
        {
            **template,
            "issue_key": lane,
            "title": title,
            "review_lane": lane,
            "conformance": "A",
        }
        for lane, title in [
            ("likely_barrier", "Named control failure"),
            ("expert_review", "Contrast calculation needs review"),
            ("informational", "Decorative image note"),
        ]
    ]
    payload.update(rows=rows, total_unfiltered=3)

    async def issues(route: Any) -> None:
        await asyncio.sleep(0.05)
        await route.fulfill(json=payload)

    await page.route(f"**/api/scans/{scan_id}/issues*", issues)
    # The report's own URL used to be its Overview tab. It opens on the
    # issue table now, so old links land there instead of breaking.
    await page.goto(f"{base}/app/scans/{scan_id}", wait_until="networkidle")
    await page.wait_for_url(f"**/app/scans/{scan_id}/issues")
    crumb = page.get_by_role("navigation", name="Breadcrumb").filter(visible=True)
    # On a phone the trail is only the step up, a back link named "Back to
    # Reports" (ReportCrumb's compact form); on a wider screen, "Reports".
    reports = crumb.get_by_role(
        "link", name="Back to Reports" if width < 640 else "Reports", exact=True
    )
    await reports.focus()
    assert await reports.evaluate("el => getComputedStyle(el).textDecorationLine") == "underline"
    assert await reports.evaluate("el => el.getBoundingClientRect().height") >= 44
    assert await reports.evaluate("el => getComputedStyle(el).boxShadow") != "none"
    await page.keyboard.press("Enter")
    await page.wait_for_url("**/app/scans")
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    issues = page.get_by_role("table", name="Accessibility issue types")
    # The table opens on every issue type (2026-11-13). What Not sure and For
    # information mean opens from the "?" beside the How sure header
    # (2026-11-16), not from a note over the rows.
    await playwright_async.expect(
        issues.get_by_role("rowheader").get_by_role("link", name="Named control failure")
    ).to_be_visible()
    await playwright_async.expect(issues.locator("tbody tr")).to_have_count(3)
    await playwright_async.expect(page.get_by_role("note", name="Issue types shown")).to_have_count(
        0
    )
    await playwright_async.expect(
        issues.get_by_role("button", name="What does \u201cHow sure\u201d mean?", exact=True)
    ).to_be_visible()
    assert await page.evaluate("document.body.scrollWidth <= innerWidth")
    # Every issue group is a row of one table, whatever lane it is in.
    # Scoped to the row header: the count link in the same row also
    # names the issue, because a link's purpose has to be clear from
    # its own name (SC 2.4.9).
    for title in (
        "Named control failure",
        "Contrast calculation needs review",
        "Decorative image note",
    ):
        await playwright_async.expect(
            issues.get_by_role("rowheader").get_by_role("link", name=title, exact=False)
        ).to_be_visible()
    search = page.get_by_label("Search issues")
    await search.focus()
    await page.keyboard.type("Contrast")
    await playwright_async.expect(search).to_have_value("Contrast")
    await playwright_async.expect(
        issues.get_by_role("rowheader").get_by_role(
            "link", name="Contrast calculation needs review", exact=False
        )
    ).to_be_visible()
    await playwright_async.expect(search).to_be_focused()
    await page.wait_for_url("**q=Contrast*")
    await playwright_async.expect(issues.locator("tbody tr")).to_have_count(1)
    # A pending search must preserve a filter changed during its debounce,
    # and the filter must not drop the term still sitting in the box.
    await search.fill("Decorative")
    await choose_filter(page, "Level", "A")
    await page.wait_for_url("**q=Decorative*")
    await playwright_async.expect(
        issues.get_by_role("rowheader").get_by_role(
            "link", name="Decorative image note", exact=False
        )
    ).to_be_visible()
    url_params = parse_qs(urlparse(page.url).query)
    assert url_params["q"] == ["Decorative"]
    assert url_params["conformance"] == ["A"]
    # Level is a checkbox group: a second level joins the first rather than
    # replacing it, and both are kept in the URL and written out.
    filter_button = page.get_by_role("button", name=re.compile(r"^Filter\b")).and_(
        page.locator("[aria-controls][aria-expanded]")
    )
    await filter_button.click()
    await (
        page.get_by_role("group", name="Level", exact=True)
        .get_by_role("checkbox", name=re.compile(r"^Level AA\b"))
        .click()
    )
    await page.wait_for_url(re.compile(r"[?&]conformance=A(%2C|,)AA(&|$)"))
    await page.keyboard.press("Escape")
    await playwright_async.expect(page.locator("p").filter(has_text="Filtered by")).to_contain_text(
        "Level: Level A, Level AA"
    )
    # "How sure" filters on the review lane the How sure column shows. It is
    # a URL parameter like the others, so it narrows the table to the
    # one lane, reads the way the cells do, and clears with the rest.
    await page.get_by_role("button", name="Clear filters").click()
    await page.wait_for_url(re.compile(r"/issues$"))
    await choose_filter(page, "How sure", "expert_review")
    await page.wait_for_url("**type=expert_review*")
    await playwright_async.expect(
        issues.get_by_role("rowheader").get_by_role(
            "link", name="Contrast calculation needs review", exact=False
        )
    ).to_be_visible()
    for hidden in ("Named control failure", "Decorative image note"):
        await playwright_async.expect(
            issues.get_by_role("rowheader").get_by_role("link", name=hidden, exact=False)
        ).to_have_count(0)
    type_cells = issues.locator("tbody tr > td:nth-child(2)")
    assert set(await type_cells.all_inner_texts()) == {"Not sure"}
    assert "conformance" not in parse_qs(urlparse(page.url).query)
    assert await page.evaluate("document.body.scrollWidth <= innerWidth")
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)


def _snapshot(scan_id: int, key: str, occurrences: int) -> dict[str, Any]:
    return {
        "occurrences": occurrences,
        "issue_occurrences": occurrences,
        "pages": 1,
        "statuses": {"new": occurrences},
        "outcomes": {},
        "issues": [{"label": key, "url": f"/app/scans/{scan_id}/issues/{quote(key, safe='')}"}],
        "evidence": [],
    }


def _comparison(scan_id: int) -> dict[str, Any]:
    """Twelve compared groups: one new, one resolved, ten remaining (two pages)."""
    rows = [
        {
            "key": "alfa:r69",
            "pipeline": "alfa",
            "title": "Text contrast",
            "category": "changed",
            "change": "new",
            "wcag_sc": "1.4.3",
            "wcag_name": "Contrast (Minimum)",
            "conformance": "AA",
            "before": None,
            "after": _snapshot(scan_id, "alfa:r69:failed", 7),
            "limitations": [],
        },
        {
            "key": "axe:image-alt",
            "pipeline": "axe",
            "title": "Images must have alternative text",
            "category": "no_longer_detected",
            "change": "resolved",
            "wcag_sc": "1.1.1",
            "wcag_name": "Non-text Content",
            "conformance": "A",
            "before": _snapshot(99, "axe:image-alt", 3),
            "after": None,
            "limitations": [],
        },
    ]
    for i in range(10):
        rows.append(
            {
                "key": f"axe:rule-{i}",
                "pipeline": "axe",
                "title": f"Remaining rule {i}",
                "category": "still_detected",
                "change": "remaining",
                "wcag_sc": None,
                "wcag_name": None,
                "conformance": "BP",
                "before": _snapshot(99, f"axe:rule-{i}", i + 1),
                "after": _snapshot(scan_id, f"axe:rule-{i}", i + 1),
                "limitations": [],
            }
        )
    return {
        "current": {"id": scan_id, "seed_url": "http://example.com/", "started_at": "2026-09-02"},
        "baseline": {"id": 99, "seed_url": "http://example.com/", "started_at": "2026-09-01"},
        "counts": {
            "new": 1,
            "still_detected": 10,
            "changed": 0,
            "no_longer_detected": 1,
            "cannot_compare": 0,
        },
        "changes": {"new": 1, "resolved": 1, "remaining": 10},
        "before_totals": {"groups": 11, "occurrences": 58},
        "after_totals": {"groups": 11, "occurrences": 62},
        "pipeline_counts": {"alfa": 1, "axe": 11},
        "coverage": [
            {
                "pipeline": "axe",
                "before": {"state": "complete", "checked": 5, "total": 5},
                "after": {"state": "complete", "checked": 5, "total": 5},
            },
            {
                "pipeline": "keyboard",
                "before": {"state": "unknown", "checked": 3, "total": 5},
                "after": {"state": "unknown", "checked": 5, "total": 5},
            },
        ],
        "settings_changed": ["form_send_empty_forms", "interaction_sends"],
        "limitations": ["Historical report coverage is incomplete."],
        "notes": [
            {
                "text": "Errors were recorded while crawling or checking pages.",
                "scans": [scan_id],
                "differs": True,
            },
            {
                "text": "Historical report coverage is incomplete.",
                "scans": [99, scan_id],
                "differs": False,
            },
        ],
        "rows": rows,
        "total": 12,
        "page": 1,
        "page_size": 500,
    }


def _history(scan_id: int) -> dict[str, Any]:
    return {
        "site_url": "http://example.com/",
        "total": 3,
        "scans": [
            {
                "id": 98,
                "started_at": "2026-08-20 12:00:00",
                "finished_at": None,
                "groups": 14,
                "occurrences": 90,
            },
            {
                "id": 99,
                "started_at": "2026-09-01 12:00:00",
                "finished_at": None,
                "groups": 11,
                "occurrences": 58,
            },
            {
                "id": scan_id,
                "started_at": "2026-09-02 12:00:00",
                "finished_at": None,
                "groups": 11,
                "occurrences": 62,
            },
        ],
    }


def _page_evidence(scan_id: int) -> dict[str, Any]:
    return {
        "page": {
            "id": 1,
            "scan_id": scan_id,
            "url_normalized": "http://example.com/",
            "title": "Home",
            "status_code": 200,
            "render_mode": "playwright",
            "fetched_at": None,
        },
        "image_occurrences": [],
        "a11y_findings": [
            {
                "id": 77,
                "pipeline": "alfa",
                "rule_id": "r69",
                "wcag_sc": "1.4.3",
                "help": "Text contrast",
                "status": "new",
                "engine_outcome": "cant_tell",
                "screenshot_hash": None,
                "target_selector": "/html/body/p[1]/text()[1]",
                "target_display": "Text in the first paragraph: “Read more”",
                "failure_summary": (
                    "Alfa could not calculate contrast because background sizing is unsupported."
                ),
                "manual_review_hint": (
                    "Measure the text against the background at the text location."
                ),
                "engine_evidence_status": "recovered",
                "revealed_by": None,
            }
        ],
    }


@pytest.mark.parametrize("width", [1280, 320])
async def test_compare_scans_keyboard_filters_trend_and_axe(
    live_server: tuple[str, int], width: int, new_page: Any, choose_filter: Any
) -> None:
    """Every control on Compare reports works from the keyboard alone."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": width, "height": 900})
    requests: list[dict[str, list[str]]] = []

    async def comparison(route: Any) -> None:
        requests.append(parse_qs(urlparse(route.request.url).query))
        await asyncio.sleep(0.05)
        await route.fulfill(json=_comparison(scan_id))

    await page.route(f"**/api/scans/{scan_id}/comparison*", comparison)
    await page.route(
        f"**/api/scans/{scan_id}/history", lambda route: route.fulfill(json=_history(scan_id))
    )
    await page.goto(f"{base}/app/scans/{scan_id}/compare/changes", wait_until="networkidle")
    await playwright_async.expect(
        page.get_by_role("heading", name="What changed", exact=True)
    ).to_be_visible()
    await playwright_async.expect(
        page.get_by_role("navigation", name="Report views").get_by_role(
            "link", name="Compare reports"
        )
    ).to_have_attribute("aria-current", "page")
    # One request for every group: the page sorts, filters and pages them.
    assert requests[-1]["page_size"] == ["500"]
    status = page.get_by_role("status").filter(has_text=re.compile(r"issue types? shown"))
    await playwright_async.expect(status).to_contain_text("12 of 12 issue types shown")

    # A number is a filter, and says so by its pressed state. It is the
    # table's Change filter too, written out under the table's bar.
    cards = page.get_by_role("group", name="Filter the table by change")
    new_card = cards.get_by_role("button", name=re.compile(r"^New"))
    await new_card.focus()
    await page.keyboard.press("Enter")
    await playwright_async.expect(new_card).to_have_attribute("aria-pressed", "true")
    await playwright_async.expect(status).to_contain_text("1 of 12 issue types shown")
    await playwright_async.expect(page.get_by_text("Filtered by Change: New")).to_be_visible()
    await page.keyboard.press("Enter")
    await playwright_async.expect(new_card).to_have_attribute("aria-pressed", "false")
    await playwright_async.expect(status).to_contain_text("12 of 12 issue types shown")

    # The table's Filter menu from the keyboard: Enter opens it, Tab reaches
    # the Change checkboxes, Space checks the focused one at once (the card
    # follows), and Escape closes it back on its button.
    filter_button = page.get_by_role("button", name=re.compile(r"^Filter\b"))
    await filter_button.focus()
    await page.keyboard.press("Enter")
    await playwright_async.expect(filter_button).to_have_attribute("aria-expanded", "true")
    change_boxes = page.get_by_role("group", name="Change", exact=True)
    new_box = change_boxes.get_by_role("checkbox", name=re.compile(r"^New\b"))
    await page.keyboard.press("Tab")
    await playwright_async.expect(new_box).to_be_focused()
    await page.keyboard.press("Space")
    await playwright_async.expect(new_box).to_be_checked()
    await playwright_async.expect(status).to_contain_text("1 of 12 issue types shown")
    await playwright_async.expect(new_card).to_have_attribute("aria-pressed", "true")
    await page.keyboard.press("Escape")
    await playwright_async.expect(filter_button).to_be_focused()
    await playwright_async.expect(filter_button).to_have_attribute("aria-expanded", "false")
    await choose_filter(page, "Change", "")
    await playwright_async.expect(new_card).to_have_attribute("aria-pressed", "false")
    await playwright_async.expect(status).to_contain_text("12 of 12 issue types shown")

    search = page.get_by_role("searchbox", name="Search issues")
    await search.focus()
    await page.keyboard.type("contrast")
    await playwright_async.expect(status).to_contain_text("1 of 12 issue types shown")
    await page.wait_for_url(re.compile(r"[?&]q=contrast"))
    await page.keyboard.press("ControlOrMeta+a")
    await page.keyboard.press("Backspace")
    await playwright_async.expect(status).to_contain_text("12 of 12 issue types shown")

    issue_header = page.get_by_role("columnheader", name=re.compile(r"^Issue type"))
    await issue_header.get_by_role("button").focus()
    await page.keyboard.press("Enter")
    await playwright_async.expect(issue_header).to_have_attribute("aria-sort", "ascending")
    await playwright_async.expect(status).to_contain_text("Sorted by issue type, A to Z")

    terms = page.get_by_role("button", name="What do these terms mean?")
    await terms.focus()
    await page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog", name="What these terms mean")
    await playwright_async.expect(dialog).to_be_visible()
    await playwright_async.expect(dialog).to_contain_text("not proof of a fix")
    await page.keyboard.press("Escape")
    await playwright_async.expect(dialog).to_be_hidden()
    await playwright_async.expect(terms).to_be_focused()

    # A trend point opens its scan's panel; closing it returns to the point.
    point = page.get_by_role("button", name=re.compile(r"^Report #98,"))
    await point.focus()
    await page.keyboard.press("Enter")
    await playwright_async.expect(point).to_have_attribute("aria-pressed", "true")
    await playwright_async.expect(
        page.get_by_role("link", name="Open report #98 issues")
    ).to_be_visible()
    await playwright_async.expect(
        page.get_by_role("link", name="Compare with this report")
    ).to_have_attribute("href", f"/app/scans/{scan_id}/compare/changes?compare_to=98")
    await page.get_by_role("button", name="Close report #98 details").focus()
    await page.keyboard.press("Enter")
    await playwright_async.expect(point).to_be_focused()
    await page.keyboard.press("ArrowRight")
    await playwright_async.expect(
        page.get_by_role("button", name=re.compile(r"^Report #99,"))
    ).to_be_focused()

    toggle = page.get_by_role("button", name="Show as data table")
    await toggle.focus()
    await page.keyboard.press("Enter")
    await playwright_async.expect(
        page.get_by_role("table", name="Completed scans of this site, oldest first")
    ).to_be_visible()

    # Closed, the notes still say how many differences there are.
    coverage = page.get_by_role("button", name=re.compile(r"^What was checked in each report"))
    await playwright_async.expect(coverage).to_have_attribute("aria-expanded", "false")
    await playwright_async.expect(coverage).to_contain_text("4 differences between the scans")
    await coverage.focus()
    await page.keyboard.press("Enter")
    await playwright_async.expect(coverage).to_have_attribute("aria-expanded", "true")
    notes = page.get_by_role("region", name="What was checked in each report")
    for heading in ["What differs between the scans", "What each check covered"]:
        await playwright_async.expect(notes.get_by_role("heading", name=heading)).to_be_visible()
    await playwright_async.expect(
        notes.get_by_role("listitem").filter(has_text=f"Report #{scan_id} only:")
    ).to_contain_text("Errors were recorded")
    # A check's setting goes by the words of the one answer that turns it on,
    # and another one by the words of its switch on New scan.
    await playwright_async.expect(
        notes.get_by_role("listitem").filter(has_text="2 settings:")
    ).to_contain_text(
        "Check forms, and send empty ones to this site, Let the buttons it presses send anything."
    )
    # A check whose coverage differs says so in words, not only by its tint.
    await playwright_async.expect(
        notes.get_by_role("rowheader", name=re.compile(r"^Keyboard check\s*,\s*Differs$"))
    ).to_be_visible()
    await playwright_async.expect(
        notes.get_by_role("rowheader", name="Rule check (axe)")
    ).to_be_visible()
    await playwright_async.expect(
        notes.get_by_text("Historical report coverage is incomplete.", exact=True)
    ).to_be_visible()

    assert await page.evaluate("document.body.scrollWidth <= innerWidth")
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)

    # The issue opens in the report it was found in, with the way back.
    # Sorted A to Z it is on the second page, so find it first.
    await search.focus()
    await page.keyboard.type("contrast")
    await playwright_async.expect(status).to_contain_text("1 of 12 issue types shown")
    # Chrome puts a space before the visually hidden words: "contrast , evidence".
    link = page.get_by_role(
        "link", name=re.compile(r"^Text contrast\s*, evidence in the later scan$")
    )
    await link.focus()
    await page.keyboard.press("Enter")
    await page.wait_for_url(
        re.compile(
            rf"/app/scans/{scan_id}/issues/alfa%3Ar69%3Afailed\?.*origin=What(?:\+|%20)changed"
        )
    )


async def test_finding_anchor_waits_for_scan_metadata(
    live_server: tuple[str, int], new_page: Any
) -> None:
    base, scan_id = live_server
    page = await new_page()
    scan = await (await page.request.get(f"{base}/api/scans/{scan_id}")).json()

    async def metadata(route: Any) -> None:
        await asyncio.sleep(0.2)
        await route.fulfill(json=scan)

    await page.route(f"**/api/scans/{scan_id}", metadata)
    await page.route(
        f"**/api/scans/{scan_id}/pages/1",
        lambda route: route.fulfill(json=_page_evidence(scan_id)),
    )
    await page.goto(f"{base}/app/scans/{scan_id}/pages/1#finding-77", wait_until="networkidle")
    await playwright_async.expect(page.locator("#finding-77")).to_be_focused()
    # The finding's evidence says what is missing, and shows the element's
    # code where its locator used to be. This Alfa record saved no code, so
    # it says so, and its locator-based description ("Text in the first
    # paragraph") is gone with the locators (2026-11-10, ElementCode in
    # components/ui.tsx). (These checks rode on the old Verify changes link
    # to this page; Compare scans links to the issue instead.)
    await playwright_async.expect(
        page.get_by_text("Some details are missing.", exact=True)
    ).to_be_visible()
    await playwright_async.expect(
        page.get_by_text("No element code was saved for this occurrence.", exact=True)
    ).to_be_visible()
    await playwright_async.expect(page.get_by_text("Text in the first paragraph")).to_have_count(0)
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)


async def test_issue_filters_announce_results_and_keep_large_targets(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Filtering says what it did, and the row's links stay 44px (SC 4.1.3, 2.5.5).

    The table used to change under a screen-reader user in silence: the count
    line in the header updated, and nothing announced it. The row links were
    38px and 18px high, inside cells that looked bigger than the targets were.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    # Every "How sure" value shown: the logo row is For information.
    await page.goto(f"{base}/app/scans/{scan_id}/issues?{ALL_HOW_SURE}", wait_until="networkidle")
    # The sort line is a status region of its own; this one reports
    # how many groups the filters left.
    status = page.get_by_role("status").filter(has_text=re.compile(r"issue types? shown"))
    await playwright_async.expect(status).to_contain_text("issue types shown")
    search = page.get_by_label("Search issues")
    await search.fill("logo")
    await page.wait_for_url("**q=logo*")
    await playwright_async.expect(status).to_contain_text("filtered")

    sizes = await page.evaluate(
        """() => [...document.querySelectorAll('table tbody a')]
            .map(a => Math.round(a.getBoundingClientRect().height))
            .filter(h => h > 0)"""
    )
    assert sizes and all(height >= 44 for height in sizes), sizes


async def test_issue_table_recommended_order_is_lane_first_and_headers_sort_flat(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """The default order is lane first, in one flat body; every header sorts the same way.

    Priority used to be the one header that grouped by type while the others
    sorted flat. The lane-first order is now its own order, the default. It
    has no row-group header rows between the types: the Type cell names each
    row's type, and the live status line reads the count of each.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    # Every "How sure" value is checked here, because the order under test
    # runs across all four. That is a filter, so the status line says
    # "filtered".
    await page.goto(f"{base}/app/scans/{scan_id}/issues?{ALL_HOW_SURE}", wait_until="networkidle")
    issues = page.get_by_role("table", name="Accessibility issue types")
    group_headers = issues.locator("tbody th[scope='rowgroup']")
    back = page.get_by_role("button", name="Back to recommended order")
    lane_order = ["Mostly sure", "Measured", "Not sure", "For information"]

    async def assert_recommended() -> None:
        # Said to a screen reader, but no visible line over the table in the
        # default order (removed at the developer's request, 2026-11-02):
        # the How sure column shows the grouping.
        await playwright_async.expect(
            page.get_by_role("status").filter(has_text="Recommended order")
        ).to_have_count(1)
        await playwright_async.expect(
            page.locator("main p:not([role=status])").filter(has_text="Recommended order")
        ).to_have_count(0)
        await playwright_async.expect(back).to_have_count(0)
        await playwright_async.expect(group_headers).to_have_count(0)
        assert await issues.locator("tbody").count() == 1
        # Row header, then How sure.
        lanes = [
            cell.strip()
            for cell in await issues.locator("tbody tr > td:nth-child(2)").all_inner_texts()
        ]
        assert lanes and lanes == sorted(lanes, key=lane_order.index), lanes
        await playwright_async.expect(
            page.get_by_role("status").filter(has_text=re.compile(r"issue types? shown"))
        ).to_have_text(
            re.compile(
                r"issue types shown, filtered: Mostly sure \d+, Measured \d+, "
                r"Not sure \d+, For information \d+$"
            )
        )
        sorted_headers = issues.locator("thead th[aria-sort]:not([aria-sort='none'])")
        await playwright_async.expect(sorted_headers).to_have_count(0)

    await assert_recommended()
    # A link saved before the change named the lane-first order this way.
    await page.goto(
        f"{base}/app/scans/{scan_id}/issues?sort=priority_desc&{ALL_HOW_SURE}",
        wait_until="networkidle",
    )
    await assert_recommended()
    await page.goto(f"{base}/app/scans/{scan_id}/issues?{ALL_HOW_SURE}", wait_until="networkidle")

    priority = issues.get_by_role("columnheader", name="Priority")
    # The sort button by name: the header also holds a "?" (2026-11-16).
    await priority.get_by_role("button", name="Priority", exact=True).click()
    await page.wait_for_url("**sort=score_desc*")
    await playwright_async.expect(priority).to_have_attribute("aria-sort", "descending")
    await playwright_async.expect(group_headers).to_have_count(0)
    await playwright_async.expect(
        page.get_by_role("status").filter(has_text="Sorted by Priority, highest first")
    ).to_be_visible()
    # Flat, and "Does not apply" is not a low priority: it trails in both
    # directions.
    for direction in ("desc", "asc"):
        # Row header, How sure, then Priority.
        cells = await issues.locator("tbody tr > td:nth-child(3)").all_inner_texts()
        assert {cell.strip() for cell in cells} <= {"High", "Medium", "Low", "Does not apply"}, (
            cells
        )
        flags = [cell.strip() == "Does not apply" for cell in cells]
        assert flags == sorted(flags), (direction, cells)
        if direction == "desc":
            # The sort button, not the "?" beside it (2026-11-16).
            await priority.get_by_role("button", name=re.compile(r"^Priority")).click()
            await page.wait_for_url("**sort=score_asc*")

    await back.click()
    await page.wait_for_url(re.compile(r"/issues\?type=[^&]+$"))
    await assert_recommended()
    # The pressed button is gone; focus lands on the table it reordered.
    await playwright_async.expect(page.get_by_role("region", name="Issues table")).to_be_focused()


async def test_issue_table_finding_types_help_text_and_middle_alignment(
    live_server: tuple[str, int],
    new_page: Any,
    choose_filter: Any,
) -> None:
    """WCAG, Click-Through and Alt Text rows share one table, and say which is which.

    The DOM-engine and image-evidence views used to be buttons at the bottom
    of the report. Their rows were already in this table; the Finding type
    column and filter tell them apart, and each detailed view is linked from
    the filter it belongs to. The review-lane words carry their meaning where
    they are read, and every cell in a row is vertically centred.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    payload = await (await page.request.get(f"{base}/api/scans/{scan_id}/issues")).json()
    template = payload["rows"][0]
    rows = [
        {
            **template,
            "issue_key": key,
            "title": title,
            "review_lane": lane,
            "pipeline": pipeline,
            "finding_types": types,
            "occurrence_count": 9,
            "click_through_occurrence_count": clicks,
        }
        for key, title, lane, pipeline, types, clicks in [
            ("axe:a", "Load-state rule failure", "likely_barrier", "axe", ["wcag"], 0),
            (
                "axe:b",
                "Contrast inside an opened menu and on load",
                "likely_barrier",
                "axe",
                ["wcag", "click_through"],
                4,
            ),
            ("axe:c", "Only behind a dialog", "likely_barrier", "axe", ["click_through"], 9),
            ("image:d", "Image of text needs review", "expert_review", "image", ["alt_text"], 0),
            ("image:e", "Adequate alternative", "informational", "image", ["alt_text"], 0),
        ]
    ]
    counts = {"wcag": 2, "click_through": 2, "alt_text": 2}
    lanes = {"likely_barrier": 3, "measured": 0, "expert_review": 1, "informational": 1}

    async def issues(route: Any) -> None:
        await route.fulfill(
            json={
                **payload,
                "rows": rows,
                "total_unfiltered": len(rows),
                "finding_type_counts": counts,
                "review_lane_counts": lanes,
            }
        )

    await page.route(f"**/api/scans/{scan_id}/issues*", issues)
    # Every "How sure" value shown, to read rows of each kind.
    await page.goto(f"{base}/app/scans/{scan_id}/issues?{ALL_HOW_SURE}", wait_until="networkidle")
    table = page.get_by_role("table", name="Accessibility issue types")
    # Each header's sort button: How sure's header also holds a "?" (HelpTip),
    # checked below.
    headers = await table.locator("thead th button:not([popovertarget])").all_inner_texts()
    names = [re.sub(r"\s+", " ", text).strip() for text in headers]
    await playwright_async.expect(
        table.locator("thead th")
        .nth(1)
        .get_by_role("button", name="What does \u201cHow sure\u201d mean?")
    ).to_have_count(1)
    # The Finding type column reads "Where it shows" ("finding" is not an interface word).
    # Check, beside it, names the check that found the row. How sure,
    # Priority and Issue occurrences come right after the name (the
    # developer's order, 2026-11-02).
    assert names[:8] == [
        "Issue type",
        "How sure",
        "Priority",
        "Issue occurrences",
        "Affected pages",
        "Where it shows",
        "Check",
        "WCAG criterion",
    ], names

    def row(title: str) -> Any:
        return table.locator("tbody tr").filter(
            has=page.get_by_role("rowheader").filter(has_text=title)
        )

    finding_type = "td:nth-child(6)"
    assert (
        await row("Load-state rule failure").locator(finding_type).inner_text()
    ).strip() == "At page load"
    # Both tags, and nothing else: no count beside the After clicking tag.
    mixed = row("Contrast inside an opened menu")
    assert re.sub(r"\s+", " ", await mixed.locator(finding_type).inner_text()).strip() == (
        "At page load After clicking"
    )
    # Stacked, one per line, at one width: the two pills' edges line up.
    first, second = [
        await pill.bounding_box()
        for pill in await mixed.locator(finding_type).locator("[title]").all()
    ]
    assert first and second
    assert second["y"] >= first["y"] + first["height"], (first, second)
    assert abs(first["x"] - second["x"]) < 1 and abs(first["width"] - second["width"]) < 1, (
        first,
        second,
    )
    assert (await row("Only behind a dialog").locator(finding_type).inner_text()).strip() == (
        "After clicking"
    )
    assert (await row("Adequate alternative").locator(finding_type).inner_text()).strip() == (
        "In an image"
    )
    check = "td:nth-child(7)"
    assert (await row("Load-state rule failure").locator(check).inner_text()).strip() == (
        "Rule check (axe)"
    )
    assert (await row("Image of text needs review").locator(check).inner_text()).strip() == (
        "Image text check"
    )

    # No row-group header rows split the types; the live status counts each.
    await playwright_async.expect(table.locator("th[scope='rowgroup']")).to_have_count(0)
    await playwright_async.expect(
        page.get_by_role("status").filter(has_text=re.compile(r"issue types? shown"))
    ).to_contain_text("Mostly sure")

    # The glossary defines both sets of words, closed until asked for, under
    # real headings, each term drawn as the chip the table uses.
    glossary = page.get_by_role(
        "button", name='What "Mostly sure", "Not sure" and the other labels mean', exact=True
    )
    # The glossary's terms, not the summary line's, which are terms too.
    definitions = page.get_by_role("term").filter(
        has_text=re.compile(
            r"^(Mostly sure|Measured|Not sure|For information"
            r"|At page load|After clicking|In an image)$"
        )
    )
    await playwright_async.expect(definitions.first).to_be_hidden()
    await glossary.focus()
    await page.keyboard.press("Enter")
    await playwright_async.expect(definitions).to_have_text(
        [
            "Mostly sure",
            "Measured",
            "Not sure",
            "For information",
            "At page load",
            "After clicking",
            "In an image",
        ]
    )
    # What the two summary numbers count, now that no line under them says it.
    for term, meaning in (
        ("Occurrence", "One place a problem appears: one element on one page"),
        ("Issue type", "All the occurrences one check found for the same reason."),
    ):
        await playwright_async.expect(
            page.get_by_role("term").filter(has_text=re.compile(rf"^{term}$"))
        ).to_be_visible()
        await playwright_async.expect(
            page.get_by_role("definition").filter(has_text=meaning)
        ).to_be_visible()
    for heading in (
        "The numbers: what is counted",
        "How sure: how sure Axcess is that an issue type is a real problem",
        "Where it shows: where the problem shows up",
    ):
        await playwright_async.expect(
            page.get_by_role("heading", name=heading, level=3)
        ).to_be_visible()
    meanings = page.get_by_role("definition")
    for meaning in (
        "A rule check (axe or Alfa) failed.",
        "The browser measured this on the page. No AI was used.",
        "A person must decide whether it is a real problem",
        "This is not a problem to fix.",
    ):
        await playwright_async.expect(meanings.filter(has_text=meaning)).to_be_visible()

    # Every cell of a data row is vertically centred.
    alignments = await table.evaluate(
        """t => [...t.querySelectorAll('tbody tr')]
            .flatMap(tr => [...tr.children].map(c => getComputedStyle(c).verticalAlign))"""
    )
    assert alignments and set(alignments) == {"middle"}, set(alignments)
    widths = await page.get_by_role("region", name="Issues table").evaluate(
        "el => ({scroll: el.scrollWidth, client: el.clientWidth})"
    )
    assert widths["scroll"] <= widths["client"], widths
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)

    # The filter narrows to the type, counts a mixed row under both, and
    # offers the detailed view the old bottom-of-report button led to.
    await choose_filter(page, "Where it shows", "click_through")
    await page.wait_for_url("**finding_type=click_through*")
    issue_rows = table.locator("tbody th[scope='row']")
    await playwright_async.expect(issue_rows).to_have_count(2)
    shown = await issue_rows.all_inner_texts()
    assert [text.split(",")[0].strip() for text in shown] == [
        "Contrast inside an opened menu and on load",
        "Only behind a dialog",
    ], shown
    wcag_view = page.get_by_role("link", name="Rule check issues by WCAG criterion")
    await playwright_async.expect(wcag_view).to_have_attribute("href", f"/app/scans/{scan_id}/a11y")
    await choose_filter(page, "Where it shows", "alt_text")
    await page.wait_for_url("**finding_type=alt_text*")
    await playwright_async.expect(
        page.get_by_role("link", name=re.compile(r"^Images \(\d+\)$"))
    ).to_have_attribute("href", f"/app/scans/{scan_id}/findings")
    # The bottom of the report no longer carries an Expert tools section.
    await playwright_async.expect(
        page.locator("summary").filter(has_text="Expert tools and scan details")
    ).to_have_count(0)
    await playwright_async.expect(page.get_by_role("link", name="DOM engines")).to_have_count(0)
    await playwright_async.expect(
        page.get_by_role("link", name=re.compile(r"^Image evidence"))
    ).to_have_count(0)
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)


async def test_pager_arrows_are_named_and_look_unavailable_at_either_end(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Previous and Next are arrows with names, grayed out where they do nothing.

    The Previous button used to look as pressable on page 1 as anywhere else:
    it was ``aria-disabled`` but styled like an active button. It stays
    ``aria-disabled`` (a native ``disabled`` drops keyboard focus), and now
    also looks unavailable.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    payload = await (await page.request.get(f"{base}/api/scans/{scan_id}/issues")).json()
    template = payload["rows"][0]
    # Mostly sure, so every row shows when the table opens.
    rows = [
        {
            **template,
            "issue_key": f"k{n}",
            "title": f"Issue {n:02d}",
            "review_lane": "likely_barrier",
        }
        for n in range(12)
    ]

    async def issues(route: Any) -> None:
        await route.fulfill(json={**payload, "rows": rows, "total_unfiltered": len(rows)})

    await page.route(f"**/api/scans/{scan_id}/issues*", issues)
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    pager = page.get_by_role("navigation", name="Issues: page controls", exact=True)
    previous = pager.get_by_role("button", name="Previous page of issues", exact=True)
    next_page = pager.get_by_role("button", name="Next page of issues", exact=True)

    async def look(button: Any) -> dict[str, Any]:
        return await button.evaluate(
            """b => ({text: b.innerText.trim(), opacity: getComputedStyle(b).opacity,
                      cursor: getComputedStyle(b).cursor,
                      w: b.getBoundingClientRect().width, h: b.getBoundingClientRect().height})"""
        )

    await playwright_async.expect(previous).to_have_attribute("aria-disabled", "true")
    await playwright_async.expect(next_page).to_have_attribute("aria-disabled", "false")
    first, onward = await look(previous), await look(next_page)
    # Arrows only: the name is the accessible name, not visible text.
    assert first["text"] == "" and onward["text"] == "", (first, onward)
    assert first["w"] >= 44 and first["h"] >= 44, first
    assert float(first["opacity"]) < 1 and first["cursor"] == "not-allowed", first
    assert float(onward["opacity"]) == 1 and onward["cursor"] != "not-allowed", onward

    await next_page.focus()
    await page.keyboard.press("Enter")
    await page.wait_for_url("**page=2*")
    await playwright_async.expect(next_page).to_have_attribute("aria-disabled", "true")
    # Focus stays on the arrow at the end instead of falling to the page.
    await playwright_async.expect(next_page).to_be_focused()
    await page.keyboard.press("Enter")
    assert "page=2" in page.url
    assert float((await look(next_page))["opacity"]) < 1
    assert float((await look(previous))["opacity"]) == 1
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)


async def test_pager_under_the_table_turns_the_page_and_returns_focus_to_the_top(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """A reader at the last row turns the page there, and lands at the new rows.

    The pager is drawn again under the table (TablePagination, ``place="end"``)
    with its own landmark name and no second live region, so the new range
    is announced once. A page turn from it moves focus to the pager over the
    table, so the reader is not left below rows they have not read.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 600})
    payload = await (await page.request.get(f"{base}/api/scans/{scan_id}/issues")).json()
    template = payload["rows"][0]
    rows = [{**template, "issue_key": f"k{n}", "title": f"Issue {n:02d}"} for n in range(12)]

    async def issues(route: Any) -> None:
        await route.fulfill(json={**payload, "rows": rows, "total_unfiltered": len(rows)})

    await page.route(f"**/api/scans/{scan_id}/issues*", issues)
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    top = page.get_by_role("navigation", name="Issues: page controls", exact=True)
    end = page.get_by_role("navigation", name="Issues: page controls under the table", exact=True)
    region = page.get_by_role("region", name="Issues table")
    await playwright_async.expect(end).to_have_count(1)

    # Under the last row, and saying the same range in words.
    region_box, end_box = await region.bounding_box(), await end.bounding_box()
    assert region_box and end_box and end_box["y"] >= region_box["y"] + region_box["height"] - 1
    await playwright_async.expect(top.get_by_role("status")).to_have_count(1)
    await playwright_async.expect(end.get_by_role("status")).to_have_count(0)
    await playwright_async.expect(end).to_contain_text(
        "Showing 1\u201310 of 12 issue types · Page 1 of 2"
    )

    end_next = end.get_by_role("button", name="Next page of issues", exact=True)
    await end_next.focus()
    await page.keyboard.press("Enter")
    await page.wait_for_url("**page=2*")
    await playwright_async.expect(top).to_be_focused()
    await playwright_async.expect(top.get_by_role("status")).to_have_text(
        "Showing 11\u201312 of 12 issue types · Page 2 of 2"
    )
    top_box = await top.bounding_box()
    # In view, below the 72 px sticky top bar (SC 2.4.11).
    assert top_box and 72 <= top_box["y"] < 600, top_box
    await playwright_async.expect(end).to_contain_text("Page 2 of 2")
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)


async def _fail_the_list(page: Any, scan_id: int) -> None:
    """Answer the issue list with an error from now on."""

    async def answer(route: Any) -> None:
        await route.fulfill(status=500, json={"detail": "The database is busy"})

    await page.route(f"**/api/scans/{scan_id}/issues*", answer)


async def test_a_filtered_link_shows_what_each_check_found_or_says_it_could_not_load(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The "Found" lines never go missing without a word (PR #29 review).

    They count the whole report. A filtered table used to hold only its own
    rows, so a second request asked for the rest, and that one could fail on
    its own. One list now serves both: the lines are there with any filter, or
    the page says that the list could not load.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    checked = page.get_by_role("region", name="What was checked", exact=True)

    async def found(query: str) -> list[str]:
        await page.goto(f"{base}/app/scans/{scan_id}/issues{query}", wait_until="networkidle")
        await page.get_by_role("button", name="What was checked", exact=True).click()
        await playwright_async.expect(checked).to_contain_text("Found:")
        return await checked.get_by_text(re.compile("^Found:")).all_inner_texts()

    whole = await found("")
    # A search that leaves no row: the lines still count the whole report.
    assert await found("?q=no-such-issue-type") == whole
    await playwright_async.expect(
        page.get_by_text("No issues match these filters.")
    ).to_be_visible()
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)

    await _fail_the_list(page, scan_id)
    await page.goto(f"{base}/app/scans/{scan_id}/issues?q=a", wait_until="networkidle")
    await playwright_async.expect(
        page.get_by_text("Nothing in the saved report has changed.").first
    ).to_be_visible()
    await playwright_async.expect(checked).to_have_count(0)


async def test_a_search_keeps_the_table_and_what_each_check_found(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The whole report's rows are still in hand after a search narrows the table."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    await page.get_by_role("button", name="What was checked", exact=True).click()
    checked = page.get_by_role("region", name="What was checked", exact=True)
    await playwright_async.expect(checked).to_contain_text("Found:")

    await _fail_the_list(page, scan_id)
    await page.get_by_role("searchbox").first.fill("logo")
    await page.wait_for_url("**q=logo*")

    rows = page.get_by_role("table", name="Accessibility issue types").locator("tbody tr")
    await playwright_async.expect(rows).to_have_count(1)
    await playwright_async.expect(checked).to_contain_text("Found:")
    await playwright_async.expect(checked).not_to_contain_text("could not load")


async def test_the_table_stays_when_search_everything_cannot_load_the_list_again(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Search (Cmd+K) asks for the page's own list again once it is 5 seconds old.

    When that failed, an error card took the place of the loaded table.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.clock.install()
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    table = page.get_by_role("table", name="Accessibility issue types")
    loaded = await table.locator("tbody tr").all_inner_texts()
    assert loaded

    await _fail_the_list(page, scan_id)
    await page.clock.fast_forward(6_000)
    failed = f"**/api/scans/{scan_id}/issues*"
    async with page.expect_response(failed):
        await page.keyboard.press("ControlOrMeta+k")
    search = page.get_by_role("dialog", name="Search everything")
    await playwright_async.expect(search).to_be_visible()
    # It tries once more, a second later, and then gives up.
    async with page.expect_response(failed):
        await page.clock.fast_forward(2_000)
    await page.wait_for_timeout(300)
    await page.keyboard.press("Escape")

    await playwright_async.expect(search).to_have_count(0)
    await playwright_async.expect(page.get_by_text("could not load")).to_have_count(0)
    assert await table.locator("tbody tr").all_inner_texts() == loaded


async def _breadcrumb(page: Any) -> list[dict[str, Any]]:
    """The one visible breadcrumb trail, item by item, as the DOM has it.

    Asserts the WAI-ARIA breadcrumb structure on the way: exactly one visible
    ``nav`` named "Breadcrumb" wrapping an ordered list, and no second trail
    anywhere on the page.
    """
    crumb = page.get_by_role("navigation", name="Breadcrumb").filter(visible=True)
    await playwright_async.expect(crumb).to_have_count(1)
    # The second trail that hung under the tabs, named "Where you are in …".
    await playwright_async.expect(
        page.get_by_role("navigation", name=re.compile("^Where you are"))
    ).to_have_count(0)
    return await crumb.evaluate(
        r"""nav => {
            const list = nav.firstElementChild;
            if (list?.tagName !== "OL") throw new Error("breadcrumb is not an ordered list");
            return [...list.children].map(li => {
                const link = li.querySelector("a");
                const current = li.querySelector("[aria-current]");
                return {
                    tag: li.tagName,
                    text: li.innerText.replace(/\s+/g, " ").trim(),
                    link: link ? link.getAttribute("href") : null,
                    current: current ? current.getAttribute("aria-current") : null,
                    currentTag: current ? current.tagName : null,
                    background: current ? getComputedStyle(current).backgroundColor : null,
                };
            });
        }"""
    )


def _assert_current_is_plain_text(items: list[dict[str, Any]]) -> None:
    """Only the last crumb is current, and it is text, not a link or a chip."""
    *earlier, last = items
    assert all(item["tag"] == "LI" for item in items), items
    assert all(item["link"] and item["current"] is None for item in earlier), items
    assert last["link"] is None, last
    assert last["current"] == "page" and last["currentTag"] == "SPAN", last
    assert last["background"] in {"rgba(0, 0, 0, 0)", "transparent"}, last


async def test_report_breadcrumb_ends_at_the_report_on_its_views(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """``Reports > example.com > Report #N``, and nothing after it, on the report's three views.

    The lit tab says which view; "Issues" as a crumb as well was the third
    time the word appeared on one screen.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    for suffix in ("/issues", "/documents", "/compare"):
        await page.goto(f"{base}/app/scans/{scan_id}{suffix}", wait_until="networkidle")
        items = await _breadcrumb(page)
        assert [item["text"] for item in items] == [
            "Reports",
            "example.com",
            f"Report #{scan_id}",
        ], items
        assert items[0]["link"] == "/app/scans", items
        _assert_current_is_plain_text(items)
    # The tabs are the report's four views; Overview is gone.
    tabs = page.get_by_role("navigation", name="Report views").get_by_role("link")
    await playwright_async.expect(tabs).to_have_text(
        ["Issues", "Images", "Documents", "Compare reports"]
    )


async def test_issue_evidence_trail_names_the_issue(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The trail's last crumb is the issue itself, under the report.

    "Issue evidence" told the reader what kind of page they were on, which
    they could already see; which issue they were reading was the part only
    the trail could carry once the title scrolled out of view. The issue
    sits inside the report, so there are no report tabs here, and the
    report crumb is the way back to the list.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    response = await page.request.get(f"{base}/api/scans/{scan_id}/issues")
    row = (await response.json())["rows"][0]
    await page.goto(
        f"{base}/app/scans/{scan_id}/issues/{quote(row['issue_key'], safe='')}",
        wait_until="networkidle",
    )
    await playwright_async.expect(
        page.get_by_role("heading", name=row["title"], level=1)
    ).to_be_visible()
    items = await _breadcrumb(page)
    # A deep link lands with the whole trail: the path alone proves the
    # issue sits in this report, and "Issues" is never a crumb of its own.
    assert [item["text"] for item in items] == [
        "Reports",
        "example.com",
        f"Report #{scan_id}",
        row["title"],
    ], items
    _assert_current_is_plain_text(items)
    await playwright_async.expect(
        page.get_by_role("navigation", name="Report views")
    ).to_have_count(0)
    crumb = page.get_by_role("navigation", name="Breadcrumb").filter(visible=True)
    await crumb.get_by_role("link", name=f"Report #{scan_id}", exact=True).click()
    await page.wait_for_url(f"**/app/scans/{scan_id}/issues")


async def test_the_site_crumb_opens_that_sites_reports(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any
) -> None:
    """The site's crumb leads to Reports, with that site found and opened.

    A place of its own, not the report's: two links side by side to one place
    would be two stops that do the same thing (2026-12-17).
    """
    with sqlite3.connect(seeded_db[0]) as conn:
        conn.execute(
            "INSERT INTO scans(seed_url,status,started_at,config_json,page_count) "
            "VALUES('https://other.test/','completed','2026-01-01 00:00:00','{}',1)"
        )
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    crumb = page.get_by_role("navigation", name="Breadcrumb").filter(visible=True)
    site = crumb.get_by_role("link", name="example.com", exact=True)
    await site.focus()
    await page.keyboard.press("Enter")
    await page.wait_for_url("**/app/scans?**")
    await playwright_async.expect(page.get_by_role("heading", level=1)).to_have_text("Reports")
    await playwright_async.expect(page.get_by_label("Search sites")).to_have_value("example.com")
    table = page.get_by_role("table", name=re.compile("^Public reports by site"))
    await playwright_async.expect(
        table.get_by_role("link", name=f"Open Report #{scan_id}", exact=True)
    ).to_be_visible()
    await playwright_async.expect(table.get_by_text("other.test")).to_have_count(0)


async def test_inspector_has_one_full_trail_and_no_report_tabs(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Issues → an issue type → the inspector: one trail naming every step.

    There used to be two: the topbar stopped at "Issues" and a second trail
    under the tabs carried the rest. The topbar now shows the whole path, and
    the report tabs are gone from a page that is inside the report rather
    than one of its views.

    Each crumb names the specific thing, not the kind of view: the issue type
    by its title and the inspector by the page's own title. "Page inspector"
    would read the same for every page. The way in is the issue type's name:
    the page count in the table is a plain number since 2026-11-02, and the
    issue type's page leads with its pages.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    response = await page.request.get(f"{base}/api/scans/{scan_id}/issues")
    row = (await response.json())["rows"][0]
    await page.goto(f"{base}/app/scans/{scan_id}/issues?type={row['review_lane']}")
    table = page.get_by_role("table", name="Accessibility issue types")
    # The page count is a number, not a second link to the same pages.
    await playwright_async.expect(
        table.get_by_role("link", name=f"with {row['title']}", exact=False)
    ).to_have_count(0)
    await (
        table.get_by_role("rowheader")
        .get_by_role("link", name=row["title"], exact=False)
        .first.click()
    )
    await page.wait_for_url(re.compile(r"/issues/[^/?]+(\?|$)"))
    await playwright_async.expect(
        page.get_by_role("navigation", name="Report views")
    ).to_have_count(0)
    inspector = page.get_by_role(
        "link", name="opens the saved copy with this issue type marked", exact=False
    )
    await inspector.first.click()
    await page.wait_for_url("**/inspect?**")
    page_id = int(re.search(r"/pages/(\d+)/inspect", page.url)[1])
    inspected = (
        await (await page.request.get(f"{base}/api/scans/{scan_id}/pages/{page_id}")).json()
    )["page"]
    page_name = inspected["title"] or inspected["url_normalized"].removeprefix("http://")
    await playwright_async.expect(
        page.get_by_role("navigation", name="Breadcrumb").filter(visible=True)
    ).to_contain_text(page_name)
    items = await _breadcrumb(page)
    assert [item["text"] for item in items] == [
        "Reports",
        "example.com",
        f"Report #{scan_id}",
        row["title"],
        page_name,
    ], items
    _assert_current_is_plain_text(items)
    # The report crumb goes back to the table the reader left, filter kept.
    assert items[2]["link"] == f"/app/scans/{scan_id}/issues?type={row['review_lane']}", items
    await playwright_async.expect(page.get_by_role("heading", level=1)).to_have_count(1)
    await playwright_async.expect(
        page.get_by_role("navigation", name="Report views")
    ).to_have_count(0)


async def test_report_crumb_returns_to_the_searched_list(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The report crumb goes back to the list as the reviewer left it.

    It points at the link the issue was opened from, so a search typed into
    the list survives the round trip through an issue.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    response = await page.request.get(f"{base}/api/scans/{scan_id}/issues")
    row = (await response.json())["rows"][0]
    query = row["title"].split()[0]
    # Every "How sure" value shown: the seeded rows are held back otherwise.
    await page.goto(
        f"{base}/app/scans/{scan_id}/issues?q={quote(query)}&{ALL_HOW_SURE}",
        wait_until="networkidle",
    )
    table = page.get_by_role("table", name="Accessibility issue types")
    await table.get_by_role("rowheader").get_by_role("link", name=row["title"]).first.click()
    await page.wait_for_url(re.compile(rf"/app/scans/{scan_id}/issues/[^?]+\?"))
    crumb = page.get_by_role("navigation", name="Breadcrumb").filter(visible=True)
    back = crumb.get_by_role("link", name=f"Report #{scan_id}", exact=True)
    await playwright_async.expect(back).to_be_visible()
    await back.click()
    await page.wait_for_url(re.compile(rf"/app/scans/{scan_id}/issues\?q="))
    returned = parse_qs(urlparse(page.url).query)
    assert returned["q"] == [query]
    # The "How sure" choice survives the round trip too.
    assert returned["type"] == [ALL_HOW_SURE.removeprefix("type=")]


async def test_a_way_back_to_another_site_is_left_out_of_the_trail(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """A crafted link puts no other site in the trail, and breaks nothing.

    A browser reads all of these as another site: it drops tabs and line
    breaks from an address (PR #99 review). The router throws an error for the
    second, which used to replace the whole page (PR #14 review).
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    response = await page.request.get(f"{base}/api/scans/{scan_id}/issues")
    row = (await response.json())["rows"][0]
    issue = f"{base}/app/scans/{scan_id}/issues/{quote(row['issue_key'], safe='')}"
    for elsewhere in (
        "//evil.example/x",
        "/\\evil.example/x",
        "/\t/evil.example/x",
        "/\r\n/evil.example/x",
    ):
        await page.goto(
            f"{issue}?origin=Issues&back={quote(elsewhere, safe='')}", wait_until="networkidle"
        )
        await playwright_async.expect(
            page.get_by_role("heading", name=row["title"], level=1)
        ).to_be_visible()
        items = await _breadcrumb(page)
        assert [item["text"] for item in items] == [
            "Reports",
            "example.com",
            f"Report #{scan_id}",
            row["title"],
        ], items
        assert not [item for item in items if "evil.example" in (item["link"] or "")], items


async def test_an_issue_types_details_are_asked_for_once(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The trail, the heading and the pages under it share one request.

    Two of them asked with a key of their own, so an issue type's page and
    its list of pages each made the same request twice (PR #22 review).
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    response = await page.request.get(f"{base}/api/scans/{scan_id}/issues")
    row = (await response.json())["rows"][0]
    asked: list[str] = []
    page.on(
        "request",
        lambda request: (
            asked.append(request.url) if f"/api/scans/{scan_id}/issues/" in request.url else None
        ),
    )
    for view in ("", "/pages"):
        asked.clear()
        await page.goto(
            f"{base}/app/scans/{scan_id}/issues/{quote(row['issue_key'], safe='')}{view}",
            wait_until="networkidle",
        )
        await playwright_async.expect(
            page.get_by_role("navigation", name="Breadcrumb").filter(visible=True)
        ).to_contain_text(row["title"])
        assert len(asked) == 1, asked


async def test_first_report_has_no_compare_tab(live_server: tuple[str, int], new_page: Any) -> None:
    """A site's first report has nothing to compare with, so no tab offers it.

    Its other two views, Issues and Documents, are still tabs. A saved link
    to its Compare reports page still opens, with its tabs.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    await playwright_async.expect(
        page.get_by_role("heading", name="Issues", exact=True, level=1)
    ).to_be_visible()
    # Its views without Compare reports: Issues, Images (2026-11-13) and
    # Documents.
    first_tabs = page.get_by_role("navigation", name="Report views").get_by_role("link")
    await playwright_async.expect(first_tabs).to_have_text(["Issues", "Images", "Documents"])
    await page.goto(f"{base}/app/scans/{scan_id}/compare", wait_until="networkidle")
    await playwright_async.expect(
        page.get_by_role("heading", name="Nothing to compare with yet")
    ).to_be_visible()
    tabs = page.get_by_role("navigation", name="Report views").get_by_role("link")
    await playwright_async.expect(tabs).to_have_text(
        ["Issues", "Images", "Documents", "Compare reports"]
    )


async def test_report_opens_keyboard_only_in_reading_order(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any
) -> None:
    """Tab from the page top: breadcrumb, tabs, search, filters, then the table.

    Every stop shows a focus indicator, and each group is reached in the
    order it reads on screen.
    """
    # Compare reports is a tab only once the site has an earlier report.
    with sqlite3.connect(seeded_db[0]) as conn:
        conn.execute(
            "INSERT INTO scans(seed_url,status,started_at,config_json) "
            "VALUES('http://example.com/','completed','2000-01-01 00:00:00','{}')"
        )
        # One rule-check failure (Mostly sure), so the table has a row when it
        # opens; the seeded image groups are held back behind the note.
        page_id = conn.execute(
            "SELECT id FROM pages WHERE scan_id = ? LIMIT 1", (seeded_db[2],)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO page_a11y_findings (page_id, scan_id, rule_id, wcag_sc, wcag_level, "
            "impact, help, target_selector, html_snippet, target_hash, status) "
            "VALUES (?, ?, 'button-name', '4.1.2', 'A', 'critical', "
            "'Buttons must have discernible text', '#b', '<button></button>', 'h-kbd', 'new')",
            (page_id, seeded_db[2]),
        )
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}", wait_until="networkidle")
    await page.wait_for_url(f"**/app/scans/{scan_id}/issues")
    # The route focuses <main> on arrival; start from the top of the
    # document instead, the skip link, so the whole order is walked.
    await page.get_by_role("link", name="Skip to main content").focus()
    stops: list[dict[str, Any]] = []
    for _ in range(40):
        await page.keyboard.press("Tab")
        stop = await page.evaluate(
            r"""() => {
                const el = document.activeElement;
                const style = getComputedStyle(el);
                const label = el.labels?.[0]?.innerText
                    ?? el.getAttribute("aria-label")
                    ?? el.innerText;
                const landmark = el.closest("nav[aria-label]")?.getAttribute("aria-label")
                    ?? (el.closest("table") ? "table" : null)
                    ?? (el.getAttribute("role") === "region" ? "table-region" : null);
                return {
                    name: (label || "").replace(/\s+/g, " ").trim(),
                    tag: el.tagName,
                    role: el.getAttribute("role"),
                    group: landmark,
                    visible: style.outlineStyle !== "none" && parseFloat(style.outlineWidth) > 0
                        || style.boxShadow !== "none",
                };
            }"""
        )
        stops.append(stop)
        if stop["group"] == "table":
            break
    names = [stop["name"] for stop in stops]

    def first(predicate: Any) -> int:
        found = next((i for i, stop in enumerate(stops) if predicate(stop)), None)
        assert found is not None, stops
        return found

    order = [
        first(lambda s: s["group"] == "Breadcrumb" and s["name"] == "Reports"),
        first(lambda s: s["group"] == "Breadcrumb" and s["name"] == "example.com"),
        first(lambda s: s["group"] == "Report views" and s["name"] == "Issues"),
        first(lambda s: s["group"] == "Report views" and s["name"] == "Compare reports"),
        first(lambda s: s["name"] == "Search issues"),
        # One Filter menu holds Level, How sure and Where it shows.
        first(lambda s: s["tag"] == "BUTTON" and s["name"] == "Filter issues"),
        first(lambda s: s["group"] == "table"),
    ]
    assert order == sorted(order), names
    # The table fits at this width, so its scroll region is no tab stop of
    # its own: Tab goes from the Filter menu straight into the table.
    assert not any(stop["group"] == "table-region" for stop in stops), names
    # The current crumb is text, so it is not a tab stop.
    assert f"Report #{scan_id}" not in names, names
    missing = [stop for stop in stops if not stop["visible"]]
    assert not missing, missing


async def test_issue_evidence_page_link_offers_the_way_back(
    seeded_db: tuple[Path, Path, int],
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Page evidence reached from an issue type names it in the trail, and returns.

    The desktop app has no browser chrome, so the topbar trail is the only way
    back out of a drill-down. Before this, the page's evidence was a dead end:
    the trail read ``Reports > site > Page evidence`` and nothing on the page
    led back to the list the reviewer had been working through. The issue's
    pages table no longer links Page details itself; the way there is the
    page's screenshots, which do.
    """
    db_path, blob_dir, _ = seeded_db
    base, scan_id = live_server
    add_screenshot_finding(db_path, blob_dir, scan_id)
    page = await new_page(viewport={"width": 1280, "height": 900})
    response = await page.request.get(f"{base}/api/scans/{scan_id}/issues")
    row = next(r for r in (await response.json())["rows"] if r["issue_key"] == SCREENSHOT_ISSUE_KEY)
    issue_path = f"/app/scans/{scan_id}/issues/{quote(row['issue_key'], safe='')}"
    await page.goto(f"{base}{issue_path}", wait_until="networkidle")
    await page.get_by_role("link", name=re.compile(r"^1 screenshot of this issue type on ")).click()
    await page.wait_for_url(re.compile(r"/pages/\d+/screenshots"))
    await page.get_by_role("link", name="Page details", exact=True).click()
    await page.wait_for_url(re.compile(rf"/app/scans/{scan_id}/pages/\d+\?"))
    crumb = page.get_by_role("navigation", name="Breadcrumb").filter(visible=True)
    back = crumb.get_by_role("link", name=row["title"], exact=True)
    await playwright_async.expect(back).to_be_visible()
    await back.click()
    await page.wait_for_url(f"**{issue_path}")


@pytest.mark.parametrize("width", [1280, 320])
async def test_actual_comparison_links_reach_the_issue(
    seeded_db: tuple[Path, Path, int],
    live_server: tuple[str, int],
    width: int,
    new_page: Any,
) -> None:
    """Follow the real service's issue URL from What changed, and the way back."""
    db_path, _, old = seeded_db
    base, _ = live_server
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE scans SET started_at='2026-09-01 12:00:00' WHERE id=?", (old,))
        new = int(
            conn.execute(
                "INSERT INTO scans(seed_url,status,started_at,config_json,"
                "page_count,alfa_pages_scanned) "
                "VALUES('http://example.com/','completed','2026-09-02 12:00:00','{}',1,1)"
            ).lastrowid
            or 0
        )
        new_page_id = int(
            conn.execute(
                "INSERT INTO pages(scan_id,url_normalized,status_code,render_mode,title) "
                "VALUES(?,'http://example.com/',200,'js','Home')",
                (new,),
            ).lastrowid
            or 0
        )
        old_page_id = conn.execute(
            "SELECT id FROM pages WHERE scan_id=? ORDER BY id", (old,)
        ).fetchone()[0]
        for report, page_id, outcome in [
            (old, old_page_id, "cant_tell"),
            (new, new_page_id, "failed"),
        ]:
            conn.execute(
                "INSERT INTO page_a11y_findings(scan_id,page_id,pipeline,rule_id,help,"
                "target_selector,target_hash,engine_outcome,engine_evidence_json,status) "
                "VALUES(?,?,'alfa','sia-r69','Text contrast','#text',?,?, '{}','new')",
                (report, page_id, f"target-{report}", outcome),
            )
        conn.commit()
    page = await new_page(viewport={"width": width, "height": 900})
    response = await page.request.get(f"{base}/api/scans/{new}/comparison?pipeline=alfa")
    assert response.ok
    payload = await response.json()
    assert payload["baseline"]["id"] == old
    row = payload["rows"][0]
    assert row["category"] == "changed"
    target = row["after"]["evidence"][0]["url"]
    assert "#finding-" in target
    await page.goto(f"{base}/app/scans/{new}/compare/changes", wait_until="networkidle")
    coverage = page.get_by_role("button", name=re.compile(r"^What was checked in each report"))
    await coverage.focus()
    await page.keyboard.press("Enter")
    await playwright_async.expect(
        page.get_by_role("table", name="What each check covered")
    ).to_be_visible()
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)
    # The issue's title opens it in the later report, carrying the way back
    # to this comparison for the topbar trail.
    issue_url = row["after"]["issues"][0]["url"]
    link = page.locator(f'a[href^="/app{issue_url}?"]')
    await link.focus()
    await page.keyboard.press("Enter")
    await page.wait_for_url(re.compile(rf"{re.escape(base)}/app{re.escape(issue_url)}\?"))
    # Issue evidence sits inside the report, so it has no report tabs; the
    # one trail carries the way back to the comparison instead.
    await playwright_async.expect(
        page.get_by_role("navigation", name="Report views")
    ).to_have_count(0)
    await playwright_async.expect(
        page.get_by_role("navigation", name="Breadcrumb").filter(visible=True)
    ).to_contain_text("What changed")
    items = await _breadcrumb(page)
    if width < 640:
        # On a phone only the step up shows: back to the comparison.
        assert [item["text"] for item in items] == ["Back to What changed"], items
        assert items[0]["link"] and items[0]["link"].startswith(
            f"/app/scans/{new}/compare/changes"
        ), items
    else:
        assert [item["text"] for item in items][:4] == [
            "Reports",
            "example.com",
            f"Report #{new}",
            "What changed",
        ], items
        assert items[3]["link"] and items[3]["link"].startswith(
            f"/app/scans/{new}/compare/changes"
        ), items
        _assert_current_is_plain_text(items)


async def test_crumbs_stay_on_one_line_and_cut_the_longest_first(
    seeded_db: tuple[Path, Path, int],
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Each page view names its page, on one line, whole whenever it fits.

    The trail never wraps or scrolls. With room to spare nothing is cut. When
    the line is full, only the longest crumbs are cut, all to the same width,
    and every shorter crumb (the report name, "Reports") keeps every
    character: cutting a short crumb removes most of what it says. A cut
    crumb keeps its whole name in the DOM for a screen reader and in
    ``title`` for a hover.
    """
    db_path, _, _ = seeded_db
    base, scan_id = live_server
    long_title = "Editing submission by … for LSA CodeGrade Test in LSA LTI Test Course - CodeGrade"
    conn = sqlite3.connect(db_path)
    try:
        page_id = conn.execute(
            "SELECT id FROM pages WHERE scan_id = ? ORDER BY id LIMIT 1", (scan_id,)
        ).fetchone()[0]
        conn.execute("UPDATE pages SET title = ? WHERE id = ?", (long_title, page_id))
        conn.commit()
    finally:
        conn.close()
    response = await (await new_page()).request.get(f"{base}/api/scans/{scan_id}/issues")
    row = (await response.json())["rows"][0]
    issue_path = f"/scans/{scan_id}/issues/{quote(row['issue_key'], safe='')}"
    measure = """nav => {
        const list = nav.firstElementChild;
        const crumbs = [...list.children].map(li => li.querySelector("a, [aria-current]"));
        return {
            overflows: list.scrollWidth > list.clientWidth + 1,
            rows: new Set(
                [...list.children].map(li => Math.round(li.getBoundingClientRect().top))
            ).size,
            texts: crumbs.map(el => {
                const text = el.querySelector("[data-crumb-text]");
                return text
                    ? {
                          natural: text.scrollWidth,
                          shown: text.getBoundingClientRect().width,
                          cut: text.scrollWidth > text.clientWidth + 1,
                      }
                    : { natural: el.scrollWidth, shown: el.clientWidth, cut: false };
            }),
            titles: crumbs.map(el => el.getAttribute("title")),
            text: crumbs.map(el => el.textContent),
        };
    }"""
    for path, expected in (
        (f"/scans/{scan_id}/pages/{page_id}/inspect", long_title),
        (f"/scans/{scan_id}/pages/{page_id}", f"Page details for {long_title}"),
    ):
        # The issue as context puts a second long crumb in the trail.
        url = f"{base}/app{path}?context=Issue&contextTo={quote(issue_path, safe='')}"
        for width, fits in ((1920, True), (1024, False)):
            page = await new_page(viewport={"width": width, "height": 900})
            try:
                await page.goto(url, wait_until="networkidle")
                crumb = page.get_by_role("navigation", name="Breadcrumb").filter(visible=True)
                await playwright_async.expect(crumb).to_contain_text(expected)
                await playwright_async.expect(crumb).to_contain_text(row["title"][:10])
                state = await crumb.evaluate(measure)
                assert state["rows"] == 1, (width, state)
                assert not state["overflows"], (width, state)
                assert state["text"][-1] == expected, state
                assert state["titles"][-1] == expected, state
                texts = state["texts"]
                cut = [t for t in texts if t["cut"]]
                if fits:
                    assert not cut, state
                    continue
                assert texts[-1]["cut"], state
                assert not any(t["cut"] for t in texts[:3]), state  # Reports, site, report
                widths = [t["shown"] for t in cut]
                assert max(widths) - min(widths) <= 2, state  # cut to one shared width
                assert all(t["natural"] <= min(widths) + 2 for t in texts if not t["cut"]), state
            finally:
                await page.context.close()


async def test_grouped_images_page_details_opens_the_page_in_this_report(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The "Page details" link under an image's pages opens that page's evidence.

    It pointed at `/pages/:id`, which the app never had, and opened "Page not
    found" (fixed 2026-10-30).
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/findings/grouped", wait_until="networkidle")
    await page.get_by_role("button", name=re.compile(r"pages? with this image")).first.click()
    details = page.get_by_role("link", name="Page details").first
    await playwright_async.expect(details).to_have_attribute(
        "href", re.compile(rf"^/app/scans/{scan_id}/pages/\d+\?origin=")
    )
    await details.click()
    await page.wait_for_url(re.compile(rf"/app/scans/{scan_id}/pages/\d+"))
    await playwright_async.expect(page.get_by_role("heading", level=1)).not_to_have_text(
        "Page not found"
    )
    # The breadcrumb leads back to the grouped images.
    await playwright_async.expect(
        page.get_by_role("link", name="Images, grouped by issue type")
    ).to_have_attribute("href", f"/app/scans/{scan_id}/findings/grouped")


@pytest.mark.parametrize("width", [320, 1280])
async def test_grouped_images_row_has_one_link_holding_the_picture(
    live_server: tuple[str, int], new_page: Any, width: int
) -> None:
    """Each image row has one link to the image: its picture and "Image #N".

    The thumbnail and "Review this image →" were two links to one page until
    2026-10-30 (WCAG technique H2: combine them, the picture's alt empty).
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": width, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/findings/grouped", wait_until="networkidle")
    rows = page.locator("table tbody tr").filter(has=page.locator("a[href*='/findings/']"))
    assert await rows.count() >= 1
    await playwright_async.expect(page.get_by_text("Review this image")).to_have_count(0)
    for index in range(await rows.count()):
        row = rows.nth(index)
        links = row.locator("a[href*='/findings/']")
        await playwright_async.expect(links).to_have_count(1)
        link = links.first
        finding = re.search(r"/findings/(\d+)$", await link.get_attribute("href") or "")
        assert finding, await link.get_attribute("href")
        # Named by its words, not by an aria-label or the picture's alt.
        await playwright_async.expect(link).to_have_accessible_name(f"Image #{finding[1]}")
        await playwright_async.expect(link).not_to_have_attribute("aria-label", re.compile(".*"))
        picture = link.locator("img")
        if await picture.count():
            await playwright_async.expect(picture).to_have_attribute("alt", "")
        box = await link.bounding_box()
        assert box and box["height"] >= 44, box
    # Pressing the picture opens the image.
    first = rows.first.locator("a[href*='/findings/']")
    target = await first.get_attribute("href")
    await (first.locator("img") if await first.locator("img").count() else first).click()
    await page.wait_for_url(f"**{target}")
    await playwright_async.expect(page.get_by_role("heading", level=1)).not_to_have_text(
        "Page not found"
    )


_LONG_ALT = (
    "the first image in this section as viewed by a person with green-blind colorblindness "
    "the colors for the normal status and the error status look almost the same"
)


async def test_images_table_has_a_severity_column_and_rows_do_not_overlap(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Severity is its own column (2026-10-30); stacked under "Image #N" it
    was taller than the fixed row and ran into the next row."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/findings", wait_until="networkidle")
    table = page.get_by_role("table", name="Images")
    await playwright_async.expect(table.get_by_role("columnheader")).to_have_text(
        [
            "Image",
            "Preview",
            "Text read from image (OCR)",
            "Alt text",
            "Image type",
            "Severity",
            "Status",
            "Page",
        ]
    )
    rows = table.get_by_role("row").filter(has=page.get_by_role("cell"))
    assert await rows.count() >= 2
    # The first cell is the link alone; the severity is in its own cell.
    first_cells = rows.locator("[role=cell]:first-child")
    await playwright_async.expect(first_cells.first).to_have_text(re.compile(r"^Image #\d+$"))
    # Nothing in a row reaches outside it.
    spills = await rows.evaluate_all(
        "rows => rows.filter(r => { const b = r.getBoundingClientRect();"
        " return [...r.querySelectorAll('[role=cell] *')].some(c => {"
        " const d = c.getBoundingClientRect();"
        " return d.bottom > b.bottom + 0.5 || d.top < b.top - 0.5; }); }).length"
    )
    assert spills == 0


async def test_image_details_pages_table_wraps_long_alt_text(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any
) -> None:
    """Long alt text wraps, so the table fits at 1280 pixels and stays short.

    Cut to one line, the alt text widened its column to the whole sentence,
    scrolled the table sideways and squeezed the other columns (2026-10-30).
    """
    db_path, _, _ = seeded_db
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("UPDATE page_images SET alt_text=?", (_LONG_ALT,))
        conn.commit()
    finally:
        conn.close()
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/findings/1", wait_until="networkidle")
    region = page.get_by_role("region", name="Pages with this image table")
    await playwright_async.expect(region).to_contain_text("look almost the same")
    assert not await region.evaluate("e => e.scrollWidth > e.clientWidth")
    # The whole alt text shows, not a cut line with the rest in a tooltip.
    alt = region.get_by_text(re.compile(r"green-blind colorblindness")).first
    await playwright_async.expect(alt).not_to_have_attribute("title", re.compile(".*"))
    # Laid out as Reports is: the page names the row, Actions comes last
    # with both links side by side (2026-10-30).
    await playwright_async.expect(region.get_by_role("columnheader")).to_have_text(
        ["Page", "Alt text on that page", "Visible without scrolling", "Actions"]
    )
    row = region.locator("tbody tr").first
    await playwright_async.expect(row.get_by_role("rowheader")).to_contain_text(
        "http://example.com"
    )
    await playwright_async.expect(row.get_by_role("rowheader").get_by_role("link")).to_have_count(1)
    actions = row.get_by_role("cell").last
    live = actions.get_by_role("link", name=re.compile(r"^Open live page"))
    details = actions.get_by_role("link", name=re.compile(r"^Page details for "))
    live_box, details_box = await live.bounding_box(), await details.bounding_box()
    assert live_box and details_box
    assert abs(live_box["y"] - details_box["y"]) < 2, (live_box, details_box)
    for link_box in (live_box, details_box):
        assert link_box["height"] >= 44, link_box
    # A row is as tall as its alt text, no taller.
    box = await row.bounding_box()
    assert box and box["height"] < 140, box
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)


async def test_images_table_header_scrolls_sideways_with_its_rows(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The header and the rows share one scrolling box (2026-10-30).

    The header used to sit outside it: scrolled sideways, only the rows moved
    and each value sat under the wrong header.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 800, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/findings", wait_until="networkidle")
    table = page.get_by_role("table", name="Images")
    box = table.locator(".overflow-auto").first
    assert await box.evaluate("e => e.scrollWidth > e.clientWidth"), "no sideways scroll at 800"
    await box.evaluate("e => { e.scrollLeft = 200; }")
    await page.wait_for_timeout(100)
    headers = table.get_by_role("columnheader")
    first_row = table.get_by_role("row").filter(has=page.get_by_role("cell")).first
    cells = first_row.get_by_role("cell")
    for index in (0, 5, 7):
        header_box = await headers.nth(index).bounding_box()
        cell_box = await cells.nth(index).bounding_box()
        assert header_box and cell_box
        assert abs(header_box["x"] - cell_box["x"]) < 1, (index, header_box, cell_box)
    # The page itself does not scroll sideways; only the table's box does.
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")


async def test_issues_never_shows_the_recommended_order_sentence(
    live_server: tuple[str, int], new_page: Any, choose_filter: Any
) -> None:
    """The line "Recommended order: …" over the table is gone (2026-11-02).

    It is still said to a screen reader. A filter brings back a line with its
    count only; a column sort brings back "Sorted by …" and the way back.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    visible_sentence = page.locator("main p:not([role=status])").filter(
        has_text="Recommended order"
    )
    await playwright_async.expect(visible_sentence).to_have_count(0)
    await choose_filter(page, "Level", "A")
    await page.wait_for_url("**conformance=A*")
    await playwright_async.expect(
        page.get_by_text(re.compile(r"^\d+ of \d+ shown$"))
    ).to_be_visible()
    await playwright_async.expect(visible_sentence).to_have_count(0)
    # Every "How sure" value shown, so the table has rows and headers to sort.
    await page.goto(f"{base}/app/scans/{scan_id}/issues?{ALL_HOW_SURE}", wait_until="networkidle")
    table = page.get_by_role("table", name="Accessibility issue types")
    await (
        table.get_by_role("columnheader", name="Priority")
        .get_by_role("button", name="Priority", exact=True)
        .click()
    )
    await playwright_async.expect(
        page.locator("main p").filter(has_text="Sorted by Priority")
    ).to_have_count(2)
    back = page.get_by_role("button", name="Back to recommended order")
    await back.click()
    await playwright_async.expect(back).to_have_count(0)
    await playwright_async.expect(visible_sentence).to_have_count(0)


async def test_every_table_has_lines_between_its_columns(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Column lines on every table, as on Reports (the shared Table, 2026-11-02)."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    for path, name in (
        (f"/app/scans/{scan_id}/issues?{ALL_HOW_SURE}", "Accessibility issue types"),
        ("/app/scans", "Public reports by site"),
    ):
        await page.goto(f"{base}{path}", wait_until="networkidle")
        table = page.get_by_role("table", name=re.compile(rf"^{name}"))
        shadows = (
            await table.locator("tbody tr")
            .first.locator("th, td")
            .evaluate_all("cells => cells.map(c => getComputedStyle(c).boxShadow)")
        )
        assert len(shadows) > 2, shadows
        # Every cell but the last draws its line on its right.
        assert all("inset" in shadow for shadow in shadows[:-1]), (path, shadows)


async def test_issue_page_says_how_many_occurrences_were_found_after_clicking(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """The Issue occurrences tile splits the count: "1 at page load, 7 after clicking".

    WAVE checks a page with its menus closed, so an issue type Click-Through
    found mostly in opened menus reads higher in Axcess. The split says why.
    The table keeps its tags without counts (the developer's choice,
    2026-11-10). With nothing found after clicking, no split shows.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    row = (await (await page.request.get(f"{base}/api/scans/{scan_id}/issues")).json())["rows"][0]
    key = quote(row["issue_key"], safe="")
    detail = await (await page.request.get(f"{base}/api/scans/{scan_id}/issues/{key}")).json()
    tile = page.locator("dl > div").filter(
        has=page.locator("dt", has_text=re.compile(r"^Issue occurrences$"))
    )

    async def show(after_clicking: int) -> str:
        body = {
            **detail,
            "row": {
                **detail["row"],
                "occurrence_count": 8,
                "click_through_occurrence_count": after_clicking,
            },
        }

        async def fulfil(route: Any) -> None:
            await route.fulfill(json=body)

        await page.unroute("**/api/scans/*/issues/**")
        await page.route(f"**/api/scans/{scan_id}/issues/{key}*", fulfil)
        await page.goto(f"{base}/app/scans/{scan_id}/issues/{key}", wait_until="networkidle")
        return re.sub(r"\s+", " ", await tile.inner_text()).strip()

    assert "1 at page load, 7 after clicking" in await show(7)
    assert "after clicking" not in await show(0)


async def test_click_through_found_line_counts_occurrences_past_the_three_sample_places(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """What was checked counts every issue type found after a click.

    An issue type's row carries only its first three places (``locations``).
    The Click-Through line used to look there for the control that revealed
    an occurrence, so an issue type whose after-click occurrences all came
    after those three was missed: the line said nothing appears only after a
    click while the table's "Where it shows" column said "After clicking".
    It now counts the rows whose ``click_through_occurrence_count`` is above
    0, the count that tag comes from.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    scan = await (await page.request.get(f"{base}/api/scans/{scan_id}")).json()
    # The seeded scan did not select Click-Through; this one ran it.
    for method in scan["methods_used"]:
        if method["key"] == "interaction":
            method.update(enabled=True, state="checked", result="2 of 2 pages checked")
    payload = await (await page.request.get(f"{base}/api/scans/{scan_id}/issues")).json()
    template = payload["rows"][0]

    def places(first: int) -> list[dict[str, Any]]:
        """Three places, all in the page as it loaded: none names a control."""
        return [
            {
                "page_id": n,
                "page_url": f"http://example.com/page-{n}",
                "page_title": f"Page {n}",
                "target": f"#control-{n}",
                "context": None,
                "evidence_url": f"/scans/{scan_id}/pages/{n}#finding-{n}",
                "revealed_by": None,
                "screenshot_hash": None,
                "html_snippet": None,
                "image_url": None,
            }
            for n in range(first, first + 3)
        ]

    # Two of this issue type's five occurrences were found after a click,
    # both past its three sample places.
    mixed = {
        **template,
        "issue_key": "axe:button-name",
        "title": "Buttons with no name",
        "pipeline": "axe",
        "review_lane": "likely_barrier",
        "occurrence_count": 5,
        "locations": places(1),
        "finding_types": ["wcag", "click_through"],
        "click_through_occurrence_count": 2,
    }
    at_load = {
        **template,
        "issue_key": "axe:image-alt",
        "title": "Images with no alt text",
        "pipeline": "axe",
        "review_lane": "likely_barrier",
        "occurrence_count": 3,
        "locations": places(4),
        "finding_types": ["wcag"],
        "click_through_occurrence_count": 0,
    }
    rows = [mixed, at_load]

    async def serve_scan(route: Any) -> None:
        await route.fulfill(json=scan)

    async def serve_issues(route: Any) -> None:
        await route.fulfill(
            json={
                **payload,
                "rows": rows,
                "total_unfiltered": len(rows),
                "finding_type_counts": {
                    "wcag": len(rows),
                    "click_through": sum("click_through" in r["finding_types"] for r in rows),
                    "alt_text": 0,
                },
                "review_lane_counts": {
                    "likely_barrier": len(rows),
                    "measured": 0,
                    "expert_review": 0,
                    "informational": 0,
                },
            }
        )

    await page.route(f"**/api/scans/{scan_id}", serve_scan)
    await page.route(f"**/api/scans/{scan_id}/issues*", serve_issues)
    table = page.get_by_role("table", name="Accessibility issue types")
    click_through = (
        page.get_by_role("region", name="What was checked", exact=True)
        .get_by_role("row")
        .filter(has=page.get_by_role("rowheader", name="Click-Through", exact=True))
    )
    see_them = click_through.get_by_role("link", name="See them in the Issues table", exact=True)

    async def open_ledger() -> None:
        await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
        await page.get_by_role("button", name="What was checked", exact=True).click()
        await playwright_async.expect(click_through).to_be_visible()

    await open_ledger()
    # The table tags the issue type After clicking, and the line counts it.
    await playwright_async.expect(
        table.locator("tbody tr").filter(
            has=page.get_by_role("rowheader").filter(has_text="Buttons with no name")
        )
    ).to_contain_text("After clicking")
    await playwright_async.expect(click_through).to_contain_text(
        "Found: 1 issue type with at least one occurrence that appears only after you "
        "use a control, such as a menu."
    )
    await playwright_async.expect(see_them).to_be_visible()

    # With nothing found after a click, the line says so and links nowhere.
    mixed.update(finding_types=["wcag"], click_through_occurrence_count=0)
    await open_ledger()
    await playwright_async.expect(click_through).to_contain_text(
        "Found: no occurrence in this report appears only after a click."
    )
    await playwright_async.expect(see_them).to_have_count(0)


async def test_a_report_says_that_its_scan_still_runs(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """On every page of the report, with a button to the scan's progress (the
    developer's request, 2026-12-24). When the scan ends, the page loads the
    final results once and says so, and focus on the button is not lost."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 320, "height": 900})
    running: int | None = scan_id
    loads = 0

    async def queue(route: Any) -> None:
        await route.fulfill(
            json={
                "running_scan_id": running,
                "running_address": "https://example.edu/" if running else None,
                "waiting": [],
                "max_waiting": 10,
            }
        )

    async def issues(route: Any) -> None:
        nonlocal loads
        loads += 1
        await route.continue_()

    await page.route("**/api/scan-queue", queue)
    await page.route(f"**/api/scans/{scan_id}/issues*", issues)
    note = page.get_by_text("This scan is still running, so these numbers will change.")
    for view in ("images", "documents", "pages", "issues"):
        await page.goto(f"{base}/app/scans/{scan_id}/{view}", wait_until="networkidle")
        await playwright_async.expect(note).to_be_visible()
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)
    assert not await page.evaluate("document.documentElement.scrollWidth > innerWidth")

    button = page.get_by_role("link", name="View progress", exact=True)
    await playwright_async.expect(button).to_have_attribute("href", f"/app/scans/{scan_id}")
    await button.focus()
    before = loads
    running = None
    ended = page.get_by_role("status").filter(
        has_text="The scan has ended. This page now shows its final numbers."
    )
    await playwright_async.expect(ended).to_be_visible()
    await playwright_async.expect(ended).to_be_focused()
    await playwright_async.expect(button).to_have_count(0)
    await page.wait_for_load_state("networkidle")
    assert loads > before

    # Another scan runs, not this report's: nothing to say.
    running = scan_id + 1000
    await page.reload(wait_until="networkidle")
    await playwright_async.expect(note).to_have_count(0)
