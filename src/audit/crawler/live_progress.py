"""Which check each page of a running scan is on, for the progress page.

The progress page shows one row per page and one column per check. The
durable record cannot fill that table: the queue knows that a page is being
worked on, and the scan row counts finished checks, but nothing stores which
check a page has reached. This module keeps that in memory, in the process
running the crawl, while the scan runs.

It is a display aid, not evidence. Nothing here is saved or exported, and a
scan run in another process (the command line) or read after a restart has
no entries: the progress page then falls back to the queue's own states,
waiting, being checked, and checked.

The page being worked on is carried in a context variable, so the browser
fetcher and the analyzers mark their check without being told the scan or
the URL. Outside a crawl the variable is unset and every call is a no-op.

It also keeps whether the scan is waiting for its site to answer again
after the connection was lost (``connection_lost``, see
``audit.crawler.connection``) or for a person at a bot check
(``bot_check_waiting``, see ``audit.crawler.bot_check_pause``), for the
progress page and the status badges, and whether it is reading the site's
sitemaps (``reading_sitemaps``), which it may do after its last page, for
the progress page's stage.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any, Literal

CheckState = Literal["waiting", "running", "done", "not_run"]

# Finished pages kept per scan, newest last. The progress page shows a
# handful; this only bounds memory on a long scan.
_KEEP_FINISHED = 25

_current: ContextVar[tuple[int, str] | None] = ContextVar("live_progress_page", default=None)
# Written by the crawl's event loop, read by request threads.
_lock = threading.Lock()
_scans: dict[int, OrderedDict[str, dict[str, Any]]] = {}
# Per scan: whether it waits for its site to answer, and the seconds it has
# waited so far, which the progress page leaves out of its time estimate.
_connections: dict[int, dict[str, Any]] = {}
# The same, for a scan that waits for a person to pass a bot check.
_bot_checks: dict[int, dict[str, Any]] = {}
# Scans reading the site's sitemaps now (audit.crawler.orchestrator,
# _read_folder_sitemaps).
_sitemaps: set[int] = set()


@contextmanager
def page(scan_id: int, url: str, checks: Iterable[str]) -> Iterator[None]:
    """Track ``url`` for the length of the block, every check waiting at first.

    A check still waiting when the page ends did not apply to it (a page the
    browser could not open gets no browser checks), and one still running
    ended with an error: both are recorded as not run, not as done.
    """
    entry: dict[str, Any] = {
        "finished": False,
        "checks": dict.fromkeys(checks, "waiting"),
        # Checks that go on after the page (``later``): left running at the
        # page's end, for their own callback to finish.
        "later": set(),
    }
    with _lock:
        pages = _scans.setdefault(scan_id, OrderedDict())
        pages.pop(url, None)
        pages[url] = entry
    token = _current.set((scan_id, url))
    try:
        yield
    finally:
        _current.reset(token)
        with _lock:
            states = entry["checks"]
            for key, state in states.items():
                if key in entry["later"] and state == "running":
                    continue
                if state != "done":
                    states[key] = "not_run"
            entry["finished"] = True
            _trim(pages)


@contextmanager
def check(key: str) -> Iterator[None]:
    """Mark ``key`` running on the current page for the block, then done.

    An exception leaves it running, which ``page`` then records as not run.
    """
    _set(key, "running")
    yield
    _set(key, "done")


def later(key: str) -> Callable[[bool], None]:
    """Mark ``key`` running on the current page, to be finished after the page.

    For work the page starts but does not wait for (its PDF downloads): the
    page's row can be checked while ``key`` still runs. The returned callback
    marks it done (``True``) or not run (``False``) whenever the work ends,
    as long as the row is still kept. Outside a page it does nothing.
    """
    current = _current.get()
    _set(key, "running")
    if current is not None:
        with _lock:
            pages = _scans.get(current[0])
            entry = pages.get(current[1]) if pages is not None else None
            if entry is not None and key in entry["checks"]:
                entry["later"].add(key)

    def finish(ok: bool) -> None:
        if current is None:
            return
        with _lock:
            pages = _scans.get(current[0])
            entry = pages.get(current[1]) if pages is not None else None
            if entry is not None and key in entry["checks"]:
                entry["checks"][key] = "done" if ok else "not_run"

    return finish


def snapshot(scan_id: int) -> list[dict[str, Any]]:
    """The tracked pages of ``scan_id``, oldest first, as plain copies."""
    with _lock:
        pages = _scans.get(scan_id)
        if not pages:
            return []
        return [
            {"url": url, "finished": entry["finished"], "checks": dict(entry["checks"])}
            for url, entry in pages.items()
        ]


def forget(scan_id: int) -> None:
    """Drop everything tracked for ``scan_id``, once the scan has ended."""
    with _lock:
        _scans.pop(scan_id, None)
        _connections.pop(scan_id, None)
        _bot_checks.pop(scan_id, None)
        _sitemaps.discard(scan_id)


def forget_page(scan_id: int, url: str) -> None:
    """Drop ``url``'s row: it went back to the queue to be checked again.

    Without this a page put back while the connection is lost kept a
    finished row with every check "not run" until it was checked again.
    """
    with _lock:
        pages = _scans.get(scan_id)
        if pages is not None:
            pages.pop(url, None)


def connection_lost(scan_id: int, *, host: str, check_every_seconds: float) -> None:
    """Mark ``scan_id`` as waiting for ``host`` to answer again."""
    _start_wait(_connections, scan_id, host=host, check_every_seconds=check_every_seconds)


def connection_back(scan_id: int) -> None:
    """``scan_id``'s site answers again: the scan goes on."""
    _end_wait(_connections, scan_id)


def connection(scan_id: int) -> dict[str, Any] | None:
    """Whether ``scan_id`` waits for its site, or None if it never has.

    ``waiting`` with ``host``, ``since`` (an ISO 8601 time) and
    ``check_every_seconds`` while it waits; ``waited_seconds`` is every wait
    so far, the current one included.
    """
    return _wait(_connections, scan_id)


def waiting_for_connection(scan_id: int) -> bool:
    """True while ``scan_id`` waits for its site to answer again."""
    return _is_waiting(_connections, scan_id)


def bot_check_waiting(scan_id: int, *, url: str, service: str | None) -> None:
    """Mark ``scan_id`` as waiting for a person to pass the bot check at ``url``."""
    _start_wait(_bot_checks, scan_id, url=url, service=service)


def bot_check_over(scan_id: int) -> None:
    """The person passed the check, or chose to go on: the scan goes on."""
    _end_wait(_bot_checks, scan_id)


def bot_check(scan_id: int) -> dict[str, Any] | None:
    """Whether ``scan_id`` waits at a bot check, or None if it never has.

    As :func:`connection`, with the page's ``url`` and the check's
    ``service`` while it waits.
    """
    return _wait(_bot_checks, scan_id)


def waiting_for_bot_check(scan_id: int) -> bool:
    """True while ``scan_id`` waits for a person to pass a bot check."""
    return _is_waiting(_bot_checks, scan_id)


def _start_wait(waits: dict[int, dict[str, Any]], scan_id: int, **facts: Any) -> None:
    with _lock:
        entry = waits.setdefault(scan_id, {"waited_seconds": 0.0})
        entry["facts"] = {**facts, "since": datetime.now(UTC).isoformat()}
        entry["since_monotonic"] = time.monotonic()


def _end_wait(waits: dict[int, dict[str, Any]], scan_id: int) -> None:
    with _lock:
        entry = waits.get(scan_id)
        if entry is None or "since_monotonic" not in entry:
            return
        entry["waited_seconds"] += time.monotonic() - entry.pop("since_monotonic")
        entry.pop("facts")


def _wait(waits: dict[int, dict[str, Any]], scan_id: int) -> dict[str, Any] | None:
    with _lock:
        entry = waits.get(scan_id)
        if entry is None:
            return None
        waited = float(entry["waited_seconds"])
        if "since_monotonic" not in entry:
            return {"waiting": False, "waited_seconds": waited}
        return {
            "waiting": True,
            **entry["facts"],
            "waited_seconds": waited + time.monotonic() - entry["since_monotonic"],
        }


def _is_waiting(waits: dict[int, dict[str, Any]], scan_id: int) -> bool:
    with _lock:
        entry = waits.get(scan_id)
        return entry is not None and "since_monotonic" in entry


def reading_sitemaps(scan_id: int, *, reading: bool) -> None:
    """Mark ``scan_id`` as reading its site's sitemaps, or as done reading."""
    with _lock:
        if reading:
            _sitemaps.add(scan_id)
        else:
            _sitemaps.discard(scan_id)


def is_reading_sitemaps(scan_id: int) -> bool:
    """True while ``scan_id`` reads its site's sitemaps."""
    with _lock:
        return scan_id in _sitemaps


def _set(key: str, state: CheckState) -> None:
    current = _current.get()
    if current is None:
        return
    scan_id, url = current
    with _lock:
        pages = _scans.get(scan_id)
        entry = pages.get(url) if pages is not None else None
        if entry is not None and key in entry["checks"]:
            entry["checks"][key] = state


def _trim(pages: OrderedDict[str, dict[str, Any]]) -> None:
    finished = [url for url, entry in pages.items() if entry["finished"]]
    for url in finished[: max(0, len(finished) - _KEEP_FINISHED)]:
        del pages[url]
