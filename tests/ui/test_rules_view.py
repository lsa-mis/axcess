"""Rule check issues by rule: every occurrence's id, and the rows of one page at a time.

Until 2026-12-24 the screen was sent every row of every rule: 193 MB for a
report of 145,258 occurrences.
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from audit.db.schema import connect
from audit.web import a11y_queries

from ._inspector_case import seed

pytestmark = pytest.mark.ui

RULE = "many-case"
CAPTURE = "<!doctype html><html><body><main><p>Saved.</p></main></body></html>"
MANY = [(f"#n{n}", f'<button id="n{n}"></button>') for n in range(25)]


def _ids(db_path: Path) -> list[int]:
    conn = sqlite3.connect(db_path)
    try:
        rows = "SELECT id FROM page_a11y_findings WHERE rule_id = ? ORDER BY id"
        return [int(row[0]) for row in conn.execute(rows, (RULE,))]
    finally:
        conn.close()


def test_a_rule_has_every_id_and_no_rows(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    """The same groups as with rows, which the issue list is made from."""
    db_path, _, scan_id = seeded_db
    seed(db_path, scan_id, CAPTURE, RULE, MANY)
    conn = connect(db_path)
    try:
        groups = a11y_queries.grouped_by_rule(conn, scan_id)
    finally:
        conn.close()
    for group in groups:
        group["finding_ids"] = [row["id"] for row in group.pop("findings")]
    assert client.get(f"/api/scans/{scan_id}/a11y/by-rule").json()["groups"] == groups
    assert [g["finding_ids"] for g in groups if g["rule_id"] == RULE] == [_ids(db_path)]


def test_rows_are_read_by_id_from_this_report_only(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    db_path, _, scan_id = seeded_db
    seed(db_path, scan_id, CAPTURE, RULE, MANY)
    ids = _ids(db_path)
    conn = sqlite3.connect(db_path)
    try:
        other = conn.execute(
            "INSERT INTO scans (seed_url, status, page_count, finding_count, config_json) "
            "VALUES ('http://other.example/', 'completed', 0, 0, '{}')"
        ).lastrowid
        conn.commit()
    finally:
        conn.close()

    def rows(scan: int | None, *asked: int) -> Any:
        return client.get(f"/api/scans/{scan}/a11y/by-rule/findings", params={"ids": asked})

    # In the order asked. A number of nothing is passed over.
    found = rows(scan_id, ids[12], 10**9, ids[3]).json()["findings"]
    assert [row["id"] for row in found] == [ids[12], ids[3]]
    assert [row["html_snippet"] for row in found] == [MANY[12][1], MANY[3][1]]
    assert rows(other, ids[3]).json() == {"findings": []}
    assert rows(scan_id).json() == {"findings": []}
    assert rows(scan_id, *range(200)).status_code == 200
    assert rows(scan_id, *range(201)).status_code == 422
    assert rows(999_999, ids[3]).status_code == 404


playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect


@pytest.mark.asyncio(loop_scope="module")
async def test_the_screen_loads_the_rows_it_shows(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    base, scan_id = live_server
    seed(seeded_db[0], scan_id, CAPTURE, RULE, MANY)
    ids = _ids(seeded_db[0])
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/a11y/by-rule", wait_until="networkidle")
    region = page.get_by_role("region", name=f"{RULE} occurrences table", exact=True)
    table = page.get_by_role("table", name=f"{RULE} occurrences", exact=True)
    codes = table.locator("pre")
    forward = page.get_by_role("button", name=f"Next page of {RULE} occurrences").first
    await expect(codes).to_have_text([code for _, code in MANY[:10]])
    # All 25 are counted and changed, not the ten on screen.
    await expect(page.get_by_text("Showing 1\u201310 of 25 occurrences").first).to_be_visible()
    await expect(page.get_by_role("button", name="Change status of all 25")).to_be_visible()

    # The old rows stay until the next ones are here, and focus stays put.
    answer = asyncio.Event()
    asked: list[str] = []

    async def hold(route: Any) -> None:
        asked.append(route.request.url)
        await answer.wait()
        await route.continue_()

    await page.route("**/by-rule/findings?*", hold)
    await forward.press("Enter")
    await expect(region).to_have_attribute("aria-busy", "true")
    await expect(codes.first).to_have_text(MANY[0][1])
    await expect(forward).to_be_disabled()
    answer.set()
    await expect(codes).to_have_text([code for _, code in MANY[10:20]])
    await expect(forward).to_be_enabled()
    await expect(forward).to_be_focused()
    assert [url.split("?")[1] for url in asked] == ["&".join(f"ids={n}" for n in ids[10:20])]


@pytest.mark.asyncio(loop_scope="module")
async def test_rows_that_do_not_load_are_said_and_the_rest_works(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    base, scan_id = live_server
    seed(seeded_db[0], scan_id, CAPTURE, RULE, MANY)
    page = await new_page(viewport={"width": 1280, "height": 900})
    first = f"ids={_ids(seeded_db[0])[0]}&"

    async def fail(route: Any) -> None:
        if first in route.request.url:
            await route.fulfill(status=500, json={"detail": "The database is busy"})
        else:
            await route.continue_()

    await page.route("**/by-rule/findings?*", fail)
    await page.goto(f"{base}/app/scans/{scan_id}/a11y/by-rule")
    said = page.get_by_role("alert").filter(has_text="These occurrences could not load.")
    await expect(said).to_be_visible()
    await expect(page.get_by_role("button", name="Change status of all 25")).to_be_enabled()
    await page.get_by_role("button", name=f"Next page of {RULE} occurrences").first.click()
    await expect(page.get_by_role("table", name=f"{RULE} occurrences").locator("pre")).to_have_text(
        [code for _, code in MANY[10:20]]
    )
    await expect(said).to_have_count(0)
