"""One WCAG criterion's list: every occurrence, a page at a time.

Until 2026-12-24 the screen asked once, was sent 200 at most, and said "200
occurrences" for a criterion with 36,127. Its status filter had the counts of
the whole report. The screen is routes/A11y.tsx. Its paging, which Pages
visited has too, is hooks/usePagedQuery.ts.
"""

from __future__ import annotations

import asyncio
import re
import sqlite3
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from ._inspector_case import seed

pytestmark = pytest.mark.ui

CAPTURE = "<!doctype html><html><body><main><p>Saved.</p></main></body></html>"
MANY = [(f"#n{n}", f'<button id="n{n}"></button>') for n in range(25)]
#: What each occurrence's code is, in the order of the list: the three that are
#: critical, then the one Alfa found, then the others in the order they were saved.
CODES = [MANY[n][1] for n in (22, 23, 24, 9, *range(9), *range(10, 22))]
COUNTS = {
    "new": 18,
    "reviewing": 7,
    "in_progress": 0,
    "remediated": 0,
    "accepted_risk": 0,
    "false_positive": 0,
}


@pytest.fixture
def many(seeded_db: tuple[Path, Path, int]) -> None:
    """25 occurrences of WCAG 4.1.2, 7 of them being reviewed, and 4 of another criterion."""
    db_path, _, scan_id = seeded_db
    seed(db_path, scan_id, CAPTURE, "many-case", MANY)
    seed(db_path, scan_id, CAPTURE, "other-case", MANY[:4])
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            UPDATE page_a11y_findings SET wcag_sc = '1.4.3', status = 'reviewing'
             WHERE rule_id = 'other-case';
            UPDATE page_a11y_findings SET impact = 'critical'
             WHERE target_selector IN ('#n22', '#n23', '#n24');
            UPDATE page_a11y_findings SET pipeline = 'alfa' WHERE target_selector = '#n9';
            UPDATE page_a11y_findings SET status = 'reviewing'
             WHERE target_selector IN ('#n0', '#n1', '#n2', '#n3', '#n4', '#n5', '#n6');
            UPDATE scans SET axe_pages_scanned = 2;
            """
        )
        conn.commit()
    finally:
        conn.close()


def test_the_pages_together_are_the_whole_list(
    client: TestClient, seeded_db: tuple[Path, Path, int], many: None
) -> None:
    def asked(**query: Any) -> Any:
        answer = client.get(
            f"/api/scans/{seeded_db[2]}/a11y/findings", params={"wcag_sc": "4.1.2", **query}
        )
        assert answer.status_code == 200
        return answer.json()

    pages = [asked(limit=10, offset=offset) for offset in (0, 10, 20, 30)]
    assert [len(page["findings"]) for page in pages] == [10, 10, 5, 0]
    assert [row["html_snippet"] for page in pages for row in page["findings"]] == CODES
    for page in pages:
        assert (page["total"], page["by_status"]) == (25, COUNTS)

    some = asked(status="reviewing", limit=5)
    assert {row["status"] for row in some["findings"]} == {"reviewing"}
    assert (len(some["findings"]), some["total"], some["by_status"]) == (5, 7, COUNTS)
    assert asked(status="remediated") == {"findings": [], "total": 0, "by_status": COUNTS}
    # As the rows have it: a word that is no status leaves nothing out.
    assert asked(status="all")["total"] == 25
    # Best practice, which has no criterion: none here.
    assert asked(wcag_sc="")["total"] == 0


playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect


def _codes(page: Any) -> Any:
    name = "Rule check occurrences for WCAG 4.1.2, most serious impact first"
    return page.get_by_role("table", name=name, exact=True).locator("pre")


async def _open(new_page: Any, live_server: tuple[str, int], screen: str) -> Any:
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/{screen}", wait_until="networkidle")
    return page


async def _hold(page: Any) -> asyncio.Event:
    """Keep every later page of the list back until the event is set."""
    answer = asyncio.Event()

    async def wait(route: Any) -> None:
        await answer.wait()
        await route.continue_()

    await page.route("**/a11y/findings?*", wait)
    return answer


@pytest.mark.asyncio(loop_scope="module")
async def test_every_occurrence_can_be_reached(
    live_server: tuple[str, int], many: None, new_page: Any
) -> None:
    page = await _open(new_page, live_server, "a11y?wcag_sc=4.1.2")
    codes = _codes(page)
    await expect(codes).to_have_text(CODES[:10])
    line = page.get_by_text("25 occurrences, most serious impact first.", exact=True)
    await expect(line).to_be_visible()
    await expect(page.get_by_text("Showing 1\u201310 of 25 occurrences").first).to_be_visible()

    # The old rows stay until the next ones are here, and focus stays put.
    answer = await _hold(page)
    region = page.get_by_role("region", name="Rule check occurrences table", exact=True)
    forward = page.get_by_role("button", name="Next page of occurrences").first
    await forward.press("Enter")
    await expect(region).to_have_attribute("aria-busy", "true")
    await expect(codes).to_have_text(CODES[:10])
    await expect(forward).to_be_disabled()
    answer.set()
    await expect(codes).to_have_text(CODES[10:20])
    await expect(forward).to_be_focused()

    # The address has the page: a reload, and the way back from one occurrence.
    await page.reload(wait_until="networkidle")
    await expect(codes).to_have_text(CODES[10:20])
    await page.get_by_role("link", name="Open the evidence for this occurrence").first.click()
    await expect(codes).to_have_count(0)
    trail = page.get_by_role("navigation", name="Breadcrumb")
    await trail.get_by_role("link", name="Rule check issues by WCAG criterion").click()
    await expect(codes).to_have_text(CODES[10:20])
    await forward.click()
    await expect(codes).to_have_text(CODES[20:])


@pytest.mark.asyncio(loop_scope="module")
async def test_the_status_filter_counts_this_criterion_only(
    live_server: tuple[str, int],
    many: None,
    new_page: Any,
    choose_filter: Callable[..., Awaitable[None]],
) -> None:
    page = await _open(new_page, live_server, "a11y?wcag_sc=4.1.2&page=3")
    codes = _codes(page)
    await expect(codes).to_have_text(CODES[20:])
    await page.get_by_role("button", name="Filter issues").click()
    await expect(page.get_by_role("radio", name="Reviewing 7", exact=True)).to_be_visible()

    # The number is right before the rows are here, and the list starts over.
    answer = await _hold(page)
    await choose_filter(page, "Status", "reviewing", menu="Filter issues")
    line = page.get_by_text("7 occurrences, most serious impact first.", exact=True)
    await expect(line).to_be_visible()
    assert urlsplit(page.url).query == "wcag_sc=4.1.2&status=reviewing"
    answer.set()
    await expect(codes).to_have_text([code for _, code in MANY[:7]])
    await choose_filter(page, "Status", "remediated", menu="Filter issues")
    await expect(page.get_by_text("No occurrences have the status Fixed.")).to_be_visible()


@pytest.mark.asyncio(loop_scope="module")
async def test_a_new_status_keeps_the_readers_place(
    live_server: tuple[str, int], many: None, new_page: Any
) -> None:
    page = await _open(new_page, live_server, "a11y?wcag_sc=4.1.2&page=2")
    codes = _codes(page)
    menu = page.get_by_role("combobox", name=re.compile(r"^Status for occurrence \d+$")).nth(4)
    await expect(menu).to_have_attribute("data-value", "new")
    # The list loads again with the status it saved.
    async with page.expect_response(lambda r: urlsplit(r.url).path.endswith("/a11y/findings")):
        await menu.press("r")  # finds Reviewing
        await page.keyboard.press("Enter")
    await expect(menu).to_have_attribute("data-value", "reviewing")
    await expect(menu).to_be_focused()
    await expect(codes).to_have_text(CODES[10:20])
    await expect(page.get_by_text("Page 2 of 3").first).to_be_visible()


@pytest.mark.asyncio(loop_scope="module")
async def test_a_list_that_does_not_load_never_says_none(
    live_server: tuple[str, int], many: None, new_page: Any
) -> None:
    page = await _open(new_page, live_server, "a11y")

    async def fail(route: Any) -> None:
        await route.fulfill(status=500, json={"detail": "The database is busy"})

    await page.route("**/a11y/findings?*", fail)
    await page.goto(f"{page.url}?wcag_sc=4.1.2")
    said = page.get_by_role("alert").filter(has_text="These occurrences could not load.")
    await expect(said).to_be_visible()
    await expect(page.get_by_text(re.compile("^(0|No) occurrences"))).to_have_count(0)


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.parametrize(
    ("screen", "rows"), [("a11y?wcag_sc=4.1.2&", "occurrences"), ("pages?", "pages")]
)
async def test_a_page_past_the_end_shows_the_last_one(
    live_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    many: None,
    new_page: Any,
    screen: str,
    rows: str,
) -> None:
    """Both screens page the same way, and the address follows."""
    conn = sqlite3.connect(seeded_db[0])
    try:  # 25 pages, with the two that are there.
        conn.executemany(
            "INSERT INTO pages (scan_id, url_normalized, status_code, render_mode)"
            " VALUES (?, ?, 200, 'static')",
            [(seeded_db[2], f"http://example.com/more/{n}") for n in range(23)],
        )
        conn.commit()
    finally:
        conn.close()
    page = await _open(new_page, live_server, f"{screen}page=99")
    await expect(page.get_by_text(f"Showing 21\u201325 of 25 {rows}").first).to_be_visible()
    assert page.url.endswith("page=3")
    back = page.get_by_role("button", name=f"Previous page of {rows}").first
    await back.press("Enter")
    await expect(page.get_by_text(f"Showing 11\u201320 of 25 {rows}").first).to_be_visible()
    await expect(back).to_be_focused()
    assert page.url.endswith("page=2")
