"""A record of what was changed, taken out or refused, and by whom.

Security review 2026-12-03 (A09): nothing said that a report was deleted or a
scan started, nor by which program. With the ``axcess`` command and AI agents
that matters more (``docs/internal/command-line-and-agents-plan.md``, step 7b).

``security-events.jsonl`` in the log folder has one JSON object for each event:

* every request that changes something, done or not: the known ones by name
  (:data:`_EVENTS`), any other as ``change``, so a new route is never missing;
* every export, because a report leaves Axcess with it;
* each browser let in with a one-time link, and each link made;
* each refusal at the gate (``audit.web.access``): a wrong or missing key, a
  request from another computer, a change from another website. One in a minute
  for each cause and sender, with how many came in between: a forgotten browser
  tab asks every few seconds.

``client`` is ``window`` (the app or a browser), ``command-line``, ``mcp``, or
``program`` for any other with the key. The last three are what the program says
of itself; that it is not the window is known from how it proved its key.

**Not in it:** keys, tokens and one-time codes, the reason a person typed, page
text, and what comes after ``?`` in an address. Ordinary reading is not recorded.

A file of its own, so it is not lost among a scan's lines and a deleted report
stays in it. Only the person's account can read it (0600; Windows has no such
mode). It is a record, not a proof: a program of the same person can change it.

The hosted sign-in routes are left to their own record
(``protected_audit_events``).
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from io import TextIOWrapper
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import structlog

from audit.crawler.start_sign_in import strip_userinfo

log = structlog.get_logger(__name__)

LOG_FILENAME = "security-events.jsonl"
_MAX_BYTES = 5_000_000
_OLDER_FILES = 5
_MAX_TEXT = 300
_MAX_NUMBERS = 50
_REFUSALS_EVERY_S = 60.0
_MAX_SENDERS = 1000

_SCAN = r"/api/scans/(?P<report>\d+)"
#: The requests worth a name of their own. First match wins.
_EVENTS: tuple[tuple[str, re.Pattern[str], str], ...] = tuple(
    (method, re.compile(path), event)
    for method, path, event in (
        ("POST", r"/api/scans", "scan.start"),
        ("POST", _SCAN + r"/continue", "scan.continue"),
        ("POST", _SCAN + r"/cancel", "scan.stop"),
        ("POST", _SCAN + r"/bot-check/skip", "scan.skip_bot_checks"),
        ("POST", r"/api/scan-queue/(?P<waiting>\d+)/cancel", "scan.cancel_waiting"),
        ("POST", r"/api/local-login-scans", "sign_in.open"),
        ("POST", r"/api/(?:local|google)-sign-ins/[^/]+/start", "scan.start_signed_in"),
        ("POST", r"/api/(?:local|google)-sign-ins/[^/]+/cancel", "sign_in.cancel"),
        ("DELETE", _SCAN, "report.delete"),
        ("GET", _SCAN + r"/export/(?P<format>[a-z]+)", "report.export"),
        ("GET", _SCAN + r"/(?P<format>pages|images)/export\.(?:csv|zip)", "report.export"),
        ("POST", r"/api/a11y-findings/(?P<occurrence>\d+)/status", "status.change"),
        ("POST", r"/api/findings/(?P<image>\d+)/status", "status.change"),
        ("POST", r"/api/(?P<many>a11y-findings|findings)/bulk-status", "status.change"),
        (
            "PATCH",
            _SCAN + r"/manual-checks/(?P<criterion>[\d.]+)",
            "manual_check.change",
        ),
        (
            "POST",
            _SCAN + r"/manual-checks/(?P<criterion>[\d.]+)/evidence",
            "manual_check.add_note",
        ),
        ("PUT", _SCAN + r"/pages/(?P<page>\d+)/review", "occurrence.review"),
        ("POST", _SCAN + r"/reviews/undo", "occurrence.undo_review"),
        ("PUT", _SCAN + r"/evaluation", "expert_review.change"),
        ("POST", r"/api/ai/install", "ai.download"),
        ("PUT", r"/api/ai/my-models", "ai.add_own_model"),
        ("POST", r"/api/ai/my-models/use", "ai.use_own_model"),
        ("PUT", r"/api/ai/preferences", "setting.ai"),
        ("DELETE", r"/api/ai", "ai.remove"),
        ("PUT", r"/api/program-access", "setting.program_access"),
        ("PUT", r"/api/terminal-command", "setting.terminal_command"),
        ("POST", r"/api/open-links", "link.make"),
        ("GET", r"/open", "link.use"),
    )
)

_facts: ContextVar[dict[str, Any] | None] = ContextVar("security_event_facts", default=None)


@contextmanager
def noting() -> Iterator[dict[str, Any]]:
    """Collect what :func:`note` is told while a request runs."""
    facts: dict[str, Any] = {}
    token = _facts.set(facts)
    try:
        yield facts
    finally:
        _facts.reset(token)


def note(**facts: Any) -> None:
    """Add what only the route knows to this request's event (the new report's
    number, the new status). Does nothing outside a request."""
    current = _facts.get()
    if current is not None:
        current.update(facts)


def site(address: str) -> str:
    """``address`` without a user name, a password, or anything after ``?``."""
    try:
        parts = urlsplit(strip_userinfo(address))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    except ValueError:
        return ""


class _PrivateFile(RotatingFileHandler):
    """A log file that only its owner can read, from its first byte."""

    def _open(self) -> TextIOWrapper:
        handle = os.open(self.baseFilename, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        return TextIOWrapper(os.fdopen(handle, "ab"), encoding="utf-8")

    def handleError(self, record: logging.LogRecord) -> None:  # noqa: N802, logging's name
        """Let ``SecurityLog`` say that nothing was written, not print it."""
        raise


class SecurityLog:
    def __init__(self, folder: Path, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._folder = folder
        self._clock = clock
        self._file: _PrivateFile | None = None
        # (cause, sender) -> when it was last written, and how many since.
        self._refused: dict[tuple[str, str], tuple[float, int]] = {}

    def event_for(self, method: str, path: str) -> tuple[str, dict[str, Any]] | None:
        """The event this request is, and the numbers in its address.

        None for one that is not recorded.
        """
        for known_method, pattern, event in _EVENTS:
            if method == known_method and (match := pattern.fullmatch(path)):
                return event, {
                    name: int(value) if value.isdigit() else value
                    for name, value in match.groupdict().items()
                }
        if method in {"GET", "HEAD", "OPTIONS"}:
            return None
        return "change", {}

    def request(
        self,
        method: str,
        path: str,
        *,
        client: str,
        status: int,
        route: str | None,
        facts: Mapping[str, Any],
    ) -> None:
        """Record one request the gate let in, if it is an event."""
        found = self.event_for(method, path)
        if found is None:
            return
        event, named = found
        if event == "change":
            # The route's own words when it has them: an address can hold the
            # secret name of a waiting sign-in.
            named = {"method": method, "route": route or _without_secrets(path)}
        self._write(
            {
                "event": event,
                "client": client,
                "done": status < 400,
                "status_code": status,
                **named,
                **{name: _bounded(value) for name, value in facts.items()},
            }
        )

    def refusal(self, cause: str, *, sender: str, method: str, path: str) -> None:
        """Record a request the gate did not let in."""
        now = self._clock()
        key = (cause, sender)
        last, skipped = self._refused.get(key, (None, 0))
        if last is not None and now - last < _REFUSALS_EVERY_S:
            self._refused[key] = (last, skipped + 1)
            return
        if len(self._refused) >= _MAX_SENDERS:
            self._refused.clear()
        self._refused[key] = (now, 0)
        self._write(
            {
                "event": "access.refused",
                "cause": cause,
                "sender": _bounded(sender),
                "method": method,
                "path": _without_secrets(path),
                "also_refused_before": skipped,
            }
        )

    def _write(self, event: dict[str, Any]) -> None:
        line = json.dumps({"time": datetime.now(UTC).isoformat(timespec="seconds"), **event})
        try:
            if self._file is None:
                self._folder.mkdir(parents=True, exist_ok=True)
                self._file = _PrivateFile(
                    self._folder / LOG_FILENAME,
                    maxBytes=_MAX_BYTES,
                    backupCount=_OLDER_FILES,
                    encoding="utf-8",
                )
            self._file.handle(logging.makeLogRecord({"msg": line}))
        except OSError:
            # The work itself is already done or refused: say it, do not fail it.
            log.exception("security_log.not_written", event_name=event["event"])


def _bounded(value: Any) -> Any:
    if isinstance(value, str):
        return value[:_MAX_TEXT]
    if isinstance(value, list):
        return value[:_MAX_NUMBERS]
    return value


def _without_secrets(path: str) -> str:
    """A path with each long part left out: a code, a key, or a sign-in's name."""
    parts = ("…" if len(part) > 24 else part for part in path.split("/"))
    return "/".join(parts)[:_MAX_TEXT]
