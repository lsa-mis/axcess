"""Unit tests for :mod:`audit.web.alt_check_all`.

"Suggest alt text for all images" asks the local model about every image of
one report that has no suggestion yet, one at a time. These tests pin what a
run covers and in what order, that it never writes over a suggestion, how it
stops and carries on, what it does when the model cannot answer, that a scan
comes first, that there is one run at a time on this computer, and that a
run for one report reads and writes nothing of another.

The model is a stand-in that says which pictures it was shown. No test
contacts a model, and none waits on a real clock except the two that let a
check time out (a few hundredths of a second).
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image

from audit.ai.model_client import ModelStatusError
from audit.analyzer.ollama_base import OllamaError
from audit.analyzer.vlm.alt_check import AltCheckInput, AltCheckResult, OllamaAltChecker
from audit.blob_store import BlobStore
from audit.db import repo
from audit.db.schema import connect
from audit.web import alt_check_all
from audit.web import image_inventory as inv
from audit.web.alt_check_all import (
    AltCheckAllRunner,
    AltCheckAllStatus,
    AltCheckError,
    StartRefusedError,
    check_one,
    eligible,
)

# How long a test waits for the run before it fails, in seconds. A run with
# the stand-in model takes a few milliseconds.
PATIENCE_S = 10.0


class _Model:
    """Stands in for the local model, and is its own factory.

    Each saved picture's bytes are its name, so ``seen`` lists the images
    the model was shown, in order. ``pause_at`` holds the model on one image
    until ``let_go``, which is how a test looks at a run that is working.
    ``turned_down`` are pictures the model service answers
    ``turned_down_status`` for, raised the way ``OllamaBase`` raises it.
    """

    model = "stub:1"
    prompt_version = "v1-test"

    def __init__(self) -> None:
        self.seen: list[str] = []
        self.given: list[AltCheckInput] = []
        self.cannot_answer: set[str] = set()
        self.never_answers: set[str] = set()
        self.turned_down: set[str] = set()
        self.turned_down_status = 400
        self.pause_at: str | None = None
        self.most_at_once = 0
        self._at_once = 0
        self._paused = asyncio.Event()
        self._resume = asyncio.Event()

    def __call__(self, _client: Any) -> _Model:
        return self

    async def check(self, image_bytes: bytes, given: AltCheckInput) -> AltCheckResult:
        name = image_bytes.decode()
        self.seen.append(name)
        self.given.append(given)
        self._at_once += 1
        self.most_at_once = max(self.most_at_once, self._at_once)
        try:
            if name == self.pause_at:
                resume = self._resume
                self._paused.set()
                await resume.wait()
            if name in self.never_answers:
                await asyncio.sleep(3600)
            if name in self.cannot_answer:
                raise OllamaError("the model did not return valid JSON")
            if name in self.turned_down:
                # llama.cpp's own words for a file it cannot open: a small
                # WebP file, before those were sent as JPEG or PNG (2026-12-08).
                answer = ModelStatusError(
                    self.turned_down_status, "Failed to load image or audio file"
                )
                raise OllamaError(f"llama.cpp server returned {answer}") from answer
            return AltCheckResult(
                verdict="needs_better" if given.alt_text else None,
                reason="Too vague.",
                suggestion=f"Suggested for {name}",
                model=self.model,
                prompt_version=self.prompt_version,
            )
        finally:
            self._at_once -= 1

    async def paused(self) -> None:
        """Wait until the model is held on ``pause_at``."""
        await asyncio.wait_for(self._paused.wait(), PATIENCE_S)

    def let_go(self, *, then_pause_at: str | None = None) -> None:
        """Let the held image go on, and hold the model at another, or at none."""
        self.pause_at = then_pause_at
        self._paused = asyncio.Event()
        resume, self._resume = self._resume, asyncio.Event()
        resume.set()


class _Report:
    """One report with one image of each kind a run tells apart.

    In the Images table's order, which is the order a run works in:
    ``two_pages`` and ``missing`` need alt text (the first is on more
    pages), ``partial`` needs better alt text, ``plain`` is a photo nobody
    has judged, and ``good`` has alt text that matches its text. ``svg`` and
    ``unsaved`` are the two kinds the model cannot look at.
    """

    ORDER = ("two_pages", "missing", "partial", "plain", "good")

    def __init__(self, conn: sqlite3.Connection, store: BlobStore, prefix: str = "") -> None:
        self.scan = _scan(conn)
        home = _page(conn, self.scan, f"/{prefix}")
        about = _page(conn, self.scan, f"/{prefix}about")
        self.names = {key: f"{prefix}{key}" for key in (*self.ORDER, "svg", "unsaved")}
        n = self.names
        self.ids = {
            "good": _image(conn, store, self.scan, n["good"], text="Department of Sociology"),
            "plain": _image(conn, store, self.scan, n["plain"]),
            "missing": _image(conn, store, self.scan, n["missing"]),
            "two_pages": _image(conn, store, self.scan, n["two_pages"]),
            "partial": _image(conn, store, self.scan, n["partial"], text="Fall course fair"),
            "svg": _image(conn, store, self.scan, n["svg"], svg=True),
            "unsaved": _image(conn, store, self.scan, n["unsaved"], saved=False),
        }
        _place(conn, home, self.ids["good"], "Department of Sociology", 0)
        _place(conn, home, self.ids["plain"], "Campus in the fall", 1)
        _place(conn, home, self.ids["missing"], None, 2)
        _place(conn, home, self.ids["two_pages"], None, 3)
        _place(conn, about, self.ids["two_pages"], None, 0)
        _place(conn, home, self.ids["partial"], "Poster", 4)
        _place(conn, home, self.ids["svg"], "Chart", 5)
        _place(conn, home, self.ids["unsaved"], "Lost picture", 6)

    @property
    def order(self) -> list[str]:
        """The names of the images a run asks about, in order."""
        return [self.names[key] for key in self.ORDER]

    def id_order(self) -> list[int]:
        return [self.ids[key] for key in self.ORDER]


def _scan(conn: sqlite3.Connection, status: str = "completed") -> int:
    cur = conn.execute(
        "INSERT INTO scans (seed_url, status, config_json)"
        " VALUES ('http://example.test/', ?, '{}')",
        (status,),
    )
    return int(cur.lastrowid or 0)


def _page(conn: sqlite3.Connection, scan_id: int, path: str) -> int:
    return repo.upsert_page(
        conn,
        scan_id=scan_id,
        url_normalized=f"http://example.test{path}",
        status_code=200,
        title=path,
        render_mode="static",
        html_hash=hashlib.sha256(f"{scan_id}{path}".encode()).hexdigest(),
    )


def _image(
    conn: sqlite3.Connection,
    store: BlobStore,
    scan_id: int,
    name: str,
    *,
    text: str | None = None,
    svg: bool = False,
    saved: bool = True,
) -> int:
    """An image whose saved bytes are its name."""
    data = name.encode()
    if svg or not saved:
        content_hash, blob_path = hashlib.sha256(data).hexdigest(), None
    else:
        content_hash, blob_path = store.store(data, "image/png")
    image_id = repo.upsert_image(
        conn,
        content_hash=content_hash,
        src_url=f"http://example.test/{name}.png",
        mime="image/svg+xml" if svg else "image/png",
        bytes_len=len(data),
        width=10,
        height=10,
        blob_path=blob_path,
        has_svg_text=svg,
        scan_id=scan_id,
    )
    if text:
        repo.upsert_analysis(
            conn,
            image_id=image_id,
            ocr_text=text,
            has_text=True,
            model_versions={"ocr": "test"},
        )
    return image_id


def _place(
    conn: sqlite3.Connection, page_id: int, image_id: int, alt: str | None, position: int
) -> None:
    repo.upsert_page_image(
        conn,
        page_id=page_id,
        image_id=image_id,
        alt_text=alt,
        role=None,
        context_snippet="Near the image",
        position=position,
    )


def _delete_report(conn: sqlite3.Connection, scan_id: int) -> None:
    """Delete a scan the way ``DELETE /api/scans/{id}`` does."""
    conn.execute(
        "UPDATE images SET first_seen_scan_id = NULL WHERE first_seen_scan_id = ?", (scan_id,)
    )
    conn.execute("DELETE FROM scans WHERE id = ?", (scan_id,))


def _suggestions(conn: sqlite3.Connection) -> dict[tuple[int, int], str]:
    """Every saved suggestion, by ``(scan_id, image_id)``."""
    rows = conn.execute("SELECT scan_id, image_id, suggestion FROM alt_text_checks").fetchall()
    return {(int(r["scan_id"]), int(r["image_id"])): str(r["suggestion"]) for r in rows}


def _save(conn: sqlite3.Connection, scan_id: int, image_id: int, suggestion: str) -> None:
    """A suggestion a person asked for from the image's row."""
    inv.save_check(
        conn,
        scan_id=scan_id,
        image_id=image_id,
        verdict=None,
        reason="",
        suggestion=suggestion,
        model="stub:1",
        prompt_version="v1-test",
    )


@pytest.fixture
def db_path(tmp_path: Path, tmp_db: sqlite3.Connection) -> Path:
    """The file behind ``tmp_db``. The runner opens its own connections to it."""
    return tmp_path / "audit.db"


@pytest.fixture
def store(tmp_path: Path) -> BlobStore:
    return BlobStore(tmp_path / "blobs")


@pytest.fixture
def report(tmp_db: sqlite3.Connection, store: BlobStore) -> _Report:
    return _Report(tmp_db, store)


@pytest.fixture
def model() -> _Model:
    return _Model()


class _Scans:
    """Whether a scan is running, as the test says, and the runner's waits.

    ``nap`` stands in for the runner's sleep between looks at the scan: it
    returns when the test calls ``wake``, so no test waits five real seconds.
    """

    def __init__(self) -> None:
        self.running = False
        self.naps: list[float] = []
        self._napping = asyncio.Event()
        self._wake = asyncio.Event()

    def is_running(self) -> bool:
        return self.running

    async def nap(self, seconds: float) -> None:
        self.naps.append(seconds)
        wake = self._wake
        self._napping.set()
        await wake.wait()

    async def napping(self) -> None:
        await asyncio.wait_for(self._napping.wait(), PATIENCE_S)

    def wake(self) -> None:
        self._napping = asyncio.Event()
        wake, self._wake = self._wake, asyncio.Event()
        wake.set()


def _runner(
    db_path: Path,
    store: BlobStore,
    model: Any,
    *,
    timeout_s: float = 30.0,
    scan_running: Callable[[], bool] = lambda: False,
    **more: Any,
) -> AltCheckAllRunner:
    return AltCheckAllRunner(
        connect=lambda: connect(db_path),
        blob_store=store,
        get_factory=lambda: model,
        get_timeout_s=lambda: timeout_s,
        scan_running=scan_running,
        **more,
    )


async def _ended(runner: AltCheckAllRunner, scan_id: int) -> AltCheckAllStatus:
    """Wait for this report's run to end, and say how it stands."""
    async with asyncio.timeout(PATIENCE_S):
        while runner.active_scan_id == scan_id:
            await asyncio.sleep(0.005)
    status = await runner.status(scan_id)
    assert status.state == "ended", status
    return status


async def _run(runner: AltCheckAllRunner, scan_id: int) -> AltCheckAllStatus:
    await runner.start(scan_id)
    return await _ended(runner, scan_id)


# What a run covers, and in what order


def test_eligible_is_the_images_tables_order_without_what_the_model_cannot_see(
    tmp_db: sqlite3.Connection, report: _Report
) -> None:
    todo, left_out = eligible(tmp_db, report.scan)
    assert todo == report.id_order()
    # The inline SVG and the picture that was not saved.
    assert left_out == 2

    _save(tmp_db, report.scan, report.ids["missing"], "A person asked for this")
    todo, left_out = eligible(tmp_db, report.scan)
    assert todo == [i for i in report.id_order() if i != report.ids["missing"]]
    assert left_out == 2


async def test_status_before_any_run_offers_the_images_left(
    db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    runner = _runner(db_path, store, model)
    status = await runner.status(report.scan)
    assert status.model_dump() == {
        "scan_id": report.scan,
        "state": "idle",
        "end_reason": None,
        "can_start": True,
        "blocked": None,
        "busy_scan_id": None,
        "remaining": 5,
        "left_out": 2,
        "total": 0,
        "written": 0,
        "failed": 0,
        "current_image_id": None,
        "seconds_left": None,
        "failed_image_ids": [],
    }
    # Asking where things stand never asks the model anything.
    assert model.seen == []


async def test_the_routes_reason_comes_before_the_runners(
    db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    # "No model is set" is said even when no image is left either.
    runner = _runner(db_path, store, model)
    await _run(runner, report.scan)
    assert (await runner.status(report.scan)).blocked == "nothing_left"
    status = await runner.status(report.scan, blocked="check_off")
    assert status.blocked == "check_off" and status.can_start is False


async def test_a_run_asks_about_each_image_once_worst_first(
    tmp_db: sqlite3.Connection, db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    runner = _runner(db_path, store, model)
    status = await _run(runner, report.scan)

    assert model.seen == report.order
    assert model.most_at_once == 1
    assert (status.end_reason, status.total, status.written, status.failed) == ("finished", 5, 5, 0)
    assert (status.remaining, status.left_out) == (0, 2)
    assert (status.can_start, status.blocked) == (False, "nothing_left")
    assert status.current_image_id is None and status.seconds_left is None
    assert _suggestions(tmp_db) == {
        (report.scan, report.ids[key]): f"Suggested for {report.names[key]}"
        for key in _Report.ORDER
    }
    # The model is told what the one-image check tells it.
    told = dict(zip(model.seen, model.given, strict=True))
    assert told[report.names["plain"]] == AltCheckInput(
        alt_text="Campus in the fall", image_text="", context_snippet="Near the image"
    )
    assert told[report.names["missing"]].alt_text is None
    assert told[report.names["partial"]].image_text == "Fall course fair"


async def test_starting_with_nothing_left_is_refused(
    db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    runner = _runner(db_path, store, model)
    await _run(runner, report.scan)
    with pytest.raises(StartRefusedError) as refused:
        await runner.start(report.scan)
    assert (refused.value.reason, refused.value.status) == ("nothing_left", 409)
    assert "already has suggested alt text" in refused.value.detail
    assert len(model.seen) == 5


# It never writes over a suggestion


async def test_a_run_skips_an_image_that_already_has_a_suggestion(
    tmp_db: sqlite3.Connection, db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    _save(tmp_db, report.scan, report.ids["plain"], "A person asked for this")
    runner = _runner(db_path, store, model)
    status = await _run(runner, report.scan)

    assert report.names["plain"] not in model.seen
    assert (status.total, status.written) == (4, 4)
    assert _suggestions(tmp_db)[report.scan, report.ids["plain"]] == "A person asked for this"


async def test_a_rows_check_takes_its_turn_and_the_run_does_not_ask_again(
    tmp_db: sqlite3.Connection, db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    """A person presses a row's button while the run works on another image."""
    first, last = report.names["two_pages"], report.names["good"]
    runner = _runner(db_path, store, model)
    model.pause_at = first
    await runner.start(report.scan)
    await model.paused()

    target = inv.check_target(tmp_db, report.scan, report.ids["good"])
    assert target is not None
    row_check = asyncio.create_task(
        runner.check_now(scan_id=report.scan, target=target, factory=model)
    )
    for _ in range(5):
        await asyncio.sleep(0)
    # It waits for the image the run is on: the model has one image, not two.
    assert model.seen == [first] and not row_check.done()

    model.let_go()
    await asyncio.wait_for(row_check, PATIENCE_S)
    status = await _ended(runner, report.scan)

    # The row's image comes next, before the run's second image, and the run
    # does not ask about it again when it gets there.
    assert model.seen == [first, last, *report.order[1:4]]
    assert model.most_at_once == 1
    assert (status.end_reason, status.total, status.written, status.failed) == ("finished", 5, 5, 0)
    assert len(_suggestions(tmp_db)) == 5


async def test_a_rows_check_that_waited_while_the_run_answered_its_image_takes_that_answer(
    tmp_db: sqlite3.Connection, db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    """The row's button is pressed while the run is on that same image.

    Between two of the card's looks the button could still be pressed. The
    run's answer is the one the person asked for, so the model is not asked
    again: that would take a minute or more and write over it (review of
    2026-12-15).
    """
    first = report.names["two_pages"]
    runner = _runner(db_path, store, model)
    model.pause_at = first
    await runner.start(report.scan)
    await model.paused()

    target = inv.check_target(tmp_db, report.scan, report.ids["two_pages"])
    assert target is not None
    row_check = asyncio.create_task(
        runner.check_now(scan_id=report.scan, target=target, factory=model)
    )
    for _ in range(10):
        await asyncio.sleep(0)
    assert not row_check.done()

    model.let_go()
    await asyncio.wait_for(row_check, PATIENCE_S)
    status = await _ended(runner, report.scan)

    assert model.seen == report.order
    assert (status.end_reason, status.written) == ("finished", 5)
    assert _suggestions(tmp_db)[(report.scan, report.ids["two_pages"])] == f"Suggested for {first}"


async def test_asking_again_from_a_row_asks_the_model_again(
    tmp_db: sqlite3.Connection, db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    """An image that had an answer when the person asked is asked again."""
    _save(tmp_db, report.scan, report.ids["plain"], "An older suggestion")
    runner = _runner(db_path, store, model)
    target = inv.check_target(tmp_db, report.scan, report.ids["plain"])
    assert target is not None

    await runner.check_now(scan_id=report.scan, target=target, factory=model)

    assert model.seen == [report.names["plain"]]
    assert _suggestions(tmp_db)[(report.scan, report.ids["plain"])] == (
        f"Suggested for {report.names['plain']}"
    )


# Stopping and carrying on


async def test_an_answer_being_written_when_stop_comes_is_written_and_counted(
    tmp_db: sqlite3.Connection,
    db_path: Path,
    store: BlobStore,
    report: _Report,
    model: _Model,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A write runs in a thread, which a cancel cannot stop.

    Stopped while it ran, a run used to give up the model and report its
    count before the write landed: one answer short, and a later answer for
    that image could be written over (review of 2026-12-15). Stop now waits
    for the write, and counts it.
    """
    first = report.names["two_pages"]
    real_save = inv.save_check
    writing, finish = threading.Event(), threading.Event()
    writes = 0

    def slow_save(conn: sqlite3.Connection, **answer: Any) -> None:
        nonlocal writes
        writes += 1
        if writes == 1:
            writing.set()
            finish.wait(PATIENCE_S)
        real_save(conn, **answer)

    monkeypatch.setattr(inv, "save_check", slow_save)
    runner = _runner(db_path, store, model)
    await runner.start(report.scan)
    assert await asyncio.to_thread(writing.wait, PATIENCE_S)

    stopping = asyncio.create_task(runner.stop(report.scan))
    for _ in range(10):
        await asyncio.sleep(0)
    # Stop waits for the write that has begun.
    assert not stopping.done()
    finish.set()
    await asyncio.wait_for(stopping, PATIENCE_S)

    stopped = await runner.status(report.scan)
    assert (stopped.end_reason, stopped.written, stopped.remaining) == ("stopped", 1, 4)
    assert set(_suggestions(tmp_db)) == {(report.scan, report.ids["two_pages"])}
    # Carrying on does not ask about that image again.
    again = await _run(runner, report.scan)
    assert model.seen == report.order
    assert model.seen.count(first) == 1
    assert (again.end_reason, again.written) == ("finished", 4)


async def test_stop_keeps_the_answers_and_carrying_on_does_the_rest(
    tmp_db: sqlite3.Connection, db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    held = report.names["partial"]
    runner = _runner(db_path, store, model)
    model.pause_at = held
    await runner.start(report.scan)
    await model.paused()

    working = await runner.status(report.scan)
    assert (working.state, working.written, working.remaining) == ("running", 2, 3)
    assert working.current_image_id == report.ids["partial"]
    assert working.can_start is False and working.blocked is None

    await runner.stop(report.scan)
    stopped = await runner.status(report.scan)
    assert (stopped.state, stopped.end_reason) == ("ended", "stopped")
    assert (stopped.total, stopped.written, stopped.failed, stopped.remaining) == (5, 2, 0, 3)
    assert stopped.can_start is True and stopped.current_image_id is None
    assert runner.active_scan_id is None
    # The image the model was on has no answer; the two before it do.
    assert set(_suggestions(tmp_db)) == {
        (report.scan, report.ids["two_pages"]),
        (report.scan, report.ids["missing"]),
    }

    # Stopping again changes nothing.
    await runner.stop(report.scan)
    assert (await runner.status(report.scan)).end_reason == "stopped"

    model.let_go()
    again = await _run(runner, report.scan)
    assert model.seen == [*report.order[:3], *report.order[2:]]
    assert (again.end_reason, again.total, again.written) == ("finished", 3, 3)
    assert len(_suggestions(tmp_db)) == 5


async def test_stopping_everything_stops_whichever_report_is_running(
    db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    # What quitting Axcess does: stop() with no report named.
    runner = _runner(db_path, store, model)
    model.pause_at = report.order[0]
    await runner.start(report.scan)
    await model.paused()
    await runner.stop()
    assert runner.active_scan_id is None
    assert (await runner.status(report.scan)).end_reason == "stopped"
    # With nothing running, it is not an error.
    await runner.stop()


async def test_stop_while_a_start_works_out_its_images_stops_the_run_it_starts(
    db_path: Path,
    store: BlobStore,
    report: _Report,
    model: _Model,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stop waits for a start that is still reading the report.

    It used to find no run then, return, and leave the run to begin after
    it (review of 2026-12-15).
    """
    real_eligible = alt_check_all.eligible
    reading, finish = threading.Event(), threading.Event()

    def slow_eligible(conn: sqlite3.Connection, scan_id: int) -> tuple[list[int], int]:
        reading.set()
        finish.wait(PATIENCE_S)
        return real_eligible(conn, scan_id)

    monkeypatch.setattr(alt_check_all, "eligible", slow_eligible)
    runner = _runner(db_path, store, model)
    starting = asyncio.create_task(runner.start(report.scan))
    assert await asyncio.to_thread(reading.wait, PATIENCE_S)

    stopping = asyncio.create_task(runner.stop(report.scan))
    for _ in range(10):
        await asyncio.sleep(0)
    # Stop waits for the start.
    assert not stopping.done()
    finish.set()
    await asyncio.wait_for(starting, PATIENCE_S)
    await asyncio.wait_for(stopping, PATIENCE_S)

    status = await runner.status(report.scan)
    assert (status.state, status.end_reason, status.written) == ("ended", "stopped", 0)
    assert runner.active_scan_id is None
    assert model.seen == []


# When the model cannot answer


async def test_an_image_the_model_cannot_answer_is_counted_and_left(
    tmp_db: sqlite3.Connection, db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    model.cannot_answer = {report.names["missing"]}
    runner = _runner(db_path, store, model)
    status = await _run(runner, report.scan)

    assert model.seen == report.order
    assert (status.end_reason, status.written, status.failed) == ("finished", 4, 1)
    assert status.failed_image_ids == [report.ids["missing"]]
    assert (report.scan, report.ids["missing"]) not in _suggestions(tmp_db)
    # It is still offered: a person can ask again.
    assert (status.remaining, status.can_start, status.blocked) == (1, True, None)


@pytest.mark.parametrize("kind", ["cannot_answer", "never_answers"])
async def test_three_failures_in_a_row_end_the_run(
    tmp_db: sqlite3.Connection,
    db_path: Path,
    store: BlobStore,
    report: _Report,
    model: _Model,
    kind: str,
) -> None:
    """A model that is not there must not cost one timeout an image for hours."""
    setattr(model, kind, set(report.order))
    runner = _runner(db_path, store, model, timeout_s=0.01)
    status = await _run(runner, report.scan)

    assert alt_check_all.FAILURES_IN_A_ROW == 3
    assert model.seen == report.order[:3]
    assert (status.end_reason, status.written, status.failed) == ("model_stopped", 0, 3)
    assert status.failed_image_ids == report.id_order()[:3]
    assert _suggestions(tmp_db) == {}
    assert (status.remaining, status.can_start) == (5, True)


async def test_an_answer_ends_a_streak_of_failures(
    db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    # Fail, fail, answer, fail, fail: never three in a row.
    order = report.order
    model.cannot_answer = {order[0], order[1], order[3], order[4]}
    runner = _runner(db_path, store, model)
    status = await _run(runner, report.scan)
    assert model.seen == order
    assert (status.end_reason, status.written, status.failed) == ("finished", 1, 4)


async def test_a_picture_that_cannot_be_opened_is_not_the_models_failure(
    tmp_db: sqlite3.Connection, db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    """Three saved pictures gone from the disk do not end the run."""
    for image_id in report.id_order()[:3]:
        row = tmp_db.execute("SELECT blob_path FROM images WHERE id = ?", (image_id,)).fetchone()
        store.path_for(row["blob_path"]).unlink()
    runner = _runner(db_path, store, model)
    status = await _run(runner, report.scan)

    assert model.seen == report.order[3:]
    assert (status.end_reason, status.written, status.failed) == ("finished", 2, 3)
    assert status.failed_image_ids == report.id_order()[:3]


async def test_image_files_the_model_service_turns_down_do_not_end_the_run(
    tmp_db: sqlite3.Connection, db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    """Seen with the real model on 2026-12-08: llama.cpp answered HTTP 400,
    "Failed to load image or audio file", for small WebP files (now sent as
    JPEG or PNG). An answer like that is about the file, and it comes at
    once, so four in a row are not a model that stopped answering: the run
    goes on to the image it can answer."""
    order = report.order
    model.turned_down = set(order[:4])
    runner = _runner(db_path, store, model)
    status = await _run(runner, report.scan)

    assert model.seen == order
    assert (status.end_reason, status.written, status.failed) == ("finished", 1, 4)
    assert status.failed_image_ids == report.id_order()[:4]
    assert set(_suggestions(tmp_db)) == {(report.scan, report.id_order()[4])}
    # They are still offered, and their rows say the model could not answer.
    assert (status.remaining, status.can_start) == (4, True)


@pytest.mark.parametrize("status_code", [401, 404, 500])
async def test_a_service_that_turns_every_request_away_still_ends_the_run(
    db_path: Path, store: BlobStore, report: _Report, model: _Model, status_code: int
) -> None:
    """Not allowed, no such model, or broken: none of these is about one
    image file, so the run gives up as it does for a model that is not there."""
    model.turned_down = set(report.order)
    model.turned_down_status = status_code
    runner = _runner(db_path, store, model)
    status = await _run(runner, report.scan)

    assert status_code not in alt_check_all.REFUSED_STATUSES
    assert model.seen == report.order[:3]
    assert (status.end_reason, status.written, status.failed) == ("model_stopped", 0, 3)


async def test_a_file_turned_down_neither_counts_toward_giving_up_nor_ends_a_streak(
    db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    # Fail, fail, turned down, fail: three failures of the model, and no
    # answer between them. Only an answer shows that the model is answering.
    order = report.order
    model.cannot_answer = {order[0], order[1], order[3]}
    model.turned_down = {order[2]}
    runner = _runner(db_path, store, model)
    status = await _run(runner, report.scan)

    assert model.seen == order[:4]
    assert (status.end_reason, status.written, status.failed) == ("model_stopped", 0, 4)


async def test_carrying_on_asks_last_about_images_that_failed_before(
    db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    """Three images the model cannot answer, at the top of the list, would
    otherwise end every new run before it reached one it can answer."""
    order = report.order
    model.cannot_answer = set(order[:3])
    runner = _runner(db_path, store, model)
    first = await _run(runner, report.scan)
    assert first.end_reason == "model_stopped" and model.seen == order[:3]

    model.seen.clear()
    second = await _run(runner, report.scan)
    assert model.seen == [*order[3:], *order[:3]]
    assert (second.end_reason, second.total, second.written, second.failed) == (
        "model_stopped",
        5,
        2,
        3,
    )


async def test_the_check_being_turned_off_ends_the_run_without_asking(
    db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    """The checker is read for each image; None is the check turned off."""
    factory: list[Any] = [model]
    runner = AltCheckAllRunner(
        connect=lambda: connect(db_path),
        blob_store=store,
        get_factory=lambda: factory[0],
        get_timeout_s=lambda: 30.0,
        scan_running=lambda: False,
    )
    model.pause_at = report.order[1]
    await runner.start(report.scan)
    await model.paused()
    factory[0] = None
    model.let_go()
    status = await _ended(runner, report.scan)

    assert model.seen == report.order[:2]
    # Nothing was asked, so nothing is counted as failed.
    assert (status.end_reason, status.written, status.failed) == ("model_stopped", 2, 0)


async def test_an_error_in_axcess_ends_the_run_with_a_reason(
    db_path: Path, store: BlobStore, report: _Report
) -> None:
    class _Broken(_Model):
        async def check(self, image_bytes: bytes, given: AltCheckInput) -> AltCheckResult:
            raise RuntimeError("not the model's kind of failure")

    runner = _runner(db_path, store, _Broken())
    status = await _run(runner, report.scan)
    assert (status.end_reason, status.written) == ("error", 0)
    # The run is over, not stuck: it can be started again.
    assert runner.active_scan_id is None and status.can_start is True


# A scan comes first


async def test_a_run_waits_between_images_while_a_scan_is_running(
    db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    scans = _Scans()
    runner = _runner(db_path, store, model, scan_running=scans.is_running, sleep=scans.nap)
    model.pause_at = report.order[0]
    await runner.start(report.scan)
    await model.paused()
    # A scan starts while the run is on its first image.
    scans.running = True
    model.let_go()
    await scans.napping()

    waiting = await runner.status(report.scan)
    assert (waiting.state, waiting.written, waiting.current_image_id) == ("waiting", 1, None)
    assert runner.active_scan_id == report.scan
    # Still running at the next look: it goes on waiting, and asks nothing.
    scans.wake()
    await scans.napping()
    assert model.seen == report.order[:1]
    assert (await runner.status(report.scan)).state == "waiting"

    scans.running = False
    scans.wake()
    status = await _ended(runner, report.scan)
    assert model.seen == report.order
    assert (status.end_reason, status.written) == ("finished", 5)
    assert scans.naps == [alt_check_all.WAIT_POLL_S] * 2


async def test_a_run_waits_for_a_scan_that_started_while_a_rows_check_held_the_model(
    tmp_db: sqlite3.Connection, db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    """The run looks for a scan again once it has the model.

    It waited for the model behind a row's check, and a scan started
    meanwhile. Going straight on, it would send an image while the scan's
    own checks need the model (review of 2026-12-15).
    """
    good = report.names["good"]
    scans = _Scans()
    runner = _runner(db_path, store, model, scan_running=scans.is_running, sleep=scans.nap)
    target = inv.check_target(tmp_db, report.scan, report.ids["good"])
    assert target is not None
    model.pause_at = good
    row_check = asyncio.create_task(
        runner.check_now(scan_id=report.scan, target=target, factory=model)
    )
    await model.paused()
    await runner.start(report.scan)
    for _ in range(10):
        await asyncio.sleep(0)
    # The run waits for the model behind the row's check. Then a scan starts.
    scans.running = True
    model.let_go()
    await asyncio.wait_for(row_check, PATIENCE_S)
    await scans.napping()

    waiting = await runner.status(report.scan)
    assert (waiting.state, waiting.written, waiting.current_image_id) == ("waiting", 0, None)
    assert model.seen == [good]

    scans.running = False
    scans.wake()
    status = await _ended(runner, report.scan)
    assert model.seen == [good, *report.order[:4]]
    assert (status.end_reason, status.written) == ("finished", 5)


async def test_a_run_waits_for_a_scan_that_started_while_it_read_about_an_image(
    db_path: Path,
    store: BlobStore,
    report: _Report,
    model: _Model,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The run looks for a scan after it reads about an image, not before.

    The read looks up where the image is used in the report, which takes a
    while on a large one. Looked at before it, a scan that started during
    the read had an image sent while its own checks needed the model
    (review of 2026-12-15).
    """
    scans = _Scans()
    real_check_target = inv.check_target
    reads = 0

    def check_target(
        conn: sqlite3.Connection, scan_id: int, image_id: int
    ) -> inv.CheckTarget | None:
        nonlocal reads
        reads += 1
        if reads == 1:
            # A scan starts while the run reads about its first image.
            scans.running = True
        return real_check_target(conn, scan_id, image_id)

    monkeypatch.setattr(inv, "check_target", check_target)
    runner = _runner(db_path, store, model, scan_running=scans.is_running, sleep=scans.nap)
    await runner.start(report.scan)
    await scans.napping()

    waiting = await runner.status(report.scan)
    assert (waiting.state, waiting.written, waiting.current_image_id) == ("waiting", 0, None)
    assert model.seen == []

    scans.running = False
    scans.wake()
    status = await _ended(runner, report.scan)
    # The image is read again after the wait, then asked about.
    assert model.seen == report.order
    assert (status.end_reason, status.written) == ("finished", 5)
    assert scans.naps == [alt_check_all.WAIT_POLL_S]


async def test_a_waiting_run_can_be_stopped(
    db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    scans = _Scans()
    scans.running = True
    runner = _runner(db_path, store, model, scan_running=scans.is_running, sleep=scans.nap)
    await runner.start(report.scan)
    await scans.napping()
    await runner.stop(report.scan)
    status = await runner.status(report.scan)
    assert (status.state, status.end_reason, status.written) == ("ended", "stopped", 0)
    assert model.seen == []


# One run at a time, and one report at a time


async def test_one_run_at_a_time_on_this_computer(
    tmp_db: sqlite3.Connection, db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    other = _Report(tmp_db, store, prefix="other-")
    runner = _runner(db_path, store, model)
    model.pause_at = report.order[0]
    await runner.start(report.scan)
    await model.paused()

    with pytest.raises(StartRefusedError) as refused:
        await runner.start(other.scan)
    assert (refused.value.reason, refused.value.status) == ("busy", 409)
    assert refused.value.busy_scan_id == report.scan

    elsewhere = await runner.status(other.scan)
    assert (elsewhere.state, elsewhere.blocked, elsewhere.can_start) == ("idle", "busy", False)
    assert (elsewhere.busy_scan_id, elsewhere.remaining, elsewhere.total) == (report.scan, 5, 0)
    assert elsewhere.current_image_id is None and elsewhere.failed_image_ids == []

    # Starting the report that is running, or stopping another report's
    # run, changes nothing.
    await runner.start(report.scan)
    await runner.stop(other.scan)
    assert runner.active_scan_id == report.scan
    assert model.seen == report.order[:1]
    assert (await runner.status(report.scan)).busy_scan_id is None

    await runner.stop(report.scan)
    free = await runner.status(other.scan)
    assert (free.blocked, free.can_start, free.busy_scan_id) == (None, True, None)


async def test_a_run_for_one_report_reads_and_writes_nothing_of_another(
    tmp_db: sqlite3.Connection, db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    other = _Report(tmp_db, store, prefix="other-")
    # The same picture on a page of each report: one image row, two reports.
    shared = _image(tmp_db, store, report.scan, "shared")
    _place(tmp_db, _page(tmp_db, report.scan, "/shared"), shared, "Shared here", 0)
    _place(tmp_db, _page(tmp_db, other.scan, "/other-shared"), shared, "Shared there", 0)
    # The other report already has a suggestion for it.
    _save(tmp_db, other.scan, shared, "Written for the other report")

    runner = _runner(db_path, store, model)
    status = await _run(runner, report.scan)

    # This report's own images and the shared one, and nothing else.
    assert sorted(model.seen) == sorted([*report.order, "shared"])
    assert status.total == 6 and status.written == 6
    # The other report's suggestion did not make this run skip the image,
    # and the model was told this report's alt text for it.
    told = dict(zip(model.seen, model.given, strict=True))
    assert told["shared"].alt_text == "Shared here"
    saved = _suggestions(tmp_db)
    assert saved[report.scan, shared] == "Suggested for shared"
    assert saved[other.scan, shared] == "Written for the other report"
    assert {scan for scan, _ in saved} == {report.scan, other.scan}
    assert sum(1 for scan, _ in saved if scan == other.scan) == 1
    # The other report is as it was: everything of its own is still to do.
    assert eligible(tmp_db, other.scan) == (other.id_order(), 2)
    assert (await runner.status(other.scan)).state == "idle"


# A report deleted under the run


async def test_a_report_deleted_between_images_ends_the_run(
    tmp_db: sqlite3.Connection, db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    deleted = False

    def scan_running() -> bool:
        # The report is deleted at the runner's first look for a scan after
        # the model has seen an image: that answer is saved by then, and the
        # second image is not yet read. Timed by what the model has seen,
        # not by counting looks: the runner looks more than once per image
        # (before it reads about the image, and again before it asks), and
        # a count went stale when a look was added (review of 2026-12-15).
        nonlocal deleted
        if model.seen and not deleted:
            deleted = True
            _delete_report(tmp_db, report.scan)
        return False

    runner = _runner(db_path, store, model, scan_running=scan_running)
    status = await _run(runner, report.scan)

    assert model.seen == report.order[:1]
    assert (status.end_reason, status.written, status.failed) == ("report_gone", 1, 0)
    assert _suggestions(tmp_db) == {}
    assert (status.remaining, status.can_start, status.blocked) == (0, False, "nothing_left")


async def test_a_report_deleted_while_the_model_looks_saves_nothing(
    tmp_db: sqlite3.Connection, db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    runner = _runner(db_path, store, model)
    model.pause_at = report.order[0]
    await runner.start(report.scan)
    await model.paused()
    _delete_report(tmp_db, report.scan)
    model.let_go()
    status = await _ended(runner, report.scan)

    assert model.seen == report.order[:1]
    assert (status.end_reason, status.written, status.failed) == ("report_gone", 0, 0)
    assert _suggestions(tmp_db) == {}


# Time left


async def test_time_left_comes_from_the_runs_own_speed(
    db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    ticks = iter(range(0, 1000, 10))
    runner = _runner(db_path, store, model, clock=lambda: float(next(ticks)))
    order = report.order

    model.pause_at = order[2]
    await runner.start(report.scan)
    await model.paused()
    # Two images timed: too few to say.
    assert alt_check_all.MIN_TIMED == 3
    assert (await runner.status(report.scan)).seconds_left is None

    model.let_go(then_pause_at=order[3])
    await model.paused()
    # Three images at ten seconds each, two left.
    status = await runner.status(report.scan)
    assert (status.written, status.remaining, status.seconds_left) == (3, 2, 20)

    model.let_go()
    assert (await _ended(runner, report.scan)).seconds_left is None


# The one-image check, which the run and a row's button share


async def test_check_one_saves_the_answer_for_this_report(
    tmp_db: sqlite3.Connection, db_path: Path, store: BlobStore, report: _Report, model: _Model
) -> None:
    target = inv.check_target(tmp_db, report.scan, report.ids["plain"])
    assert target is not None
    await check_one(
        connect=lambda: connect(db_path),
        blob_store=store,
        factory=model,
        timeout_s=30.0,
        scan_id=report.scan,
        target=target,
    )
    assert _suggestions(tmp_db) == {
        (report.scan, report.ids["plain"]): f"Suggested for {report.names['plain']}"
    }
    row = inv.get_report_image(tmp_db, report.scan, report.ids["plain"])
    assert row is not None
    assert (row.verdict, row.verdict_source) == ("needs_better", "local_model")


@pytest.mark.parametrize(
    ("which", "kind", "status"),
    [
        ("svg", "cannot_look", 422),
        ("unsaved", "cannot_look", 422),
        ("gone", "image_missing", 422),
        ("outside", "image_missing", 422),
        ("cannot_answer", "bad_answer", 502),
        # The route answers as for any unusable answer; only a run tells a
        # file the service turned down from a model that is not answering.
        ("turned_down", "refused", 502),
        ("never_answers", "timeout", 504),
    ],
)
async def test_check_one_says_why_an_image_could_not_be_checked(
    tmp_db: sqlite3.Connection,
    tmp_path: Path,
    db_path: Path,
    store: BlobStore,
    report: _Report,
    model: _Model,
    which: str,
    kind: str,
    status: int,
) -> None:
    key = which if which in ("svg", "unsaved") else "plain"
    target = inv.check_target(tmp_db, report.scan, report.ids[key])
    assert target is not None
    if which == "gone":
        store.path_for(str(target.blob_path)).unlink()
    elif which == "outside":
        # A saved path that leaves the image store is never read.
        (tmp_path / "secret.png").write_bytes(b"not an image of this report")
        target = inv.CheckTarget(
            image_id=target.image_id,
            blob_path="../secret.png",
            mime="image/png",
            has_svg_text=False,
            alt_text=target.alt_text,
            image_text=target.image_text,
            context_snippet=target.context_snippet,
        )
    elif which in ("cannot_answer", "turned_down", "never_answers"):
        setattr(model, which, {report.names["plain"]})

    with pytest.raises(AltCheckError) as failed:
        await check_one(
            connect=lambda: connect(db_path),
            blob_store=store,
            factory=model,
            timeout_s=0.01,
            scan_id=report.scan,
            target=target,
        )
    assert (failed.value.kind, failed.value.status) == (kind, status)
    assert _suggestions(tmp_db) == {}
    # The model is asked only when there is a picture to show it.
    asked = which in ("cannot_answer", "turned_down", "never_answers")
    assert model.seen == ([report.names["plain"]] if asked else [])


async def test_a_picture_too_large_to_read_is_never_sent(
    tmp_db: sqlite3.Connection, db_path: Path, store: BlobStore, report: _Report
) -> None:
    """A small file can unpack into a huge picture. Axcess does not read one
    (audit.image_decode), and the model service is not asked to: the reader is
    told why. Here with the real checker, and a service that keeps what it gets."""
    sent: list[httpx.Request] = []

    def service(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"models": [{"name": "vision"}]})

    class _Checker:
        def open_client(self) -> httpx.AsyncClient:
            return httpx.AsyncClient(transport=httpx.MockTransport(service))

        def __call__(self, client: httpx.AsyncClient) -> OllamaAltChecker:
            return OllamaAltChecker(client, model="vision", base_url="http://localhost")

    target = inv.check_target(tmp_db, report.scan, report.ids["plain"])
    assert target is not None
    huge = io.BytesIO()
    Image.new("1", (12_000, 12_000)).save(huge, format="PNG")
    store.path_for(str(target.blob_path)).write_bytes(huge.getvalue())
    with pytest.warns(Image.DecompressionBombWarning), pytest.raises(AltCheckError) as failed:
        await check_one(
            connect=lambda: connect(db_path),
            blob_store=store,
            factory=_Checker(),
            timeout_s=30.0,
            scan_id=report.scan,
            target=target,
        )
    assert (failed.value.kind, failed.value.status) == ("cannot_look", 422)
    assert "too large" in failed.value.detail
    assert sent == []
