"""A scan that stops in the middle of a page goes on from the check it stopped at.

The developer's request, 2026-12-25: the checks that are written down are not run
again, the others are, and the report is the one an undisturbed scan makes.
"""

from __future__ import annotations

import asyncio
import contextlib
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from audit.analyzer.browser_check import CheckResult
from audit.analyzer.focus.check import FocusCheck
from audit.analyzer.keyboard.check import KeyboardCheck
from audit.crawler.orchestrator import CrawlConfig, run_crawl
from audit.db import repo
from audit.web import continuing

from .test_saved_copy_styles_crawl import _serve

pytestmark = pytest.mark.integration


def _found(conn: sqlite3.Connection, scan_id: int) -> list[tuple[Any, ...]]:
    rows = conn.execute(
        "SELECT pipeline, rule_id, target_hash, revealed_by, screenshot_hash IS NOT NULL "
        "FROM page_a11y_findings WHERE scan_id = ? ORDER BY 1, 2, 3",
        (scan_id,),
    )
    return [tuple(row) for row in rows]


@pytest.mark.parametrize("ends", ["stopped", "browser lost"])
def test_only_the_checks_that_were_not_done_run_again(
    tmp_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ends: str
) -> None:
    monkeypatch.setenv("AUDIT_BLOB_DIR", str(tmp_path / "blobs"))
    ran: list[str] = []
    interrupt = False
    keyboard, focus = KeyboardCheck.run, FocusCheck.run

    async def keyboard_runs(self: KeyboardCheck, page: Any, visit: Any) -> CheckResult:
        ran.append("keyboard")
        return await keyboard(self, page, visit)

    async def focus_runs(self: FocusCheck, page: Any, visit: Any) -> CheckResult:
        nonlocal interrupt
        ran.append("focus")
        if interrupt and ends == "stopped":
            raise asyncio.CancelledError
        if interrupt:
            interrupt = False
            await page.close()
            # As a check that took the browser's error for its own.
            return CheckResult(answered=("pages",))
        return await focus(self, page, visit)

    monkeypatch.setattr(KeyboardCheck, "run", keyboard_runs)
    monkeypatch.setattr(FocusCheck, "run", focus_runs)
    with _serve() as base:
        config = CrawlConfig(
            js_eager=True,
            seed_url=f"{base}/known_issues/",
            max_pages=1,
            rps=100.0,
            workers=1,
            vlm_enabled=False,
            semantic_enabled=False,
            # It runs the checks again on each page state it opens.
            interaction_checks_enabled=False,
        )
        whole = asyncio.run(run_crawl(tmp_db, config)).scan_id
        assert ran == ["keyboard", "focus"]
        ran.clear()
        interrupt = True
        with contextlib.suppress(asyncio.CancelledError):
            asyncio.run(run_crawl(tmp_db, config))
        scan = dict(tmp_db.execute("SELECT * FROM scans ORDER BY id DESC LIMIT 1").fetchone())
        assert scan["id"] != whole
        if ends == "stopped":
            interrupt = False
            continuing.prepare_run(tmp_db, scan, None, config)
            asyncio.run(run_crawl(tmp_db, config))
    assert ran == ["keyboard", "focus", "focus"]
    assert _found(tmp_db, scan["id"]) == _found(tmp_db, whole) != []
    assert repo.check_counts(tmp_db, scan["id"]) == repo.check_counts(tmp_db, whole)
    assert tmp_db.execute("SELECT count(*) FROM page_progress").fetchone()[0] == 0
