"""The report's "What was checked" table, in a report with no count of a check's pages.

Axcess counts the pages of the focus check and the motion check since migration
0058. A report made before says "Not recorded" for both. What they found is
still in it, and the table has to say so.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from .test_accessibility_axe import _render_violations, _run_axe

playwright_async = pytest.importorskip("playwright.async_api")

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]


@pytest.mark.parametrize("width", [1280, 320])
async def test_a_check_with_no_page_count_still_says_what_it_found(
    seeded_db: tuple[Path, Path, int], live_server: tuple[str, int], new_page: Any, width: int
) -> None:
    """ "No result" stood beside issue types that the Issues table lists: 27 of
    108 real reports have some from the focus check (2026-12-24)."""
    db_path, _, scan_id = seeded_db
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE scans SET config_json = json_set(config_json, "
            "'$.focus_checks_enabled', json('true'), '$.visual_checks_enabled', json('true')) "
            "WHERE id = ?",
            (scan_id,),
        )
        conn.execute(
            """
            INSERT INTO page_a11y_findings (
                page_id, scan_id, rule_id, help, target_selector, target_hash,
                status, created_at, updated_at, pipeline
            ) SELECT id, scan_id, 'focus-not-obscured', 'A sticky header hides a control',
                     'a#menu', 'seeded-focus', 'new', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP,
                     'focus'
              FROM pages WHERE scan_id = ? ORDER BY id LIMIT 1
            """,
            (scan_id,),
        )
    base, _ = live_server
    page = await new_page(viewport={"width": width, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    # The closed row does not count the two as checks that did not run.
    await playwright_async.expect(
        page.get_by_text(re.compile(r"^\d+ of \d+ checks ran, \d+ not recorded$"))
    ).to_be_visible()
    await page.get_by_role("button", name="What was checked", exact=True).click()
    region = page.get_by_role("region", name="What was checked", exact=True)

    def cells(check: str) -> Any:
        header = page.get_by_role("rowheader", name=check, exact=True)
        return region.get_by_role("row").filter(has=header).get_by_role("cell")

    focus, motion = cells("Focus check"), cells("Motion and reading-order check")
    await playwright_async.expect(focus.nth(0)).to_have_text("Not recorded")
    await playwright_async.expect(focus.nth(1)).to_have_text(
        "Found: 1 issue type. See them in the Issues table"
    )
    # Nothing found, and no record that it ran: never "no issues".
    await playwright_async.expect(motion.nth(0)).to_have_text("Not recorded")
    await playwright_async.expect(motion.nth(1)).to_have_text("No result")
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)
    assert await page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )
