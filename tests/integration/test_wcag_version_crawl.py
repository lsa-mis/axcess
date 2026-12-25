"""Both rule engines check a page against its scan's WCAG version.

A real crawl of one page in a hidden browser. Stand-ins for axe and Alfa keep
the version they are asked for: when the page has loaded, and again in each
page state that Click-Through opens. A scan stored before the setting existed
ran the 2.2 rules, so it resumes on them, whatever a new request says.

``tests/unit/test_wcag_version.py`` covers how the setting is stored and read.
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from audit.analyzer.alfa import AlfaAvailability, AlfaResult
from audit.analyzer.alfa_worker import AlfaWorker
from audit.analyzer.axe import AxeAnalyzer
from audit.crawler import orchestrator
from audit.crawler.orchestrator import CrawlConfig, run_crawl
from audit.db import queue

from .test_saved_copy_styles_crawl import _serve

pytestmark = pytest.mark.integration


def _interrupted_scan(conn: sqlite3.Connection, seed: str, config_json: str) -> None:
    scan_id = conn.execute(
        "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'interrupted', ?)",
        (seed, config_json),
    ).lastrowid
    queue.enqueue(
        conn, "fetch", {"scan_id": scan_id, "url": seed, "depth": 0}, dedupe_key=f"{scan_id}:{seed}"
    )


@pytest.mark.parametrize(
    ("stored", "requested", "expected"),
    [(None, "2.1", "2.1"), (None, "2.2", "2.2"), ('{"axe_level": "AA"}', "2.1", "2.2")],
    ids=["new_on_21", "new_on_22", "resumed_from_before_the_setting"],
)
def test_both_engines_get_the_scan_version_at_load_and_in_each_page_state(
    tmp_db: sqlite3.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stored: str | None,
    requested: str,
    expected: str,
) -> None:
    asked: dict[str, list[str]] = {"axe": [], "alfa": []}

    async def axe_run(
        _self: Any, _page: Any, level: str = "AA", version: str = "not given", **_options: Any
    ) -> list[Any]:
        asked["axe"].append(version)
        return []

    async def alfa_submit(
        _self: Any, target: Any, *, level: str, version: str = "not given"
    ) -> asyncio.Task[AlfaResult]:
        asked["alfa"].append(version)

        async def answer() -> AlfaResult:
            return AlfaResult(target.url, 200, (), 0, 0, False)

        return asyncio.create_task(answer())

    monkeypatch.setattr(AxeAnalyzer, "run", axe_run)
    monkeypatch.setattr(AlfaWorker, "submit", alfa_submit)
    monkeypatch.setattr(orchestrator, "alfa_availability", lambda: AlfaAvailability(True))
    monkeypatch.setenv("AUDIT_BLOB_DIR", str(tmp_path / "blobs"))
    with _serve() as base:
        seed = f"{base}/interaction/notifications_menu.html"
        if stored is not None:
            _interrupted_scan(tmp_db, seed, stored)
        summary = asyncio.run(
            run_crawl(
                tmp_db,
                CrawlConfig(
                    seed_url=seed,
                    wcag_version=requested,  # type: ignore[arg-type]
                    js_eager=True,
                    max_pages=1,
                    rps=100.0,
                    workers=1,
                    alfa_enabled=True,
                    vlm_enabled=False,
                    semantic_enabled=False,
                    keyboard_probe_enabled=False,
                    responsive_checks_enabled=False,
                    focus_checks_enabled=False,
                    visual_checks_enabled=False,
                    image_extraction_enabled=False,
                ),
            )
        )

    assert summary.pages_fetched == 1
    for engine, versions in asked.items():
        assert len(versions) > 1, f"{engine} must check the page and at least one page state"
        assert set(versions) == {expected}, engine
