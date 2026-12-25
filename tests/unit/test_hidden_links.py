"""The hidden-link check for the Documents tab: marking, scan isolation, memory, warm-up.

The browser part runs in ``tests/integration/test_hidden_links_browser.py``.
"""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import re
import sqlite3
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from audit.blob_store import BlobStore
from audit.db import linked_files as store
from audit.linked_files import hidden_links
from audit.web.page_inspector import InspectionUnavailableError

FILE = "https://a.test/files/map.pdf"
OTHER = "https://a.test/files/other.pdf"


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    hidden_links.clear_cache()
    yield
    hidden_links.clear_cache()


def test_prepare_marks_each_link_with_the_file_it_reaches() -> None:
    body = (
        b"<html><head><link rel='stylesheet' href='/site.css'><style>a{color:red}</style>"
        b"<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'\">"
        b"<script>document.title='x'</script></head><body>"
        b"<a href='/files/map.pdf'>Map</a>"
        b"<a href='https://a.test/files/map.pdf'>Map again</a>"
        b"<a href='/files/other.pdf'>Other</a>"
        b"<a href='/files/not-in-the-report.pdf'>Not in the report</a>"
        b"<a href='#top'>Top</a>"
        b"<noscript><a href='/files/map.pdf'>No script</a></noscript>"
        b"<template><a href='/files/map.pdf'>Template</a></template>"
        b"<iframe src='/files/map.pdf' title='Map'></iframe>"
        b"</body></html>"
    )
    html, counts = hidden_links.prepare(
        body, "https://a.test/", {FILE: 7, OTHER: 8}, "nav{display:none}</style>"
    )

    # Two links and the frame for one file, one link for the other; never a
    # file the report does not list, the in-page link, or anything in
    # <noscript> or <template>.
    assert counts == {7: 3, 8: 1}
    assert html.count('data-axcess-doc-link="7"') == 3
    assert html.count('data-axcess-doc-link="8"') == 1
    assert "<script" not in html and "<noscript" not in html
    assert "site.css" not in html and "color:red" not in html
    assert "Content-Security-Policy" not in html
    # The saved CSS goes last in <head>, and cannot end its element early.
    assert "<style>nav{display:none}<\\/style></style></head>" in html


def test_prepare_marks_a_link_drawn_in_an_svg() -> None:
    body = b'<svg><a xlink:href="/files/map.pdf"><text>Map</text></a></svg>'
    _, counts = hidden_links.prepare(body, "https://a.test/", {FILE: 7}, "")
    assert counts == {7: 1}


def test_prepare_keeps_the_pages_own_doctype() -> None:
    # An older one has a browser lay the page out by older rules, as in the scan.
    old = '<!DOCTYPE html PUBLIC "-//W3C//DTD HTML 4.01 Transitional//EN">'
    for before in ("", "<!-- <!doctype html> -->\n", '<?xml version="1.0"?>\n'):
        html, _ = hidden_links.prepare(f"{before}{old}<p>Text".encode(), "https://a.test/", {}, "")
        assert html.startswith(old)
    html, _ = hidden_links.prepare(b"<p>Text", "https://a.test/", {}, "")
    assert "<!doctype" not in html.lower()


def _scan(
    conn: sqlite3.Connection, host: str, html: bytes | None, config: str = "{}"
) -> tuple[int, int]:
    scan = conn.execute(
        "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'completed', ?)",
        (f"https://{host}/", config),
    ).lastrowid
    page = _page(conn, int(scan or 0), f"https://{host}/", html)
    return int(scan or 0), page


def _page(conn: sqlite3.Connection, scan: int, url: str, html: bytes | None) -> int:
    return int(
        conn.execute(
            "INSERT INTO pages (scan_id, url_normalized, render_mode, rendered_html) "
            "VALUES (?, ?, 'js', ?)",
            (scan, url, gzip.compress(html) if html is not None else None),
        ).lastrowid
        or 0
    )


def _file(conn: sqlite3.Connection, scan: int, pages: Sequence[int], url: str = FILE) -> int:
    file_id = store.upsert_file(
        conn, scan_id=scan, url=url, file_type="pdf", found_by="extension", off_site=False
    )
    assert file_id is not None
    for page in pages:
        store.add_ref(
            conn, scan_id=scan, file_id=file_id, page_id=page, how="link", link_text="Map"
        )
    return file_id


@pytest.fixture
def saved_css(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every page has saved CSS, without writing style blobs."""

    def fake(
        conn: sqlite3.Connection, blob_store: BlobStore, *, scan_id: int, page_id: int
    ) -> tuple[str, str]:
        return "nav{display:none}", "etag"

    monkeypatch.setattr("audit.web.page_inspector.saved_styles_css", fake)


# Full addresses, so they reach the files from a page on any host.
PAGE = (
    b"<html><head></head><body><nav>"
    b"<a href='https://a.test/files/map.pdf'>Map</a>"
    b"<a href='https://a.test/files/other.pdf'>Other</a></nav></body></html>"
)


class _Draws:
    """A stand-in for the browser: every link hidden, every call recorded."""

    def __init__(self, fail: Sequence[int] = ()) -> None:
        self.calls: list[tuple[list[int], int]] = []
        self.fail = set(fail)

    async def __call__(
        self, jobs: Sequence[Any], workers: int, browser: Any = None
    ) -> dict[int, dict[int, hidden_links._Tally] | None]:
        self.calls.append(([job.page_id for job in jobs], workers))
        return {
            job.page_id: None
            if job.page_id in self.fail
            else {
                file_id: hidden_links._Tally(hidden=n, screen_reader=0, causes=["display-none"])
                for file_id, n in job.links.items()
            }
            for job in jobs
        }


@pytest.mark.usefixtures("saved_css")
def test_only_this_reports_pages_that_reach_the_file_are_read(
    tmp_db: sqlite3.Connection, tmp_path: Path
) -> None:
    blobs = BlobStore(tmp_path / "blobs")
    scan_a, page_a = _scan(tmp_db, "a.test", PAGE)
    scan_b, page_b = _scan(tmp_db, "b.test", PAGE)
    file_a = _file(tmp_db, scan_a, [page_a])
    file_b = _file(tmp_db, scan_b, [page_b], "https://b.test/files/map.pdf")
    # A page of report A that does not link to the file.
    other_page = _page(tmp_db, scan_a, "https://a.test/other", PAGE)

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
    bare = _page(tmp_db, scan, "https://a.test/bare", None)
    file_id = _file(tmp_db, scan, [page, bare])

    gathered = hidden_links.gather(tmp_db, blobs, scan, file_id, [page, bare])
    assert gathered is not None
    assert gathered.jobs == []
    assert sorted((a.page_id, a.hidden) for a in gathered.known) == [(page, None), (bare, None)]


@pytest.mark.usefixtures("saved_css")
async def test_a_page_is_drawn_once_for_every_file_and_failures_are_retried(
    tmp_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blobs = BlobStore(tmp_path / "blobs")
    scan, page = _scan(tmp_db, "a.test", PAGE, '{"workers": 3}')
    failing = _page(tmp_db, scan, "https://a.test/failing", PAGE)
    file_id = _file(tmp_db, scan, [page, failing])
    other = _file(tmp_db, scan, [page], OTHER)
    draws = _Draws(fail=[failing])
    monkeypatch.setattr(hidden_links, "_draw", draws)

    gathered = hidden_links.gather(tmp_db, blobs, scan, file_id, [page, failing])
    assert gathered is not None
    first = await hidden_links.finish(gathered)
    assert sorted((a.page_id, a.links, a.hidden) for a in first) == [
        (page, 1, 1),
        (failing, 1, None),
    ]
    # Drawn as many at a time as the report's Workers setting.
    assert draws.calls == [([page, failing], 3)]

    # The other file on the same page was answered by the same drawing.
    for_other = hidden_links.gather(tmp_db, blobs, scan, other, [page])
    assert for_other is not None
    assert (for_other.jobs, [(a.links, a.hidden) for a in for_other.known]) == ([], [(1, 1)])
    # The page that failed is drawn again; the other is remembered.
    again = hidden_links.gather(tmp_db, blobs, scan, file_id, [page, failing])
    assert again is not None
    assert [a.page_id for a in again.known] == [page]
    assert [job.page_id for job in again.jobs] == [failing]


class _Browser:
    async def close(self) -> None:
        return None

    async def stop(self) -> None:
        return None


@pytest.mark.usefixtures("saved_css")
async def test_the_warm_up_draws_every_linked_page_in_batches_of_workers(
    tmp_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = Path(tmp_db.execute("PRAGMA database_list").fetchone()[2])
    blobs = BlobStore(tmp_path / "blobs")
    scan, home = _scan(tmp_db, "a.test", PAGE, '{"workers": 2}')
    pages = [home] + [_page(tmp_db, scan, f"https://a.test/p{n}", PAGE) for n in range(2)]
    unlinked = _page(tmp_db, scan, "https://a.test/unlinked", PAGE)
    file_id = _file(tmp_db, scan, pages)
    # Another report's page is never drawn.
    other_scan, other_page = _scan(tmp_db, "b.test", PAGE)
    _file(tmp_db, other_scan, [other_page], "https://b.test/files/map.pdf")
    tmp_db.commit()
    draws = _Draws()
    monkeypatch.setattr(hidden_links, "_draw", draws)

    async def launch() -> tuple[Any, Any]:
        return _Browser(), _Browser()

    monkeypatch.setattr(hidden_links, "_launch", launch)

    def connect() -> sqlite3.Connection:
        return sqlite3.connect(db_path)

    await hidden_links.warm_report(connect, blobs, scan)
    drawn = [page for batch, _ in draws.calls for page in batch]
    assert sorted(drawn) == sorted(pages) and unlinked not in drawn
    assert [len(batch) for batch, _ in draws.calls] == [2, 1]
    assert {workers for _, workers in draws.calls} == {2}

    # The table then reads every answer from memory, and the warm-up does
    # not run again for the same report.
    gathered = hidden_links.gather(tmp_db, blobs, scan, file_id, pages)
    assert gathered is not None
    assert gathered.jobs == [] and len(gathered.known) == 3
    await hidden_links.warm_report(connect, blobs, scan)
    assert len(draws.calls) == 2


async def test_one_warm_up_at_a_time_and_a_new_report_replaces_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    started: list[int] = []
    release = asyncio.Event()

    async def slow(connect: Any, blob_store: Any, scan_id: int) -> None:
        started.append(scan_id)
        await release.wait()

    monkeypatch.setattr(hidden_links, "warm_report", slow)
    blobs = BlobStore(tmp_path / "blobs")

    def no_connect() -> sqlite3.Connection:
        raise AssertionError("not used")

    await hidden_links.start_warm(no_connect, blobs, 1)
    first = hidden_links._warm["task"]
    await hidden_links.start_warm(no_connect, blobs, 1)
    assert hidden_links._warm["task"] is first
    await asyncio.sleep(0)
    await hidden_links.start_warm(no_connect, blobs, 2)
    with contextlib.suppress(asyncio.CancelledError):
        await first
    assert first.cancelled()
    await asyncio.sleep(0)
    assert started == [1, 2]
    release.set()
    await hidden_links._warm["task"]


RULE = Path(__file__).parents[2] / "src/audit/rules"


def test_the_rule_runs_as_a_function_with_its_export_line_removed() -> None:
    script = hidden_links.measure_script()
    assert script.startswith("(mark) => {")
    assert not re.search(r"^export ", script, re.MULTILINE)
    assert "function hiddenAtLoad(el)" in script
    # Measured with CSS motion off, as the inspector measures.
    assert "return withoutMotion(document, '*', () => " in script
    assert "[el.getAttribute(mark), hiddenAtLoad(el)]" in script


def test_the_rules_causes_are_the_same_in_every_place_that_names_them() -> None:
    """The JavaScript rule, its types for the app, and the server's order."""
    source = (RULE / "hidden_at_load.js").read_text(encoding="utf-8")
    block = source.split("const HIDDEN_CAUSE_TERMS = {", 1)[1].split("};", 1)[0]
    in_rule = re.findall(r'^\s*"?([a-z-]+)"?:', block, re.MULTILINE)
    types = (RULE / "hidden_at_load.d.ts").read_text(encoding="utf-8")
    in_types = re.findall(r'\|\s*"([a-z-]+)"', types)
    assert in_rule == list(hidden_links._CAUSE_ORDER)
    assert in_types == list(hidden_links._CAUSE_ORDER)


def _states(conn: sqlite3.Connection, page: int, scan: int, keys: Sequence[str]) -> None:
    for key in keys:
        conn.execute(
            "INSERT INTO page_dom_states (page_id, scan_id, state_key, revealed_by, path_labels, "
            "encoding, dom) VALUES (?, ?, ?, ?, '[]', 'gzip', ?)",
            (page, scan, key, key, gzip.compress(PAGE)),
        )


def test_page_states_are_read_only_for_this_reports_page_and_file(
    tmp_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "audit.web.page_inspector.saved_styles_css",
        lambda conn, blob_store, *, scan_id, page_id, state_key="": ("", "etag"),
    )
    blobs = BlobStore(tmp_path / "blobs")
    scan_a, page_a = _scan(tmp_db, "a.test", PAGE)
    scan_b, page_b = _scan(tmp_db, "b.test", PAGE)
    file_a = _file(tmp_db, scan_a, [page_a])
    file_b = _file(tmp_db, scan_b, [page_b], "https://b.test/files/map.pdf")
    _states(tmp_db, page_a, scan_a, ["menu"])

    gathered = hidden_links.gather_states(tmp_db, blobs, scan_a, file_a, page_a)
    assert gathered is not None
    assert [copy.state_key for copy in gathered.copies] == ["", "menu"]
    # Another report's file or page, through this report: refused.
    assert hidden_links.gather_states(tmp_db, blobs, scan_a, file_b, page_b) is None
    assert hidden_links.gather_states(tmp_db, blobs, scan_a, file_a, page_b) is None


def test_a_state_without_saved_css_is_unchecked_and_page_load_without_is_not_checked(
    tmp_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing: set[str] = {"menu"}

    def css(
        conn: sqlite3.Connection,
        blob_store: BlobStore,
        *,
        scan_id: int,
        page_id: int,
        state_key: str = "",
    ) -> tuple[str, str]:
        if state_key in missing:
            raise InspectionUnavailableError(
                "This saved copy has no saved styles.", status_code=404
            )
        return "", "etag"

    monkeypatch.setattr("audit.web.page_inspector.saved_styles_css", css)
    blobs = BlobStore(tmp_path / "blobs")
    scan, page = _scan(tmp_db, "a.test", PAGE)
    file_id = _file(tmp_db, scan, [page])
    _states(tmp_db, page, scan, ["menu", "chat"])

    gathered = hidden_links.gather_states(tmp_db, blobs, scan, file_id, page)
    assert gathered is not None
    assert [copy.state_key for copy in gathered.copies] == ["", "chat"]
    assert gathered.unchecked == 1

    missing.add("")
    hidden_links.clear_cache()
    gathered = hidden_links.gather_states(tmp_db, blobs, scan, file_id, page)
    assert gathered is not None and gathered.known is not None
    assert gathered.known.checked is False
