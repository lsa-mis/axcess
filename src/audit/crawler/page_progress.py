"""What is already done on a page that the scan has not finished.

A page's checks take from seconds to many minutes, and the page used to be saved
only at the end of them. When its tab crashed or the scan stopped, every check that
was done went with it. Now each check's result is written down as the check ends
(table ``page_progress``, migration 0060). When the page is visited again, in the
same scan or by **Continue scan**, the checks that are written down are not run
again: only the others are. The page's rows go when it is finished.

Three kinds of row, by the start of ``part``:

- a check's result, under the check's own name (``Part``). Only a check that gave
  an answer is written down, so one that failed runs again.
- ``saved:<step>``: this step's results are in the report. A step is saved once, in
  the same transaction as its mark (``save_once``), so nothing is counted twice.
- ``lost:<check>``: how many times the page's tab was lost during this check. At
  ``MAX_LOSSES`` the check is left out, or the page would never get past it. At
  ``MAX_LOSSES_ON_PAGE`` in all, every check not yet done is, and the page is saved
  with those that are.

**Only for the same page.** A page can be another one at its next visit: the site
changed, or a different person is signed in. What was written down is about elements
that may be gone, so it is used only when the page's elements, ids and words are the
same, and the scan's settings too (``same_page``). Numbers in the words do not
count: a clock or a visitor counter is no other page.

Rejected: opening the saved copy of the page for the checks that are left. It is not
the live page: no script of it runs, and most checks need the page to work.
"""

from __future__ import annotations

import base64
import functools
import gzip
import hashlib
import json
import re
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Generic, TypeVar

from pydantic import TypeAdapter

from audit import check_log
from audit.db.schema import write_batch
from audit.html_tree import HTMLParser, as_text
from audit.logging import get_logger

if TYPE_CHECKING:
    import asyncio

log = get_logger(__name__)

#: Raise it when a kept result's form changes. A result of another version is not
#: used, and its check runs again.
VERSION = 1
#: A check during which the page lost its tab this often is left out.
MAX_LOSSES = 2
#: Several checks can lose it, and each loss loads the page again.
MAX_LOSSES_ON_PAGE = 6
#: A larger result is not written down. The page's checks are bounded, so this
#: guards only against a page that gets around the bounds.
MAX_BYTES = 50_000_000

_KEPT_TEXT = 1000
_MARK = "\0"
_TEXT, _BYTES = _MARK + "text", _MARK + "bytes"
_NOT_SHOWN = frozenset({"script", "style", "noscript", "template"})
_NUMBERS = re.compile(r"\d+")

_T = TypeVar("_T")


@dataclass(frozen=True)
class Part(Generic[_T]):
    """One check's result: the name it is kept under, and its type."""

    name: str
    holds: Any


class PageProgress:
    """One page's rows. Made for each visit to it; ``close`` it when the visit ends.

    With ``conn`` None nothing is written down: for a fetcher used outside a scan.
    Writing down is a help and never a condition: when it fails, the log says so,
    and the visit goes on.
    """

    def __init__(
        self,
        conn: sqlite3.Connection | None = None,
        *,
        scan_id: int = 0,
        url: str = "",
        settings: str = "",
        private: bool = False,
    ) -> None:
        # A scan can run before migration 0060 has. It then goes on as it did before it.
        self._conn = conn if conn is not None and has_table(conn) else None
        self._page = (scan_id, url)
        self._settings = settings
        #: A sign-in scan, whose log lines do not say which page it was.
        self._private = private
        self._during: str | None = None
        self._rows: dict[str, bytes] = {}
        if self._conn is not None:
            self._rows = {
                str(row["part"]): bytes(row["payload"])
                for row in self._conn.execute(
                    "SELECT part, payload FROM page_progress "
                    "WHERE scan_id = ? AND url_normalized = ?",
                    self._page,
                )
            }

    # The checks' results.

    def same_page(self, body: bytes) -> None:
        """Call with the page as it loaded, before anything is read from here.

        For another page than last time, everything is forgotten. Not once the
        browser's checks are in the report: they stay, and so does the page's copy
        that they are about (``orchestrator._record_page``).
        """
        if self._conn is None or self.saved("browser"):
            return
        looks = _looks_of(body, self._settings)
        before = self._rows.get("page")
        if before == looks:
            return
        if before is not None:
            log.info("page_progress.page_changed", **self._fields())
            lost = {part: row for part, row in self._rows.items() if _is_loss(part)}
            self._forget()
            for part, row in lost.items():
                self._write(part, row)
        self._write("page", looks)

    def get(self, part: Part[_T]) -> _T | None:
        """What was written down, or None when the check has yet to run."""
        row = self._rows.get(part.name)
        if row is None:
            return None
        try:
            kept: _T = _unpack(part.holds, row)
        except Exception as exc:
            log.warning("page_progress.unreadable", part=part.name, error=type(exc).__name__)
            return None
        log.info("page_progress.kept", part=part.name, **self._fields())
        return kept

    def keep(self, part: Part[_T], value: _T) -> None:
        """Write a check's result down. Never raises."""
        if self._during == part.name:
            self._during = None
        if self._conn is None:
            return
        try:
            row = _pack(part.holds, value)
        except Exception as exc:
            log.warning("page_progress.not_kept", part=part.name, error=type(exc).__name__)
            return
        if len(row) > MAX_BYTES:
            log.warning("page_progress.not_kept", part=part.name, bytes=len(row))
            return
        self._write(part.name, row)

    def keep_when_done(
        self, part: Part[_T], tasks: Iterable[asyncio.Task[Any]], result: Callable[[], _T]
    ) -> None:
        """Write ``result()`` down once every task has ended. Not when one was stopped."""
        waiting = set(tasks)

        def keep() -> None:
            if not any(task.cancelled() for task in everything):
                self.keep(part, result())

        def ended(task: asyncio.Task[Any]) -> None:
            waiting.discard(task)
            if not waiting:
                keep()

        everything = tuple(waiting)
        if not everything:
            keep()
        for task in everything:
            task.add_done_callback(ended)

    # A tab lost during a check.

    def starting(self, check: str | None) -> None:
        """``check`` runs now, so a tab lost from here on is its doing, until it is
        written down or another one starts. None: no check is running."""
        self._during = check

    def tab_lost(self) -> bool:
        """The page's tab crashed or was closed. Whether a check is why: another visit
        then gets further, because a check can be why only so many times."""
        if self._conn is None or self._during is None:
            return False
        part = f"lost:{self._during}"
        self._write(part, str(self._losses(self._during) + 1).encode())
        return True

    def left_out(self, check: str) -> bool:
        """Whether ``check`` is not to run here again. Logged when it is not."""
        lost = self._losses(check)
        lost_on_page = sum(int(row) for part, row in self._rows.items() if _is_loss(part))
        if lost < MAX_LOSSES and lost_on_page < MAX_LOSSES_ON_PAGE:
            return False
        name, _, state = check.partition("@")
        check_log.not_run(
            name,
            scope="page_state" if state else "page",
            url=None if self._private else self._page[1],
            protected=self._private,
            reason=(
                f"The page's tab was lost {lost} times during this check. "
                "The page's other checks went on without it."
                if lost >= MAX_LOSSES
                else f"The page's tab was lost {lost_on_page} times during its checks. "
                "The checks that were not done by then were left out."
            ),
        )
        return True

    def _losses(self, check: str) -> int:
        return int(self._rows.get(f"lost:{check}", b"0"))

    # What is in the report.

    def saved(self, step: str) -> bool:
        """Whether this step of the page is in the report."""
        return f"saved:{step}" in self._rows

    def mark_saved(self, step: str) -> None:
        self._write(f"saved:{step}", b"")

    def save_once(self, step: str, save: Callable[[], None]) -> None:
        """Put a step in the report with its mark, or neither. Nothing when it is there."""
        if self.saved(step):
            return
        if self._conn is None:
            save()
            return
        try:
            with write_batch(self._conn, immediate=True):
                save()
                self.mark_saved(step)
        except Exception:
            self._rows.pop(f"saved:{step}", None)
            raise

    def finish(self) -> None:
        """The page is finished: call in the transaction that says so in the queue."""
        self._forget()
        self.close()

    def close(self) -> None:
        """This visit is over: a check that ends after it is not written down."""
        self._conn = None

    # The rows.

    def _write(self, part: str, row: bytes) -> None:
        if self._conn is None:
            return
        try:
            self._conn.execute(
                "INSERT INTO page_progress (scan_id, url_normalized, part, payload) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(scan_id, url_normalized, part) "
                "DO UPDATE SET payload = excluded.payload",
                (*self._page, part, row),
            )
        except sqlite3.Error as exc:
            log.warning("page_progress.not_kept", part=part, error=type(exc).__name__)
            return
        self._rows[part] = row

    def _forget(self) -> None:
        self._rows.clear()
        if self._conn is not None:
            self._conn.execute(
                "DELETE FROM page_progress WHERE scan_id = ? AND url_normalized = ?", self._page
            )

    def _fields(self) -> dict[str, Any]:
        return {"protected_context": True} if self._private else {"url": self._page[1]}


def _is_loss(part: str) -> bool:
    return part.startswith("lost:")


def has_table(conn: sqlite3.Connection) -> bool:
    """Whether the database has migration 0060."""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'page_progress'"
    ).fetchone()
    return row is not None


def half_checked_pages(conn: sqlite3.Connection, scan_id: int) -> list[str]:
    """The pages that are in the report and not finished: the scan stopped during them.

    One it stopped before that is not in the report. It is among the pages not visited,
    or those that could not be loaded.
    """
    if not has_table(conn):
        return []
    rows = conn.execute(
        "SELECT url_normalized AS url FROM page_progress "
        "WHERE scan_id = ? AND part = 'saved:page' ORDER BY url_normalized",
        (scan_id,),
    )
    return [str(row["url"]) for row in rows]


def _looks_of(body: bytes, settings: str) -> bytes:
    """The same for two loads of one page under the same settings."""
    seen = hashlib.sha256(settings.encode())
    root = HTMLParser(as_text(body)).root
    if root is not None:
        for node in root.traverse(include_text=True):
            tag = node.tag or ""
            if tag == "-text":
                parent = node.parent
                if parent is not None and parent.tag in _NOT_SHOWN:
                    continue
                words = " ".join(_NUMBERS.sub("", node.text_content or "").split())
                if not words:
                    continue
                said = words
            else:
                # Its id as it is: the checks name an element by it.
                said = f"<{tag}#{(node.attributes or {}).get('id') or ''}>"
            seen.update(said.encode("utf-8", errors="replace"))
            seen.update(b"\x00")
    return seen.hexdigest().encode()


# A result as bytes. Pydantic knows the types (the results are dataclasses), so there is
# no list of them here, and what is read back is checked. Never ``pickle``: a row
# holds what a web page wrote.


@functools.cache
def _adapter(holds: Any) -> TypeAdapter[Any]:
    return TypeAdapter(holds)


def _pack(holds: Any, value: Any) -> bytes:
    texts: dict[str, int] = {}

    def plain(item: Any) -> Any:
        if isinstance(item, dict):
            return {key: plain(inner) for key, inner in item.items()}
        if isinstance(item, (list, tuple, set, frozenset)):
            return [plain(inner) for inner in item]
        if isinstance(item, bytes):
            return {_BYTES: base64.b64encode(item).decode("ascii")}
        if isinstance(item, str) and len(item) > _KEPT_TEXT:
            # Once each: every page state holds the same style sheets.
            return {_TEXT: texts.setdefault(item, len(texts))}
        return item

    result = plain(_adapter(holds).dump_python(value))
    whole = {"version": VERSION, "result": result, "texts": list(texts)}
    return gzip.compress(json.dumps(whole).encode("ascii"), compresslevel=1, mtime=0)


def _unpack(holds: Any, row: bytes) -> Any:
    whole = json.loads(gzip.decompress(row))
    if whole["version"] != VERSION:
        raise ValueError("written down by another version")
    texts = whole["texts"]

    def full(item: Any) -> Any:
        if isinstance(item, dict):
            if _BYTES in item:
                return base64.b64decode(item[_BYTES])
            if _TEXT in item:
                return texts[item[_TEXT]]
            return {key: full(inner) for key, inner in item.items()}
        if isinstance(item, list):
            return [full(inner) for inner in item]
        return item

    return _adapter(holds).validate_python(full(whole["result"]))
