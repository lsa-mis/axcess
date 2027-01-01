"""A scan finds sound that plays by itself on a page a site serves.

Chromium holds such sound back on a page with an address until a person presses
something, and lets it play on a blank one. The tests of the motion check write
their pages into a blank one, so they all passed while no scan could find any
sound (WCAG 2.2 SC 1.4.2 Audio Control, Level A).
"""

from __future__ import annotations

import asyncio
import http.server
import shutil
import sqlite3
import threading
from functools import partial
from pathlib import Path

import pytest

from audit.analyzer.visual.base import RULE_AUTOPLAY_AUDIO_NO_CONTROL
from audit.crawler.orchestrator import CrawlConfig, run_crawl

pytestmark = pytest.mark.integration

_CHIME = Path(__file__).parents[1] / "fixtures" / "tool_comparison" / "assets" / "harbor-chime.wav"
_PAGES = {
    "index.html": "<a href=by_code.html>1</a> <a href=by_script.html>2</a>"
    " <a href=stops.html>3</a>",
    "by_code.html": "<audio autoplay loop src=chime.wav></audio>",
    "by_script.html": "<audio loop src=chime.wav></audio>"
    "<script>document.querySelector('audio').play()</script>",
    "stops.html": "<button aria-controls=chime onclick=chime.pause()>Stop the sound</button>"
    "<audio id=chime autoplay loop src=chime.wav></audio>",
}


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return


def test_sound_that_starts_by_itself_is_found(
    tmp_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AUDIT_BLOB_DIR", str(tmp_path / "blobs"))
    site = tmp_path / "site"
    site.mkdir()
    shutil.copy(_CHIME, site / "chime.wav")
    for name, body in _PAGES.items():
        (site / name).write_text(
            f"<!doctype html><html lang=en><title>{name}</title><main><h1>{name}</h1>{body}</main>",
            encoding="utf-8",
        )
    with http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(_Quiet, directory=str(site))
    ) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            config = CrawlConfig(
                js_eager=True,
                seed_url=f"http://127.0.0.1:{server.server_address[1]}/",
                max_pages=4,
                rps=100.0,
                workers=2,
                vlm_enabled=False,
                semantic_enabled=False,
                interaction_checks_enabled=False,
                visual_checks_enabled=True,
            )
            scan_id = asyncio.run(run_crawl(tmp_db, config)).scan_id
        finally:
            server.shutdown()
    found = tmp_db.execute(
        "SELECT p.url_normalized, f.rule_id FROM page_a11y_findings f"
        " JOIN pages p ON p.id = f.page_id WHERE f.scan_id = ? AND f.pipeline = 'visual'",
        (scan_id,),
    ).fetchall()
    assert sorted((row[0].rsplit("/", 1)[1], row[1]) for row in found) == [
        ("by_code.html", RULE_AUTOPLAY_AUDIO_NO_CONTROL),
        ("by_script.html", RULE_AUTOPLAY_AUDIO_NO_CONTROL),
    ]
