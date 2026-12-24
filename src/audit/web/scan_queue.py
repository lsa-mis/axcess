"""Scans waiting to start: the line behind the scan that runs now.

Axcess runs one scan at a time (``crawl_state`` in ``audit.web.server``).
Until 2026-12-19 a second New scan or Continue scan was refused with "A scan
is already running." Now it waits here and starts by itself when the scan
before it ends, however that scan ends: finished, stopped or failed (the
developer's request, 2026-12-19). See ``docs/internal/scan-queue.md`` for
the research behind the design.

Since 2026-12-22 (the developer's request) the line is kept when Axcess
quits, in the database (``audit.db.waiting_scans``, migration 0056), and
the first waiting scan starts when Axcess opens again. The scan running
when Axcess quits goes to the front of the line (``put_first``), so it
carries on before the waiting scans, with what its limits had left (the
developer's choice, the same day; ``audit.web.continuing.carry_on``). One
that used a sign-in cannot: it stays "Not finished", and Continue scan
opens its sign-in window again.

A waiting scan is the person's choices, not a crawl's settings. The
settings are built from the choices when its turn comes, with the server's
settings of that moment, as for a scan started at once (``config_for``;
Continue scan's in the server, from the same code as its route). So a
scan that waited across a restart gets this launch's AI service, not the
last one's.

What is never stored:

- A start address's ``user:password@`` lives only in ``CrawlConfig`` and in
  this process's memory (review M5). A waiting scan that needs one cannot
  start once Axcess has quit, so it is deleted when Axcess quits or opens
  (``forget_unstartable``), and the app says so on its bar.
- A waiting scan has no report: it gets its report number when it starts,
  as every scan does, so ``scans.status`` keeps its four values (AGENTS.md,
  implementation rule 5).

Scans that use a sign-in do not wait (a sign-in scan, a scan that signs in
to Google): their sign-in waits in a window for a person, and they start
only when no scan is running or waiting. They are refused as before.

The list is bounded (``MAX_WAITING``), as every list here is (AGENTS.md,
implementation rule 6).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from audit.config import Settings
from audit.crawler.orchestrator import CrawlConfig
from audit.crawler.search import SearchConfig
from audit.crawler.start_sign_in import StartSignIn, strip_userinfo
from audit.db import waiting_scans
from audit.web.continuing import ContinueScanRequest
from audit.web.scan_settings import build_crawl_config
from audit.web.start_address import StartChoice, stored_address, with_start

#: The most scans that can wait at once.
MAX_WAITING = 10


class WaitingFullError(Exception):
    """The line holds ``MAX_WAITING`` scans already."""


class WaitingUnavailableError(Exception):
    """No scan can wait: Axcess is quitting, or its database does not have
    the line yet (migration 0056). The scan is refused, as before the line."""


@dataclass(frozen=True)
class WaitingScan:
    """One scan in the line, as stored: what it scans and the choices to
    build it from (``audit.db.waiting_scans``)."""

    id: int
    added_at: str
    #: The start page, never with a user name or password.
    address: str
    #: The report a Continue scan adds to; None for a new report.
    continues_report: int | None
    #: The start address had a user name and password, kept in memory only.
    start_address_sign_in: bool
    choices: dict[str, Any] = field(repr=False)
    #: It was running when Axcess quit, and goes first.
    carries_on: bool = False

    @property
    def made_with_sign_in(self) -> bool:
        """A start address with ``user:password@`` makes a report made with a
        sign-in (``program_access``), hidden from the ``axcess`` command and
        agents until the person allows them."""
        return self.start_address_sign_in

    @property
    def request(self) -> ContinueScanRequest | None:
        """A Continue scan's choices, without a user name or password."""
        stored = self.choices.get("request")
        return ContinueScanRequest.model_validate(stored) if stored is not None else None


class WaitingScanView(BaseModel):
    """One waiting scan, as the app, the command and agents see it."""

    model_config = ConfigDict(extra="forbid")

    id: int = Field(description="The waiting scan's number, for cancelling it.")
    address: str = Field(
        description="The address as it was typed, without any user name or password."
    )
    continues_report: int | None = Field(
        description="The report Continue scan adds to; null for a new report."
    )
    place: int = Field(description="1 starts next, when the running scan ends.")
    added_at: str = Field(description="When it was added, in UTC (ISO 8601).")
    kept_if_axcess_quits: bool = Field(
        description="Whether it still waits after Axcess quits and opens again. False when "
        "its start address has a user name and password, which Axcess never saves."
    )


class ScanQueueView(BaseModel):
    """``GET /api/scan-queue``: the scan running now and the scans waiting."""

    model_config = ConfigDict(extra="forbid")

    running_scan_id: int | None
    running_address: str | None
    running_carried_on: bool = Field(
        default=False,
        description="The running scan was cut off when Axcess closed, and carried on by itself "
        "when Axcess opened again.",
    )
    waiting: list[WaitingScanView]
    max_waiting: int = MAX_WAITING


class WaitingAdded(BaseModel):
    """``POST /api/scans`` and ``/api/scans/{id}/continue`` while a scan
    runs: nothing started, so no report number yet."""

    model_config = ConfigDict(extra="forbid")

    scan_id: None = None
    waiting: WaitingScanView


def _form_choices(form: Mapping[str, Any]) -> dict[str, Any]:
    """New scan's choices as stored: no user name or password in an address."""
    kept = dict(form)
    kept["url"] = strip_userinfo(str(form["url"]))
    search = form.get("search")
    if isinstance(search, SearchConfig):
        dumped = search.model_dump(mode="json")
        dumped["page_url"] = strip_userinfo(dumped["page_url"]) if dumped["page_url"] else ""
        kept["search"] = dumped
    return kept


def _start_choice(start: StartChoice | None) -> dict[str, Any] | None:
    if start is None:
        return None
    stored = asdict(start)
    stored["seed_url"] = strip_userinfo(start.seed_url)
    if start.fallback_seed_url:
        stored["fallback_seed_url"] = strip_userinfo(start.fallback_seed_url)
    return stored


class ScanQueue:
    """The scans waiting to start, first in, first out, kept in the database.

    ``connect`` opens the database. What may not be stored, a start
    address's sign-in or a Continue scan's password, is kept here in memory
    by waiting scan, until the scan starts or Axcess quits.
    """

    def __init__(
        self, connect: Callable[[], sqlite3.Connection], *, max_waiting: int = MAX_WAITING
    ) -> None:
        self._connect = connect
        self._max = max_waiting
        self._closed = False
        self._sign_ins: dict[int, StartSignIn] = {}
        self._requests: dict[int, ContinueScanRequest] = {}

    def _with(self, use: Callable[[sqlite3.Connection], Any]) -> Any:
        conn = self._connect()
        try:
            with conn:
                return use(conn)
        finally:
            conn.close()

    def __len__(self) -> int:
        return int(self._with(waiting_scans.count))

    def __bool__(self) -> bool:
        return len(self) > 0

    def _add(
        self,
        config: CrawlConfig,
        *,
        continues_report: int | None,
        choices: dict[str, Any],
    ) -> WaitingScan:
        def write(conn: sqlite3.Connection) -> waiting_scans.WaitingRow:
            if self._closed or not waiting_scans.has_table(conn):
                raise WaitingUnavailableError
            if waiting_scans.count(conn) >= self._max:
                raise WaitingFullError
            return waiting_scans.add(
                conn,
                added_at=datetime.now(UTC).isoformat(),
                address=strip_userinfo(stored_address(config.seed_url, config.host_pattern)[0]),
                continues_report=continues_report,
                start_address_sign_in=config.start_sign_in is not None,
                choices=choices,
            )

        return _entry(self._with(write))

    def add_new(
        self, config: CrawlConfig, *, form: Mapping[str, Any], start: StartChoice | None
    ) -> WaitingScan:
        """Put a new scan at the end of the line. ``form`` is New scan's
        choices (``scan_settings.new_scan_form``) and ``start`` a wildcard
        address's start; ``config`` is the scan built from them now, for
        its address and its sign-in, which stays in memory.

        Raises :class:`WaitingFullError` or :class:`WaitingUnavailableError`
        when it cannot wait.
        """
        entry = self._add(
            config,
            continues_report=None,
            choices={"form": _form_choices(form), "start": _start_choice(start)},
        )
        if config.start_sign_in is not None:
            self._sign_ins[entry.id] = config.start_sign_in
        return entry

    def add_continue(
        self, config: CrawlConfig, *, scan_id: int, request: ContinueScanRequest | None
    ) -> WaitingScan:
        """Put a Continue scan of report ``scan_id`` at the end of the line.
        ``request`` is its choices; a user name and password in it stay in
        memory only."""
        stored = request and request.model_copy(update={"user_name": None, "password": None})
        entry = self._add(
            config,
            continues_report=scan_id,
            choices={"request": stored.model_dump(mode="json") if stored else None},
        )
        if request is not None and request.password is not None:
            self._requests[entry.id] = request
        return entry

    def put_first(self, *, scan_id: int, address: str, request: ContinueScanRequest) -> bool:
        """Put the scan Axcess was running when it closed at the front of the
        line, to carry its report on when Axcess opens. Also once the line is
        closed, since quitting is when it is called, and past the limit,
        which is for scans a person adds. False when the database has no
        line, or the report waits already."""

        def write(conn: sqlite3.Connection) -> bool:
            if (
                not waiting_scans.has_table(conn)
                or waiting_scans.for_report(conn, scan_id) is not None
            ):
                return False
            waiting_scans.add(
                conn,
                added_at=datetime.now(UTC).isoformat(),
                address=strip_userinfo(address),
                continues_report=scan_id,
                start_address_sign_in=False,
                choices={"request": request.model_dump(mode="json")},
                carries_on=True,
            )
            return True

        return bool(self._with(write))

    def waiting(self) -> tuple[WaitingScan, ...]:
        return tuple(_entry(row) for row in self._with(waiting_scans.rows))

    def get(self, waiting_id: int) -> WaitingScan | None:
        row = self._with(lambda conn: waiting_scans.get(conn, waiting_id))
        return _entry(row) if row is not None else None

    def continuing(self, scan_id: int) -> WaitingScan | None:
        """The waiting Continue scan of report ``scan_id``, if there is one."""
        row = self._with(lambda conn: waiting_scans.for_report(conn, scan_id))
        return _entry(row) if row is not None else None

    def _forget_secrets(self, waiting_id: int) -> None:
        self._sign_ins.pop(waiting_id, None)
        self._requests.pop(waiting_id, None)

    def cancel(self, waiting_id: int) -> bool:
        """Take a scan out of the line. False when it is not waiting (any more)."""
        taken = bool(self._with(lambda conn: waiting_scans.take(conn, waiting_id)))
        self._forget_secrets(waiting_id)
        return taken

    def next(self) -> WaitingScan | None:
        """Take the first scan out of the line, to start it. Nothing once
        Axcess is quitting."""
        while not self._closed:
            line = self.waiting()
            if not line:
                return None
            if self.take(line[0]):
                return line[0]
            # Another request took it first: try the new first one.
        return None

    def take(self, entry: WaitingScan) -> bool:
        """Take ``entry`` out of the line, to start it. False when another
        request took it first."""
        waiting_id = entry.id
        return bool(self._with(lambda conn: waiting_scans.take(conn, waiting_id)))

    def start_sign_in(self, entry: WaitingScan) -> StartSignIn | None:
        """A new scan's start-address sign-in, kept in memory; taken once."""
        return self._sign_ins.pop(entry.id, None)

    def continue_request(self, entry: WaitingScan) -> ContinueScanRequest | None:
        """A Continue scan's choices, with the password kept in memory when
        it had one; taken once."""
        return self._requests.pop(entry.id, None) or entry.request

    def forget_unstartable(self) -> int:
        """Delete the waiting scans that need a password this process does
        not hold: at start-up, every one that had one. Returns how many."""
        forgotten = int(self._with(waiting_scans.forget_needing_sign_in))
        self._sign_ins.clear()
        self._requests.clear()
        return forgotten

    def close(self) -> tuple[int, int]:
        """Axcess is quitting: start no more scans and take no more. The
        scans that can start later are kept; those that need a password,
        held in memory only, are deleted. Returns (kept, forgotten)."""
        self._closed = True
        forgotten = self.forget_unstartable()
        return len(self), forgotten

    def view(self, entry: WaitingScan, *, place: int | None = None) -> WaitingScanView:
        if place is None:
            ids = [waiting.id for waiting in self.waiting()]
            place = ids.index(entry.id) + 1 if entry.id in ids else 1
        return WaitingScanView(
            id=entry.id,
            address=entry.address,
            continues_report=entry.continues_report,
            place=place,
            added_at=entry.added_at,
            kept_if_axcess_quits=not entry.start_address_sign_in,
        )

    def views(self, *, hide_sign_in: bool) -> list[WaitingScanView]:
        """The line in order. ``hide_sign_in``: leave out scans whose report
        will count as made with a sign-in, for a program not yet allowed to
        see those. Each keeps its true place."""
        return [
            self.view(entry, place=place)
            for place, entry in enumerate(self.waiting(), start=1)
            if not (hide_sign_in and entry.made_with_sign_in)
        ]


def _entry(row: waiting_scans.WaitingRow) -> WaitingScan:
    return WaitingScan(
        id=row.id,
        added_at=row.added_at,
        address=row.address,
        continues_report=row.continues_report,
        start_address_sign_in=row.start_address_sign_in,
        choices=row.choices,
        carries_on=row.carries_on,
    )


def config_for(
    entry: WaitingScan, settings: Settings, *, start_sign_in: StartSignIn | None
) -> CrawlConfig:
    """A waiting new scan's settings, built from its choices now, as
    ``api_create_scan`` builds a scan started at once. ``start_sign_in``:
    the start address's sign-in, which only memory held."""
    form = dict(entry.choices["form"])
    search = form.get("search")
    form["search"] = SearchConfig.model_validate(search) if search else None
    stored_start = entry.choices.get("start")
    start = StartChoice(**stored_start) if stored_start else None
    config = with_start(build_crawl_config(form, settings), start)
    if start_sign_in is not None:
        config = replace(config, start_sign_in=start_sign_in)
    return config
