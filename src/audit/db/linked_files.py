"""Writes for linked files (migration 0039).

Every write is idempotent on the row's natural key, as in :mod:`audit.db.repo`,
so a resumed crawl that sees a page again adds nothing twice. Every write
also states its scan: a reference from one scan's page to another scan's file
is refused, so one report can never show another's evidence.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from audit.linked_files.formats import (
    CheckedAs,
    FailedCheck,
    FileType,
    FoundBy,
    Reason,
    RefKind,
    Status,
    initial_status,
)

#: No cap on the files a scan records (the developer's decision, 2026-12-18):
#: a document library can link thousands, and every one belongs in the
#: report. It was 2,000. The report's list is paged, and how many are
#: downloaded and checked is the scan's own setting (``max_documents``).
#: References kept per file. A file in a site-wide footer is linked from
#: every page; the count stops being useful long before this.
MAX_REFS_PER_FILE = 500
#: Characters kept of a link's text or a control's name.
MAX_TEXT = 300


@dataclass(frozen=True)
class CheckResult:
    """What one attempt to check a file found."""

    status: Status
    reason: Reason | None = None
    failed_checks: Sequence[FailedCheck] = ()
    #: Checks the file was given (migration 0048); None for no check.
    checks_run: Sequence[FailedCheck] | None = None
    http_status: int | None = None
    content_type: str | None = None
    byte_size: int | None = None
    sha256: str | None = None
    is_form: bool | None = None
    page_count: int | None = None
    # A JPEG of the first page in the blob store (migration 0041); PDFs only.
    thumbnail_hash: str | None = None
    # The same page, small, for the Documents table.
    thumbnail_small_hash: str | None = None
    # Which check read the file: "pdf", "docx" or "pptx" (migration 0045).
    # The bytes decide, not the link: a Google Doc is checked as "docx".
    checked_as: CheckedAs | None = None
    # When the file says it was created and last changed, ISO 8601, read
    # from its own properties (migration 0050; linked_files/file_dates.py).
    file_created_at: str | None = None
    file_modified_at: str | None = None


def upsert_file(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    url: str,
    file_type: FileType,
    found_by: FoundBy,
    off_site: bool,
) -> int:
    """The file's id, recording it first if this scan has not seen it.

    A file seen again keeps its first type and status: the first answer is
    the one the checks ran on.
    """
    row = conn.execute(
        "SELECT id FROM linked_files WHERE scan_id = ? AND url = ?", (scan_id, url)
    ).fetchone()
    if row is not None:
        return int(row[0])
    status, reason = initial_status(file_type)
    cur = conn.execute(
        "INSERT INTO linked_files (scan_id, url, file_type, found_by, off_site, status, reason) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (scan_id, url, file_type, found_by, int(off_site), status, reason),
    )
    return int(cur.lastrowid or 0)


def add_ref(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    file_id: int,
    page_id: int,
    how: RefKind,
    link_text: str,
    revealed_by: str | None = None,
) -> bool:
    """Record one place a page reaches a file. True when a row was added."""
    owner = conn.execute(
        "SELECT (SELECT scan_id FROM linked_files WHERE id = ?), "
        "(SELECT scan_id FROM pages WHERE id = ?)",
        (file_id, page_id),
    ).fetchone()
    if owner is None or owner[0] != scan_id or owner[1] != scan_id:
        raise ValueError("Linked file and page must belong to the same scan")
    cur = conn.execute(
        "INSERT OR IGNORE INTO linked_file_refs "
        "(file_id, scan_id, page_id, how, link_text, revealed_by) "
        "SELECT ?, ?, ?, ?, ?, ? "
        "WHERE (SELECT COUNT(*) FROM linked_file_refs WHERE file_id = ?) < ?",
        (
            file_id,
            scan_id,
            page_id,
            how,
            link_text[:MAX_TEXT],
            revealed_by[:MAX_TEXT] if revealed_by else None,
            file_id,
            MAX_REFS_PER_FILE,
        ),
    )
    return cur.rowcount > 0


def set_result(
    conn: sqlite3.Connection, *, scan_id: int, file_id: int, result: CheckResult
) -> None:
    """Store what checking a file found. The file must belong to ``scan_id``."""
    if result.status == "could_not_check" and result.reason is None:
        raise ValueError("A file that could not be checked needs a reason")
    cur = conn.execute(
        "UPDATE linked_files SET status = ?, reason = ?, failed_checks = ?, checks_run = ?, "
        "http_status = ?, content_type = ?, byte_size = ?, sha256 = ?, is_form = ?, "
        "page_count = ?, thumbnail_hash = ?, thumbnail_small_hash = ?, checked_as = ?, "
        "file_created_at = ?, file_modified_at = ?, checked_at = CURRENT_TIMESTAMP "
        "WHERE id = ? AND scan_id = ?",
        (
            result.status,
            result.reason if result.status == "could_not_check" else None,
            json.dumps(list(result.failed_checks)),
            None if result.checks_run is None else json.dumps(list(result.checks_run)),
            result.http_status,
            (result.content_type or "")[:200] or None,
            result.byte_size,
            result.sha256,
            None if result.is_form is None else int(result.is_form),
            result.page_count,
            result.thumbnail_hash,
            result.thumbnail_small_hash,
            result.checked_as,
            result.file_created_at,
            result.file_modified_at,
            file_id,
            scan_id,
        ),
    )
    if cur.rowcount != 1:
        raise ValueError("Linked file is not part of this scan")


def checked_copy(
    conn: sqlite3.Connection, *, scan_id: int, sha256: str, file_id: int
) -> CheckResult | None:
    """The result of another file of ``scan_id`` with the same bytes, already checked.

    Only a finished check (Mostly sure or Not sure) is reused: a file the
    same bytes could not be checked for timed out or failed for a reason
    that may not repeat, so its copy is checked on its own.
    """
    row = conn.execute(
        "SELECT status, failed_checks, is_form, page_count, thumbnail_hash, "
        "thumbnail_small_hash, checked_as, checks_run, file_created_at, file_modified_at "
        "FROM linked_files "
        "WHERE scan_id = ? AND sha256 = ? AND id != ? "
        "AND status IN ('mostly_sure', 'not_sure') ORDER BY id LIMIT 1",
        (scan_id, sha256, file_id),
    ).fetchone()
    if row is None:
        return None
    return CheckResult(
        status=row[0],
        failed_checks=tuple(json.loads(row[1] or "[]")),
        is_form=None if row[2] is None else bool(row[2]),
        page_count=row[3],
        thumbnail_hash=row[4],
        thumbnail_small_hash=row[5],
        checked_as=row[6],
        checks_run=None if row[7] is None else tuple(json.loads(row[7])),
        file_created_at=row[8],
        file_modified_at=row[9],
    )


def file_status(conn: sqlite3.Connection, *, scan_id: int, file_id: int) -> str | None:
    row = conn.execute(
        "SELECT status FROM linked_files WHERE id = ? AND scan_id = ?", (file_id, scan_id)
    ).fetchone()
    return None if row is None else str(row[0])


def pending_files(conn: sqlite3.Connection, scan_id: int) -> list[tuple[int, str]]:
    """``(id, url)`` of every file still waiting to be checked, oldest first."""
    return [
        (int(row[0]), str(row[1]))
        for row in conn.execute(
            "SELECT id, url FROM linked_files WHERE scan_id = ? AND status = 'pending' ORDER BY id",
            (scan_id,),
        )
    ]


def pending_files_for_page(
    conn: sqlite3.Connection, scan_id: int, page_id: int
) -> list[tuple[int, str]]:
    """``(id, url)`` of every file ``page_id`` reaches that is still waiting, oldest first."""
    return [
        (int(row[0]), str(row[1]))
        for row in conn.execute(
            """
            SELECT DISTINCT f.id, f.url FROM linked_files f
              JOIN linked_file_refs r ON r.file_id = f.id AND r.scan_id = f.scan_id
             WHERE f.scan_id = ? AND r.page_id = ? AND f.status = 'pending'
             ORDER BY f.id
            """,
            (scan_id, page_id),
        )
    ]


def content_type_files(conn: sqlite3.Connection, scan_id: int) -> dict[str, int]:
    """Files found by their server's Content-Type: ``url -> id``.

    A resumed crawl reloads these, so a page fetched after the restart still
    records its link to a file whose address alone does not say it is one.
    """
    return {
        str(row[0]): int(row[1])
        for row in conn.execute(
            "SELECT url, id FROM linked_files WHERE scan_id = ? AND found_by = 'content_type'",
            (scan_id,),
        )
    }


def google_files_without_dates(conn: sqlite3.Connection, scan_id: int) -> list[tuple[int, str]]:
    """``(id, url)`` of each Google Doc, Sheet and Slides file with no date, oldest first.

    For a public scan signed in to Google (2026-11-26): the files whose
    dates Google's File > Details can give. A Drive file is not one: it
    gets its dates from its own properties, when it is checked.
    """
    return [
        (int(row[0]), str(row[1]))
        for row in conn.execute(
            "SELECT id, url FROM linked_files WHERE scan_id = ? "
            "AND file_type IN ('google_doc', 'google_sheet', 'google_slides') "
            "AND file_created_at IS NULL AND file_modified_at IS NULL ORDER BY id",
            (scan_id,),
        )
    ]


def set_file_dates(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    file_id: int,
    created: str | None,
    modified: str | None,
) -> bool:
    """Fill in a file's created and modified dates where it has none.

    A date the file itself gave is never replaced (COALESCE keeps it). The
    file must belong to ``scan_id``. True when the row was found.
    """
    cur = conn.execute(
        "UPDATE linked_files SET file_created_at = COALESCE(file_created_at, ?), "
        "file_modified_at = COALESCE(file_modified_at, ?) WHERE id = ? AND scan_id = ?",
        (created, modified, file_id, scan_id),
    )
    return cur.rowcount == 1


def mark_unchecked(conn: sqlite3.Connection, scan_id: int) -> int:
    """Close every file still pending as "not checked". Returns how many."""
    cur = conn.execute(
        "UPDATE linked_files SET status = 'could_not_check', reason = 'not_checked' "
        "WHERE scan_id = ? AND status = 'pending'",
        (scan_id,),
    )
    return cur.rowcount


#: Reasons a continued report checks again (``reopen_for_continuing``).
_REOPENED_REASONS = ("not_checked", "type_not_checked_yet", "google_file")
#: Reasons that say only that the scan did not get to the file, checked
#: again when continuing (2026-12-18): the scan's document limit, and a
#: download that got no answer in time.
MISSED_REASONS = ("limit", "timed_out")
#: Reasons decided by what an older build could check, not by the scan.
_TYPE_REASONS = ("type_not_checked_yet", "google_file")
#: A Google file that answered as needing a sign-in: Google sent its
#: sign-in page, which ``google._get`` records as HTTP 401. A continued run
#: signed in to Google checks it again (2026-12-19). A Google Sheet never
#: gets here: Sheets are not downloaded at all (``google_file``).
_NEEDS_GOOGLE_SQL = (
    "status = 'could_not_check' AND reason = 'http_error' AND http_status = 401 "
    "AND file_type IN ('google_doc', 'google_slides', 'google_drive')"
)


def count_needing_google(conn: sqlite3.Connection, scan_id: int) -> int:
    """How many of the report's Google files need a Google sign-in."""
    row = conn.execute(
        f"SELECT COUNT(*) FROM linked_files WHERE scan_id = ? AND {_NEEDS_GOOGLE_SQL}",  # noqa: S608
        (scan_id,),
    ).fetchone()
    return int(row[0])


def downloads_since(conn: sqlite3.Connection, scan_id: int, started_at: object) -> int:
    """How many files a run that began at ``started_at`` has downloaded or
    tried to, for what is left of its document limit when it was cut off."""
    row = conn.execute(
        "SELECT COUNT(*) FROM linked_files WHERE scan_id = ? "
        "AND datetime(checked_at) >= datetime(?) AND (status IN ('mostly_sure', 'not_sure') "
        "OR reason IN ('broken_link', 'http_error', 'password', 'too_large', 'timed_out', "
        "'not_a_pdf', 'damaged'))",
        (scan_id, str(started_at)),
    ).fetchone()
    return int(row[0])


def reopen_for_continuing(
    conn: sqlite3.Connection, scan_id: int, *, google_sign_in: bool = False
) -> int:
    """Put back in the queue the files a continued report can still check.

    For **Continue scan** (``audit.web.continuing``), when the person keeps
    documents in the run. Three kinds of row, and a fourth with
    ``google_sign_in``:

    - ``not_checked``: the scan stopped before the file's check finished.
    - ``limit``, over the scan's document limit, and ``timed_out``, a
      download that got no answer in time (since 2026-12-18). The
      continued run's own "Maximum documents to download" decides how many
      are checked.
    - A type the build that started the report could not check yet, which
      this one can: ``type_not_checked_yet`` on a Word or PowerPoint file,
      ``google_file`` on a Google Doc or Slides deck (both checked since
      2026-11-18). A Doc published to the web still has no file to download
      (``google.export_address``), so it keeps its reason.
    - With ``google_sign_in``, a run signed in to Google: the Google files
      that needed a sign-in (``count_needing_google``).

    Returns how many files were put back.
    """
    from audit.linked_files.google import export_address

    reasons = _REOPENED_REASONS + MISSED_REASONS
    placeholders = ", ".join("?" * len(reasons))
    reopened: list[int] = []
    rows = conn.execute(
        "SELECT id, url, file_type, reason FROM linked_files "  # noqa: S608, placeholders only
        f"WHERE scan_id = ? AND status = 'could_not_check' AND reason IN ({placeholders})",
        (scan_id, *reasons),
    ).fetchall()
    for file_id, url, file_type, reason in rows:
        if reason in _TYPE_REASONS:
            if initial_status(file_type)[0] != "pending":
                continue
            if file_type in {"google_doc", "google_slides"} and export_address(url) is None:
                continue
        reopened.append(int(file_id))
    if google_sign_in:
        reopened += [
            int(row[0])
            for row in conn.execute(
                f"SELECT id FROM linked_files WHERE scan_id = ? AND {_NEEDS_GOOGLE_SQL}",  # noqa: S608
                (scan_id,),
            )
        ]
    conn.executemany(
        "UPDATE linked_files SET status = 'pending', reason = NULL WHERE id = ? AND scan_id = ?",
        [(file_id, scan_id) for file_id in reopened],
    )
    return len(reopened)
