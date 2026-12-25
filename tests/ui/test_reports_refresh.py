"""A scan shows on Reports while it runs, wherever it was started.

Starting a scan from New scan used only to navigate, so Reports showed its
cached list for the five seconds it counts as fresh. Before a first scan that
list is empty: open Reports, start a scan, go back, and it said "No reports
yet". Now it shows as any later scan does: the site's row, and in its list of
scans the report marked as scanning.

A scan started outside the window, by the ``axcess`` command, an AI agent or
another window, shows too, without leaving Reports: the list is loaded again
every five seconds (``LIST_REFRESH_MS`` in ``routes/Scans.tsx``). It was not
while no scan was running.
"""

from __future__ import annotations

import re
from typing import Any

import pytest

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]
playwright_async = pytest.importorskip("playwright.async_api")

NEW_SITE = "https://first.example/"


def _first_scan_running(number: int = 99) -> list[dict[str, Any]]:
    scan = {
        "id": number,
        "seed_url": NEW_SITE,
        "status": "running",
        "page_count": 0,
        "dom_state_count": 0,
        "finding_count": 0,
        "started_at": None,
        "finished_at": None,
    }
    return [
        {
            "site_url": NEW_SITE,
            "scan_count": 1,
            "report_count": 0,
            "most_recent": scan,
            "most_recent_report": None,
            "most_recent_report_issue_count": None,
            "most_recent_report_occurrence_count": None,
            "scans": [scan],
        }
    ]


async def test_a_first_scan_shows_on_reports_while_it_runs(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Reports, New scan, start, and straight back, all inside the app."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    started = False

    # The real app, except that no report exists yet and starting the scan
    # is answered here, so nothing is crawled.
    async def create(route: Any) -> None:
        nonlocal started
        if route.request.method != "POST":
            await route.continue_()
            return
        started = True
        await route.fulfill(status=201, json={"scan_id": 99})

    async def sites(route: Any) -> None:
        await route.fulfill(json=_first_scan_running() if started else [])

    await page.route("**/api/scans", create)
    await page.route("**/api/sites", sites)
    await page.goto(f"{base}/app/scans", wait_until="networkidle")
    main = page.get_by_role("main")
    await playwright_async.expect(main.get_by_text("No reports yet")).to_be_visible()

    # In-app navigation throughout: a page load would empty the cache.
    await main.get_by_role("link", name="Start a new scan").click()
    await main.get_by_role("textbox").first.fill(NEW_SITE)
    await page.locator("main button[type=submit]").first.click()
    await page.wait_for_url(re.compile(r"/app/scans/99"))
    await (
        page.get_by_role("navigation").get_by_role("link", name="Reports", exact=True).first.click()
    )
    await page.wait_for_url(re.compile(r"/app/scans$"))

    # Well inside the five seconds the old list counted as fresh: the site's
    # row, and in its list of scans the report, marked as scanning.
    table = page.get_by_role("table", name="Public reports by site", exact=False)
    site = table.get_by_role("button", name=re.compile("first.example"))
    await playwright_async.expect(site).to_be_visible(timeout=3000)
    await site.click()
    report = table.get_by_role("row").filter(has=page.get_by_role("link", name="Report #99"))
    await playwright_async.expect(report.get_by_text("Scan status: Scanning")).to_be_visible()


async def test_a_scan_started_elsewhere_shows_by_itself(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """While the reader is in the list, who stays where they are."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    running: int | None = None

    async def sites(route: Any) -> None:
        reports = await (await route.fetch()).json()
        await route.fulfill(json=[*_first_scan_running(running), *reports] if running else reports)

    await page.route("**/api/sites", sites)
    await page.clock.install()
    await page.goto(f"{base}/app/scans", wait_until="networkidle")
    table = page.get_by_role("table", name="Public reports by site", exact=False)
    await table.evaluate("element => { element.mine = true; }")
    search = page.get_by_role("searchbox", name="Search sites")
    await search.fill("exam")
    progress = page.get_by_role("link", name="View progress of the scan of first.example")
    said = page.get_by_role("status").filter(has_text="A scan of first.example is running")
    await playwright_async.expect(progress).to_have_count(0)
    await playwright_async.expect(said).to_have_count(0)

    running = 99
    await page.clock.fast_forward(5_000)

    await playwright_async.expect(progress).to_be_visible()
    # For a screen reader, whose reader may be anywhere on the page.
    await playwright_async.expect(said).to_have_text(
        "A scan of first.example is running. It makes report #99."
    )
    await playwright_async.expect(
        table.get_by_role("button", name=re.compile("first.example"))
    ).to_be_visible()
    await playwright_async.expect(search).to_be_focused()
    await playwright_async.expect(search).to_have_value("exam")
    await playwright_async.expect(table).to_have_js_property("mine", True)

    # The next scan of the same site, begun before Reports saw the first one end.
    running = 100
    await page.clock.fast_forward(5_000)
    await playwright_async.expect(said).to_have_text(
        "A scan of first.example is running. It makes report #100."
    )
