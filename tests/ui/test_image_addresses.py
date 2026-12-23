"""Every screen and export shows the address a page itself has for an image.

Two made-up sites share one image file. ``images`` keeps a file once for every
report, with the address the first scan that saw it found it at, so anything
that shows that address gives the second site's report an address on the first
site. These tests scan both sites and read everything that says where an image
is: the screens' data, the exports, the agents' tool and the question asked of
the AI model. ``tests/unit/test_image_addresses.py`` covers how the addresses are
saved.
"""

from __future__ import annotations

import asyncio
import csv
import gzip
import io
import json
import sqlite3
import time
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from audit import mcp_server
from audit.blob_store import BlobStore
from audit.db import repo
from audit.db.schema import connect
from audit.extractor.downloader import DownloadedImage
from audit.extractor.pipeline import process_page
from audit.occurrence_reviews import save_review
from audit.suggest import context
from audit.synthesizer.findings import synthesize_findings
from audit.web.server import create_app

from .conftest import _pixel_png

pytestmark = pytest.mark.ui

_MIGRATIONS = Path(__file__).resolve().parents[2] / "src" / "audit" / "db" / "migrations"
_DRAWING = '<svg role="img" aria-label="Open today"><text>Open today</text></svg>'

ONE, TWO = "one.example", "two.example"
#: Each site's two pages, and what the code of each has as the image's address.
_PAGES = {
    ONE: {f"https://{ONE}/": "/logo.png", f"https://{ONE}/about": "/img/logo.png?v=2"},
    TWO: {f"https://{TWO}/": "assets/mark.png", f"https://{TWO}/about": f"//cdn.{TWO}/mark.png"},
}
#: Those addresses in full, in the same order.
_OWN = {
    ONE: (f"https://{ONE}/logo.png", f"https://{ONE}/img/logo.png?v=2"),
    TWO: (f"https://{TWO}/assets/mark.png", f"https://cdn.{TWO}/mark.png"),
}
#: The one address ``images`` has, when site one was scanned first.
_STORED = _OWN[ONE][0]
#: A saved page damaged after its first bytes, so that it fails while it is unpacked.
_DAMAGED = gzip.compress(b"<p>Our shop</p>")[:10] + b"\xff" * 20


@dataclass(frozen=True)
class _App:
    client: TestClient
    conn: sqlite3.Connection
    db_path: Path
    blob_dir: Path


@pytest.fixture
def app(tmp_path: Path, migrate_db: Callable[[sqlite3.Connection], None]) -> Iterator[_App]:
    """The app on an empty database. Its start-up work does not run (see the last test)."""
    db_path, blob_dir = tmp_path / "audit.db", tmp_path / "blobs"
    blob_dir.mkdir()
    conn = connect(db_path)
    try:
        migrate_db(conn)
        client = TestClient(create_app(db_path=db_path, blob_dir=blob_dir))
        yield _App(client, conn, db_path, blob_dir)
    finally:
        conn.close()


class _OneFile:
    """Every address gives the same file."""

    def __init__(self, blob_dir: Path) -> None:
        self._data = _pixel_png()
        self._hash, self._path = BlobStore(blob_dir).store(self._data, "image/png")

    async def download(self, url: str) -> DownloadedImage:
        return DownloadedImage(
            url=url,
            content_hash=self._hash,
            blob_path=str(self._path),
            mime="image/png",
            bytes_len=len(self._data),
            width=40,
            height=40,
        )


def _scan(app: _App, site: str, *, keep_code: bool = True) -> int:
    """A finished scan of a site whose every occurrence a person marked to report."""
    conn = app.conn
    pages = _PAGES[site]
    cur = conn.execute(
        "INSERT INTO scans (seed_url, status, page_count, config_json, finished_at) "
        "VALUES (?, 'completed', ?, '{}', CURRENT_TIMESTAMP)",
        (next(iter(pages)), len(pages)),
    )
    scan_id = int(cur.lastrowid or 0)
    for url, src in pages.items():
        element = f'<img src="{src}">'
        body = f"<p>Our shop</p>{element}{_DRAWING}".encode()
        page_id = repo.upsert_page(
            conn,
            scan_id=scan_id,
            url_normalized=url,
            status_code=200,
            title="Our shop",
            render_mode="static",
            html_hash="0" * 64,
            rendered_html=gzip.compress(body) if keep_code else None,
        )
        asyncio.run(
            process_page(
                conn,
                page_id=page_id,
                scan_id=scan_id,
                page_url=url,
                body=body,
                downloader=_OneFile(app.blob_dir),
            )
        )
        repo.upsert_axe_violation(
            conn,
            page_id=page_id,
            scan_id=scan_id,
            rule_id="image-alt",
            wcag_sc="1.1.1",
            wcag_scs="1.1.1",
            wcag_level="A",
            impact="critical",
            help="Images must have alternative text",
            help_url="https://dequeuniversity.com/rules/axe/4.10/image-alt",
            target_selector="img",
            failure_summary="The image has no alt text.",
            html_snippet=element,
            target_hash=f"image-alt-{page_id}",
        )
    repo.upsert_analysis(
        conn,
        image_id=_image_id(app),
        ocr_text="Big sale today",
        ocr_confidence=90.0,
        vlm_classification="essential",
        vlm_rationale="A promotion drawn as a picture.",
        has_text=True,
        model_versions={"ocr": "test"},
    )
    synthesize_findings(conn, scan_id=scan_id)
    for table in ("findings", "page_a11y_findings"):
        conn.execute(
            f"UPDATE {table} SET status = 'in_progress' WHERE scan_id = ?",  # noqa: S608, fixed
            (scan_id,),
        )
    for page_id in _ids(conn, "SELECT id FROM pages WHERE scan_id = ?", scan_id):
        save_review(
            conn,
            scan_id=scan_id,
            page_id=page_id,
            a11y_finding_ids=_ids(
                conn, "SELECT id FROM page_a11y_findings WHERE page_id = ?", page_id
            ),
            page_image_ids=_ids(conn, "SELECT id FROM page_images WHERE page_id = ?", page_id),
            decision="report",
            notes="Checked by a person.",
        )
    return scan_id


def _ids(conn: sqlite3.Connection, sql: str, value: int) -> list[int]:
    return [int(row[0]) for row in conn.execute(sql, (value,)).fetchall()]


def _image_id(app: _App) -> int:
    """The one image file. The drawing has a row of its own."""
    row = app.conn.execute("SELECT id FROM images WHERE has_svg_text = 0").fetchone()
    return int(row["id"])


def _forget(app: _App, scan_id: int) -> None:
    """Make a report one from before the pages' own addresses were saved."""
    app.conn.execute(
        "UPDATE page_images SET src_url = NULL "
        "WHERE page_id IN (SELECT id FROM pages WHERE scan_id = ?)",
        (scan_id,),
    )


def _get(app: _App, path: str) -> bytes:
    response = app.client.get(path)
    assert response.status_code == 200, (path, response.text[:500])
    return response.content


def _export(app: _App, scan_id: int, fmt: str) -> bytes:
    return _get(app, f"/api/scans/{scan_id}/export/{fmt}?draft=acknowledged")


def _sheets(data: bytes) -> str:
    """Everything a workbook says: its cells, and where its links go."""
    said = []
    for sheet in load_workbook(io.BytesIO(data)).worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                said.append(str(cell.value or ""))
                if cell.hyperlink is not None:
                    said.append(str(cell.hyperlink.target or ""))
    return "\n".join(said)


def _surfaces(
    app: _App, scan_id: int, own: tuple[str, str]
) -> Iterator[tuple[str, str, tuple[str, ...]]]:
    """``(name, everything it says, the addresses it should give the image)``.

    ``own`` is the image's address on the report's first page and on its second.
    A list of places gives each place's. A row for the image gives the first
    place's, which is the page it names.
    """
    conn, report, image_id = app.conn, f"/api/scans/{scan_id}", _image_id(app)
    first = own[:1]
    [finding_id] = [
        int(row["id"])
        for row in conn.execute(
            "SELECT id FROM findings WHERE scan_id = ? AND image_id = ?", (scan_id, image_id)
        )
    ]
    yield "Images tab", _get(app, f"{report}/images?group=with_text").decode(), first
    yield "An image's own page", _get(app, f"{report}/images/{image_id}").decode(), first
    yield "List of findings", _get(app, f"{report}/findings").decode(), first
    yield "Findings by fix", _get(app, f"{report}/findings/grouped").decode(), own
    yield "One finding", _get(app, f"/api/findings/{finding_id}").decode(), first
    yield "Issue type", _get(app, f"{report}/issues/image:essential_missing").decode(), own
    evidence = mcp_server.get_finding_evidence(conn, scan_id=scan_id, finding_id=finding_id)
    yield "Agents' tool", json.dumps(evidence), first
    places = conn.execute(
        "SELECT pi.id, pi.page_id FROM page_images pi JOIN pages p ON p.id = pi.page_id "
        "WHERE p.scan_id = ? AND pi.image_id = ? ORDER BY p.id",
        (scan_id, image_id),
    ).fetchall()
    for place, address in zip(places, own, strict=True):
        page = place["page_id"]
        yield f"Page {page}", _get(app, f"{report}/pages/{page}").decode(), (address,)
        asked = context.build(
            conn,
            app.blob_dir,
            scan_id=scan_id,
            occurrence_kind="image",
            occurrence_id=int(place["id"]),
        )
        yield f"Question to the AI model about page {page}", str(asked.image_facts), (address,)
    for fmt in ("csv", "json", "jira", "markdown", "audit", "brief"):
        yield f"Export: {fmt}", _export(app, scan_id, fmt).decode(), own
    yield "Export: xlsx", _sheets(_export(app, scan_id, "xlsx")), own
    yield "Export: its", _sheets(_export(app, scan_id, "its")), ()
    archive = zipfile.ZipFile(io.BytesIO(_get(app, f"{report}/images/export.zip")))
    [listed] = [name for name in archive.namelist() if name.endswith("/images.xlsx")]
    yield "Images ZIP", _sheets(archive.read(listed)), first


def _check(app: _App, scan_id: int, own: tuple[str, str], *, never: str) -> None:
    for name, said, addresses in _surfaces(app, scan_id, own):
        assert never not in said, f"{name} says {never}"
        for address in addresses:
            assert address in said, f"{name} does not say {address}"


@pytest.mark.parametrize(("site", "other"), [(ONE, TWO), (TWO, ONE)])
def test_everything_shows_a_reports_own_addresses(app: _App, site: str, other: str) -> None:
    reports = {scanned: _scan(app, scanned) for scanned in (ONE, TWO)}
    # Both sites' reports have the same two images: the file and the drawing.
    stored = [row[0] for row in app.conn.execute("SELECT src_url_canonical FROM images")]
    assert stored == [_STORED, f"inline-svg://https://{ONE}/#0"]
    _check(app, reports[site], _OWN[site], never=other)


def test_a_list_of_places_gives_each_place_its_own_address(app: _App) -> None:
    """The page and the address in one row belong together."""
    _scan(app, ONE)
    scan_id = _scan(app, TWO)
    own = dict(zip(_PAGES[TWO], _OWN[TWO], strict=True))
    drawings = {url: f"inline-svg://{url}#0" for url in own}
    expected = sorted([*own.items(), *drawings.items()])

    rows = csv.DictReader(io.StringIO(_export(app, scan_id, "csv").decode()))
    assert sorted((row["page_url"], row["image_url"]) for row in rows if row["image_url"]) == (
        expected
    )
    exported = json.loads(_export(app, scan_id, "json"))
    grouped = json.loads(_get(app, f"/api/scans/{scan_id}/findings/grouped"))
    for findings in (
        exported["findings"],
        [finding for group in grouped["groups"] for finding in group["findings"]],
    ):
        places = [place for finding in findings for place in finding["occurrences"]]
        assert sorted((place["page_url"], place["image_url"]) for place in places) == expected
        # A finding's one address is the one at its first place.
        assert {finding["image_url"] for finding in findings} == {
            _OWN[TWO][0],
            f"inline-svg://https://{TWO}/#0",
        }


def test_a_ticket_names_an_address_again_only_where_it_is_another_one(app: _App) -> None:
    """A logo can be on hundreds of pages, so the same address is not repeated for each."""
    _scan(app, ONE)
    scan_id = _scan(app, TWO)
    first, second = _PAGES[TWO]

    def check(jira: str, markdown: str) -> None:
        for fmt, address in (("jira", jira), ("markdown", markdown)):
            lines = _export(app, scan_id, fmt).decode().splitlines()
            assert f"  - {first}, alt='(missing)'" in lines, fmt
            assert f"  - {second}, alt='(missing)', {address}" in lines, fmt
            # A drawing has no address. Its marker only names the page once more.
            assert f"inline-svg://{second}#0" not in "\n".join(lines), fmt

    check(f"image URL: {_OWN[TWO][1]}", f"image: {_OWN[TWO][1]}")
    app.conn.execute(
        "UPDATE page_images SET src_url = '' WHERE image_id = ? AND page_id IN "
        "(SELECT id FROM pages WHERE url_normalized = ?)",
        (_image_id(app), second),
    )
    check("image URL: not saved", "image: address not saved")


def test_an_export_of_an_older_report_has_its_own_addresses(app: _App) -> None:
    """An export works them out first, so one from the command line has them too."""
    _scan(app, ONE)
    scan_id = _scan(app, TWO)
    _forget(app, scan_id)
    listed = f"/api/scans/{scan_id}/images?group=with_text"
    # Until then a screen shows what it had.
    assert _STORED in _get(app, listed).decode()
    assert ONE not in _export(app, scan_id, "csv").decode()
    _check(app, scan_id, _OWN[TWO], never=ONE)


def test_the_images_zip_of_an_older_report_has_its_own_addresses(app: _App) -> None:
    """It reads the list of images, not what the other exports collect."""
    _scan(app, ONE)
    scan_id = _scan(app, TWO)
    _forget(app, scan_id)
    archive = zipfile.ZipFile(
        io.BytesIO(_get(app, f"/api/scans/{scan_id}/images/export.zip")),
    )
    [listed] = [name for name in archive.namelist() if name.endswith("/images.xlsx")]
    said = _sheets(archive.read(listed))
    assert _OWN[TWO][0] in said and ONE not in said


@pytest.mark.parametrize("why", ["its pages' code was not kept", "a migration is still to run"])
def test_a_report_with_no_addresses_of_its_own_shows_the_stored_one(app: _App, why: str) -> None:
    """Every screen and export still works. The stored address is all there is."""
    _scan(app, ONE)
    scan_id = _scan(app, TWO, keep_code=False)
    if why == "a migration is still to run":
        rollback = _MIGRATIONS / "0054_page_image_addresses.rollback.sql"
        app.conn.executescript(rollback.read_text(encoding="utf-8"))
    else:
        _forget(app, scan_id)
    _check(app, scan_id, (_STORED, _STORED), never="Image address not saved")


def test_a_damaged_saved_page_does_not_stop_an_export(app: _App) -> None:
    """An export works the addresses out first. This page's stay as they were."""
    _scan(app, ONE)
    scan_id = _scan(app, TWO)
    _forget(app, scan_id)
    app.conn.execute(
        "UPDATE pages SET rendered_html = ? WHERE scan_id = ? AND url_normalized = ?",
        (_DAMAGED, scan_id, next(iter(_PAGES[TWO]))),
    )
    exported = json.loads(_export(app, scan_id, "json"))
    [image] = [finding for finding in exported["findings"] if not finding["has_svg_text"]]
    assert [place["image_url"] for place in image["occurrences"]] == [_STORED, _OWN[TWO][1]]
    for fmt in ("csv", "jira", "markdown", "audit", "brief", "xlsx", "its"):
        _export(app, scan_id, fmt)
    _get(app, f"/api/scans/{scan_id}/images/export.zip")


def test_an_image_its_saved_page_does_not_have_shows_no_address(app: _App) -> None:
    """The stored address can be another site's, so it is not shown in its place."""
    _scan(app, ONE)
    scan_id = _scan(app, TWO)
    _forget(app, scan_id)
    app.conn.execute(
        "UPDATE pages SET rendered_html = ? WHERE scan_id = ?",
        (gzip.compress(b"<p>Our shop</p>"), scan_id),
    )
    exported = json.loads(_export(app, scan_id, "json"))
    [image] = [finding for finding in exported["findings"] if not finding["has_svg_text"]]
    assert image["image_url"] == ""
    assert [place["image_url"] for place in image["occurrences"]] == ["", ""]
    said = {name: text for name, text, _ in _surfaces(app, scan_id, ("", ""))}
    for name, text in said.items():
        assert ONE not in text, name
    assert "**Image URL:** not saved" in said["Export: jira"]
    assert "- **Image:** address not saved" in said["Export: markdown"]
    assert "image file address: not saved" in said["Export: brief"]
    assert "Image address not saved" in said["Export: xlsx"]


def test_an_agent_and_the_ai_model_get_no_secret_from_an_address(app: _App) -> None:
    """What they are given can leave this computer. A person's screens show it as it is."""
    scan_id = _scan(app, ONE)
    address = f"{_STORED}?token=abc123"
    app.conn.execute(
        "UPDATE page_images SET src_url = ? WHERE image_id = ?", (address, _image_id(app))
    )
    said = {name: text for name, text, _ in _surfaces(app, scan_id, (address, address))}
    given = [name for name in said if name.startswith(("Agents' tool", "Question to the AI"))]
    assert len(given) == 3
    for name in given:
        assert _STORED in said[name] and "abc123" not in said[name], name
    assert address in said["An image's own page"]


def test_a_search_finds_the_addresses_a_report_shows(app: _App) -> None:
    """Not those the same file has in another report."""
    reports = [_scan(app, site) for site in (ONE, TWO)]

    def found(words: str) -> list[int]:
        return [
            json.loads(_get(app, f"/api/scans/{report}/findings?q={words}"))["total"]
            for report in reports
        ]

    assert found("logo.png") == [1, 0]
    assert found("mark.png") == [0, 1]
    # On the second page only, and by what the image says.
    assert found(f"cdn.{TWO}") == [0, 1]
    assert found("Big sale") == [1, 1]


def test_older_reports_get_their_own_addresses_once_the_server_has_started(app: _App) -> None:
    """It works beside the server, so the first answers do not wait for it."""
    reports = {site: _scan(app, site) for site in (ONE, TWO)}
    for scan_id in reports.values():
        _forget(app, scan_id)
    with TestClient(create_app(db_path=app.db_path, blob_dir=app.blob_dir)) as client:
        assert client.get(f"/api/scans/{reports[TWO]}").status_code == 200
        left = "SELECT COUNT(*) FROM page_images WHERE src_url IS NULL"
        deadline = time.monotonic() + 20
        while app.conn.execute(left).fetchone()[0] and time.monotonic() < deadline:
            time.sleep(0.02)
    for site, scan_id in reports.items():
        saved = app.conn.execute(
            "SELECT pi.src_url FROM page_images pi JOIN pages p ON p.id = pi.page_id "
            "WHERE p.scan_id = ? AND pi.image_id = ? ORDER BY p.id",
            (scan_id, _image_id(app)),
        ).fetchall()
        assert tuple(row["src_url"] for row in saved) == _OWN[site]
