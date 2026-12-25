"""A scan keeps a page's results while a person changes many statuses.

A large change holds the database until it is done, for up to a few seconds. A
scan that saves meanwhile must wait. Until 2026-12-24 it did not when it had just
read something: SQLite said "database is locked" at once, and the page lost what
a click had shown on it, or its documents.
"""

from __future__ import annotations

import gzip
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from audit.analyzer.axe import AxeViolation
from audit.analyzer.interaction.base import RevealedViolation, StateCapture
from audit.crawler.orchestrator import CrawlSummary, _persist_interaction
from audit.crawler.url_policy import HostScope
from audit.db import repo
from audit.db.schema import connect, write_batch
from audit.linked_files.tracker import LinkedFileTracker

SITE = "https://site.example/"

ISSUE = AxeViolation(
    rule_id="image-alt",
    impact="critical",
    help="Images must have alternative text",
    help_url="https://example.test/image-alt",
    wcag_sc="1.1.1",
    wcag_scs="1.1.1",
    wcag_level="A",
    target_selector="#menu img",
    failure_summary="Element does not have an alt attribute",
    html_snippet="<img>",
)


def _seed_page(conn: sqlite3.Connection) -> tuple[int, int]:
    scan = conn.execute(
        "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'running', '{}')", (SITE,)
    )
    scan_id = int(scan.lastrowid or 0)
    page_id = repo.upsert_page(
        conn,
        scan_id=scan_id,
        url_normalized=SITE,
        status_code=200,
        title="Site",
        render_mode="js",
        html_hash="a" * 64,
    )
    return scan_id, page_id


@contextmanager
def _statuses_being_saved(scan: sqlite3.Connection) -> Iterator[None]:
    """Another connection has the database for a moment, as a large change does."""
    path = Path(scan.execute("PRAGMA database_list").fetchone()["file"])
    has_it = threading.Event()

    def change() -> None:
        conn = connect(path)
        with write_batch(conn, immediate=True):
            has_it.set()
            time.sleep(0.2)
        conn.close()

    thread = threading.Thread(target=change)
    thread.start()
    assert has_it.wait(5)
    yield
    thread.join()


def _count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])  # noqa: S608


def test_what_a_click_showed_is_saved(tmp_db: sqlite3.Connection) -> None:
    scan_id, page_id = _seed_page(tmp_db)
    summary = CrawlSummary(scan_id=scan_id, seed_url=SITE)
    context = SimpleNamespace(conn=tmp_db, scan_id=scan_id, summary=summary)
    menu = StateCapture(
        state_key="menu", revealed_by="Menu", path_labels=("Menu",), html=gzip.compress(b"<img>")
    )
    with _statuses_being_saved(tmp_db):
        _persist_interaction(
            cast(Any, context),
            page_id=page_id,
            findings=(RevealedViolation(violation=ISSUE, revealed_by="Menu", state_key="menu"),),
            states=1,
            screenshots={},
            captures=(menu,),
        )
    assert _count(tmp_db, "page_a11y_findings") == 1
    assert _count(tmp_db, "page_dom_states") == 1


def test_a_pages_documents_are_saved(tmp_db: sqlite3.Connection) -> None:
    scan_id, page_id = _seed_page(tmp_db)
    host = "site.example"
    tracker = LinkedFileTracker(
        tmp_db, scan_id=scan_id, scope=HostScope(host, host, host), allow_subdomains=False
    )
    with _statuses_being_saved(tmp_db):
        tracker.record_page(page_id=page_id, base_url=SITE, body=b'<a href="/guide.pdf">Guide</a>')
    assert _count(tmp_db, "linked_files") == 1
    assert _count(tmp_db, "linked_file_refs") == 1
