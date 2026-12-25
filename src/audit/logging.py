"""Structured logging setup using structlog.

Logs go to stderr and, when a directory is given, to a rotating file. The
file matters: a desktop scan runs inside Electron, where stderr is not
something the auditor can reach. Without it the only record of a scan was
whatever could be reconstructed from database rows afterwards, which is how
three consecutive failed sign-in scans were diagnosed by comparing HTML
hashes rather than by reading what happened.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
from collections.abc import Callable
from contextvars import ContextVar
from pathlib import Path
from typing import Any

import structlog

# One scan's worth of page-level lines is small; keeping a few rotations
# means a failure can still be inspected after a couple of later runs.
_MAX_LOG_BYTES = 5_000_000
_LOG_BACKUPS = 3
LOG_FILENAME = "axcess.log"

#: How the log shows a line, for all that one scan does. Unset, as it is. A sign-in scan
#: sets this (``run_crawl``): its addresses can hold a ticket or a token.
shown_line: ContextVar[Callable[[str], str] | None] = ContextVar("shown_line", default=None)


def configure_logging(verbose: bool = False, log_dir: Path | None = None) -> Path | None:
    """Configure stdlib + structlog. Idempotent; safe to call repeatedly.

    Returns the log file path when file logging was established, so a caller
    can tell the user where to look.
    """
    level = logging.DEBUG if verbose else logging.INFO
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    log_path: Path | None = None
    if log_dir is not None:
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            log_path = log_dir / LOG_FILENAME
            handlers.append(
                logging.handlers.RotatingFileHandler(
                    log_path,
                    maxBytes=_MAX_LOG_BYTES,
                    backupCount=_LOG_BACKUPS,
                    encoding="utf-8",
                )
            )
        except OSError:
            # A log file is diagnostic, never a precondition for scanning.
            log_path = None

    logging.basicConfig(format="%(message)s", level=level, handlers=handlers, force=True)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            # No colour: the same rendered line goes to the file, and escape
            # codes there make it unreadable in an editor.
            structlog.dev.ConsoleRenderer(colors=False),
            _show_line,
        ],
        # Route through stdlib so both handlers above receive every line.
        # structlog's default factory prints directly and bypasses them,
        # which is why nothing ever reached the configured log directory.
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.make_filtering_bound_logger(level),
        cache_logger_on_first_use=False,
    )
    return log_path


def _show_line(_logger: Any, _method: str, line: Any) -> str:
    """The finished line, as ``shown_line`` wants it.

    Here, and not where a line is written: many steps of a scan name an address, also in
    the text of an error, and a rule for each of them would miss the next one.
    """
    show = shown_line.get()
    return str(line) if show is None else show(str(line))


def get_logger(name: str | None = None) -> Any:
    """Return a structlog bound logger."""
    return structlog.get_logger(name)
