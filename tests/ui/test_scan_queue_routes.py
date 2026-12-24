"""Scans that wait in line while another runs (audit.web.scan_queue).

Until 2026-12-19 a second New scan or Continue scan was refused with "A scan
is already running." Now it waits, with no report yet, and starts by itself
when the scan before it ends. Since 2026-12-22 the line outlives a quit: the
first waiting scan starts when Axcess opens again, after the scan that was
running, which carries on first unless it needs a person to sign in. These tests hold each
fake crawl open until the test lets it end, so "when it ends" happens where
the test says. A second ``create_app`` on the same database is Axcess opened
again.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from audit.db import queue, scan_runs
from audit.db.schema import connect
from audit.web.scan_queue import MAX_WAITING
from audit.web.server import create_app

pytestmark = pytest.mark.ui

FIRST = "https://first.example.test/"
SECOND = "https://second.example.test/"
THIRD = "https://third.example.test/"


def _body(url: str, **changes: Any) -> dict[str, Any]:
    return {
        "url": url,
        "max_pages": 5,
        "max_depth": 2,
        "skip_ocr": True,
        "skip_vlm": True,
        "skip_semantic": True,
        **changes,
    }


class Crawls:
    """Fake crawls that run until the test ends them, by start address."""

    def __init__(self) -> None:
        self.started: list[Any] = []
        self._ended: dict[str, threading.Event] = {}
        self._all = threading.Event()

    def _gate(self, seed: str) -> threading.Event:
        return self._ended.setdefault(seed, threading.Event())

    async def run(self, _db: object, config: Any, *, google_files: Any = None) -> None:
        import asyncio

        self.started.append(config)
        gate = self._gate(config.seed_url)
        while not (gate.is_set() or self._all.is_set()):
            await asyncio.sleep(0.01)

    def end(self, seed: str) -> None:
        self._gate(seed).set()

    def end_all(self) -> None:
        self._all.set()

    def seeds(self) -> list[str]:
        return [config.seed_url for config in self.started]


@pytest.fixture
def crawls(monkeypatch: pytest.MonkeyPatch) -> Iterator[Crawls]:
    from audit.web import server

    fake = Crawls()
    monkeypatch.setattr(server, "_run_background_crawl", fake.run)
    yield fake
    fake.end_all()


@pytest.fixture
def app_client(seeded_db: tuple[Path, Path, int]) -> Iterator[TestClient]:
    """One event loop for the whole test (``with``), so a crawl started by
    one request is still running at the next."""
    db_path, blob_dir, _ = seeded_db
    with TestClient(create_app(db_path=db_path, blob_dir=blob_dir)) as client:
        yield client


def _until(check: Callable[[], bool], *, seconds: float = 5.0) -> None:
    deadline = time.monotonic() + seconds
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError("waited too long")
        time.sleep(0.02)


def _scan_seeds(db_path: Path) -> list[str]:
    with connect(db_path) as conn:
        return [str(row[0]) for row in conn.execute("SELECT seed_url FROM scans ORDER BY id")]


def test_a_second_scan_waits_and_starts_when_the_first_ends(
    app_client: TestClient, seeded_db: tuple[Path, Path, int], crawls: Crawls
) -> None:
    db_path = seeded_db[0]
    first = app_client.post("/api/scans", json=_body(FIRST))
    assert first.status_code == 201, first.text
    first_id = first.json()["scan_id"]
    before = _scan_seeds(db_path)

    second = app_client.post("/api/scans", json=_body(SECOND))

    assert second.status_code == 202, second.text
    answer = second.json()
    assert answer["scan_id"] is None
    assert answer["waiting"]["address"] == SECOND
    assert answer["waiting"]["place"] == 1
    assert answer["waiting"]["continues_report"] is None
    # No report until it starts.
    assert _scan_seeds(db_path) == before
    line = app_client.get("/api/scan-queue").json()
    assert line["running_scan_id"] == first_id
    assert line["running_address"] == FIRST
    assert [scan["address"] for scan in line["waiting"]] == [SECOND]
    assert line["max_waiting"] == MAX_WAITING

    crawls.end(FIRST)
    _until(lambda: crawls.seeds() == [FIRST, SECOND])

    line = app_client.get("/api/scan-queue").json()
    assert line["waiting"] == []
    assert line["running_address"] == SECOND
    assert _scan_seeds(db_path) == [*before, SECOND]
    # Handed to the crawler by its new report's number, as a scan started at once is.
    assert crawls.started[-1].scan_id == line["running_scan_id"]


def test_stopping_the_running_scan_starts_the_next(app_client: TestClient, crawls: Crawls) -> None:
    first_id = app_client.post("/api/scans", json=_body(FIRST)).json()["scan_id"]
    assert app_client.post("/api/scans", json=_body(SECOND)).status_code == 202

    stopped = app_client.post(f"/api/scans/{first_id}/cancel")

    assert stopped.json()["stopped"] is True
    _until(lambda: crawls.seeds() == [FIRST, SECOND])


def test_waiting_scans_start_one_at_a_time_in_order(app_client: TestClient, crawls: Crawls) -> None:
    app_client.post("/api/scans", json=_body(FIRST))
    app_client.post("/api/scans", json=_body(SECOND))
    third = app_client.post("/api/scans", json=_body(THIRD)).json()["waiting"]
    assert third["place"] == 2

    crawls.end(FIRST)
    _until(lambda: crawls.seeds() == [FIRST, SECOND])
    # The third waits for the second, now running.
    assert [scan["place"] for scan in app_client.get("/api/scan-queue").json()["waiting"]] == [1]
    crawls.end(SECOND)
    _until(lambda: crawls.seeds() == [FIRST, SECOND, THIRD])


def test_a_waiting_scan_can_be_cancelled_before_it_starts(
    app_client: TestClient, crawls: Crawls
) -> None:
    app_client.post("/api/scans", json=_body(FIRST))
    second = app_client.post("/api/scans", json=_body(SECOND)).json()["waiting"]
    app_client.post("/api/scans", json=_body(THIRD))

    cancelled = app_client.post(f"/api/scan-queue/{second['id']}/cancel")

    assert cancelled.status_code == 200
    line = app_client.get("/api/scan-queue").json()["waiting"]
    assert [(scan["address"], scan["place"]) for scan in line] == [(THIRD, 1)]
    again = app_client.post(f"/api/scan-queue/{second['id']}/cancel")
    assert again.status_code == 404
    crawls.end(FIRST)
    _until(lambda: crawls.seeds() == [FIRST, THIRD])


def test_the_line_has_a_limit(app_client: TestClient, crawls: Crawls) -> None:
    app_client.post("/api/scans", json=_body(FIRST))
    for number in range(MAX_WAITING):
        waiting = app_client.post("/api/scans", json=_body(f"https://w{number}.example.test/"))
        assert waiting.status_code == 202

    refused = app_client.post("/api/scans", json=_body(SECOND))

    assert refused.status_code == 409
    assert f"{MAX_WAITING} scans are already waiting" in refused.json()["error"]


def test_a_mistake_in_the_form_is_said_now_not_when_its_turn_comes(
    app_client: TestClient, crawls: Crawls
) -> None:
    app_client.post("/api/scans", json=_body(FIRST))

    refused = app_client.post("/api/scans", json=_body(SECOND, wcag_version="9.9"))

    assert refused.status_code == 422
    assert app_client.get("/api/scan-queue").json()["waiting"] == []


def _saved(
    db_path: Path,
    scan_id: int,
    *,
    pages: int = 2,
    waiting: bool = True,
    max_pages: int = 5,
    config: dict[str, Any] | None = None,
) -> None:
    """What a real crawl would have saved by now; the fake ones save nothing."""
    with connect(db_path) as conn:
        scan_runs.begin(conn, scan_id, max_pages=max_pages, max_depth=2, max_documents=10)
        for number in range(pages):
            conn.execute(
                "INSERT INTO pages (scan_id, url_normalized, status_code, render_mode) "
                "VALUES (?, ?, 200, 'static')",
                (scan_id, f"{FIRST}{number}"),
            )
        if waiting:
            queue.enqueue(conn, "fetch", {"scan_id": scan_id, "url": f"{FIRST}next", "depth": 1})
        if config:
            stored = json.loads(
                conn.execute("SELECT config_json FROM scans WHERE id = ?", (scan_id,)).fetchone()[0]
            )
            conn.execute(
                "UPDATE scans SET config_json = ? WHERE id = ?",
                (json.dumps({**stored, **config}), scan_id),
            )
        conn.commit()


def _waiting_rows_text(db_path: Path) -> str:
    with connect(db_path) as conn:
        return repr([tuple(row) for row in conn.execute("SELECT * FROM waiting_scans")])


def test_waiting_scans_outlive_a_quit_and_the_first_starts_when_axcess_opens(
    seeded_db: tuple[Path, Path, int], crawls: Crawls
) -> None:
    db_path, blob_dir, _ = seeded_db
    with TestClient(create_app(db_path=db_path, blob_dir=blob_dir)) as client:
        first_id = client.post("/api/scans", json=_body(FIRST)).json()["scan_id"]
        second = client.post("/api/scans", json=_body(SECOND))
        assert second.status_code == 202
        assert second.json()["waiting"]["kept_if_axcess_quits"] is True
        assert client.post("/api/scans", json=_body(THIRD)).status_code == 202
    # Quitting stopped the running scan; its end started nothing.
    assert crawls.seeds() == [FIRST]
    assert SECOND not in _scan_seeds(db_path)

    with TestClient(create_app(db_path=db_path, blob_dir=blob_dir)) as client:
        _until(lambda: crawls.seeds() == [FIRST, SECOND])
        line = client.get("/api/scan-queue").json()
        assert line["running_address"] == SECOND
        assert [(scan["address"], scan["place"]) for scan in line["waiting"]] == [(THIRD, 1)]
        # The scan running at the quit had saved nothing to carry on from
        # here (the fake crawl); the tests below are about one that had.
        assert _status(db_path, first_id) == "interrupted"
        crawls.end(SECOND)
        _until(lambda: crawls.seeds() == [FIRST, SECOND, THIRD])
    assert crawls.seeds().count(FIRST) == 1


def test_the_scan_running_at_a_quit_carries_on_first_when_axcess_opens(
    seeded_db: tuple[Path, Path, int], crawls: Crawls
) -> None:
    """The developer's choice, 2026-12-22: before the scans that waited, on
    the same report, with what its page limit of 5 had left."""
    db_path, blob_dir, _ = seeded_db
    with TestClient(create_app(db_path=db_path, blob_dir=blob_dir)) as client:
        first_id = client.post("/api/scans", json=_body(FIRST)).json()["scan_id"]
        assert client.post("/api/scans", json=_body(SECOND)).status_code == 202
        _saved(db_path, first_id)
    assert crawls.seeds() == [FIRST]
    before = _scan_seeds(db_path)

    with TestClient(create_app(db_path=db_path, blob_dir=blob_dir)) as client:
        _until(lambda: crawls.seeds() == [FIRST, FIRST])
        carried_on = crawls.started[-1]
        assert (carried_on.scan_id, carried_on.max_pages) == (first_id, 3)
        assert _scan_seeds(db_path) == before
        line = client.get("/api/scan-queue").json()
        assert (line["running_scan_id"], line["running_carried_on"]) == (first_id, True)
        assert [(scan["address"], scan["place"]) for scan in line["waiting"]] == [(SECOND, 1)]
        crawls.end(FIRST)
        _until(lambda: crawls.seeds() == [FIRST, FIRST, SECOND])
        assert client.get("/api/scan-queue").json()["running_carried_on"] is False


@pytest.mark.parametrize(("pages", "carries_on"), [(2, True), (0, False)])
def test_a_crash_carries_the_scan_on_only_if_it_had_saved_a_page(
    seeded_db: tuple[Path, Path, int], crawls: Crawls, pages: int, carries_on: bool
) -> None:
    """Still "running" in the database: Axcess died. A page that makes it
    crash must not do it again at every start."""
    db_path, blob_dir, _ = seeded_db
    with TestClient(create_app(db_path=db_path, blob_dir=blob_dir)) as client:
        first_id = client.post("/api/scans", json=_body(FIRST)).json()["scan_id"]
        assert client.post("/api/scans", json=_body(SECOND)).status_code == 202
        crawls.end(FIRST)
        _until(lambda: SECOND in crawls.seeds())
    _saved(db_path, first_id, pages=pages)
    with connect(db_path) as conn:
        conn.execute("DELETE FROM waiting_scans")
        conn.execute("UPDATE scans SET status = 'running' WHERE id = ?", (first_id,))
        conn.execute("UPDATE scans SET status = 'completed' WHERE seed_url = ?", (SECOND,))
        conn.commit()
    started = len(crawls.started)

    with TestClient(create_app(db_path=db_path, blob_dir=blob_dir)) as client:
        if carries_on:
            _until(lambda: len(crawls.started) == started + 1)
            assert crawls.started[-1].scan_id == first_id
        else:
            line = client.get("/api/scan-queue").json()
            assert (line["running_scan_id"], line["waiting"]) == (None, [])
            assert _status(db_path, first_id) == "interrupted"
            assert len(crawls.started) == started


def test_a_scan_a_person_stopped_does_not_carry_on(
    seeded_db: tuple[Path, Path, int], crawls: Crawls
) -> None:
    db_path, blob_dir, _ = seeded_db
    with TestClient(create_app(db_path=db_path, blob_dir=blob_dir)) as client:
        first_id = client.post("/api/scans", json=_body(FIRST)).json()["scan_id"]
        _saved(db_path, first_id)
        assert client.post(f"/api/scans/{first_id}/cancel").status_code == 200

    with TestClient(create_app(db_path=db_path, blob_dir=blob_dir)) as client:
        line = client.get("/api/scan-queue").json()
        assert (line["running_scan_id"], line["waiting"]) == (None, [])
    assert crawls.seeds() == [FIRST]


@pytest.mark.parametrize(
    ("config", "needed"),
    [
        ({"resumable": False}, "site"),
        ({"google_sign_in": True}, "google"),
        ({"start_address_sign_in": True}, "address"),
    ],
)
def test_a_cut_off_scan_that_used_a_sign_in_waits_for_the_person(
    seeded_db: tuple[Path, Path, int],
    crawls: Crawls,
    config: dict[str, Any],
    needed: str,
) -> None:
    """Reports then shows why, with Continue scan (``continue_sign_in``). The
    scans that waited do not wait for it."""
    db_path, blob_dir, _ = seeded_db
    with TestClient(create_app(db_path=db_path, blob_dir=blob_dir)) as client:
        first_id = client.post("/api/scans", json=_body(FIRST)).json()["scan_id"]
        assert client.post("/api/scans", json=_body(SECOND)).status_code == 202
        _saved(db_path, first_id, config=config)

    with TestClient(create_app(db_path=db_path, blob_dir=blob_dir)) as client:
        _until(lambda: crawls.seeds() == [FIRST, SECOND])
        assert client.get("/api/scan-queue").json()["running_carried_on"] is False
        row = next(row for row in client.get("/api/scans").json() if row["id"] == first_id)
        assert (row["can_continue"], row["continue_sign_in"]) == (True, needed)


def test_a_waiting_scan_keeps_its_start_address_sign_in_in_memory_until_it_starts(
    app_client: TestClient, seeded_db: tuple[Path, Path, int], crawls: Crawls
) -> None:
    app_client.post("/api/scans", json=_body(FIRST))

    waiting = app_client.post(
        "/api/scans", json=_body("https://me:secret@second.example.test/")
    ).json()["waiting"]

    assert waiting["address"] == SECOND
    assert waiting["kept_if_axcess_quits"] is False
    assert "secret" not in _waiting_rows_text(seeded_db[0])
    crawls.end(FIRST)
    _until(lambda: crawls.seeds() == [FIRST, SECOND])
    sign_in = crawls.started[-1].start_sign_in
    assert sign_in is not None
    assert (sign_in.username, sign_in.password) == ("me", "secret")


def test_a_waiting_scan_with_a_password_in_its_address_is_forgotten_at_a_quit(
    seeded_db: tuple[Path, Path, int], crawls: Crawls
) -> None:
    db_path, blob_dir, _ = seeded_db
    with TestClient(create_app(db_path=db_path, blob_dir=blob_dir)) as client:
        client.post("/api/scans", json=_body(FIRST))
        signed = client.post("/api/scans", json=_body("https://me:secret@second.example.test/"))
        assert signed.status_code == 202, signed.text
        assert client.post("/api/scans", json=_body(THIRD)).status_code == 202
    # The password was in memory only: that scan cannot start any more.
    assert SECOND not in _waiting_rows_text(db_path)

    with TestClient(create_app(db_path=db_path, blob_dir=blob_dir)):
        _until(lambda: crawls.seeds() == [FIRST, THIRD])
    assert "secret" not in _waiting_rows_text(db_path)


def _interrupted_with_pages_waiting(db_path: Path) -> int:
    stored = {"max_pages": 50, "max_depth": 4, "rps": 1.0, "workers": 2}
    with connect(db_path) as conn:
        scan_id = int(
            conn.execute(
                "INSERT INTO scans (seed_url, status, page_count, config_json) "
                "VALUES (?, 'interrupted', 3, ?)",
                (THIRD, json.dumps(stored)),
            ).lastrowid
            or 0
        )
        conn.execute(
            "INSERT INTO jobs (kind, payload_json, state, dedupe_key) "
            "VALUES ('fetch', ?, 'pending', ?)",
            (json.dumps({"scan_id": scan_id, "url": f"{THIRD}later"}), f"{scan_id}:later"),
        )
        conn.commit()
    return scan_id


def _status(db_path: Path, scan_id: int) -> str:
    with connect(db_path) as conn:
        return str(conn.execute("SELECT status FROM scans WHERE id = ?", (scan_id,)).fetchone()[0])


def test_continue_scan_waits_and_the_report_is_untouched_until_its_turn(
    app_client: TestClient, seeded_db: tuple[Path, Path, int], crawls: Crawls
) -> None:
    db_path = seeded_db[0]
    report = _interrupted_with_pages_waiting(db_path)
    app_client.post("/api/scans", json=_body(FIRST))

    waiting = app_client.post(f"/api/scans/{report}/continue")

    assert waiting.status_code == 202, waiting.text
    assert waiting.json()["waiting"]["continues_report"] == report
    assert _status(db_path, report) == "interrupted"
    again = app_client.post(f"/api/scans/{report}/continue")
    assert again.status_code == 409
    assert "already waiting to continue" in again.json()["error"]

    crawls.end(FIRST)
    _until(lambda: crawls.seeds() == [FIRST, THIRD])
    assert crawls.started[-1].scan_id == report
    assert _status(db_path, report) == "running"


def test_a_waiting_continue_outlives_a_quit(
    seeded_db: tuple[Path, Path, int], crawls: Crawls
) -> None:
    db_path, blob_dir, _ = seeded_db
    report = _interrupted_with_pages_waiting(db_path)
    with TestClient(create_app(db_path=db_path, blob_dir=blob_dir)) as client:
        client.post("/api/scans", json=_body(FIRST))
        assert client.post(f"/api/scans/{report}/continue").status_code == 202
    assert _status(db_path, report) == "interrupted"

    with TestClient(create_app(db_path=db_path, blob_dir=blob_dir)):
        _until(lambda: crawls.seeds() == [FIRST, THIRD])
        # Built again from the report when its turn came, as Continue scan's
        # route builds it.
        assert crawls.started[-1].scan_id == report
        assert _status(db_path, report) == "running"


def test_deleting_a_report_cancels_its_waiting_continue(
    app_client: TestClient, seeded_db: tuple[Path, Path, int], crawls: Crawls
) -> None:
    report = _interrupted_with_pages_waiting(seeded_db[0])
    app_client.post("/api/scans", json=_body(FIRST))
    assert app_client.post(f"/api/scans/{report}/continue").status_code == 202

    assert app_client.delete(f"/api/scans/{report}").status_code == 200

    assert app_client.get("/api/scan-queue").json()["waiting"] == []
    crawls.end(FIRST)
    time.sleep(0.2)
    assert crawls.seeds() == [FIRST]


def test_a_scan_that_signs_in_to_google_does_not_wait(
    app_client: TestClient, crawls: Crawls
) -> None:
    app_client.post("/api/scans", json=_body(FIRST))

    refused = app_client.post("/api/scans", json=_body(SECOND, google_sign_in=True))

    assert refused.status_code == 409
    assert "does not wait in line" in refused.json()["error"]
    assert app_client.get("/api/scan-queue").json()["waiting"] == []


def test_the_command_lists_the_line_and_cancels_from_it(
    app_client: TestClient, crawls: Crawls
) -> None:
    from audit.actions import catalogue, plain

    app_client.post("/api/scans", json=_body(FIRST))
    waiting = app_client.post("/api/scans", json=_body(SECOND)).json()

    started = catalogue._started(catalogue.NoInput(), waiting)
    lines = list(plain.scan_started(catalogue.NoInput(), started))
    assert lines[0].startswith("Another scan is running, so this scan waits in line.")
    assert plain.WAITING_KEPT in lines
    line = catalogue._scan_line(catalogue.NoInput(), app_client.get("/api/scan-queue").json())
    said = list(plain.scan_line(catalogue.NoInput(), line))
    assert any(SECOND in text and "new report" in text for text in said)
