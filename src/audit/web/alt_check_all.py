"""Suggest alt text for every image of one report, one image at a time.

The report's Images tab lets a person ask the local model about one image
(``POST /api/scans/{id}/images/{image_id}/alt-check``). A report holds from a
dozen images to a few thousand, and one image can take a minute or more, so
the tab also has one button that asks about all of them
(``POST /api/scans/{id}/images/alt-check-all``, the developer's request,
2026-12-08). This module is that job, and the one-image check both share.

What a run does:

* It covers the whole report: every image that has no suggestion yet and
  that the model can look at, in the Images table's own order (worst verdict
  first, then most pages), so the images that need alt text are done first.
* It skips an image that already has a suggestion, and never writes over
  one. So starting again after a stop, or after Axcess restarts, carries on
  with what is left. Nothing about a run is kept in the database: the
  answers in ``alt_text_checks`` are the only record, and they are the same
  rows the one-image check writes.
* One run at a time for the whole process, like one active crawl
  (``crawl_state`` in ``server.py``), and one image at a time: a row's own
  check during a run waits for the image the run is on, then the run waits
  for it. Two images sent at once would queue inside the model service
  while both timeouts ran, and one of them would be counted as a failure
  it did not have. A row's check that waited while the run answered that
  same image takes the run's answer instead of asking again.
* A scan comes first. While any scan runs, the run waits between images and
  carries on when the scan ends, so it cannot slow a scan's own model checks
  or make them time out. It looks again just before it asks the model,
  after it has the model and has read about the image: a scan may have
  started while a row's check held the model, or while the run read the
  report.
* Stop ends a run between two steps. An answer that is being written when
  Stop comes is written, and counted, before the run gives up the model.
  Stop that comes while a run is starting waits for the start, then ends
  that run.
* An image the model cannot answer is counted and left without a
  suggestion. :data:`FAILURES_IN_A_ROW` of those end the run: a model that
  is not there would otherwise burn one timeout per image for hours.
* An image file the model service turns down (:data:`REFUSED_STATUSES`) is
  counted and left in the same way, but not toward giving up. The service
  answered, at once, and what it said was about the file. Seen with the
  real model on 2026-12-08: the app's own model service (llama.cpp)
  answered HTTP 400, "Failed to load image or audio file", for small WebP
  files. Counted as the model's failure, three WebP files in a row ended a
  run with "the model could not answer three images in a row" while the
  model was answering every other image, and two such groups in one report
  kept every new run from getting past them. WebP and AVIF files are now
  sent as JPEG or PNG (``audit.ai.model_image``); this still covers any
  file the service cannot open, such as one that is not an image at all.

Like the one-image check, a run starts only when a person presses a button,
never on its own, and it is not part of a scan: it changes neither
``analyses`` nor ``findings``. The route applies the same guards before it
starts one (a model on this computer, never a cloud model; not a protected
report; a scan that has ended).

Everything here reads and writes one ``scan_id``. A run for one report never
reads another report's images or checks.
"""

from __future__ import annotations

import asyncio
import contextlib
import sqlite3
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal, TypeVar

import httpx
from pydantic import BaseModel, Field

from audit.blob_store import BlobStore
from audit.logging import get_logger
from audit.web import image_inventory

log = get_logger(__name__)

T = TypeVar("T")

RunState = Literal["idle", "running", "waiting", "ended"]
# How a run ended. ``model_stopped``: the model could not answer several
# images in a row. ``report_gone``: the report was deleted under the run.
EndReason = Literal["finished", "stopped", "model_stopped", "report_gone", "error"]
# Why a run cannot start now. The first four are the one-image check's own
# guards; the route works them out. ``busy`` and ``nothing_left`` are the
# runner's.
BlockedReason = Literal[
    "check_off", "protected", "not_a_report", "service_stopped", "busy", "nothing_left"
]
# ``refused``: the model service turned this image file down. ``bad_answer``:
# every other answer that could not be used. The one-image route says the
# same words for both; only a run tells them apart.
CheckErrorKind = Literal["cannot_look", "image_missing", "timeout", "refused", "bad_answer"]

#: Images in a row that the model could not answer before a run gives up.
FAILURES_IN_A_ROW = 3
#: The HTTP statuses with which a model service turns down one request for
#: what is in it: a bad request, too large, a kind of file it does not read,
#: one it cannot work on. Not 401, 403 or 404 (no such model): those say the
#: service will answer no image, so they count toward giving up.
REFUSED_STATUSES = frozenset({400, 413, 415, 422})
#: Failed image ids a status carries, so the Images table can say so in
#: each one's row; ``failed`` says how many there are in all.
MAX_FAILED_IDS = 200
#: Images a run times before it says how long is left.
MIN_TIMED = 3
#: Recent images the time left is worked out from.
TIMED_WINDOW = 20
#: Seconds between looks at whether the scan has ended, while a run waits.
WAIT_POLL_S = 5.0

# What the routes answer when a check cannot run. One copy, so the one-image
# check and the run say the same thing.
NO_MODEL_DETAIL = (
    "No local model is set up to check alt text. Ask the person who runs Axcess to set one."
)
PROTECTED_DETAIL = "Images in a protected report are not sent to a model."
SERVICE_STOPPED_DETAIL = (
    "The private AI service is not running. Start it in Settings → AI features, then try again."
)

_REFUSALS: dict[BlockedReason, tuple[int, str]] = {
    "check_off": (503, NO_MODEL_DETAIL),
    "protected": (403, PROTECTED_DETAIL),
    "not_a_report": (409, "This works once the scan has ended and saved pages."),
    "service_stopped": (503, SERVICE_STOPPED_DETAIL),
    "busy": (
        409,
        "The local AI model is suggesting alt text for another report. Start here when that ends.",
    ),
    "nothing_left": (409, "Every image the model can look at already has suggested alt text."),
}


class AltCheckError(Exception):
    """One image could not be checked.

    ``status`` and ``detail`` are what the one-image route answers with.
    """

    def __init__(self, kind: CheckErrorKind, status: int, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind
        self.status = status
        self.detail = detail


class StartRefusedError(Exception):
    """A run cannot start. ``status`` and ``detail`` are the route's answer."""

    def __init__(self, reason: BlockedReason, *, busy_scan_id: int | None = None) -> None:
        self.reason = reason
        self.status, self.detail = _REFUSALS[reason]
        self.busy_scan_id = busy_scan_id
        super().__init__(self.detail)


class AltCheckAllStatus(BaseModel):
    """Where "suggest alt text for all images" stands for one report."""

    scan_id: int
    state: RunState
    end_reason: EndReason | None = None
    # Whether pressing the button would start a run now, and why not.
    can_start: bool
    blocked: BlockedReason | None = None
    # The report whose run holds the model, when it is another report.
    busy_scan_id: int | None = None
    # Images with no suggestion that the model can look at: what a run would
    # cover now, or what this run has left.
    remaining: int
    # Images with no suggestion that the model cannot look at (drawn in the
    # page code, or not saved). A run leaves them out.
    left_out: int
    # This run, or the last one for this report since Axcess started.
    total: int = 0
    written: int = 0
    failed: int = 0
    current_image_id: int | None = None
    # From this run's own speed; None until MIN_TIMED images are timed.
    seconds_left: int | None = None
    failed_image_ids: list[int] = Field(default_factory=list)


async def in_thread(
    connect: Callable[[], sqlite3.Connection], fn: Callable[[sqlite3.Connection], T]
) -> T:
    """Run ``fn`` on a connection of its own, in a thread.

    A report's images are worked out from every page of the scan, which is
    too slow to do on the event loop once per image for hours. The
    connection is opened and closed in the thread that uses it.
    """

    def run() -> T:
        conn = connect()
        try:
            return fn(conn)
        finally:
            conn.close()

    return await asyncio.to_thread(run)


async def _land(work: Awaitable[T]) -> T:
    """Wait for ``work`` to end, even when this task is cancelled meanwhile.

    For a write to the database, which runs in a thread that a cancel cannot
    stop. Cancelled while one ran (Stop), a run used to give up the model and
    say how far it got before the write landed: its count was one short, and
    a later answer for the same image could be written over by the late one
    (review of 2026-12-15). Now the write lands first, and the cancel goes on
    as it came.
    """
    inner = asyncio.ensure_future(work)
    try:
        return await asyncio.shield(inner)
    except asyncio.CancelledError:
        while not inner.done():
            # A second Stop while the write lands changes nothing.
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.shield(inner)
        raise


def _when_saved(saved: Callable[[], None]) -> Callable[[asyncio.Future[None]], None]:
    """A done-callback that calls ``saved`` if the write went through."""

    def done(write: asyncio.Future[None]) -> None:
        if not write.cancelled() and write.exception() is None:
            saved()

    return done


def eligible(conn: sqlite3.Connection, scan_id: int) -> tuple[list[int], int]:
    """The images a run would cover, in order, and how many it leaves out.

    Covered: no suggestion yet, and the model can look at it. Left out: no
    suggestion, and the model cannot look at it. The order is the Images
    table's (``image_inventory.all_report_images``): worst verdict first.
    """
    rows = image_inventory.all_report_images(conn, scan_id)
    todo = [row.image_id for row in rows if row.can_check and not row.suggestion]
    left_out = sum(1 for row in rows if not row.can_check and not row.suggestion)
    return todo, left_out


def _turned_down(exc: BaseException) -> bool:
    """Whether a model service answered, and turned this one request down.

    The service's own answer travels as the cause: ``OllamaBase`` raises
    ``OllamaError ... from ModelStatusError`` for a status it will not try
    again. Looked for a few causes deep, in case a caller wraps it once more.
    """
    from audit.ai.model_client import ModelStatusError

    cause: BaseException | None = exc
    for _ in range(4):
        if cause is None:
            return False
        if isinstance(cause, ModelStatusError):
            return cause.status_code in REFUSED_STATUSES
        cause = cause.__cause__
    return False


async def check_one(
    *,
    connect: Callable[[], sqlite3.Connection],
    blob_store: BlobStore,
    factory: Any,
    timeout_s: float,
    scan_id: int,
    target: image_inventory.CheckTarget,
    saved: Callable[[], None] | None = None,
) -> None:
    """Ask the local model about one image and keep its answer.

    The one path to the model for the Images tab: the one-image route and a
    run both come through here, so their guards cannot drift apart. Raises
    :class:`AltCheckError` when the image cannot be checked or the model
    gives no usable answer; then nothing is saved.

    A write that has begun always lands, even when the caller is cancelled
    meanwhile; ``saved`` is called as soon as it has, before the cancel goes
    on, so a run that is stopped still counts it.
    """
    from PIL import Image

    from audit.analyzer.vlm.alt_check import AltCheckInput, OllamaError

    if not target.can_check:
        raise AltCheckError(
            "cannot_look",
            422,
            "The model cannot look at this image: it is drawn in the page code (SVG) "
            "or was not saved. Check its alt text by hand.",
        )
    full = blob_store.path_for(str(target.blob_path)).resolve()
    try:
        full.relative_to(blob_store.root.resolve())
        image_bytes = full.read_bytes()
    except (ValueError, OSError) as exc:
        raise AltCheckError(
            "image_missing", 422, "The saved copy of this image is missing."
        ) from exc
    given = AltCheckInput(
        alt_text=target.alt_text,
        image_text=target.image_text,
        context_snippet=target.context_snippet,
    )
    try:
        # trust_env=False: proxy settings in the environment (HTTP_PROXY,
        # ALL_PROXY) must not route the image and page text through another
        # computer; the service is on this computer.
        open_client = getattr(factory, "open_client", None)
        client_cm = open_client() if open_client else httpx.AsyncClient(trust_env=False)
        async with client_cm as client:
            checker = factory(client)
            answer = await asyncio.wait_for(checker.check(image_bytes, given), timeout=timeout_s)
    except TimeoutError as exc:
        raise AltCheckError(
            "timeout", 504, "The local model took too long to answer. Try again later."
        ) from exc
    except Image.DecompressionBombError as exc:
        # Never sent (``audit.ai.model_image``), so not a failure of the model.
        raise AltCheckError(
            "cannot_look",
            422,
            "The model cannot look at this image: it is too large. Check its alt text by hand.",
        ) from exc
    except (OllamaError, httpx.HTTPError) as exc:
        log.warning("alt_check.failed", scan_id=scan_id, image_id=target.image_id, error=str(exc))
        raise AltCheckError(
            "refused" if _turned_down(exc) else "bad_answer",
            502,
            "The local model did not give a usable answer. Nothing was saved.",
        ) from exc

    def save(conn: sqlite3.Connection) -> None:
        image_inventory.save_check(
            conn,
            scan_id=scan_id,
            image_id=target.image_id,
            verdict=answer.verdict,
            reason=answer.reason,
            suggestion=answer.suggestion,
            model=answer.model,
            prompt_version=answer.prompt_version,
        )

    write = asyncio.ensure_future(in_thread(connect, save))
    if saved is not None:
        # Added before _land waits, so it runs before the wait ends.
        write.add_done_callback(_when_saved(saved))
    await _land(write)


@dataclass
class _Run:
    """One run, while it works and after it ends. Memory only."""

    scan_id: int
    ids: list[int]
    left_out: int
    written: int = 0
    # Every image the model could not answer, in the order it was asked.
    failed_ids: list[int] = field(default_factory=list)
    current: int | None = None
    waiting: bool = False
    ended: EndReason | None = None
    timings: deque[float] = field(default_factory=lambda: deque(maxlen=TIMED_WINDOW))
    task: asyncio.Task[None] | None = None

    @property
    def total(self) -> int:
        return len(self.ids)

    @property
    def failed(self) -> int:
        return len(self.failed_ids)

    @property
    def remaining(self) -> int:
        return max(0, self.total - self.written - self.failed)

    def seconds_left(self) -> int | None:
        if self.ended is not None or len(self.timings) < MIN_TIMED:
            return None
        return max(0, round(sum(self.timings) / len(self.timings) * self.remaining))


_Outcome = Literal["written", "skipped", "failed", "model_failed", "report_gone"]


@dataclass(frozen=True)
class _Next:
    """What a run finds when it reaches an image."""

    report_gone: bool
    has_suggestion: bool
    target: image_inventory.CheckTarget | None


class AltCheckAllRunner:
    """The one "suggest alt text for all images" run of this process.

    It remembers the run that is working, or the last one that ended, so the
    report's Images tab can say how it went. That is forgotten when Axcess
    restarts; the answers are not.
    """

    def __init__(
        self,
        *,
        connect: Callable[[], sqlite3.Connection],
        blob_store: BlobStore,
        get_factory: Callable[[], Any],
        get_timeout_s: Callable[[], float],
        scan_running: Callable[[], bool],
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._connect = connect
        self._blob_store = blob_store
        # Read for each image, not kept: tests set the checker on the app
        # after it is built, and the timeout is a setting.
        self._get_factory = get_factory
        self._get_timeout_s = get_timeout_s
        self._scan_running = scan_running
        self._sleep = sleep
        self._clock = clock
        self._run: _Run | None = None
        self._starting = asyncio.Lock()
        # Held for one model call. asyncio.Lock wakes waiters in the order
        # they came, so a row's check gets the model after the image the
        # run is on, not after the whole run.
        self._model_turn = asyncio.Lock()
        # How many answers this process has saved for each (report, image):
        # a row's check that waited for the model compares it, to tell
        # whether its image was answered meanwhile. In memory, with no
        # database read, so a check queues for the model at once. One small
        # entry per image answered while Axcess runs.
        self._answers_saved: dict[tuple[int, int], int] = {}

    @property
    def active_scan_id(self) -> int | None:
        """The report a run is working on now, or None."""
        run = self._run
        return run.scan_id if run is not None and run.ended is None else None

    async def check_now(
        self, *, scan_id: int, target: image_inventory.CheckTarget, factory: Any
    ) -> None:
        """Check one image for its row's button, taking its turn with a run.

        The caller has applied the route's guards. Raises
        :class:`AltCheckError` as :func:`check_one` does.

        An answer saved for this image while this waited for the model is
        the answer the person asked for: the run was on this very image, and
        between two of the card's looks the row's button could still be
        pressed. The model is not asked again, which would take a minute or
        more and write over that answer (review of 2026-12-15). An image that
        already had an answer when the person asked is asked again: that is
        what the row's button is for then.
        """
        image_id = target.image_id
        # Read before the first await, so this takes its place in the queue
        # for the model with nothing in between.
        saved_before = self._answers_saved.get((scan_id, image_id), 0)
        async with self._model_turn:
            if self._answers_saved.get((scan_id, image_id), 0) != saved_before:
                return
            await check_one(
                connect=self._connect,
                blob_store=self._blob_store,
                factory=factory,
                timeout_s=self._get_timeout_s(),
                scan_id=scan_id,
                target=target,
                saved=lambda: self._note_saved(scan_id, image_id),
            )

    def _note_saved(self, scan_id: int, image_id: int) -> None:
        """One more answer saved for this image, by a run or by its row."""
        key = (scan_id, image_id)
        self._answers_saved[key] = self._answers_saved.get(key, 0) + 1

    async def start(self, scan_id: int) -> None:
        """Start a run for this report. The caller has applied the route's guards.

        Starting the report that is already running changes nothing.
        """
        async with self._starting:
            active = self.active_scan_id
            if active == scan_id:
                return
            if active is not None:
                raise StartRefusedError("busy", busy_scan_id=active)
            todo, left_out = await in_thread(self._connect, lambda conn: eligible(conn, scan_id))
            if not todo:
                raise StartRefusedError("nothing_left")
            # Images the model could not answer last time are asked last.
            # Asked first again, three of them at the top of the list would
            # end every new run before it reached an image it can answer.
            last = self._run
            if last is not None and last.scan_id == scan_id and last.failed_ids:
                failed_before = set(last.failed_ids)
                todo.sort(key=lambda image_id: image_id in failed_before)
            run = _Run(scan_id=scan_id, ids=todo, left_out=left_out)
            self._run = run
            run.task = asyncio.create_task(self._work(run))
            log.info("alt_check_all.started", scan_id=scan_id, images=run.total)

    async def stop(self, scan_id: int | None = None) -> None:
        """Stop the run (this report's, when a report is named). Answers so far stay.

        A start that is still working out its images is waited for, and the
        run it makes is the one stopped. Stop used to find no run then, and
        the run began after Stop had returned (review of 2026-12-15). The
        wait is short: a start holds ``_starting`` only while it reads the
        report, never for a model call, and Stop takes no other lock, so it
        does not wait behind AI settings changes or a row's check.

        The start lock is held until the run has ended. A start for this
        report that comes meanwhile then starts a new run; let in sooner, it
        would find this run still working and do nothing.
        """
        async with self._starting:
            run = self._run
            if run is None or run.ended is not None:
                return
            if scan_id is not None and run.scan_id != scan_id:
                return
            task = run.task
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
            # A task cancelled before its first step never reaches _end.
            self._end(run, "stopped")

    async def status(
        self, scan_id: int, *, blocked: BlockedReason | None = None
    ) -> AltCheckAllStatus:
        """Where things stand for this report.

        ``blocked`` is the route's own reason a run cannot start (no model,
        a protected report, a scan that has not ended); it comes before the
        runner's two.
        """
        run = self._run
        mine = run if run is not None and run.scan_id == scan_id else None
        active = self.active_scan_id
        if mine is not None and mine.ended is None:
            # A working run knows its own count; no need to read the report.
            remaining, left_out = mine.remaining, mine.left_out
        else:
            todo, left_out = await in_thread(self._connect, lambda conn: eligible(conn, scan_id))
            remaining = len(todo)
        reason = blocked
        if reason is None and active is not None and active != scan_id:
            reason = "busy"
        if reason is None and active is None and remaining == 0:
            reason = "nothing_left"
        state: RunState
        if mine is None:
            state = "idle"
        elif mine.ended is not None:
            state = "ended"
        else:
            state = "waiting" if mine.waiting else "running"
        return AltCheckAllStatus(
            scan_id=scan_id,
            state=state,
            end_reason=mine.ended if mine is not None else None,
            can_start=reason is None and active is None,
            blocked=reason,
            busy_scan_id=active if active is not None and active != scan_id else None,
            remaining=remaining,
            left_out=left_out,
            total=mine.total if mine is not None else 0,
            written=mine.written if mine is not None else 0,
            failed=mine.failed if mine is not None else 0,
            current_image_id=mine.current if mine is not None else None,
            seconds_left=mine.seconds_left() if mine is not None else None,
            failed_image_ids=mine.failed_ids[:MAX_FAILED_IDS] if mine is not None else [],
        )

    async def _work(self, run: _Run) -> None:
        try:
            reason = await self._work_through(run)
        except asyncio.CancelledError:
            self._end(run, "stopped")
            raise
        except Exception:  # a run must end with a reason, never vanish
            log.exception("alt_check_all.failed", scan_id=run.scan_id)
            self._end(run, "error")
        else:
            self._end(run, reason)

    @staticmethod
    def _end(run: _Run, reason: EndReason) -> None:
        if run.ended is not None:
            return
        run.current = None
        run.waiting = False
        run.ended = reason
        log.info(
            "alt_check_all.ended",
            scan_id=run.scan_id,
            reason=reason,
            written=run.written,
            failed=run.failed,
        )

    async def _work_through(self, run: _Run) -> EndReason:
        failures_in_a_row = 0
        for image_id in run.ids:
            outcome = await self._take_turn(run, image_id)
            if outcome is None:
                # The check was turned off under the run. Nothing was asked.
                return "model_stopped"
            if outcome == "report_gone":
                return "report_gone"
            if outcome == "written":
                failures_in_a_row = 0
            elif outcome == "model_failed":
                failures_in_a_row += 1
                if failures_in_a_row >= FAILURES_IN_A_ROW:
                    return "model_stopped"
        return "finished"

    async def _take_turn(self, run: _Run, image_id: int) -> _Outcome | None:
        """Ask about one image once no scan runs and the model is free.

        None: the check was turned off under the run, so nothing was asked.
        """
        while True:
            await self._wait_for_scan(run)
            factory = self._get_factory()
            if factory is None:
                return None
            async with self._model_turn:
                # Read only once the model is free: a row's check that held
                # it may have answered this very image, and a run never
                # writes over an answer.
                found = await in_thread(self._connect, _looker(run.scan_id, image_id))
                if found.report_gone:
                    return "report_gone"
                if found.has_suggestion:
                    run.written += 1
                    return "skipped"
                if found.target is None:
                    # Not on a page of this report any more.
                    run.failed_ids.append(image_id)
                    return "failed"
                # Looked at again last of all, just before the model is
                # asked: a scan can start while a row's check holds the
                # model, or while the read above works through a large
                # report, and a scan comes first. Then the model is let go,
                # and the run waits for the scan (reviews of 2026-12-15).
                if not self._scan_running():
                    return await self._ask(run, image_id, factory, found.target)

    async def _ask(
        self,
        run: _Run,
        image_id: int,
        factory: Any,
        target: image_inventory.CheckTarget,
    ) -> _Outcome:
        """Ask the model about one image of a run. Counts it, says how it went."""
        run.current = image_id
        started = self._clock()

        def count() -> None:
            # When the answer is in: also when Stop came while it was being
            # written, so a stopped run's count is the answers it saved.
            run.written += 1
            run.timings.append(self._clock() - started)
            self._note_saved(run.scan_id, image_id)

        try:
            await check_one(
                connect=self._connect,
                blob_store=self._blob_store,
                factory=factory,
                timeout_s=self._get_timeout_s(),
                scan_id=run.scan_id,
                target=target,
                saved=count,
            )
        except AltCheckError as exc:
            run.failed_ids.append(image_id)
            # A picture that cannot be opened, here or by the model service
            # ("refused"), says nothing about whether the model is answering;
            # only the model's own failures count toward giving up.
            return "model_failed" if exc.kind in ("timeout", "bad_answer") else "failed"
        except sqlite3.IntegrityError:
            # The report was deleted between the look and the save.
            return "report_gone"
        finally:
            run.current = None
        return "written"

    async def _wait_for_scan(self, run: _Run) -> None:
        while self._scan_running():
            run.waiting = True
            await self._sleep(WAIT_POLL_S)
        run.waiting = False


def _looker(scan_id: int, image_id: int) -> Callable[[sqlite3.Connection], _Next]:
    """Read, in one go, what a run needs to know before it asks about an image."""

    def look(conn: sqlite3.Connection) -> _Next:
        if conn.execute("SELECT 1 FROM scans WHERE id = ?", (scan_id,)).fetchone() is None:
            return _Next(report_gone=True, has_suggestion=False, target=None)
        if image_inventory.has_suggestion(conn, scan_id, image_id):
            return _Next(report_gone=False, has_suggestion=True, target=None)
        return _Next(
            report_gone=False,
            has_suggestion=False,
            target=image_inventory.check_target(conn, scan_id, image_id),
        )

    return look


__all__ = [
    "FAILURES_IN_A_ROW",
    "NO_MODEL_DETAIL",
    "PROTECTED_DETAIL",
    "REFUSED_STATUSES",
    "SERVICE_STOPPED_DETAIL",
    "AltCheckAllRunner",
    "AltCheckAllStatus",
    "AltCheckError",
    "BlockedReason",
    "StartRefusedError",
    "check_one",
    "eligible",
    "in_thread",
]
