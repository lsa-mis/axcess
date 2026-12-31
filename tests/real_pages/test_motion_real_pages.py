"""The motion check's metric: what it says about the videos on real pages.

AGENTS.md ("Building a check: real pages first", steps 6 and 7): a check is
measured on a labelled set of real pages, not on pages we wrote. This scans
each page of ``motion_pages.py`` as the app does, one at a time, and scores what
the motion check said about its video. The checks that a scan runs before it run
here too: the keyboard check leaves a page scrolled down, and that once hid five
of these videos from the motion check.

It visits outside sites, so it runs only on request:

    AXCESS_REAL_PAGES=1 uv run pytest tests/real_pages/test_motion_real_pages.py -s

or ``make real-pages``. ``AXCESS_REAL_PAGES_WINDOW=1`` shows the browser window.
It presses no control on a page. It writes ``motion_real_pages.json`` and a
screenshot of each video under ``AXCESS_REAL_PAGES_OUT``, default
``build/real_pages``. Live sites change: a video that is gone fails the run as
"not found", to be relabelled, not silently scored.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from audit.analyzer.visual import probe
from audit.crawler import scan_browser
from audit.crawler.orchestrator import CrawlConfig, run_crawl
from audit.crawler.user_agent import chromium_user_agent

from .motion_pages import PAGES, RealVideo
from .scoring import upper_95

pytestmark = pytest.mark.skipif(
    os.environ.get("AXCESS_REAL_PAGES") != "1",
    reason="visits outside sites; set AXCESS_REAL_PAGES=1 to run",
)

_OUT = Path(os.environ.get("AXCESS_REAL_PAGES_OUT", "build/real_pages"))

# The labelled video, and which of the reported ones it is (-1: none of them).
_WHICH = """([wanted, reported]) => {
  const labelled = [...document.querySelectorAll(wanted)];
  if (!labelled.length) return null;
  const judged = reported.map((selector) => document.querySelector(selector));
  const item = judged.findIndex((video) => labelled.includes(video));
  const video = judged[item] || labelled[0];
  video.scrollIntoView({block: 'center', behavior: 'instant'});
  return {autoplay: video.hasAttribute('autoplay'), item};
}"""

_SAYS = {"none": "fail", "unclear": "unclear", "clear": "not fail"}


def _config(url: str) -> CrawlConfig:
    """A public-website scan of one page. Off is only what comes after the motion
    check, so it cannot change the answer: first of all the two checks that press
    a page's own controls."""
    return CrawlConfig(
        seed_url=url,
        max_pages=1,
        max_depth=1,
        read_sitemaps=False,
        js_eager=True,
        browser_headless=os.environ.get("AXCESS_REAL_PAGES_WINDOW") != "1",
        user_agent=chromium_user_agent(),
        interaction_checks_enabled=False,
        form_error_checks_enabled=False,
        visual_checks_enabled=True,
        responsive_checks_enabled=False,
        capture_screenshots=False,
        image_extraction_enabled=False,
        linked_files_enabled=False,
        vlm_enabled=False,
        semantic_enabled=False,
        ocr_enabled=False,
    )


def score(rows: list[dict[str, Any]]) -> dict[str, Any]:
    scored = [
        r for r in rows if r["expected"] in ("fail", "not fail") and r["predicted"] != "not found"
    ]

    def count(expected: str, *predicted: str) -> int:
        return sum(r["expected"] == expected and r["predicted"] in predicted for r in scored)

    tp, fp = count("fail", "fail"), count("not fail", "fail")
    failing = sum(r["expected"] == "fail" for r in scored)
    return {
        "videos": len(rows),
        "scored": len(scored),
        "tp": tp,
        "fp": fp,
        "fn": failing - tp,
        "precision": tp / (tp + fp) if tp + fp else None,
        "false_discovery_upper_95": upper_95(fp, tp + fp),
        "recall": tp / failing if failing else None,
        # Reported all the same, for a person to decide.
        "failing_not_sure": count("fail", "unclear"),
        "working_button_not_sure": count("not fail", "unclear"),
        "not_found": [r["id"] for r in rows if r["predicted"] == "not found"],
        "confusion": dict(
            Counter(f"{r['expected']} ({r['basis']}) -> {r['predicted']}" for r in rows)
        ),
    }


async def _scan(conn: sqlite3.Connection, video: RealVideo) -> dict[str, Any]:
    """Scan one page; what the motion check said about its labelled video."""
    row = {"id": video.id, "url": video.url, "expected": video.expected, "basis": video.basis}
    row |= {"limit": video.limit, "predicted": "not found", "why": "", "control": ""}
    original = probe.moving_content

    async def moving_content(page: Any, playing: Any = None) -> list[dict[str, Any]]:
        items = await original(page, playing)
        found = await page.evaluate(_WHICH, [video.selector, [i["selector"] for i in items]])
        if found is None:
            return items
        await page.screenshot(path=_OUT / f"motion-{video.id}.png")
        row["starts"] = "autoplay" if found["autoplay"] else "script"
        if found["item"] < 0:
            row.update(predicted="nothing", why=video.limit or "it did not move for long enough")
            return items
        item = items[found["item"]]
        control = item["control"]
        row.update(
            predicted=_SAYS[control["answer"]],
            why=control.get("why", ""),
            control=control.get("name", ""),
        )
        if row["predicted"] == "fail" and not item["by_itself"]:
            row.update(predicted="unclear", why="a check may have started it")
        return items

    probe.moving_content = moving_content
    try:
        await run_crawl(conn, _config(video.url))
    finally:
        probe.moving_content = original
    said = ", ".join(str(row[key]) for key in ("predicted", "why", "control") if row[key])
    print(f"{video.id:<18} expected {video.expected:<9} got {said}", flush=True)
    return row


def _report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Two scores: for the videos the check looks at, and for all of them. People meet both."""
    report = {"looked at": score([r for r in rows if not r["limit"]]), "all": score(rows)}
    print(json.dumps(report, indent=2))
    (_OUT / "motion_real_pages.json").write_text(json.dumps({**report, "rows": rows}, indent=2))
    return report


def test_real_pages(tmp_db: sqlite3.Connection, tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("AUDIT_BLOB_DIR", str(tmp_path / "blobs"))
    # Some videos have sound, and somebody is sitting at this computer.
    args = (*scan_browser.SCAN_BROWSER_ARGS, "--mute-audio")
    monkeypatch.setattr(scan_browser, "SCAN_BROWSER_ARGS", args)
    _OUT.mkdir(parents=True, exist_ok=True)
    gone = _report([asyncio.run(_scan(tmp_db, video)) for video in PAGES])["all"]["not_found"]
    assert not gone, f"relabel these, the live page changed: {gone}"
