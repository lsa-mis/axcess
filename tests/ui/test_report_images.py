"""Route tests for the report Images tab API.

``GET /api/scans/{id}/images`` lists a report's images by group;
``POST /api/scans/{id}/images/{image_id}/alt-check`` asks the local model
about one image. These pin the guards: no model set, a scan that is not
complete, an image from another scan, a model that times out or answers
nonsense. The list must keep working in every one of those cases.

``GET`` and ``POST /api/scans/{id}/images/alt-check-all`` and
``POST .../alt-check-all/cancel`` are "Suggest alt text for all images": a
run that asks about every image with no suggestion yet. Its tests are at the
end of this file; the run itself is tested without the app in
``tests/unit/test_alt_check_all.py``.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from audit.analyzer.ollama_base import OllamaError
from audit.analyzer.vlm.alt_check import AltCheckInput, AltCheckResult
from audit.blob_store import BlobStore
from audit.db import repo
from audit.db.schema import connect
from audit.web import alt_check_all
from audit.web.server import create_app


class _Gate:
    """Holds the stub model's answers until the test lets images through.

    "Suggest alt text for all images" works on in the server after its
    request is answered. A test holds the model here to look at a run while
    it works, then lets it go on. Shut when made: no image is answered.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._left: int | None = 0

    def allow(self, images: int | None) -> None:
        """Let this many more images be answered. None lets every one through."""
        with self._lock:
            self._left = images

    def take(self) -> bool:
        with self._lock:
            if self._left is None:
                return True
            if self._left > 0:
                self._left -= 1
                return True
            return False


class _Stub:
    model = "stub:1"
    prompt_version = "v1-test"

    def __init__(self, behaviour: str = "ok", gate: _Gate | None = None) -> None:
        self.behaviour = behaviour
        self.gate = gate
        self.calls: list[AltCheckInput] = []

    async def check(self, image_bytes: bytes, given: AltCheckInput) -> AltCheckResult:
        self.calls.append(given)
        while self.gate is not None and not self.gate.take():
            await asyncio.sleep(0.01)
        if self.behaviour == "slow":
            await asyncio.sleep(30)
        if self.behaviour == "bad":
            raise OllamaError("the model did not return valid JSON")
        return AltCheckResult(
            verdict="needs_better" if given.alt_text else None,
            reason="Too vague.",
            suggestion="Students talking outside Haven Hall",
            model=self.model,
            prompt_version=self.prompt_version,
        )


def _pixel_png(color: tuple[int, int, int]) -> bytes:
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (4, 4), color).save(buffer, format="PNG")
    return buffer.getvalue()


def _photo(
    db_path: Path,
    blob_dir: Path,
    scan_id: int,
    *,
    alt: str | None,
    color: tuple[int, int, int] = (10, 120, 40),
) -> int:
    """Add a photo with no text to a scan's first page; return its image id."""
    conn = connect(db_path)
    try:
        data = _pixel_png(color)
        content_hash, rel = BlobStore(blob_dir).store(data, "image/png")
        image_id = repo.upsert_image(
            conn,
            content_hash=content_hash,
            src_url="http://example.com/students.png",
            mime="image/png",
            bytes_len=len(data),
            width=40,
            height=40,
            blob_path=rel,
            has_svg_text=False,
            scan_id=scan_id,
        )
        page_id = conn.execute(
            "SELECT id FROM pages WHERE scan_id = ? ORDER BY id LIMIT 1", (scan_id,)
        ).fetchone()["id"]
        repo.upsert_page_image(
            conn,
            page_id=page_id,
            image_id=image_id,
            alt_text=alt,
            role=None,
            context_snippet="Our students",
            position=9,
        )
        conn.commit()
        return image_id
    finally:
        conn.close()


@pytest.fixture
def app_and_ids(seeded_db: tuple[Path, Path, int]) -> tuple[TestClient, int, int, Path]:
    db_path, blob_dir, scan_id = seeded_db
    photo = _photo(db_path, blob_dir, scan_id, alt="Campus")
    client = TestClient(create_app(db_path=db_path, blob_dir=blob_dir))
    return client, scan_id, photo, db_path


def test_list_groups_and_verdicts(app_and_ids: Any) -> None:
    client, scan_id, photo, _ = app_and_ids
    body = client.get(f"/api/scans/{scan_id}/images?group=with_text").json()
    assert body["counts"]["with_text"]["total"] == 2
    verdicts = {row["image_url"].rsplit("/", 1)[-1]: row["verdict"] for row in body["rows"]}
    assert verdicts == {"banner.png": "needs_alt", "logo.png": "good"}
    assert body["check_available"] is False

    with_alt = client.get(f"/api/scans/{scan_id}/images?group=with_alt").json()
    row = next(r for r in with_alt["rows"] if r["image_id"] == photo)
    assert row["verdict"] == "not_checked" and row["can_check"] is True


@pytest.mark.parametrize(
    "query",
    [
        "group=everything",
        "group=with_alt&verdict=bad",
        "group=with_alt&limit=51",
        "group=with_alt&limit=0",
    ],
)
def test_list_rejects_bad_parameters(app_and_ids: Any, query: str) -> None:
    client, scan_id, _, _ = app_and_ids
    assert client.get(f"/api/scans/{scan_id}/images?{query}").status_code in (400, 422)


def test_list_unknown_scan_is_404(app_and_ids: Any) -> None:
    client, *_ = app_and_ids
    assert client.get("/api/scans/9999/images").status_code == 404


def test_check_without_model_is_refused(app_and_ids: Any) -> None:
    client, scan_id, photo, _ = app_and_ids
    response = client.post(f"/api/scans/{scan_id}/images/{photo}/alt-check")
    assert response.status_code == 503
    assert "No local model" in response.json()["detail"]


@pytest.mark.parametrize(
    ("base_url", "available"),
    [
        ("http://127.0.0.1:11434", True),
        ("http://localhost:11434", True),
        ("http://192.168.1.20:11434", False),
        ("https://ollama.example.com", False),
    ],
)
def test_check_runs_only_against_a_model_on_this_computer(
    seeded_db: tuple[Path, Path, int],
    monkeypatch: pytest.MonkeyPatch,
    base_url: str,
    available: bool,
) -> None:
    # The check sends the image and nearby page text to the model, and the
    # Images tab says that stays on this computer.
    db_path, blob_dir, _ = seeded_db
    monkeypatch.setenv("AUDIT_ALT_CHECK_MODEL", "llava:7b")
    monkeypatch.setenv("AUDIT_OLLAMA_BASE_URL", base_url)
    app = create_app(db_path=db_path, blob_dir=blob_dir)
    assert (app.state.alt_checker_factory is not None) is available


def test_check_saves_and_returns_the_row(app_and_ids: Any) -> None:
    client, scan_id, photo, _ = app_and_ids
    stub = _Stub()
    client.app.state.alt_checker_factory = lambda _client: stub
    response = client.post(f"/api/scans/{scan_id}/images/{photo}/alt-check")
    assert response.status_code == 200, response.text
    row = response.json()
    assert row["verdict"] == "needs_better" and row["verdict_source"] == "local_model"
    assert row["suggestion"] == "Students talking outside Haven Hall"
    assert stub.calls[0].alt_text == "Campus"
    listed = client.get(f"/api/scans/{scan_id}/images?group=with_alt").json()
    assert listed["check_available"] is True
    assert next(r for r in listed["rows"] if r["image_id"] == photo)["suggestion"]


@pytest.mark.parametrize(
    ("model", "available"),
    [
        ("llava:7b", True),
        ("qwen2.5vl:latest", True),
        ("gpt-oss:120b-cloud", False),
        ("qwen3-vl:235b-cloud", False),
        ("some-model:cloud", False),
    ],
)
def test_check_refuses_ollama_cloud_models(
    seeded_db: tuple[Path, Path, int],
    monkeypatch: pytest.MonkeyPatch,
    model: str,
    available: bool,
) -> None:
    # Ollama runs a cloud model on its own servers, even through localhost.
    db_path, blob_dir, _ = seeded_db
    monkeypatch.setenv("AUDIT_ALT_CHECK_MODEL", model)
    monkeypatch.setenv("AUDIT_OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    app = create_app(db_path=db_path, blob_dir=blob_dir)
    assert (app.state.alt_checker_factory is not None) is available


def test_check_ignores_proxy_settings(app_and_ids: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    # A proxy in the environment would send the image and page text to
    # another computer even though the model address is loopback.
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example.com:3128")
    monkeypatch.setenv("ALL_PROXY", "http://proxy.example.com:3128")
    client, scan_id, photo, _ = app_and_ids
    seen: list[httpx.AsyncClient] = []

    def factory(http: httpx.AsyncClient) -> _Stub:
        seen.append(http)
        return _Stub()

    client.app.state.alt_checker_factory = factory
    response = client.post(f"/api/scans/{scan_id}/images/{photo}/alt-check")
    assert response.status_code == 200, response.text
    assert seen and seen[0].trust_env is False


def test_check_refuses_image_from_another_scan(app_and_ids: Any) -> None:
    client, scan_id, _, db_path = app_and_ids
    conn = connect(db_path)
    try:
        other = int(
            conn.execute(
                "INSERT INTO scans (seed_url, status, config_json) "
                "VALUES ('http://other.test/', 'completed', '{}')"
            ).lastrowid
            or 0
        )
        conn.commit()
    finally:
        conn.close()
    blob_dir = Path(str(db_path)).parent / "blobs"
    repo_page = connect(db_path)
    try:
        repo.upsert_page(
            repo_page,
            scan_id=other,
            url_normalized="http://other.test/",
            status_code=200,
            title="Other",
            render_mode="static",
            html_hash="9" * 64,
        )
        repo_page.commit()
    finally:
        repo_page.close()
    # A different picture, so a different image row from the one in this scan.
    foreign = _photo(db_path, blob_dir, other, alt="Other", color=(200, 10, 10))
    client.app.state.alt_checker_factory = lambda _client: _Stub()
    # The image is real, but not on any page of this scan.
    response = client.post(f"/api/scans/{scan_id}/images/{foreign}/alt-check")
    assert response.status_code == 404
    # And the other scan's check never appears here.
    client.post(f"/api/scans/{other}/images/{foreign}/alt-check")
    rows = client.get(f"/api/scans/{scan_id}/images?group=with_alt").json()["rows"]
    assert all(r["image_id"] != foreign for r in rows)


def test_one_image_lists_every_page_it_appears_on(app_and_ids: Any) -> None:
    """``GET /api/scans/{id}/images/{image_id}``: the row and its pages, each
    once, with the alt text the image has there (2026-11-16)."""
    client, scan_id, photo, _ = app_and_ids
    body = client.get(f"/api/scans/{scan_id}/images/{photo}").json()
    assert body["image"]["image_id"] == photo
    assert body["image"]["page_count"] == len(body["pages"]) == 1
    page = body["pages"][0]
    assert page["page_url"].startswith("http") and page["alt_texts"] == ["Campus"]
    assert body["check_available"] is False


def test_one_image_from_another_scan_is_404(app_and_ids: Any) -> None:
    """A report cannot read another report's image, nor its pages."""
    client, scan_id, _, db_path = app_and_ids
    conn = connect(db_path)
    try:
        other = int(
            conn.execute(
                "INSERT INTO scans (seed_url, status, config_json) "
                "VALUES ('http://other.test/', 'completed', '{}')"
            ).lastrowid
            or 0
        )
        repo.upsert_page(
            conn,
            scan_id=other,
            url_normalized="http://other.test/",
            status_code=200,
            title="Other",
            render_mode="static",
            html_hash="8" * 64,
        )
        conn.commit()
    finally:
        conn.close()
    blob_dir = Path(str(db_path)).parent / "blobs"
    foreign = _photo(db_path, blob_dir, other, alt="Other", color=(10, 10, 200))
    assert client.get(f"/api/scans/{scan_id}/images/{foreign}").status_code == 404
    assert client.get(f"/api/scans/{other}/images/{foreign}").status_code == 200
    assert client.get("/api/scans/999999/images/1").status_code == 404


def test_check_refuses_scan_that_is_not_complete(app_and_ids: Any) -> None:
    client, scan_id, photo, db_path = app_and_ids
    conn = connect(db_path)
    try:
        conn.execute("UPDATE scans SET status = 'running' WHERE id = ?", (scan_id,))
        conn.commit()
    finally:
        conn.close()
    client.app.state.alt_checker_factory = lambda _client: _Stub()
    assert client.post(f"/api/scans/{scan_id}/images/{photo}/alt-check").status_code == 409
    # Browsing still works.
    assert client.get(f"/api/scans/{scan_id}/images").status_code == 200


def test_check_reports_bad_answer_and_saves_nothing(app_and_ids: Any) -> None:
    client, scan_id, photo, db_path = app_and_ids
    client.app.state.alt_checker_factory = lambda _client: _Stub("bad")
    response = client.post(f"/api/scans/{scan_id}/images/{photo}/alt-check")
    assert response.status_code == 502
    assert "Nothing was saved" in response.json()["detail"]
    conn = connect(db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM alt_text_checks").fetchone()[0] == 0
    finally:
        conn.close()


def test_check_times_out(app_and_ids: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    client, scan_id, photo, _ = app_and_ids
    client.app.state.alt_checker_factory = lambda _client: _Stub("slow")
    real_wait_for = asyncio.wait_for

    async def short_wait_for(awaitable: Any, timeout: float) -> Any:
        return await real_wait_for(awaitable, timeout=0.05)

    monkeypatch.setattr(asyncio, "wait_for", short_wait_for)
    response = client.post(f"/api/scans/{scan_id}/images/{photo}/alt-check")
    assert response.status_code == 504


def test_rollback_drops_the_table(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2] / "src" / "audit" / "db" / "migrations"
    conn = sqlite3.connect(tmp_path / "x.db")
    conn.execute("CREATE TABLE scans (id INTEGER PRIMARY KEY)")
    conn.execute("CREATE TABLE images (id INTEGER PRIMARY KEY)")
    conn.executescript((root / "0032_alt_text_checks.sql").read_text())
    conn.executescript((root / "0032_alt_text_checks.rollback.sql").read_text())
    assert (
        conn.execute("SELECT name FROM sqlite_master WHERE name = 'alt_text_checks'").fetchone()
        is None
    )


def _zip(client: TestClient, scan_id: int) -> Any:
    import io
    import zipfile

    response = client.get(f"/api/scans/{scan_id}/images/export.zip")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    assert f"report-{scan_id}-images.zip" in response.headers["content-disposition"]
    return zipfile.ZipFile(io.BytesIO(response.content))


def test_zip_puts_images_in_group_and_verdict_folders(app_and_ids: Any) -> None:
    from openpyxl import load_workbook

    client, scan_id, photo, db_path = app_and_ids
    # Alt text from a crawled page that looks like a formula.
    conn = connect(db_path)
    try:
        conn.execute(
            "UPDATE page_images SET alt_text = ? WHERE image_id = ?",
            ('=HYPERLINK("http://evil.test","x")', photo),
        )
        conn.commit()
    finally:
        conn.close()
    archive = _zip(client, scan_id)
    names = archive.namelist()
    root = f"report-{scan_id}-images/"
    banner = [n for n in names if n.endswith("banner.png")]
    # An image with text and no alt text is in both of its groups.
    assert sorted(n.removeprefix(root).rsplit("/", 1)[0] for n in banner) == [
        "Images with text/Needs alt text",
        "Images without alt text/Needs alt text",
    ]
    assert any(
        n.startswith(root + "Images with text/Good alt text/") and n.endswith("logo.png")
        for n in names
    )
    assert any(
        n.startswith(root + "Images with alt text/Needs a person to check/")
        and n.endswith("students.png")
        for n in names
    )

    import io

    wb = load_workbook(io.BytesIO(archive.read(root + "images.xlsx")))
    assert wb.sheetnames == ["About", "Images"]
    ws = wb["Images"]
    header = [c.value for c in ws[1]]
    assert header[:5] == ["Image number", "Image", "File name", "Groups", "Alt text verdict"]
    rows = [[c.value for c in r] for r in ws.iter_rows(min_row=2)]
    assert len(rows) == 3
    alt_col = header.index("Current alt text")
    photo_row = next(r for r in rows if r[0] == photo)
    cell = ws.cell(row=rows.index(photo_row) + 2, column=alt_col + 1)
    assert cell.data_type == "s" and cell.value.startswith("=HYPERLINK")
    files_col = header.index("Files in this ZIP")
    assert "Images with alt text/Needs a person to check/" in photo_row[files_col]
    about = " ".join(str(c.value) for c in wb["About"]["A"] if c.value)
    assert "does not prove" in about

    # Each picture is previewed in the Image column, beside its row.
    assert header[1] == "Image"
    anchored_rows = sorted(img.anchor._from.row + 1 for img in ws._images)
    assert anchored_rows == [2, 3, 4]
    assert all(img.anchor._from.col == 1 for img in ws._images)
    # The file name opens that picture from the unzipped folder.
    name_col = header.index("File name") + 1
    link = ws.cell(row=rows.index(photo_row) + 2, column=name_col).hyperlink
    assert link is not None and link.target == photo_row[files_col].split("\n")[0]
    assert root + link.target in names
    # The image address opens the picture on the site.
    address = ws.cell(row=rows.index(photo_row) + 2, column=header.index("Image address") + 1)
    assert address.hyperlink.target == "http://example.com/students.png"


def test_stopped_scan_with_saved_pages_is_a_report(app_and_ids: Any) -> None:
    # Since 2026-11-14 a scan that ended with saved pages is a full report.
    client, scan_id, photo, db_path = app_and_ids
    conn = connect(db_path)
    try:
        conn.execute(
            "UPDATE scans SET status = 'interrupted', page_count = 3 WHERE id = ?", (scan_id,)
        )
        conn.commit()
    finally:
        conn.close()
    client.app.state.alt_checker_factory = lambda _client: _Stub()
    assert client.post(f"/api/scans/{scan_id}/images/{photo}/alt-check").status_code == 200
    assert client.get(f"/api/scans/{scan_id}/images/export.zip").status_code == 200


def test_zip_refuses_report_that_is_not_complete(app_and_ids: Any) -> None:
    client, scan_id, _, db_path = app_and_ids
    conn = connect(db_path)
    try:
        conn.execute("UPDATE scans SET status = 'running' WHERE id = ?", (scan_id,))
        conn.commit()
    finally:
        conn.close()
    assert client.get(f"/api/scans/{scan_id}/images/export.zip").status_code == 409
    assert client.get("/api/scans/9999/images/export.zip").status_code == 404


# "Suggest alt text for all images": GET and POST .../images/alt-check-all,
# and POST .../images/alt-check-all/cancel.
#
# The seeded report has three images the model can look at. In the Images
# table's order, which is the order a run works in: the banner (no alt
# attribute), the photo (alt text "Campus", nobody has judged it), and the
# logo (alt text "Acme Corp", which matches its text).
_RUN_ORDER_ALT_TEXTS = [None, "Campus", "Acme Corp"]


@pytest.fixture
def run_client(seeded_db: tuple[Path, Path, int]) -> Iterator[tuple[TestClient, int, int, Path]]:
    """``app_and_ids`` with the app kept running between requests.

    A run works on in the server after its request is answered.
    ``TestClient`` gives each request an event loop of its own unless it is
    used as a context manager, and a run would end with the loop that
    started it. Leaving the context shuts the app down, which stops a run a
    test left working.
    """
    db_path, blob_dir, scan_id = seeded_db
    photo = _photo(db_path, blob_dir, scan_id, alt="Campus")
    with TestClient(create_app(db_path=db_path, blob_dir=blob_dir)) as client:
        yield client, scan_id, photo, db_path


@pytest.fixture
def desktop_run_client(
    seeded_db: tuple[Path, Path, int], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, int, int, Path]]:
    """``run_client`` in the desktop app, where changes to AI take turns."""
    monkeypatch.setenv("AUDIT_ACCESS_TOKEN", "")
    monkeypatch.setenv("AUDIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AUDIT_DESKTOP", "1")
    db_path, blob_dir, scan_id = seeded_db
    photo = _photo(db_path, blob_dir, scan_id, alt="Campus")
    with TestClient(create_app(db_path=db_path, blob_dir=blob_dir)) as client:
        yield client, scan_id, photo, db_path


def _run_url(scan_id: int, action: str = "") -> str:
    return f"/api/scans/{scan_id}/images/alt-check-all{action}"


def _run_status(client: TestClient, scan_id: int) -> dict[str, Any]:
    response = client.get(_run_url(scan_id))
    assert response.status_code == 200, response.text
    return dict(response.json())


def _wait_for_run(
    client: TestClient, scan_id: int, done: Callable[[dict[str, Any]], bool]
) -> dict[str, Any]:
    """Ask where the run stands until ``done`` says so, for ten seconds at most."""
    deadline = time.monotonic() + 10
    while True:
        status = _run_status(client, scan_id)
        if done(status):
            return status
        assert time.monotonic() < deadline, status
        time.sleep(0.02)


def _ended(status: dict[str, Any]) -> bool:
    return bool(status["state"] == "ended")


def _suggestions(client: TestClient, scan_id: int) -> dict[int, str | None]:
    """Each image of the report and its suggestion, as the Images table lists them."""
    found: dict[int, str | None] = {}
    for group in ("with_text", "missing_alt", "with_alt"):
        body = client.get(f"/api/scans/{scan_id}/images?group={group}&limit=50").json()
        found.update({row["image_id"]: row["suggestion"] for row in body["rows"]})
    return found


def _other_report(db_path: Path, blob_dir: Path, *, status: str = "completed") -> tuple[int, int]:
    """A second scan with one photo of its own. Returns ``(scan_id, image_id)``."""
    conn = connect(db_path)
    try:
        other = int(
            conn.execute(
                "INSERT INTO scans (seed_url, status, config_json) "
                "VALUES ('http://other.test/', ?, '{}')",
                (status,),
            ).lastrowid
            or 0
        )
        repo.upsert_page(
            conn,
            scan_id=other,
            url_normalized="http://other.test/",
            status_code=200,
            title="Other",
            render_mode="static",
            html_hash="7" * 64,
        )
        conn.commit()
    finally:
        conn.close()
    # A different picture, so an image row of its own.
    return other, _photo(db_path, blob_dir, other, alt="Other", color=(200, 10, 10))


def _set_scan_status(db_path: Path, scan_id: int, status: str, page_count: int = 2) -> None:
    conn = connect(db_path)
    try:
        conn.execute(
            "UPDATE scans SET status = ?, page_count = ? WHERE id = ?",
            (status, page_count, scan_id),
        )
        conn.commit()
    finally:
        conn.close()


def test_run_status_says_what_a_run_would_cover_and_starts_nothing(app_and_ids: Any) -> None:
    client, scan_id, _, _ = app_and_ids
    off = _run_status(client, scan_id)
    assert (off["state"], off["can_start"], off["blocked"]) == ("idle", False, "check_off")

    stub = _Stub()
    client.app.state.alt_checker_factory = lambda _client: stub
    assert _run_status(client, scan_id) == {
        "scan_id": scan_id,
        "state": "idle",
        "end_reason": None,
        "can_start": True,
        "blocked": None,
        "busy_scan_id": None,
        "remaining": 3,
        "left_out": 0,
        "total": 0,
        "written": 0,
        "failed": 0,
        "current_image_id": None,
        "seconds_left": None,
        "failed_image_ids": [],
    }
    # Asking where things stand never asks the model anything.
    assert stub.calls == []


def test_run_routes_are_404_for_an_unknown_report(app_and_ids: Any) -> None:
    client, *_ = app_and_ids
    client.app.state.alt_checker_factory = lambda _client: _Stub()
    assert client.get(_run_url(9999)).status_code == 404
    assert client.post(_run_url(9999)).status_code == 404
    assert client.post(_run_url(9999, "/cancel")).status_code == 404


def test_run_suggests_alt_text_for_every_image_worst_first(run_client: Any) -> None:
    client, scan_id, photo, _ = run_client
    stub = _Stub()
    client.app.state.alt_checker_factory = lambda _client: stub
    started = client.post(_run_url(scan_id))
    assert started.status_code == 202, started.text
    body = started.json()
    assert (body["state"], body["total"], body["can_start"]) == ("running", 3, False)

    ended = _wait_for_run(client, scan_id, _ended)
    assert (ended["end_reason"], ended["written"], ended["failed"]) == ("finished", 3, 0)
    assert (ended["remaining"], ended["can_start"], ended["blocked"]) == (0, False, "nothing_left")
    assert [given.alt_text for given in stub.calls] == _RUN_ORDER_ALT_TEXTS
    suggestions = _suggestions(client, scan_id)
    assert len(suggestions) == 3 and photo in suggestions
    assert set(suggestions.values()) == {"Students talking outside Haven Hall"}

    # Nothing is left, so a second run is refused and asks nothing.
    again = client.post(_run_url(scan_id))
    assert again.status_code == 409
    assert "already has suggested alt text" in again.json()["detail"]
    assert len(stub.calls) == 3


def test_zip_sheet_holds_what_a_run_wrote(run_client: Any) -> None:
    import io

    from openpyxl import load_workbook

    client, scan_id, _, _ = run_client
    client.app.state.alt_checker_factory = lambda _client: _Stub()
    assert client.post(_run_url(scan_id)).status_code == 202
    _wait_for_run(client, scan_id, _ended)

    archive = _zip(client, scan_id)
    ws = load_workbook(io.BytesIO(archive.read(f"report-{scan_id}-images/images.xlsx")))["Images"]
    header = [c.value for c in ws[1]]
    suggested = header.index("Suggested alt text") + 1
    by = header.index("Suggested by") + 1
    for row in (2, 3, 4):
        assert ws.cell(row=row, column=suggested).value == "Students talking outside Haven Hall"
        assert ws.cell(row=row, column=by).value == "stub:1"


def test_run_stops_and_carries_on_with_what_is_left(run_client: Any) -> None:
    client, scan_id, photo, _ = run_client
    gate = _Gate()
    stub = _Stub(gate=gate)
    client.app.state.alt_checker_factory = lambda _client: stub
    assert client.post(_run_url(scan_id)).status_code == 202

    # One image is answered; the model is held on the next, the photo.
    gate.allow(1)
    working = _wait_for_run(
        client, scan_id, lambda s: s["written"] == 1 and s["current_image_id"] == photo
    )
    assert (working["state"], working["remaining"], working["can_start"]) == ("running", 2, False)

    stopped = client.post(_run_url(scan_id, "/cancel"))
    assert stopped.status_code == 200, stopped.text
    body = stopped.json()
    assert (body["state"], body["end_reason"], body["written"]) == ("ended", "stopped", 1)
    assert (body["remaining"], body["can_start"], body["current_image_id"]) == (2, True, None)
    suggestions = _suggestions(client, scan_id)
    assert sum(1 for text in suggestions.values() if text) == 1
    assert suggestions[photo] is None

    # Stopping again changes nothing and is not an error.
    assert client.post(_run_url(scan_id, "/cancel")).json()["end_reason"] == "stopped"

    gate.allow(None)
    again = client.post(_run_url(scan_id))
    assert again.status_code == 202 and again.json()["total"] == 2
    ended = _wait_for_run(client, scan_id, _ended)
    assert (ended["end_reason"], ended["written"]) == ("finished", 2)
    assert all(_suggestions(client, scan_id).values())
    # The photo was asked about twice: the first time was stopped.
    assert [given.alt_text for given in stub.calls] == [None, "Campus", "Campus", "Acme Corp"]


def test_run_is_one_report_at_a_time(run_client: Any) -> None:
    client, scan_id, _, db_path = run_client
    other, _ = _other_report(db_path, Path(str(db_path)).parent / "blobs")
    gate = _Gate()
    client.app.state.alt_checker_factory = lambda _client: _Stub(gate=gate)
    assert client.post(_run_url(scan_id)).status_code == 202

    refused = client.post(_run_url(other))
    assert refused.status_code == 409
    assert "suggesting alt text for another report" in refused.json()["detail"]
    elsewhere = _run_status(client, other)
    assert (elsewhere["state"], elsewhere["blocked"], elsewhere["busy_scan_id"]) == (
        "idle",
        "busy",
        scan_id,
    )
    assert (elsewhere["can_start"], elsewhere["remaining"], elsewhere["total"]) == (False, 1, 0)
    # Nothing of the working run shows in another report's status.
    assert elsewhere["current_image_id"] is None and elsewhere["failed_image_ids"] == []

    # Stopping the other report's run, which does not exist, and starting
    # the report that is already running both change nothing.
    assert client.post(_run_url(other, "/cancel")).status_code == 200
    assert client.post(_run_url(scan_id)).status_code == 202
    here = _run_status(client, scan_id)
    assert (here["state"], here["total"], here["busy_scan_id"]) == ("running", 3, None)

    assert client.post(_run_url(scan_id, "/cancel")).json()["end_reason"] == "stopped"
    assert _run_status(client, other)["can_start"] is True


def test_run_counts_what_the_model_cannot_answer_and_gives_up_after_three(
    run_client: Any,
) -> None:
    client, scan_id, _, db_path = run_client
    stub = _Stub("bad")
    client.app.state.alt_checker_factory = lambda _client: stub
    assert client.post(_run_url(scan_id)).status_code == 202
    ended = _wait_for_run(client, scan_id, _ended)
    assert (ended["end_reason"], ended["written"], ended["failed"]) == ("model_stopped", 0, 3)
    assert len(ended["failed_image_ids"]) == 3
    # Every image is still on offer, and nothing was saved.
    assert (ended["remaining"], ended["can_start"]) == (3, True)
    conn = connect(db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM alt_text_checks").fetchone()[0] == 0
    finally:
        conn.close()
    # Browsing still works.
    assert client.get(f"/api/scans/{scan_id}/images").status_code == 200


def test_run_waits_while_a_scan_is_running(
    run_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The run looks again every five seconds; a test cannot wait that long.
    monkeypatch.setattr(alt_check_all, "WAIT_POLL_S", 0.02)
    client, scan_id, _, db_path = run_client
    stub = _Stub()
    client.app.state.alt_checker_factory = lambda _client: stub
    # Made after the app started: at start it marks a scan left "running" as
    # not finished.
    crawling, _ = _other_report(db_path, Path(str(db_path)).parent / "blobs", status="running")

    assert client.post(_run_url(scan_id)).status_code == 202
    waiting = _wait_for_run(client, scan_id, lambda s: s["state"] == "waiting")
    assert (waiting["written"], waiting["can_start"]) == (0, False)
    assert stub.calls == []

    _set_scan_status(db_path, crawling, "completed")
    ended = _wait_for_run(client, scan_id, _ended)
    assert (ended["end_reason"], ended["written"]) == ("finished", 3)


def test_run_is_refused_without_a_model(app_and_ids: Any) -> None:
    client, scan_id, _, _ = app_and_ids
    response = client.post(_run_url(scan_id))
    assert response.status_code == 503
    assert "No local model" in response.json()["detail"]


def test_run_is_refused_until_the_scan_has_ended(app_and_ids: Any) -> None:
    client, scan_id, _, db_path = app_and_ids
    _set_scan_status(db_path, scan_id, "running")
    stub = _Stub()
    client.app.state.alt_checker_factory = lambda _client: stub
    response = client.post(_run_url(scan_id))
    assert response.status_code == 409
    assert response.json()["detail"] == "This works once the scan has ended and saved pages."
    status = _run_status(client, scan_id)
    assert (status["blocked"], status["can_start"]) == ("not_a_report", False)
    assert stub.calls == []
    # Browsing still works.
    assert client.get(f"/api/scans/{scan_id}/images").status_code == 200


def test_run_starts_for_a_stopped_scan_with_saved_pages(run_client: Any) -> None:
    # How a scan ended does not make it less of a report (2026-11-14).
    client, scan_id, _, db_path = run_client
    _set_scan_status(db_path, scan_id, "interrupted", page_count=3)
    client.app.state.alt_checker_factory = lambda _client: _Stub()
    assert client.post(_run_url(scan_id)).status_code == 202
    ended = _wait_for_run(client, scan_id, _ended)
    assert (ended["end_reason"], ended["written"]) == ("finished", 3)


def test_run_never_starts_for_a_protected_report(app_and_ids: Any) -> None:
    client, scan_id, _, db_path = app_and_ids
    conn = connect(db_path)
    try:
        conn.execute("ALTER TABLE protected_scans RENAME TO saved_protected_scans")
        conn.execute("CREATE TABLE protected_scans(scan_id INTEGER, authorized_by TEXT)")
        conn.execute("INSERT INTO protected_scans VALUES(?, 'private-reviewer')", (scan_id,))
        conn.commit()
    finally:
        conn.close()
    stub = _Stub()
    client.app.state.alt_checker_factory = lambda _client: stub
    # The protected-report middleware answers a request without the
    # reviewer's identity before the route does (as in
    # test_pages_visited_route.py); the route's own answer for the reviewer
    # is 403. Either way no run starts and no image is sent.
    refused = {401, 403, 404}
    assert client.post(_run_url(scan_id)).status_code in refused
    status = client.get(_run_url(scan_id))
    assert status.status_code in refused or status.json()["blocked"] == "protected"
    assert stub.calls == []
    assert "private-reviewer" not in status.text


def test_a_report_cannot_be_deleted_while_its_run_works(run_client: Any) -> None:
    client, scan_id, _, _ = run_client
    gate = _Gate()
    client.app.state.alt_checker_factory = lambda _client: _Stub(gate=gate)
    assert client.post(_run_url(scan_id)).status_code == 202

    refused = client.delete(f"/api/scans/{scan_id}")
    assert refused.status_code == 409
    assert (
        "Stop suggesting alt text for this report before deleting it." in refused.json()["detail"]
    )
    assert _run_status(client, scan_id)["state"] == "running"

    assert client.post(_run_url(scan_id, "/cancel")).status_code == 200
    assert client.delete(f"/api/scans/{scan_id}").status_code == 200
    assert client.get(_run_url(scan_id)).status_code == 404


def test_ai_settings_wait_for_a_run_in_the_desktop_app(desktop_run_client: Any) -> None:
    """Changing the model under a run would mix two models' answers in it."""
    client, scan_id, _, _ = desktop_run_client
    gate = _Gate()
    client.app.state.alt_checker_factory = lambda _client: _Stub(gate=gate)
    assert client.post(_run_url(scan_id)).status_code == 202

    refused = client.put("/api/ai/preferences", json={"enabled": False})
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert f"Stop suggesting alt text for report #{scan_id}" in detail
    assert "Images tab" in detail

    assert client.post(_run_url(scan_id, "/cancel")).json()["end_reason"] == "stopped"
    assert client.put("/api/ai/preferences", json={"enabled": False}).status_code == 200


def test_stop_does_not_wait_behind_a_one_image_check_in_the_desktop_app(
    desktop_run_client: Any,
) -> None:
    """The desktop app lets one change to AI work through at a time, and a
    row's check holds that turn while it waits for the run's image. Stop is
    let past it; otherwise neither could finish until the model answered."""
    client, scan_id, photo, _ = desktop_run_client
    gate = _Gate()
    client.app.state.alt_checker_factory = lambda _client: _Stub(gate=gate)
    assert client.post(_run_url(scan_id)).status_code == 202
    # The run is on its first image, the banner, and the model is held.
    _wait_for_run(client, scan_id, lambda s: s["current_image_id"] is not None)

    with ThreadPoolExecutor(max_workers=2) as executor:
        row_check = executor.submit(client.post, f"/api/scans/{scan_id}/images/{photo}/alt-check")
        # Let the row's check arrive and wait its turn.
        time.sleep(0.1)
        try:
            assert not row_check.done()
            stop = executor.submit(client.post, _run_url(scan_id, "/cancel"))
            assert stop.result(timeout=3).json()["end_reason"] == "stopped"
            # The row's check has the model now, and is still held.
            assert not row_check.done()
        finally:
            gate.allow(None)
        answered = row_check.result(timeout=5)
    assert answered.status_code == 200, answered.text
    assert answered.json()["suggestion"] == "Students talking outside Haven Hall"
