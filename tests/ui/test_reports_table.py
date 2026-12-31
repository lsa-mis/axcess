"""Reports navigation and table semantics, with an entirely intercepted browser origin."""

import asyncio
import re
from pathlib import Path
from typing import Any

import pytest

from .test_accessibility_axe import _render_violations, _run_axe

playwright_async = pytest.importorskip("playwright.async_api")
# One browser per module (tests/ui/conftest.py), so the tests run on the
# module's event loop. Each ``new_page`` call still opens its own context.
pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]
DIST = Path(__file__).resolve().parents[2] / "src/audit/web/frontend/dist"


def _scan(scan_id: int, status: str, *, site: str, findings: int = 0) -> dict[str, Any]:
    return {
        "id": scan_id,
        "seed_url": site,
        "address": site,
        "site_url": site,
        "status": status,
        "page_count": 2 if status == "completed" else 0,
        "dom_state_count": 4 if status == "completed" else 0,
        "finding_count": findings,
        "rule_checks": ["axe", "alfa"] if status == "completed" else [],
        "started_at": None,
        "finished_at": None,
    }


def _site(index: int, findings: int) -> dict[str, Any]:
    """Site ``index``: a completed report, then a newer interrupted one.

    Site 0 has only a failed report, so it has no headline scan.
    """
    url = f"https://site{index}.example/"
    if index == 0:
        failed = _scan(1, "failed", site=url)
        return {
            "site_url": url,
            "scan_count": 1,
            "report_count": 0,
            "most_recent": failed,
            "most_recent_report": None,
            "most_recent_report_issue_count": None,
            "most_recent_report_occurrence_count": None,
            "scans": [failed],
        }
    completed = _scan(7 + 2 * (index - 1), "completed", site=url, findings=findings)
    interrupted = _scan(8 + 2 * (index - 1), "interrupted", site=url)
    return {
        "site_url": url,
        "scan_count": 2,
        "report_count": 1,
        "most_recent": interrupted,
        "most_recent_report": completed,
        "most_recent_report_issue_count": 5,
        "most_recent_report_occurrence_count": 5 + findings,
        "scans": [interrupted, completed],
    }


async def _open_reports(
    new_page: Any,
    sites: list[dict[str, Any]],
    api_paths: list[str] | None = None,
    queue: dict[str, Any] | None = None,
) -> Any:
    """Reports at 320px wide. ``queue``: what ``/api/scan-queue`` answers;
    left out, it is not served, as on an older server."""
    page = await new_page(viewport={"width": 320, "height": 900})

    async def respond(route: Any) -> None:
        path = route.request.url.split("reports.test", 1)[-1].split("?", 1)[0]
        if api_paths is not None and path.startswith("/api/"):
            api_paths.append(path)
        cancel = re.fullmatch(r"/api/scan-queue/(\d+)/cancel", path)
        if path == "/api/sites":
            await route.fulfill(json=sites)
        elif queue is not None and path == "/api/scan-queue":
            await route.fulfill(json=queue)
        elif queue is not None and cancel:
            # As the server does: out of the line, and the rest move up.
            queue["waiting"] = [
                {**scan, "place": place}
                for place, scan in enumerate(
                    (scan for scan in queue["waiting"] if scan["id"] != int(cancel.group(1))),
                    start=1,
                )
            ]
            await route.fulfill(json={"ok": True, "cancelled": int(cancel.group(1))})
        elif counts := re.fullmatch(r"/api/scans/(\d+)/issue-counts", path):
            # Only completed reports are counted, as the server does.
            completed = {
                s["most_recent_report"]["id"]: s
                for s in sites
                if s["most_recent_report"] is not None
            }
            site = completed.get(int(counts.group(1)))
            if site is None:
                await route.fulfill(status=409, json={"detail": "Not finished"})
            else:
                await route.fulfill(
                    # The shown counts are left out when a site has none, as
                    # in a response cached before the fields existed.
                    json={
                        "issue_count": site["most_recent_report_issue_count"],
                        "occurrence_count": site["most_recent_report_occurrence_count"],
                        **(
                            {
                                "shown_issue_count": site["most_recent_report_shown_issue_count"],
                                "shown_occurrence_count": site[
                                    "most_recent_report_shown_occurrence_count"
                                ],
                            }
                            if "most_recent_report_shown_issue_count" in site
                            else {}
                        ),
                    }
                )
        elif path.startswith("/api/"):
            await route.fulfill(status=404, json={"detail": "Unavailable"})
        elif path.startswith("/app/assets/"):
            await route.fulfill(path=str(DIST / path.removeprefix("/app/")))
        else:
            await route.fulfill(path=str(DIST / "index.html"))

    await page.route("**/*", respond)
    await page.goto("http://reports.test/app/scans", wait_until="networkidle")
    return page


@pytest.mark.parametrize("count", [0, 3])
@pytest.mark.parametrize("site_count", [2, 23])
async def test_reports_table_keyboard_and_columns(
    count: int, site_count: int, new_page: Any
) -> None:
    if not (DIST / "index.html").exists():
        pytest.skip("Build the frontend first")
    # Newest site first, as the API returns them; site 0 (failed only) is oldest.
    sites = [_site(index, count) for index in reversed(range(site_count))]
    page = await _open_reports(new_page, sites)
    table = page.get_by_role("table", name="Public reports by site", exact=False)
    # One header row (a simple table: scope="col" only, no column group),
    # and every column after Site is about the latest completed scan, as the
    # caption says.
    await playwright_async.expect(table.locator("thead tr")).to_have_count(1)
    await playwright_async.expect(table.locator("thead th[scope='colgroup']")).to_have_count(0)
    await playwright_async.expect(table.locator("td[headers]")).to_have_count(0)
    # The sorted header also carries its direction chip, so match the labels.
    await playwright_async.expect(table.locator("thead tr").first.locator("th")).to_contain_text(
        ["Site", "Scanned", "Issue types", "Issue occurrences", "Pages", "Rule check", "Actions"]
    )
    # The caption says where a site row's numbers come from; the sentence
    # that repeated it over the table was removed after user testing.
    await playwright_async.expect(table).to_have_accessible_name(
        "Public reports by site. A site\u2019s row shows its most recent report. "
        "Open a site to list each of its scans under it."
    )
    await playwright_async.expect(page.get_by_text("Each row shows", exact=False)).to_have_count(0)
    completed = table.locator("thead th").nth(1)
    await playwright_async.expect(completed).to_have_attribute("aria-sort", "descending")
    await playwright_async.expect(completed).to_contain_text("new → old")
    # The order is still announced, in a live region, though no longer shown
    # as a line of its own: the chip shows it.
    order = page.get_by_role("status").filter(has_text="Sorted by")
    await playwright_async.expect(order).to_have_text("Sorted by Scanned, newest first.")
    box = await order.bounding_box()
    assert box and box["width"] <= 1 and box["height"] <= 1, box
    await playwright_async.expect(table.locator(":scope > tbody > tr")).to_have_count(
        min(10, site_count)
    )
    row = table.locator(":scope > tbody > tr").first
    newest = site_count - 1
    await playwright_async.expect(row.get_by_role("rowheader")).to_contain_text(
        f"site{newest}.example"
    )
    # How many scans the site has sits under its name, not in a column.
    await playwright_async.expect(row.get_by_role("rowheader")).to_contain_text("2 scans")
    headline_id = 7 + 2 * (newest - 1)
    # The site's newest run was interrupted ("Stopped"); the row shows only
    # the completed one.
    await playwright_async.expect(row).not_to_contain_text("Stopped")
    await playwright_async.expect(row.locator("td")).to_have_count(6)
    await playwright_async.expect(row.locator("td").nth(0)).to_have_text("Not recorded")
    # Issue types counts the report's rows, Issue occurrences every place a
    # problem appears, then Pages (the developer's order, 2026-10-30). Plain
    # numbers, as in the scan rows: the count is no longer a second link to
    # the report "Open latest scan" opens.
    await playwright_async.expect(row.locator("td").nth(1)).to_have_text("5")
    await playwright_async.expect(row.locator("td").nth(2)).to_have_text(f"{5 + count}")
    await playwright_async.expect(row.locator("td").nth(2).get_by_role("link")).to_have_count(0)
    await playwright_async.expect(row.locator("td").nth(3)).to_have_text("2")
    # Which rule checks tested pages, and, on the header, who makes each.
    await playwright_async.expect(row.locator("td").nth(4)).to_have_text("axe and Alfa")
    await playwright_async.expect(
        table.locator("thead").get_by_role("button", name=re.compile(r"^Rule check"))
    ).to_have_attribute("title", re.compile(r"Alfa \(made by Siteimprove\)"))
    # The places' column went back to "Occurrences" on 2026-10-28; no
    # header is the bare "Issues" of 2026-10-26 to 2026-10-28.
    await playwright_async.expect(
        table.locator("thead th").filter(has_text=re.compile(r"^\s*Issues\b"))
    ).to_have_count(0)
    # Images with text and page states are no longer columns.
    await playwright_async.expect(table.locator("thead")).not_to_contain_text("Images with text")
    await playwright_async.expect(table.locator("thead")).not_to_contain_text("Page states")
    open_link = row.get_by_role(
        "link",
        name=f"Open latest scan of site{newest}.example, the most recent report",
    )
    await playwright_async.expect(open_link).to_have_attribute("href", f"/app/scans/{headline_id}")
    # Both actions are shown, no menu to open: "Scan again" sits beside
    # "Open latest scan" and starts from the same report's settings.
    scan_again = row.get_by_role(
        "link",
        name=re.compile(
            rf"^Scan again\W+site{newest}\.example, "
            rf"starting from the settings of report #{headline_id}$"
        ),
    )
    await playwright_async.expect(scan_again).to_be_visible()
    await playwright_async.expect(scan_again).to_have_attribute(
        "href", f"/app/scans/new?from={headline_id}"
    )
    actions_menu = row.get_by_role("button", name=re.compile("^Actions"))
    await playwright_async.expect(actions_menu).to_have_count(0)
    # Keyboard order follows the reading order: open first, then scan again.
    await open_link.focus()
    await page.keyboard.press("Tab")
    await playwright_async.expect(scan_again).to_be_focused()
    await playwright_async.expect(table.locator('a[href$="/findings"]')).to_have_count(0)
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)

    # Expand by keyboard: the site's scans appear as rows of the same table,
    # under its own column headers, so their columns line up with the site's.
    toggle = row.get_by_role("button", name=f"Show all 2 scans for site{newest}.example")
    await toggle.focus()
    await page.keyboard.press("Enter")
    expanded = row.get_by_role("button", name=f"Hide all 2 scans for site{newest}.example")
    await playwright_async.expect(expanded).to_have_attribute("aria-expanded", "true")
    await playwright_async.expect(expanded).to_be_focused()
    scans = table.locator(":scope > tbody > tr").filter(
        has=page.get_by_role("link", name=re.compile(r"^Open Report #\d+$"))
    )
    await playwright_async.expect(scans).to_have_count(2)
    # No table inside the table, and still one header row.
    await playwright_async.expect(table.locator("table")).to_have_count(0)
    await playwright_async.expect(table.locator("thead tr")).to_have_count(1)
    # The toggle names the rows it shows.
    controlled = (await expanded.get_attribute("aria-controls") or "").split()
    assert len(controlled) == 2, controlled
    for row_id in controlled:
        await playwright_async.expect(table.locator(f"tr#{row_id}")).to_have_count(1)
    # Fetched when the rows are shown. The completed scan is counted; the
    # interrupted one says so in words rather than showing a 0. Its cells
    # sit under the site's: Scanned, Issue types, Issue occurrences, Pages,
    # Rule check, Actions.
    stopped, done = scans.nth(0), scans.nth(1)
    await playwright_async.expect(done.locator("td")).to_have_count(6)
    await playwright_async.expect(done.locator("td").nth(1)).to_have_text("5")
    await playwright_async.expect(done.locator("td").nth(2)).to_have_text(str(5 + count))
    await playwright_async.expect(stopped.locator("td").nth(1)).to_have_text("Not counted")
    await playwright_async.expect(stopped.locator("td").nth(2)).to_have_text("Not counted")
    await playwright_async.expect(done.locator("td").nth(4)).to_have_text("axe and Alfa")
    await playwright_async.expect(stopped.locator("td").nth(4)).to_have_text("None")
    # A status shows only when the scan did not complete: "Stopped" beside
    # the interrupted run's number, nothing beside the completed one.
    await playwright_async.expect(stopped.get_by_role("rowheader")).to_contain_text("Stopped")
    await playwright_async.expect(done.get_by_role("rowheader")).to_have_text(
        f"Open Report #{headline_id}"
    )
    await playwright_async.expect(table).not_to_contain_text("shown in the site row")
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)

    # The site's name is part of the toggle: clicking it closes and reopens
    # the list, not only the chevron.
    name = row.get_by_text(f"site{newest}.example", exact=True)
    await name.click()
    await playwright_async.expect(scans).to_have_count(0)
    await name.click()
    await playwright_async.expect(scans).to_have_count(2)

    region = page.get_by_role("region", name="Public reports table")
    await region.focus()
    await page.keyboard.press("ArrowRight")
    await playwright_async.expect(region).to_be_focused()
    pagination = page.get_by_role("navigation", name="Public reports: page controls", exact=True)
    previous = pagination.get_by_role("button", name="Previous page of public reports")
    next_page = pagination.get_by_role("button", name="Next page of public reports")
    if site_count > 10:
        # The pager sits in the bar above the table, so a reader learns there
        # is more before reading the rows, and it comes before them in the
        # tab order.
        region_box = await region.bounding_box()
        pager_box = await pagination.bounding_box()
        assert region_box and pager_box and pager_box["y"] < region_box["y"]
        notice_link = page.get_by_role("link", name="Go to page controls")
        await playwright_async.expect(notice_link).to_have_count(0)
        await playwright_async.expect(previous).to_have_attribute("aria-disabled", "true")
        numbered = pagination.get_by_role("button", name=re.compile(r"^Page \d of"))
        await playwright_async.expect(numbered).to_have_text(["1", "2", "3"])
        await playwright_async.expect(numbered.first).to_have_attribute("aria-current", "page")
        await next_page.focus()
        await page.keyboard.press("Enter")
        await playwright_async.expect(next_page).to_be_focused()
        await playwright_async.expect(pagination.get_by_role("status")).to_contain_text(
            f"Showing 11\u201320 of {site_count} sites"
        )
        await playwright_async.expect(numbered.nth(1)).to_have_attribute("aria-current", "page")
        await pagination.get_by_role("button", name="Page 3 of public reports").click()
        await playwright_async.expect(table.locator(":scope > tbody > tr")).to_have_count(3)
        await playwright_async.expect(next_page).to_have_attribute("aria-disabled", "true")
        # A short last page leaves the table short: no block of empty rows
        # held from the full page before it (removed 2026-10-30).
        region_box = await region.bounding_box()
        table_box = await table.bounding_box()
        assert region_box and table_box
        assert region_box["height"] <= table_box["height"] + 2, (region_box, table_box)
        # The failed-only site is last: its scan saved no page, so no report.
        last = table.locator(":scope > tbody > tr").last
        await playwright_async.expect(last).to_contain_text("No report yet")
        # Nothing to open yet, so only "Scan again", from its latest scan.
        await playwright_async.expect(
            last.get_by_role("link", name=re.compile(r"^Scan again\W+site\d+\.example"))
        ).to_have_attribute("href", re.compile(r"/app/scans/new\?from=\d+$"))
        await playwright_async.expect(
            last.get_by_role("link", name=re.compile(r"^Open latest scan"))
        ).to_have_count(0)
        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)
        await previous.click()
        await previous.click()
    else:
        # One page: no pager at all.
        await playwright_async.expect(pagination).to_have_count(0)
        await playwright_async.expect(page.get_by_text("Page 1 of", exact=False)).to_have_count(0)

    # One small search in the table bar filters sites by address as you type,
    # and the count of matches is announced.
    search = page.get_by_role("searchbox", name="Search sites")
    status = page.get_by_role("status").filter(has_text="match")
    # Site rows only: an expanded site adds a row per scan.
    site_rows = table.locator(":scope > tbody > tr").filter(
        has=page.locator("button[aria-expanded]")
    )
    await search.fill(f"site{newest}.example")
    await playwright_async.expect(status).to_have_text(
        f"1 of {site_count} sites match \u201csite{newest}.example\u201d."
    )
    await playwright_async.expect(site_rows).to_have_count(1)
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)
    await search.fill("no-such-site")
    await playwright_async.expect(table).to_contain_text("No sites match \u201cno-such-site\u201d.")
    # Escape clears it and brings every site back.
    await search.press("Escape")
    await playwright_async.expect(search).to_have_value("")
    await playwright_async.expect(site_rows).to_have_count(min(10, site_count))

    # The report number is the one way into a scan: a completed scan's goes
    # straight to its Issues page, and no "All issues" link repeats it.
    await playwright_async.expect(
        table.get_by_role("link", name=re.compile(r"^All issues"))
    ).to_have_count(0)
    link = table.get_by_role("link", name=f"Open Report #{headline_id}", exact=True)
    await playwright_async.expect(link).to_have_attribute(
        "href", f"/app/scans/{headline_id}/issues"
    )
    stopped_link = table.get_by_role("link", name=f"Open Report #{headline_id + 1}", exact=True)
    await playwright_async.expect(stopped_link).to_have_attribute(
        "href", f"/app/scans/{headline_id + 1}"
    )
    await link.focus()
    await playwright_async.expect(link).to_be_focused()
    await page.keyboard.press("Enter")
    await page.wait_for_url(f"**/app/scans/{headline_id}/issues")


def _comparable_site() -> dict[str, Any]:
    """A site with two completed reports (21 the latest) and a stopped one."""
    url = "https://compared.example/"
    latest = _scan(21, "completed", site=url, findings=2)
    earlier = _scan(20, "completed", site=url, findings=4)
    stopped = _scan(22, "interrupted", site=url)
    return {
        "site_url": url,
        "scan_count": 3,
        "report_count": 2,
        "most_recent": stopped,
        "most_recent_report": latest,
        "most_recent_report_issue_count": 3,
        "most_recent_report_occurrence_count": 6,
        # What the report's Issues table shows when it opens: 2 of the 3
        # issue types (Mostly sure, Measured), 4 of the 6 occurrences.
        "most_recent_report_shown_issue_count": 2,
        "most_recent_report_shown_occurrence_count": 4,
        "scans": [stopped, latest, earlier],
    }


@pytest.mark.parametrize("width", [320, 1280])
async def test_compare_with_on_each_completed_scan_row(width: int, new_page: Any) -> None:
    """A completed scan row offers "Compare with" and the site's other completed reports.

    The developer chose the scan rows for comparing (2026-10-29). The
    button shows a list of links (the APG disclosure pattern), never a
    select that navigates on choice (SC 3.2.2), and it does not close when
    the page scrolls.
    """
    if not (DIST / "index.html").exists():
        pytest.skip("Build the frontend first")
    # Enough sites that the page scrolls at 700 pixels tall (see "Scrolling
    # never closes it" below).
    page = await _open_reports(
        new_page, [_comparable_site(), *(_site(index, 0) for index in range(1, 8))]
    )
    await page.set_viewport_size({"width": width, "height": 700})
    table = page.get_by_role("table", name="Public reports by site", exact=False)
    rows = table.locator(":scope > tbody > tr")
    compared = rows.nth(0)
    # The counts are what the report's Issues table shows when it opens,
    # with what it holds back said under each number, never dropped.
    await playwright_async.expect(compared.locator("td").nth(1)).to_have_text("2plus 1 hidden")
    await playwright_async.expect(compared.locator("td").nth(2)).to_have_text("4plus 2 hidden")
    # The site row has no compare link any more: its two links stay.
    await playwright_async.expect(
        table.get_by_role("link", name=re.compile(r"^Compare"))
    ).to_have_count(0)
    await playwright_async.expect(
        table.get_by_role("button", name=re.compile(r"^Compare with"))
    ).to_have_count(0)
    open_link = compared.get_by_role("link", name=re.compile(r"^Open latest scan of compared"))
    scan_again = compared.get_by_role("link", name=re.compile(r"^Scan again\W+compared\.example"))
    await open_link.focus()
    await page.keyboard.press("Tab")
    await playwright_async.expect(scan_again).to_be_focused()

    await compared.get_by_role("button", name=re.compile(r"^Show all 3 scans")).click()
    scan_rows = rows.filter(has=page.get_by_role("link", name=re.compile(r"^Open Report #\d+$")))
    await playwright_async.expect(scan_rows).to_have_count(3)
    latest = scan_rows.filter(has=page.get_by_role("link", name="Open Report #21", exact=True))
    stopped = scan_rows.filter(has=page.get_by_role("link", name="Open Report #22", exact=True))
    earlier = scan_rows.filter(has=page.get_by_role("link", name="Open Report #20", exact=True))
    # Only on a completed scan with another completed scan in the site; a
    # stopped scan has nothing, not a disabled control.
    await playwright_async.expect(
        stopped.get_by_role("button", name=re.compile(r"^Compare with"))
    ).to_have_count(0)
    await playwright_async.expect(
        earlier.get_by_role(
            "button", name="Compare with another report, for Report #20", exact=True
        )
    ).to_have_count(1)

    # The visible words lead the name; the row's report is screen-reader-only
    # text inside it (technique C7), not an aria-label.
    button = latest.get_by_role(
        "button", name="Compare with another report, for Report #21", exact=True
    )
    await playwright_async.expect(button).to_be_visible()
    await playwright_async.expect(button).not_to_have_attribute("aria-label", re.compile(".*"))
    assert (await button.inner_text()).strip().startswith("Compare with")
    await playwright_async.expect(button).to_have_attribute("aria-expanded", "false")
    panel_id = await button.get_attribute("aria-controls")
    assert panel_id
    button_box = await button.bounding_box()
    assert button_box and button_box["height"] >= 44, button_box

    # Reading order: the report's link, Compare with, then Delete.
    report_link = latest.get_by_role("link", name="Open Report #21", exact=True)
    delete = latest.get_by_role("button", name="Delete report 21")
    await report_link.focus()
    await page.keyboard.press("Tab")
    await playwright_async.expect(button).to_be_focused()
    await page.keyboard.press("Tab")
    await playwright_async.expect(delete).to_be_focused()

    # Enter opens it; the links follow the button in the tab order.
    await button.focus()
    await page.keyboard.press("Enter")
    await playwright_async.expect(button).to_have_attribute("aria-expanded", "true")
    panel = page.locator(f"[id='{panel_id}']")
    await playwright_async.expect(panel).to_be_visible()
    link = panel.get_by_role("link", name="Report #20 (compare with Report #21)", exact=True)
    await playwright_async.expect(panel.get_by_role("link")).to_have_count(1)
    await playwright_async.expect(link).to_have_attribute(
        "href", "/app/scans/21/compare?compare_to=20"
    )
    assert (await link.inner_text()).strip().startswith("Report #20")
    link_box = await link.bounding_box()
    assert link_box and link_box["height"] >= 44, link_box
    await page.keyboard.press("Tab")
    await playwright_async.expect(link).to_be_focused()
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)
    # Escape closes it and puts focus back on the button.
    await page.keyboard.press("Escape")
    await playwright_async.expect(button).to_have_attribute("aria-expanded", "false")
    await playwright_async.expect(panel).to_be_hidden()
    await playwright_async.expect(button).to_be_focused()

    # Down arrow opens it on the first link.
    await page.keyboard.press("ArrowDown")
    await playwright_async.expect(link).to_be_focused()
    # Scrolling never closes it (screen-magnifier users pan by scrolling);
    # the list moves with its button.
    before, button_before = await panel.bounding_box(), await button.bounding_box()
    await page.evaluate("document.querySelector('main').scrollBy(0, 40); window.scrollBy(0, 40)")
    await page.mouse.wheel(0, 60)
    await page.wait_for_timeout(150)
    await playwright_async.expect(button).to_have_attribute("aria-expanded", "true")
    await playwright_async.expect(panel).to_be_visible()
    after = await panel.bounding_box()
    button_after = await button.bounding_box()
    assert before and after and button_before and button_after
    assert button_after["y"] != button_before["y"], "the page did not scroll"
    # Still right under or right over its button, wherever that is now: it
    # followed (it may flip to the side with more room).

    def beside(panel_box: dict[str, float], anchor: dict[str, float]) -> bool:
        under = abs(panel_box["y"] - (anchor["y"] + anchor["height"]) - 6) < 2
        over = abs(panel_box["y"] + panel_box["height"] - anchor["y"] + 6) < 2
        return under or over

    assert beside(before, button_before), (before, button_before)
    assert beside(after, button_after), (after, button_after)
    # A press outside closes it.
    await page.get_by_role("heading", name="Reports", level=1).click()
    await playwright_async.expect(button).to_have_attribute("aria-expanded", "false")
    if width == 320:
        assert await page.evaluate("document.body.scrollWidth <= innerWidth")

    # From the older row, the same pair opens the same address: the newer
    # report goes in the path, the older is compare_to (the comparison needs
    # the baseline to be the earlier report).
    older_button = earlier.get_by_role(
        "button", name="Compare with another report, for Report #20", exact=True
    )
    # By keyboard, as the rest of this test is.
    await older_button.focus()
    await page.keyboard.press("Enter")
    older_panel = page.locator(f"[id='{await older_button.get_attribute('aria-controls')}']")
    await playwright_async.expect(
        older_panel.get_by_role("link", name="Report #21 (compare with Report #20)", exact=True)
    ).to_have_attribute("href", "/app/scans/21/compare?compare_to=20")
    await page.keyboard.press("Escape")

    # Following a link opens Compare reports for the pair.
    await button.focus()
    await page.keyboard.press("ArrowDown")
    await page.keyboard.press("Enter")
    await page.wait_for_url("**/app/scans/21/compare?compare_to=20")


async def test_site_actions_line_up_with_their_heading_and_have_even_space(
    new_page: Any,
) -> None:
    """A site's links start where "Actions" does, with equal space each side.

    The developer's request (2026-11-20): the Actions column was 22rem with
    the links centred in it, so they sat well right of the heading's words
    with wide space round them. The column now fits its widest row, which
    is not always the site row ("Compare with" and Delete can be wider), so
    the links spread to the cell's edges. A wider column is forced below to
    show the edges stay even when another row sets the width.
    """
    if not (DIST / "index.html").exists():
        pytest.skip("Build the frontend first")
    page = await _open_reports(
        new_page, [_comparable_site(), *(_site(index, 1) for index in range(1, 4))]
    )
    await page.set_viewport_size({"width": 1280, "height": 900})
    await _assert_site_actions_even(page)
    # An open site's "Compare with" starts its words where "Open latest
    # scan" does (2026-11-20), whichever row sets the column's width.
    table = page.get_by_role("table", name="Public reports by site", exact=False)
    await table.get_by_role("button", name=re.compile(r"^Show all 3 scans for compared")).click()
    await playwright_async.expect(
        table.get_by_role("button", name=re.compile(r"^Hide all 3 scans for compared"))
    ).to_have_attribute("aria-expanded", "true")
    await playwright_async.expect(
        table.get_by_role("button", name=re.compile(r"^Compare with")).first
    ).to_be_visible()
    await _assert_compare_words_line_up(page)
    await _assert_lone_delete_centred(page)
    # A scan row much wider than the site's links, as a larger font can make
    # it: the extra width goes between the links, not to one side.
    await page.add_style_tag(content="tfoot td:last-child > div { padding-right: 300px; }")
    await _assert_site_actions_even(page)
    await _assert_compare_words_line_up(page)
    await _assert_lone_delete_centred(page)


async def _assert_lone_delete_centred(page: Any) -> None:
    """Delete alone (the stopped scan: nothing to compare) is centred (2026-11-20).

    Between the column's left line and the right edge of the white box drawn
    behind the scan rows (its ``::before``, inset from the column's edge).
    """
    left, right = await page.evaluate(
        """() => {
          const heading = document.querySelector('table thead th:last-child');
          const column = heading.getBoundingClientRect();
          const cell = [...document.querySelectorAll('table tbody > tr > td:last-child')]
            .find((td) => td.textContent.startsWith('Delete'));
          const button = [...cell.querySelectorAll('button')]
            .find((b) => b.textContent.startsWith('Delete'))
            .getBoundingClientRect();
          const boxRight = column.right - parseFloat(getComputedStyle(cell, '::before').right);
          return [button.left - column.left, boxRight - button.right];
        }"""
    )
    assert abs(left - right) <= 1, (left, right)
    assert left > 20, left


async def _assert_compare_words_line_up(page: Any) -> None:
    """The words, not the boxes: "Compare with" has a border and padding."""
    starts = await page.evaluate(
        """() => {
          const start = (el, text) => {
            const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
            while (walk.nextNode()) {
              const at = walk.currentNode.data.indexOf(text);
              if (at < 0) continue;
              const range = document.createRange();
              range.setStart(walk.currentNode, at);
              range.setEnd(walk.currentNode, at + text.length);
              return range.getBoundingClientRect().left;
            }
            return null;
          };
          const rows = [...document.querySelectorAll('table tbody > tr')];
          const site = rows.find((r) => r.querySelector('button[aria-expanded="true"]'));
          const scan = rows.find((r) => start(r, 'Compare with') !== null);
          return [start(site, 'Open latest scan'), start(scan, 'Compare with')];
        }"""
    )
    assert None not in starts, starts
    assert abs(starts[0] - starts[1]) <= 1, starts


async def _assert_site_actions_even(page: Any) -> None:
    table = page.get_by_role("table", name="Public reports by site", exact=False)
    heading = table.locator("thead th").last.get_by_text("Actions", exact=True)
    row = table.locator(":scope > tbody > tr").first
    cell = row.locator(":scope > td").last
    open_link = row.get_by_role("link", name=re.compile(r"^Open latest scan"))
    again_link = row.get_by_role("link", name=re.compile(r"^Scan again"))
    heading_box = await heading.bounding_box()
    cell_box = await cell.bounding_box()
    open_box = await open_link.bounding_box()
    again_box = await again_link.bounding_box()
    assert heading_box and cell_box and open_box and again_box
    # Both boxes include their 4px of side padding (px-1), so their left
    # edges line up exactly when their words do.
    assert abs(open_box["x"] - heading_box["x"]) <= 1, (open_box, heading_box)
    left = open_box["x"] - cell_box["x"]
    right = cell_box["x"] + cell_box["width"] - (again_box["x"] + again_box["width"])
    assert abs(left - right) <= 1, (left, right)
    assert left <= 13, left


async def test_a_new_sort_order_is_announced(new_page: Any) -> None:
    """The order is said in a live region (SC 4.1.3), not in a visible line."""
    if not (DIST / "index.html").exists():
        pytest.skip("Build the frontend first")
    page = await _open_reports(new_page, [_site(index, 1) for index in reversed(range(3))])
    order = page.get_by_role("status").filter(has_text="Sorted by")
    await playwright_async.expect(order).to_have_text("Sorted by Scanned, newest first.")
    table = page.get_by_role("table", name="Public reports by site", exact=False)
    await table.get_by_role("button", name="Pages", exact=False).click()
    await playwright_async.expect(order).to_contain_text("Sorted by Pages")
    await playwright_async.expect(table.locator("thead th").nth(4)).not_to_have_attribute(
        "aria-sort", "none"
    )
    # The Scans column, and sorting by it, are gone.
    await playwright_async.expect(
        table.locator("thead").get_by_role("button", name=re.compile(r"^Scans\b"))
    ).to_have_count(0)


async def test_reports_page_has_no_last_scanned_card_but_shows_a_running_scan(
    new_page: Any,
) -> None:
    """The heading, a running scan's banner, then the table (2026-10-30).

    The "11 sites · 27 scans" line and the "Last scanned" card were removed:
    the table's first row is the latest site, with "Open latest scan".
    """
    if not (DIST / "index.html").exists():
        pytest.skip("Build the frontend first")
    running = _scan(20, "running", site="https://site3.example/")
    sites = [
        _site(1, 0),
        _site(2, 0),
        {
            "site_url": "https://site3.example/",
            "scan_count": 1,
            "report_count": 0,
            "most_recent": running,
            "most_recent_report": None,
            "most_recent_report_issue_count": None,
            "most_recent_report_occurrence_count": None,
            "scans": [running],
        },
    ]
    api_paths: list[str] = []
    page = await _open_reports(new_page, sites, api_paths)
    await playwright_async.expect(
        page.get_by_role("region", name="Last scanned site")
    ).to_have_count(0)
    await playwright_async.expect(page.locator("main h1 + p")).to_have_count(0)
    await playwright_async.expect(
        page.get_by_text(re.compile(r"\d+ sites? · \d+ scans?"))
    ).to_have_count(0)
    # The landing page never loads a report's issues.
    assert not any(re.fullmatch(r"/api/scans/\d+/issues", path) for path in api_paths), api_paths
    # The running scan's banner names the site; its page count joins once the
    # scan's own progress loads, which this test's stubbed API does not serve.
    await playwright_async.expect(
        page.get_by_text(re.compile(r"^Scanning site3\.example"))
    ).to_be_visible()
    await playwright_async.expect(
        page.get_by_role("link", name="View progress of the scan of site3.example", exact=True)
    ).to_have_attribute("href", "/app/scans/20")
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)


def _waiting(
    waiting_id: int, address: str, place: int, report: int | None = None, *, kept: bool = True
) -> dict[str, Any]:
    return {
        "id": waiting_id,
        "address": address,
        "continues_report": report,
        "place": place,
        "added_at": "2026-12-19T10:00:00+00:00",
        "kept_if_axcess_quits": kept,
    }


async def test_scans_waiting_to_start_show_under_the_running_one(new_page: Any) -> None:
    """A second scan waits in line instead of being refused (2026-12-19).

    Each waiting scan is a bar under the running one, in order, saying in
    words that it waits and where it stands, with Cancel scan; a line under
    them says they start one at a time, that quitting keeps them (since
    2026-12-22), and that the running scan carries on first. A scan with a
    password in its start address says on its own bar that a quit forgets it.
    """
    if not (DIST / "index.html").exists():
        pytest.skip("Build the frontend first")
    running = _scan(20, "running", site="https://site3.example/")
    sites = [
        {
            "site_url": "https://site3.example/",
            "scan_count": 1,
            "report_count": 0,
            "most_recent": running,
            "most_recent_report": None,
            "most_recent_report_issue_count": None,
            "most_recent_report_occurrence_count": None,
            "scans": [running],
        },
    ]
    queue = {
        "running_scan_id": 20,
        "running_address": "https://site3.example/",
        "waiting": [
            _waiting(1, "https://lsa.example/", 1),
            _waiting(2, "https://site1.example/", 2, report=7, kept=False),
        ],
        "max_waiting": 10,
    }
    page = await _open_reports(new_page, sites, queue=queue)

    waiting = page.get_by_role("list").filter(has_text="Waiting to")
    await playwright_async.expect(waiting.get_by_role("listitem")).to_have_text(
        [
            re.compile(r"^Waiting to scan lsa\.example · starts next"),
            re.compile(r"^Waiting to continue site1\.example \(report #7\) · number 2 in line"),
        ]
    )
    await playwright_async.expect(
        page.get_by_role("heading", name="Scans waiting to start", exact=True)
    ).to_have_count(1)
    footer = page.get_by_text("Waiting scans start one at a time, in this order.", exact=False)
    await playwright_async.expect(footer).to_contain_text(
        "If you quit Axcess, it keeps the scans that are waiting and starts them when you open "
        "it again."
    )
    await playwright_async.expect(footer).to_contain_text(
        "A scan that is running when you quit carries on first. If it uses a sign-in, it waits "
        "for you: select Continue scan to sign in again."
    )
    forgotten = (
        "If you quit Axcess before this scan starts, Axcess forgets it, because it never saves "
        "the password in a start address."
    )
    await playwright_async.expect(waiting.get_by_role("listitem").nth(1)).to_contain_text(forgotten)
    await playwright_async.expect(waiting.get_by_role("listitem").nth(0)).not_to_contain_text(
        forgotten
    )
    # The running scan's banner is still first.
    await playwright_async.expect(
        page.get_by_text(re.compile(r"^Scanning site3\.example"))
    ).to_be_visible()
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)

    asked: list[str] = []

    async def accept(dialog: Any) -> None:
        asked.append(dialog.message)
        await dialog.accept()

    page.once("dialog", accept)
    await page.get_by_role("button", name="Cancel scan of lsa.example", exact=True).click()

    notice = page.get_by_role("status").filter(has_text="Cancelled the waiting scan")
    await playwright_async.expect(notice).to_have_text(
        "Cancelled the waiting scan of lsa.example. It will not start."
    )
    assert asked and asked[0].startswith("Cancel the waiting scan of lsa.example?"), asked
    await playwright_async.expect(notice).to_be_focused()
    await playwright_async.expect(waiting.get_by_role("listitem")).to_have_text(
        [re.compile(r"^Waiting to continue site1\.example \(report #7\) · starts next")]
    )


def _site_with(scan: dict[str, Any]) -> dict[str, Any]:
    """A site whose one report is ``scan``."""
    return {
        "site_url": scan["seed_url"],
        "scan_count": 1,
        "report_count": 1,
        "most_recent": scan,
        "most_recent_report": scan,
        "most_recent_report_issue_count": 0,
        "most_recent_report_occurrence_count": 0,
        "scans": [scan],
    }


async def test_a_scan_that_carried_on_by_itself_says_so(new_page: Any) -> None:
    """It started without anyone pressing anything, so its bar says why
    (2026-12-22)."""
    if not (DIST / "index.html").exists():
        pytest.skip("Build the frontend first")
    url = "https://site3.example/"
    queue = {
        "running_scan_id": 20,
        "running_address": url,
        "running_carried_on": True,
        "waiting": [],
        "max_waiting": 10,
    }
    page = await _open_reports(new_page, [_site_with(_scan(20, "running", site=url))], queue=queue)
    await playwright_async.expect(
        page.get_by_text(
            "Axcess closed during this scan, so it carried on when Axcess opened again."
        )
    ).to_be_visible()
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)


async def test_a_continued_scans_page_limit_counts_on_top_of_earlier_pages(
    new_page: Any,
) -> None:
    """A run's page limit is for the pages it adds, and the bar counts the
    whole report's: 3 pages from before and a limit of 7 stop at 10. The bar
    used to say "3 of 7 pages (the page limit)" (2026-12-22)."""
    if not (DIST / "index.html").exists():
        pytest.skip("Build the frontend first")
    url = "https://site3.example/"
    page = await _open_reports(new_page, [_site_with(_scan(20, "running", site=url))])
    detail = {
        "id": 20,
        "seed_url": url,
        "address": url,
        "site_url": url,
        "page_count": 3,
        "status": "running",
        "coverage": {
            "page_limit": 7,
            "runs": [
                {"run": 1, "page_limit": 10, "pages_at_start": 0},
                {"run": 2, "page_limit": 7, "pages_at_start": 3},
            ],
        },
        "progress": {"stage": "scanning", "discovered": 14, "completed": 3},
    }
    await page.route("**/api/scans/20", lambda route: route.fulfill(json=detail))
    await page.reload(wait_until="networkidle")
    await playwright_async.expect(
        page.get_by_text("(3 of 10 pages (the page limit), 14 found so far)")
    ).to_be_visible()


async def test_scans_cut_off_that_need_a_sign_in_get_a_bar_with_continue_scan(
    new_page: Any,
) -> None:
    """They cannot carry on by themselves (the developer's request,
    2026-12-22): the bar says why, and Continue scan opens the sign-in window
    again, for a sign-in scan and for one signed in to Google."""
    if not (DIST / "index.html").exists():
        pytest.skip("Build the frontend first")
    site, google = "https://members.example/", "https://files.example/"
    cut_off = {"can_continue": True}
    sites = [
        _site_with({**_scan(91, "interrupted", site=site), **cut_off, "continue_sign_in": "site"}),
        _site_with(
            {**_scan(92, "interrupted", site=google), **cut_off, "continue_sign_in": "google"}
        ),
        # Cut off, with no sign-in: it carries on by itself, so it has no bar.
        _site_with(
            {
                **_scan(93, "interrupted", site="https://open.example/"),
                **cut_off,
                "continue_sign_in": None,
            }
        ),
    ]
    page = await _open_reports(new_page, sites)
    await _route_scan_detail(page, 91, site, _continue_options(site_sign_in=True))
    await _route_scan_detail(
        page,
        92,
        google,
        _continue_options(
            google_sign_in_used=True,
            documents={
                "limit": 0,
                "not_checked": 0,
                "timed_out": 0,
                "waiting": 0,
                "google_sign_in": 2,
            },
        ),
    )
    sent: list[Any] = []

    sign_in = {
        "sign_in_id": "abc123",
        "status": "awaiting_authentication",
        "window_open": True,
        "error": None,
        "keep_minutes": 30,
        "forget_in_seconds": None,
        "already_waiting": False,
        "settings": None,
        "continues_report": 91,
        "google": None,
    }

    async def continue_scan(route: Any) -> None:
        sent.append(route.request.post_data_json)
        await route.fulfill(status=202, json={"local_sign_in": sign_in})

    await page.route("**/api/scans/91/continue", continue_scan)
    await page.route("**/api/local-sign-ins/abc123", lambda route: route.fulfill(json=sign_in))
    region = page.get_by_role("region", name="Scans that need you to sign in again")
    await playwright_async.expect(region.get_by_role("listitem")).to_have_text(
        [
            re.compile(
                r"^Not finished: members\.example \(report #91\)Axcess closed before this scan "
                r"finished\. Sign in to the site again to continue it\."
            ),
            re.compile(
                r"^Not finished: files\.example \(report #92\)Axcess closed before this scan "
                r"finished\. Sign in to Google again to continue it\."
            ),
        ]
    )
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)

    # A scan that was signed in to Google starts with that sign-in on.
    button = region.get_by_role("button", name=re.compile(r"report #92, files\.example$"))
    await button.focus()
    await page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog", name="Continue report #92 (files.example)?")
    await playwright_async.expect(
        dialog.get_by_role("switch", name="Sign in to Google for Google files")
    ).to_be_checked()
    await page.keyboard.press("Escape")
    await playwright_async.expect(button).to_be_focused()

    # A sign-in scan: the window opens, and the dialog waits for the person.
    button = region.get_by_role("button", name=re.compile(r"report #91, members\.example$"))
    await button.focus()
    await page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog", name="Continue report #91 (members.example)?")
    await dialog.get_by_role("button", name="Continue scan").click()
    await playwright_async.expect(
        dialog.get_by_role("button", name="I\u2019m signed in, continue scan")
    ).to_be_visible()
    assert len(sent) == 1
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)


async def test_a_report_opens_on_its_progress_while_its_scan_runs(new_page: Any) -> None:
    """A report with pages opens on Issues once its scan has ended, and on its
    progress while the scan runs: also when the browser still holds a copy
    from before the scan went on, as right after Continue scan (the
    developer's report, 2026-12-24)."""
    if not (DIST / "index.html").exists():
        pytest.skip("Build the frontend first")
    url = "https://unfinished.example/"
    status = "interrupted"
    progress_now = {
        "stage": "scanning",
        "discovered": 20,
        "completed": 14,
        "pending": 5,
        "leased": 1,
        "failed": 0,
        "images_seen": 0,
        "rendered_pages": 14,
        "static_pages": 0,
        "eta": {
            "state": "estimating",
            "min_seconds": None,
            "max_seconds": None,
            "based_on_pages": 0,
        },
        "recent_pages": [],
        "in_flight_pages": [],
    }

    def site() -> dict[str, Any]:
        cut_off = status == "interrupted"
        return _site_with(
            {**_scan(91, status, site=url), "page_count": 14, "can_continue": cut_off}
        )

    async def sites(route: Any) -> None:
        await route.fulfill(json=[site()])

    async def detail(route: Any) -> None:
        running = status == "running"
        # As slow as a real answer can be: the old copy shows meanwhile.
        await asyncio.sleep(0.3)
        await route.fulfill(
            json={
                "id": 91,
                "seed_url": url,
                "address": url,
                "site_url": url,
                "status": status,
                "started_at": "2026-12-12 14:02:00",
                "finished_at": None,
                "page_count": 14,
                "methods_used": [],
                "coverage": {"unvisited": None, "page_limit": 100},
                "continuing": None if running else _continue_options(),
                "progress": progress_now if running else None,
            }
        )

    async def continue_scan(route: Any) -> None:
        nonlocal status
        status = "running"
        await route.fulfill(status=202, json={"scan_id": 91})

    page = await _open_reports(new_page, [site()])
    await page.route("**/api/sites", sites)
    await page.route("**/api/scans/91", detail)
    await page.route("**/api/scans/91/continue", continue_scan)
    opened: list[str] = []
    page.on("framenavigated", lambda frame: opened.append(frame.url))
    progress = re.compile(r"/scans/91$")

    await page.get_by_role("button", name=re.compile(r"^Continue scan")).first.click()
    await page.get_by_role("dialog").get_by_role("button", name="Continue scan").click()
    await page.wait_for_url(progress)
    await playwright_async.expect(
        page.get_by_role("heading", name="Scan in progress", exact=True)
    ).to_be_visible()
    # The report so far is one button away, once a page is saved.
    await playwright_async.expect(
        page.get_by_role("link", name="See the issues found so far", exact=True)
    ).to_have_attribute("href", re.compile(r"/scans/91/issues$"))
    await page.go_back()

    # The report's own row, with pages saved already.
    await page.get_by_role("button", name=re.compile("unfinished.example")).first.click()
    link = page.get_by_role("link", name="Open Report #91")
    await playwright_async.expect(link).to_have_attribute("href", progress)
    assert not any("/issues" in address for address in opened), opened

    # Ended: the same address opens the report.
    status = "completed"
    await page.goto(page.url.split("/scans", 1)[0] + "/scans/91")
    await page.wait_for_url(re.compile(r"/scans/91/issues"))


async def test_a_running_scan_row_says_how_many_pages_it_has_so_far(new_page: Any) -> None:
    """The list's own count is written when the scan ends, so the row said 0."""
    if not (DIST / "index.html").exists():
        pytest.skip("Build the frontend first")
    running = _scan(20, "running", site="https://site3.example/")
    site = {
        "site_url": "https://site3.example/",
        "scan_count": 1,
        "report_count": 0,
        "most_recent": running,
        "most_recent_report": None,
        "most_recent_report_issue_count": None,
        "most_recent_report_occurrence_count": None,
        "scans": [running],
    }
    page = await _open_reports(new_page, [site])
    detail = {**running, "page_count": 12, "coverage": {"page_limit": None}}

    async def scan(route: Any) -> None:
        await route.fulfill(json=detail)

    await page.route("**/api/scans/20", scan)
    await page.reload()
    table = page.get_by_role("table", name="Public reports by site", exact=False)
    await table.get_by_role("button", name=re.compile("site3.example")).click()
    row = table.locator("tbody tr").filter(has=page.get_by_role("link", name="Open Report #20"))
    await playwright_async.expect(row.get_by_role("cell", name="12", exact=True)).to_be_visible()
    # It goes on by itself: the banner asks every few seconds.
    detail["page_count"] = 1250
    await playwright_async.expect(row.get_by_role("cell", name="1,250", exact=True)).to_be_visible(
        timeout=15_000
    )


async def test_a_scan_waiting_for_its_connection_says_so_on_reports(new_page: Any) -> None:
    """The banner and the status badge say it waits, not "Scanning" (2026-12-11).

    A scan whose site stopped answering is held until it answers again
    (audit/crawler/connection.py). Its progress is not served here, so the
    banner reads the list's own ``waiting_for_connection``.
    """
    if not (DIST / "index.html").exists():
        pytest.skip("Build the frontend first")
    held = {**_scan(20, "running", site="https://site3.example/"), "waiting_for_connection": True}
    sites = [
        {
            "site_url": "https://site3.example/",
            "scan_count": 1,
            "report_count": 0,
            "most_recent": held,
            "most_recent_report": None,
            "most_recent_report_issue_count": None,
            "most_recent_report_occurrence_count": None,
            "scans": [held],
        },
    ]
    page = await _open_reports(new_page, sites)
    await playwright_async.expect(
        page.get_by_text(re.compile(r"^Waiting for the connection to site3\.example"))
    ).to_be_visible()
    await playwright_async.expect(page.get_by_text(re.compile(r"^Scanning site3"))).to_have_count(0)
    table = page.get_by_role("table", name="Public reports by site", exact=False)
    await table.get_by_role("button", name=re.compile("site3.example")).click()
    # The row's badge; a second copy, for the other layout, is hidden at 320 px.
    await playwright_async.expect(
        table.get_by_text("Scan status: Waiting for connection", exact=True).locator("visible=true")
    ).to_have_count(1)
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)


async def test_back_brings_the_table_back_as_it_was(new_page: Any) -> None:
    """Sort, search, open sites and scroll survive going to a report and back.

    Back used to bring the table back sorted by date, with every site
    closed, so the reader had to find their place again.
    """
    if not (DIST / "index.html").exists():
        pytest.skip("Build the frontend first")
    sites = [_site(index, 1) for index in reversed(range(8))]
    page = await new_page(viewport={"width": 1280, "height": 600})

    async def respond(route: Any) -> None:
        path = route.request.url.split("reports.test", 1)[-1].split("?", 1)[0]
        if path == "/api/sites":
            await route.fulfill(json=sites)
        elif path.startswith("/api/"):
            await route.fulfill(status=404, json={"detail": "Unavailable"})
        elif path.startswith("/app/assets/"):
            await route.fulfill(path=str(DIST / path.removeprefix("/app/")))
        else:
            await route.fulfill(path=str(DIST / "index.html"))

    await page.route("**/*", respond)
    await page.goto("http://reports.test/app/scans", wait_until="networkidle")
    table = page.get_by_role("table", name="Public reports by site", exact=False)
    await table.locator("thead").get_by_role("button", name=re.compile(r"^Site\b")).click()
    toggle = table.get_by_role("button", name="Show all 2 scans for site3.example")
    await toggle.click()
    await playwright_async.expect(
        table.get_by_role("button", name="Hide all 2 scans for site3.example")
    ).to_have_attribute("aria-expanded", "true")
    # The view is in the URL, and changing it added no history entries.
    await playwright_async.expect(page).to_have_url(re.compile(r"sort=site_asc"))
    await playwright_async.expect(page).to_have_url(re.compile(r"open=https%3A%2F%2Fsite3"))
    assert await page.evaluate("history.length") == 2
    await page.evaluate("window.scrollTo(0, 400)")
    link = table.get_by_role("link", name=re.compile(r"^Open latest scan of site5\.example"))
    # Clicking scrolls the link into view first; the place to come back to
    # is where the page is when the reader leaves it.
    await link.scroll_into_view_if_needed()
    scrolled = await page.evaluate("window.scrollY")
    assert scrolled > 0, scrolled

    await link.click()
    await page.wait_for_url(re.compile(r"/app/scans/\d+$"))
    await page.go_back()

    await playwright_async.expect(
        table.get_by_role("button", name="Hide all 2 scans for site3.example")
    ).to_have_attribute("aria-expanded", "true")
    await playwright_async.expect(table.locator("thead th").first).to_have_attribute(
        "aria-sort", "ascending"
    )
    await page.wait_for_function(f"Math.abs(window.scrollY - {scrolled}) < 40")
    await page.context.close()


async def test_sites_stay_open_when_coming_back_by_the_navigation(new_page: Any) -> None:
    """The navigation's "Reports" carries no view; the tab remembers it.

    Testers opened a site, went to a report, came back by the navigation
    and had to open the site again every time (2026-10-28).
    """
    if not (DIST / "index.html").exists():
        pytest.skip("Build the frontend first")
    sites = [_site(index, 1) for index in reversed(range(4))]
    page = await new_page(viewport={"width": 1280, "height": 800})

    async def respond(route: Any) -> None:
        path = route.request.url.split("reports.test", 1)[-1].split("?", 1)[0]
        if path == "/api/sites":
            await route.fulfill(json=sites)
        elif path.startswith("/api/"):
            await route.fulfill(status=404, json={"detail": "Unavailable"})
        elif path.startswith("/app/assets/"):
            await route.fulfill(path=str(DIST / path.removeprefix("/app/")))
        else:
            await route.fulfill(path=str(DIST / "index.html"))

    await page.route("**/*", respond)
    await page.goto("http://reports.test/app/scans", wait_until="networkidle")
    table = page.get_by_role("table", name="Public reports by site", exact=False)
    reports_nav = page.get_by_role("navigation").get_by_role("link", name="Reports", exact=True)

    async def leave_and_come_back() -> None:
        await table.get_by_role("link", name=re.compile(r"^Open latest scan of site1\.")).click()
        await page.wait_for_url(re.compile(r"/app/scans/\d+$"))
        await reports_nav.first.click()
        await page.wait_for_url(re.compile(r"/app/scans(\?|$)"))

    await table.get_by_role("button", name="Show all 2 scans for site2.example").click()
    await table.locator("thead").get_by_role("button", name=re.compile(r"^Pages\b")).click()
    await leave_and_come_back()
    await playwright_async.expect(
        table.get_by_role("button", name="Hide all 2 scans for site2.example")
    ).to_have_attribute("aria-expanded", "true")
    await playwright_async.expect(table.locator("thead th").nth(4)).not_to_have_attribute(
        "aria-sort", "none"
    )
    # Put back by replacing the entry, so Back still leaves the page.
    await playwright_async.expect(page).to_have_url(re.compile(r"open=https%3A%2F%2Fsite2"))

    # Closing is remembered the same way.
    await table.get_by_role("button", name="Hide all 2 scans for site2.example").click()
    await leave_and_come_back()
    await playwright_async.expect(
        table.get_by_role("button", name="Show all 2 scans for site2.example")
    ).to_have_attribute("aria-expanded", "false")

    # A link that names a view opens that view, not the remembered one.
    await table.get_by_role("button", name="Show all 2 scans for site3.example").click()
    await page.goto("http://reports.test/app/scans?open=https%3A%2F%2Fsite1.example%2F")
    await playwright_async.expect(
        table.get_by_role("button", name="Hide all 2 scans for site1.example")
    ).to_be_visible()
    await playwright_async.expect(
        table.get_by_role("button", name="Show all 2 scans for site3.example")
    ).to_be_visible()
    await page.context.close()


def _continue_options(**changes: Any) -> dict[str, Any]:
    """What a report missed, as the scan detail's ``continuing`` says it."""
    return {
        "site_sign_in": False,
        "google_sign_in_used": False,
        "pages_waiting": 5,
        "pages_failed": 0,
        "pages_half_checked": 0,
        "pages_beyond_depth": [],
        "documents": {"limit": 0, "not_checked": 0, "timed_out": 0, "waiting": 0},
        "documents_checked": True,
        "max_pages": 50,
        "max_depth": 4,
        "max_documents": 200,
        "sign_in_needed": False,
        **changes,
    }


async def _route_scan_detail(page: Any, scan_id: int, site: str, options: dict[str, Any]) -> None:
    """The report's own data, which the Continue scan dialog reads when it opens."""

    async def detail(route: Any) -> None:
        await route.fulfill(
            json={
                "id": scan_id,
                "seed_url": site,
                "address": site,
                "site_url": site,
                "status": "interrupted",
                "started_at": "2026-12-12 14:02:00",
                "finished_at": None,
                "coverage": {"unvisited": None},
                "continuing": options,
            }
        )

    await page.route(f"**/api/scans/{scan_id}", detail)


async def test_an_unfinished_report_offers_continue_scan_in_place_of_scan_again(
    new_page: Any,
) -> None:
    """A report cut off when Axcess closed, with pages still waiting, is
    "Not finished" and offers Continue scan, not Scan again (the developer's
    decision, 2026-11-20). Continue opens a dialog first (2026-12-18), then
    carries on the same report and opens its progress page."""
    if not (DIST / "index.html").exists():
        pytest.skip("Build the frontend first")
    url = "https://unfinished.example/"
    unfinished = {**_scan(71, "interrupted", site=url), "page_count": 142, "can_continue": True}
    older = _scan(70, "completed", site=url)
    site = {
        "site_url": url,
        "scan_count": 2,
        "report_count": 2,
        "most_recent": unfinished,
        "most_recent_report": unfinished,
        "most_recent_report_issue_count": 4,
        "most_recent_report_occurrence_count": 9,
        "scans": [unfinished, older],
    }
    page = await _open_reports(new_page, [site])
    await _route_scan_detail(page, 71, url, _continue_options())
    sent: list[Any] = []

    async def continue_scan(route: Any) -> None:
        sent.append(route.request.post_data_json)
        await route.fulfill(status=202, json={"scan_id": 71})

    await page.route("**/api/scans/71/continue", continue_scan)
    table = page.get_by_role("table", name="Public reports by site", exact=False)
    row = table.locator(":scope > tbody > tr").first
    button = row.get_by_role(
        "button", name=re.compile(r"^Continue scan\W+report #71, unfinished\.example$")
    )
    await playwright_async.expect(button).to_be_visible()
    await playwright_async.expect(
        row.get_by_role("link", name=re.compile(r"^Scan again"))
    ).to_have_count(0)
    # Its own status, in words: not finished, not stopped.
    await row.get_by_role("button", name=re.compile(r"^Show all 2 scans")).click()
    # One visible badge; the hidden sizing rows (SizerRows) copy its words.
    await playwright_async.expect(
        table.get_by_text("Scan status: Not finished", exact=True).locator("visible=true")
    ).to_have_count(1)
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)

    # By keyboard: it opens a dialog first, and Escape starts nothing and
    # puts focus back on the button.
    await button.focus()
    await page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog", name="Continue report #71 (unfinished.example)?")
    await playwright_async.expect(dialog).to_be_visible()
    await playwright_async.expect(
        dialog.get_by_role("switch", name="Visit the pages found but not visited")
    ).to_be_checked()
    await playwright_async.expect(
        dialog.get_by_role("spinbutton", name="Maximum pages to add")
    ).to_have_value("50")
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)
    await page.keyboard.press("Escape")
    await playwright_async.expect(dialog).to_be_hidden()
    await playwright_async.expect(button).to_be_focused()
    assert sent == []

    await page.keyboard.press("Enter")
    await dialog.get_by_role("spinbutton", name="Maximum pages to add").fill("20")
    await dialog.get_by_role("button", name="Continue scan").focus()
    await page.keyboard.press("Enter")
    await page.wait_for_url(re.compile(r"/app/scans/71$"))
    # No document was missed, so the run leaves documents out.
    assert sent == [
        {"visit_pages": True, "check_documents": False, "max_depth": 4, "max_pages": 20}
    ]


async def test_continue_scan_says_when_nothing_is_chosen(new_page: Any) -> None:
    """With pages and documents both left out, Continue scan sends nothing
    and says why, and focus goes to the message (SC 3.3.1)."""
    if not (DIST / "index.html").exists():
        pytest.skip("Build the frontend first")
    url = "https://unfinished.example/"
    unfinished = {**_scan(72, "interrupted", site=url), "can_continue": True}
    site = {
        "site_url": url,
        "scan_count": 1,
        "report_count": 1,
        "most_recent": unfinished,
        "most_recent_report": unfinished,
        "most_recent_report_issue_count": 0,
        "most_recent_report_occurrence_count": 0,
        "scans": [unfinished],
    }
    page = await _open_reports(new_page, [site])
    await _route_scan_detail(page, 72, url, _continue_options())
    sent: list[Any] = []
    await page.route("**/api/scans/72/continue", lambda route: sent.append(route))
    table = page.get_by_role("table", name="Public reports by site", exact=False)
    await table.get_by_role("button", name=re.compile(r"^Continue scan")).click()
    dialog = page.get_by_role("dialog", name=re.compile(r"^Continue report #72"))
    await dialog.get_by_role("switch", name="Visit the pages found but not visited").uncheck()
    await dialog.get_by_role("button", name="Continue scan").click()
    alert = dialog.get_by_role("alert")
    await playwright_async.expect(alert).to_have_text(
        "Choose pages, documents or both to continue the scan."
    )
    await playwright_async.expect(alert).to_be_focused()
    assert sent == []


async def test_continue_scan_can_sign_in_to_google_for_google_files(new_page: Any) -> None:
    """New scan's "Sign in to Google for Google files" in the dialog
    (2026-12-19): it says how many Google files wait for it, is needed when
    they are all that is left, and once sent the dialog shows the Google
    sign-in card, to continue from there."""
    if not (DIST / "index.html").exists():
        pytest.skip("Build the frontend first")
    url = "https://unfinished.example/"
    unfinished = {**_scan(73, "interrupted", site=url), "can_continue": True}
    site = {
        "site_url": url,
        "scan_count": 1,
        "report_count": 1,
        "most_recent": unfinished,
        "most_recent_report": unfinished,
        "most_recent_report_issue_count": 0,
        "most_recent_report_occurrence_count": 0,
        "scans": [unfinished],
    }
    page = await _open_reports(new_page, [site])
    documents = {"limit": 0, "not_checked": 0, "timed_out": 0, "waiting": 0, "google_sign_in": 2}
    await _route_scan_detail(page, 73, url, _continue_options(pages_waiting=0, documents=documents))
    sign_in = {
        "sign_in_id": "AbCdEfGhIjKlMnOp",
        "status": "awaiting_authentication",
        "window_open": True,
        "error": None,
        "keep_minutes": 30,
        "already_waiting": False,
        "settings": None,
        "continues_report": 73,
    }
    sent: list[Any] = []

    async def continue_scan(route: Any) -> None:
        sent.append(route.request.post_data_json)
        await route.fulfill(status=202, json={"google_sign_in": sign_in})

    await page.route("**/api/scans/73/continue", continue_scan)
    await page.route(
        f"**/api/google-sign-ins/{sign_in['sign_in_id']}",
        lambda route: route.fulfill(json=sign_in),
    )
    table = page.get_by_role("table", name="Public reports by site", exact=False)
    await table.get_by_role("button", name=re.compile(r"^Continue scan")).click()
    dialog = page.get_by_role("dialog", name=re.compile(r"^Continue report #73"))
    google = dialog.get_by_role("switch", name="Sign in to Google for Google files")
    await playwright_async.expect(google).not_to_be_checked()
    await playwright_async.expect(google).to_have_accessible_description(
        re.compile(r"^2 Google files in this report need a Google sign-in\. Off by default\.")
    )
    # Only those files are left: without the sign-in the run would do nothing.
    await dialog.get_by_role("button", name="Continue scan").click()
    await playwright_async.expect(dialog.get_by_role("alert")).to_have_text(
        "Only Google files that need a Google sign-in are left. Turn on "
        "“Sign in to Google for Google files” to check them."
    )
    assert sent == []

    await google.check()
    await dialog.get_by_role("button", name="Continue scan").click()
    heading = dialog.get_by_role("heading", name="Sign in to Google", level=3)
    await playwright_async.expect(heading).to_be_focused()
    await playwright_async.expect(
        dialog.get_by_role("button", name="I\u2019m signed in to Google, continue scan")
    ).to_be_visible()
    assert sent == [
        {
            "visit_pages": False,
            "check_documents": True,
            "max_documents": 200,
            "google_sign_in": True,
        }
    ]
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)


async def test_continue_scan_asks_again_for_the_start_address_sign_in(new_page: Any) -> None:
    """A report whose start address had a user name and password: Axcess
    keeps neither after a scan (review M5, 2026-12-04), so the Continue scan
    dialog asks for both, by keyboard alone, and sends them with the request
    (the developer chose the dialog, 2026-12-04)."""
    if not (DIST / "index.html").exists():
        pytest.skip("Build the frontend first")
    url = "https://staging.example/"
    unfinished = {
        **_scan(81, "interrupted", site=url),
        "can_continue": True,
        "start_address_sign_in": True,
    }
    site = {
        "site_url": url,
        "scan_count": 1,
        "report_count": 1,
        "most_recent": unfinished,
        "most_recent_report": unfinished,
        "most_recent_report_issue_count": 0,
        "most_recent_report_occurrence_count": 0,
        "scans": [unfinished],
    }
    page = await _open_reports(new_page, [site])
    await _route_scan_detail(page, 81, url, _continue_options(sign_in_needed=True))
    sent: list[Any] = []

    async def continue_scan(route: Any) -> None:
        body = route.request.post_data_json
        sent.append(body)
        if not body or not body.get("password"):
            await route.fulfill(
                status=422,
                json={"error": "Enter them again to continue the scan."},
            )
            return
        await route.fulfill(status=202, json={"scan_id": 81})

    await page.route("**/api/scans/81/continue", continue_scan)
    table = page.get_by_role("table", name="Public reports by site", exact=False)
    button = table.get_by_role(
        "button", name=re.compile(r"^Continue scan\W+report #81, staging\.example$")
    )
    await button.focus()
    await page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog", name="Continue report #81 (staging.example)?")
    await playwright_async.expect(dialog).to_be_visible()
    await playwright_async.expect(dialog.get_by_label("User name")).to_be_visible()
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)

    # Escape closes it, sends nothing, and puts focus back on the button.
    await page.keyboard.press("Escape")
    await playwright_async.expect(dialog).to_be_hidden()
    await playwright_async.expect(button).to_be_focused()
    assert sent == []

    # Without a password the server's refusal shows inside the dialog.
    await page.keyboard.press("Enter")
    await dialog.get_by_label("User name").fill("auditor")
    await dialog.get_by_label("User name").press("Enter")
    await playwright_async.expect(dialog.get_by_role("alert")).to_contain_text("Enter them again")

    await dialog.get_by_label("Password").fill("s3cret")
    await dialog.get_by_label("Password").press("Enter")
    await page.wait_for_url(re.compile(r"/app/scans/81$"))
    assert sent[-1] == {
        "visit_pages": True,
        "check_documents": False,
        "max_depth": 4,
        "max_pages": 50,
        "user_name": "auditor",
        "password": "s3cret",
    }


async def test_the_columns_keep_their_widths_from_page_to_page(new_page: Any) -> None:
    """Every page of sites has the same column widths (the developer's
    request, 2026-12-18), and the table never scrolls up and down.

    The hidden sizing rows hold every site in the list, not only the page's,
    so a long address or a longer rule check on one page widens its column
    on every page. Their zero-height boxes are ``relative``, so a status
    badge's screen-reader-only words stay clipped inside them: before, they
    sat 14px below the table and gave its region a scroll bar of its own.
    """
    if not (DIST / "index.html").exists():
        pytest.skip("Build the frontend first")
    sites = [_site(index, 3) for index in reversed(range(1, 24))]
    # Only the last page has a long address and a lone rule check.
    long_url = "https://www.engineering-department.example/about/history-and-traditions/"
    sites[-1] = {**sites[-1], "site_url": long_url}
    sites[-1]["most_recent_report"] = {**sites[-1]["most_recent_report"], "rule_checks": ["alfa"]}
    page = await _open_reports(new_page, sites)
    await page.set_viewport_size({"width": 1600, "height": 900})
    table = page.get_by_role("table", name="Public reports by site", exact=False)
    region = page.get_by_role("region", name="Public reports table")
    pagination = page.get_by_role("navigation", name="Public reports: page controls", exact=True)

    async def widths() -> list[float]:
        return await table.locator("thead th").evaluate_all(
            "els => els.map(e => Math.round(e.getBoundingClientRect().width))"
        )

    first = await widths()
    assert await region.evaluate("el => el.scrollHeight <= el.clientHeight")
    pages = ["1"]
    for number in ("2", "3"):
        await pagination.get_by_role("button", name=f"Page {number} of public reports").click()
        await playwright_async.expect(
            pagination.get_by_role("button", name=f"Page {number} of public reports")
        ).to_have_attribute("aria-current", "page")
        pages.append(number)
        assert await widths() == first, (pages, first, await widths())
        assert await region.evaluate("el => el.scrollHeight <= el.clientHeight"), pages
