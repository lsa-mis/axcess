"""A crawl counts the pages the focus and motion checks finished on.

Two of the three pages in tests/fixtures/site/check_counts/ replace something
of the browser's that a check needs, as a real page's own code can. On one the
focus check fails and the motion check does not, and on the other it is the
reverse. The report has to say "2 of 3 pages checked" for each: with no count
(before migration 0058), a check that failed looked like one that found
nothing.
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from audit.crawler.orchestrator import CrawlConfig, run_crawl
from audit.db import repo
from audit.web.server import _methods_used, _scan_method_coverage

from .test_saved_copy_styles_crawl import _serve

pytestmark = pytest.mark.integration


def test_a_page_a_check_failed_on_is_not_counted(
    tmp_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AUDIT_BLOB_DIR", str(tmp_path / "blobs"))
    with _serve() as base:
        config = CrawlConfig(
            js_eager=True,
            seed_url=f"{base}/check_counts/",
            max_pages=3,
            rps=100.0,
            workers=1,
            vlm_enabled=False,
            semantic_enabled=False,
            interaction_checks_enabled=False,
            visual_checks_enabled=True,
        )
        scan_id = asyncio.run(run_crawl(tmp_db, config)).scan_id

    scan = dict(tmp_db.execute("SELECT * FROM scans WHERE id = ?", (scan_id,)).fetchone())
    assert scan["page_count"] == 3
    counts = repo.check_counts(tmp_db, scan_id)
    assert (counts["focus"], counts["visual"]) == ({"pages": 2}, {"pages": 2})
    rows = {
        row["key"]: (row["state"], row["result"])
        for row in _methods_used(scan, _scan_method_coverage(tmp_db, scan_id), counts)
    }
    assert rows["focus"] == ("partial", "2 of 3 pages checked")
    assert rows["visual"] == (
        "partial",
        "2 of 3 pages checked; reading order not compared, because the vision model was off",
    )
    assert rows["documents"] == ("checked", "No documents found to check")
    # What the motion check found on the page the focus check failed on is kept.
    found = tmp_db.execute(
        "SELECT rule_id FROM page_a11y_findings WHERE scan_id = ? AND pipeline = 'visual'",
        (scan_id,),
    ).fetchall()
    assert [row["rule_id"] for row in found] == ["visual-motion-no-pause"]
