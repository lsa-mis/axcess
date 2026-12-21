"""Scans waiting to start: the line behind the scan that runs now.

Axcess runs one scan at a time (``crawl_state`` in ``audit.web.server``).
Until 2026-12-19 a second New scan or Continue scan was refused with "A scan
is already running." Now it waits here and starts by itself when the scan
before it ends, however that scan ends: finished, stopped or failed (the
developer's request, 2026-12-19). See ``docs/internal/scan-queue.md`` for
the research behind the design.

The line is kept in this process's memory and not in ``scans``, on purpose:

- A waiting scan has no report yet. It gets its report number when it
  starts, as every scan does, so ``scans.status`` keeps its four values and
  every screen, export and command that reads it means what it meant
  (AGENTS.md, implementation rule 5). A "queued" status would also need the
  scans table rebuilt, since its CHECK constraint cannot be altered.
- A start address's ``user:password@`` lives only in ``CrawlConfig`` and
  never reaches SQLite (review M5). Waiting in memory keeps it that way.
- Quitting Axcess forgets the line. A scan nobody is watching never starts
  by itself the next time Axcess opens. The interface says so beside the
  waiting scans, so no one is surprised.

Scans that use a sign-in do not wait (a sign-in scan, a scan that signs in
to Google): their sign-in waits in a window for a person, and they start
only when no scan is running or waiting. They are refused as before.

The list is bounded (``MAX_WAITING``), as every list here is (AGENTS.md,
implementation rule 6).
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field

from audit.crawler.orchestrator import CrawlConfig
from audit.crawler.start_sign_in import strip_userinfo
from audit.web.continuing import ContinueScanRequest

#: The most scans that can wait at once.
MAX_WAITING = 10


class WaitingFullError(Exception):
    """The line holds ``MAX_WAITING`` scans already."""


@dataclass(frozen=True)
class WaitingScan:
    """One scan in the line: everything its start needs, in memory only."""

    id: int
    #: The crawl's settings, as they were when the scan was added. A Continue
    #: scan's carry the report's number (``scan_id``).
    config: CrawlConfig = field(repr=False)
    added_at: datetime
    #: The report a Continue scan adds to; None for a new report.
    continues_report: int | None = None
    #: Continue scan's choices, without a user name or password (``config``
    #: holds those), for ``continuing.prepare_run`` when its turn comes.
    request: ContinueScanRequest | None = field(default=None, repr=False)

    @property
    def address(self) -> str:
        """The start page, never with a user name or password."""
        return strip_userinfo(self.config.seed_url)

    @property
    def made_with_sign_in(self) -> bool:
        """A start address with ``user:password@`` makes a report made with a
        sign-in (``program_access``), hidden from the ``axcess`` command and
        agents until the person allows them."""
        return self.config.start_sign_in is not None


class WaitingScanView(BaseModel):
    """One waiting scan, as the app, the command and agents see it."""

    model_config = ConfigDict(extra="forbid")

    id: int = Field(description="The waiting scan's number, for cancelling it.")
    address: str = Field(description="The start page, without any user name or password.")
    continues_report: int | None = Field(
        description="The report Continue scan adds to; null for a new report."
    )
    place: int = Field(description="1 starts next, when the running scan ends.")
    added_at: str = Field(description="When it was added, in UTC (ISO 8601).")


class ScanQueueView(BaseModel):
    """``GET /api/scan-queue``: the scan running now and the scans waiting."""

    model_config = ConfigDict(extra="forbid")

    running_scan_id: int | None
    running_address: str | None
    waiting: list[WaitingScanView]
    max_waiting: int = MAX_WAITING


class WaitingAdded(BaseModel):
    """``POST /api/scans`` and ``/api/scans/{id}/continue`` while a scan
    runs: nothing started, so no report number yet."""

    model_config = ConfigDict(extra="forbid")

    scan_id: None = None
    waiting: WaitingScanView


class ScanQueue:
    """The scans waiting to start, first in, first out."""

    def __init__(self, *, max_waiting: int = MAX_WAITING) -> None:
        self._max = max_waiting
        self._line: list[WaitingScan] = []
        self._numbers = itertools.count(1)
        self._closed = False

    def __len__(self) -> int:
        return len(self._line)

    def __bool__(self) -> bool:
        return bool(self._line)

    def add(
        self,
        config: CrawlConfig,
        *,
        continues_report: int | None = None,
        request: ContinueScanRequest | None = None,
        now: datetime | None = None,
    ) -> WaitingScan:
        """Put a scan at the end of the line.

        Raises :class:`WaitingFullError` when ``MAX_WAITING`` scans wait, or
        once Axcess is quitting (``close``).
        """
        if self._closed or len(self._line) >= self._max:
            raise WaitingFullError
        kept = request and request.model_copy(update={"user_name": None, "password": None})
        entry = WaitingScan(
            id=next(self._numbers),
            config=config,
            added_at=now or datetime.now(UTC),
            continues_report=continues_report,
            request=kept,
        )
        self._line.append(entry)
        return entry

    def waiting(self) -> tuple[WaitingScan, ...]:
        return tuple(self._line)

    def get(self, waiting_id: int) -> WaitingScan | None:
        return next((entry for entry in self._line if entry.id == waiting_id), None)

    def continuing(self, scan_id: int) -> WaitingScan | None:
        """The waiting Continue scan of report ``scan_id``, if there is one."""
        return next((entry for entry in self._line if entry.continues_report == scan_id), None)

    def cancel(self, waiting_id: int) -> WaitingScan | None:
        """Take a scan out of the line. None when it is not waiting (any more)."""
        entry = self.get(waiting_id)
        if entry is not None:
            self._line.remove(entry)
        return entry

    def next(self) -> WaitingScan | None:
        """Take the first scan out of the line, to start it."""
        return self._line.pop(0) if self._line and not self._closed else None

    def close(self) -> int:
        """Axcess is quitting: forget every waiting scan, take no more, and
        say how many were forgotten. A scan that ends while Axcess quits
        must not start the next one."""
        self._closed = True
        forgotten = len(self._line)
        self._line.clear()
        return forgotten

    def view(self, entry: WaitingScan) -> WaitingScanView:
        return WaitingScanView(
            id=entry.id,
            address=entry.address,
            continues_report=entry.continues_report,
            place=self._line.index(entry) + 1,
            added_at=entry.added_at.isoformat(),
        )

    def views(self, *, hide_sign_in: bool) -> list[WaitingScanView]:
        """The line in order. ``hide_sign_in``: leave out scans whose report
        will count as made with a sign-in, for a program not yet allowed to
        see those. Each keeps its true place."""
        return [
            self.view(entry)
            for entry in self._line
            if not (hide_sign_in and entry.made_with_sign_in)
        ]
