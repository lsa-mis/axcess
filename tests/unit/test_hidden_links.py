"""The hidden-link check for the Documents tab: marking, scan isolation, memory.

The browser part runs in ``tests/integration/test_hidden_links_browser.py``.
"""

from __future__ import annotations

import gzip
import sqlite3
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

from audit.blob_store import BlobStore
from audit.db import linked_files as store
from audit.linked_files import hidden_links
from audit.web.page_inspector import InspectionUnavailableError

FILE = "https://a.test/files/map.pdf"


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    hidden_links.clear_cache()
    yield
    hidden_links.clear_cache()


def test_prepare_marks_the_links_the_inspector_marks() -> None:
    body = (
        b"<html><head><link rel='stylesheet' href='/site.css'><style>a{color:red}</style>"
        b"<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'\">"
        b"<script>document.title='x'</script></head><body>"
        b"<a href='/files/map.pdf'>Map</a>"
        b"<a href='https://a.test/files/map.pdf'>Map again</a>"
        b"<a href='/files/other.pdf'>Other</a>"
        b"<a href='#top'>Top</a>"
        b"<noscript><a href='/files/map.pdf'>No script</a></noscript>"
        b"<template><a href='/files/map.pdf'>Template</a></template>"
        b"<iframe src='/files/map.pdf' title='Map'></iframe>"
        b"</body></html>"
    )
    html, count = hidden_links.prepare(body, "https://a.test/", FILE, "nav{display:none}</style>")

    # Two links and the frame; not the other file, the in-page link, or
    # anything in <noscript> or <template>.
    assert count == 3
    assert html.count('data-axcess-doc-link="') == 3
    assert "<script" not in html and "<noscript" not in html
    assert "site.css" not in html and "color:red" not in html
    assert "Content-Security-Policy" not in html
    # The saved CSS goes last in <head>, and cannot end its element early.
    assert "<style>nav{display:none}<\\/style></style></head>" in html


def _scan(conn: sqlite3.Connection, host: str, html: bytes | None) -> tuple[int, int]:
    scan = conn.execute(
        "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'completed', '{}')",
        (f"https://{host}/",),
    ).lastrowid
    page = conn.execute(
        "INSERT INTO pages (scan_id, url_normalized, render_mode, rendered_html) "
        "VALUES (?, ?, 'js', ?)",
        (scan, f"https://{host}/", gzip.compress(html) if html is not None else None),
    ).lastrowid
    return int(scan or 0), int(page or 0)


def _file(conn: sqlite3.Connection, scan: int, page: int, url: str = FILE) -> int:
    file_id = store.upsert_file(
        conn, scan_id=scan, url=url, file_type="pdf", found_by="extension", off_site=False
    )
    assert file_id is not None
    store.add_ref(conn, scan_id=scan, file_id=file_id, page_id=page, how="link", link_text="Map")
    return file_id


@pytest.fixture
def saved_css(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every page has saved CSS, without writing style blobs."""

    def fake(
        conn: sqlite3.Connection, blob_store: BlobStore, *, scan_id: int, page_id: int
    ) -> tuple[str, str]:
        return "nav{display:none}", "etag"

    monkeypatch.setattr("audit.web.page_inspector.saved_styles_css", fake)


# A full address, so it reaches FILE from a page on any host.
PAGE = (
    b"<html><head></head><body><nav>"
    b"<a href='https://a.test/files/map.pdf'>Map</a></nav></body></html>"
)


@pytest.mark.usefixtures("saved_css")
def test_only_this_reports_pages_that_reach_the_file_are_read(
    tmp_db: sqlite3.Connection, tmp_path: Path
) -> None:
    blobs = BlobStore(tmp_path / "blobs")
    scan_a, page_a = _scan(tmp_db, "a.test", PAGE)
    scan_b, page_b = _scan(tmp_db, "b.test", PAGE)
    file_a = _file(tmp_db, scan_a, page_a)
    file_b = _file(tmp_db, scan_b, page_b, "https://b.test/files/map.pdf")
    # A page of report A that does not link to the file.
    other_page = int(
        tmp_db.execute(
            "INSERT INTO pages (scan_id, url_normalized, render_mode) VALUES (?, ?, 'js')",
            (scan_a, "https://a.test/other"),
        ).lastrowid
        or 0
    )

    gathered = hidden_links.gather(tmp_db, blobs, scan_a, file_a, [page_a, page_b, other_page])
    assert gathered is not None
    assert [job.page_id for job in gathered.jobs] == [page_a]
    assert gathered.known == []
    # Report B's file is not reachable through report A.
    assert hidden_links.gather(tmp_db, blobs, scan_a, file_b, [page_b]) is None


def test_a_page_without_saved_css_or_copy_is_not_checked(
    tmp_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_css(*args: object, **kwargs: object) -> tuple[str, str]:
        raise InspectionUnavailableError("This saved copy has no saved styles.", status_code=404)

    monkeypatch.setattr("audit.web.page_inspector.saved_styles_css", no_css)
    blobs = BlobStore(tmp_path / "blobs")
    scan, page = _scan(tmp_db, "a.test", PAGE)
    file_id = _file(tmp_db, scan, page)
    _, bare = _scan(tmp_db, "bare.test", None)
    tmp_db.execute("UPDATE pages SET scan_id = ? WHERE id = ?", (scan, bare))
    store.add_ref(tmp_db, scan_id=scan, file_id=file_id, page_id=bare, how="link", link_text="M")

    gathered = hidden_links.gather(tmp_db, blobs, scan, file_id, [page, bare])
    assert gathered is not None
    assert gathered.jobs == []
    assert sorted((a.page_id, a.hidden) for a in gathered.known) == [(page, None), (bare, None)]


@pytest.mark.usefixtures("saved_css")
async def test_answers_are_remembered_and_failures_are_not(
    tmp_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blobs = BlobStore(tmp_path / "blobs")
    scan, page = _scan(tmp_db, "a.test", PAGE)
    _, failing = _scan(tmp_db, "failing.test", PAGE)
    tmp_db.execute("UPDATE pages SET scan_id = ? WHERE id = ?", (scan, failing))
    file_id = _file(tmp_db, scan, page)
    store.add_ref(tmp_db, scan_id=scan, file_id=file_id, page_id=failing, how="link", link_text="M")
    drawn: list[int] = []

    async def fake_draw(jobs: Sequence[object]) -> dict[int, int | None]:
        ids = [job.page_id for job in jobs]  # type: ignore[attr-defined]
        drawn.extend(ids)
        return {page: 1, failing: None}

    monkeypatch.setattr(hidden_links, "_draw", fake_draw)

    gathered = hidden_links.gather(tmp_db, blobs, scan, file_id, [page, failing])
    assert gathered is not None
    first = await hidden_links.finish(gathered)
    assert sorted((a.page_id, a.links, a.hidden) for a in first) == [
        (page, 1, 1),
        (failing, 1, None),
    ]

    again = hidden_links.gather(tmp_db, blobs, scan, file_id, [page, failing])
    assert again is not None
    # The answer is kept; the page that failed is drawn again.
    assert [a.page_id for a in again.known] == [page]
    assert [job.page_id for job in again.jobs] == [failing]
    assert drawn == [page, failing]
