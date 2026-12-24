"""The files one report's pages link to, for the report's Documents tab.

Reads ``linked_files`` and ``linked_file_refs`` (migration 0039, written by
:mod:`audit.linked_files.tracker`). Every query is bound to one ``scan_id``:
a file, a reference or a page from another scan is never returned, whatever
the caller passes.

The order is fixed, and it is the point of the list ("which file do I fix
first"):

1. Status: Mostly sure, then Not sure, then Could not check.
2. Exposure: the number of pages that link to the file, most first; then a
   PDF with fillable form fields before one without (someone has to fill a
   form in, so they cannot just skip it).
3. Severity: a file that fails a check that stops a screen reader reading it
   at all (not tagged, no text, blocked by its security settings) before one
   that fails only the title or language checks.
4. Address, A to Z, then id, so paging never repeats or skips a row.

Exposure comes before severity because the brief that defined this list
named it first. There is no single score: each step is shown in the row, so
a reader can see why a file sits where it does.

A file still ``pending`` (a scan that stopped during the checks, or one still
running) is shown as Could not check with the reason ``not_checked``: the
report never shows a fourth status.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Literal
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel

from audit.linked_files.formats import (
    SEVERE_CHECKS,
    CheckedAs,
    FailedCheck,
    FileType,
    Reason,
    RefKind,
)
from audit.linked_files.office_check import checks_for, counts

#: Largest page of rows one request may ask for. The Documents tab asks
#: for every file at once (up to this many) and sorts, filters and pages
#: them in the browser, as the Issues tab does with its rows.
MAX_LIMIT = 5000
DEFAULT_LIMIT = 50
#: Referring pages one inspector lookup lists for a file on one page.
MAX_REFS_SHOWN = 20

ShownStatus = Literal["mostly_sure", "not_sure", "could_not_check"]


class LinkedFileRef(BaseModel):
    """One place a page of this report reaches the file."""

    page_id: int
    page_url: str
    page_title: str | None
    how: RefKind
    #: The link's accessible name, or the frame's or embed's title.
    link_text: str
    #: The control a reader presses before the link exists, if any.
    revealed_by: str | None


class SameFile(BaseModel):
    """The first file of the report with the same bytes as this one."""

    file_id: int
    name: str


class LinkedFileRow(BaseModel):
    file_id: int
    url: str
    #: A short name for the file: its file name, else the first link text.
    name: str
    file_type: FileType
    off_site: bool
    status: ShownStatus
    reason: Reason | None
    #: The checks that failed and prove a problem: what makes the file
    #: "Mostly sure". Every failed PDF check; for a Word or PowerPoint file,
    #: the ones ``office_check.COUNTED`` names.
    failed_checks: list[FailedCheck]
    #: Checks that failed but do not by themselves prove a barrier, for a
    #: person to look at (Word and PowerPoint only, such as link text that
    #: is a web address). They never make a file "Mostly sure".
    possible_problems: list[FailedCheck] = []
    #: Which check read the file: "pdf", "docx" or "pptx"; None when no
    #: check read it. Decided by the bytes, so a Google Doc is "docx".
    checked_as: CheckedAs | None = None
    #: Every check that ran on the file, in report order, for the document
    #: page's table of checks; empty when no check read it. A PDF stores its
    #: own (the structure checks run only where they apply, migration 0048);
    #: one checked before that, and every Word or PowerPoint file, ran all
    #: the checks for its kind (``office_check.checks_for``).
    checks_run: list[FailedCheck] = []
    http_status: int | None
    is_form: bool | None
    page_count: int | None
    #: Distinct pages of this report that reach the file. The pages
    #: themselves are on the file's own page (``get_scan_document``).
    referring_page_count: int
    #: The first file at another address with the same bytes (by SHA-256),
    #: whose result this one shares; None for a file with no earlier copy.
    #: The address stays each file's identity: copies are separate rows.
    same_as: SameFile | None = None
    #: A picture of the first page is stored (PDFs the check could read);
    #: served by ``/api/scans/{scan}/documents/{file}/thumbnail``.
    has_thumbnail: bool = False
    #: When the file says it was created and last changed (ISO 8601), from
    #: its own properties (migration 0050, ``linked_files.file_dates``).
    #: None when it does not say (Google's exports never do), when no check
    #: read it, or when it was checked before 2026-11-25. Not when the file
    #: was posted: a copy of an older file keeps the older date.
    created_at: str | None = None
    modified_at: str | None = None


class LinkedFileCounts(BaseModel):
    """Files per status, across the whole report."""

    mostly_sure: int = 0
    not_sure: int = 0
    could_not_check: int = 0

    @property
    def total(self) -> int:
        return self.mostly_sure + self.not_sure + self.could_not_check


class ScanDocumentsResponse(BaseModel):
    scan_id: int
    #: False when the scan did not look for linked files at all: a report
    #: made before this feature, a sign-in scan made before 2026-11-16, or
    #: one with it turned off.
    #: An empty list then means "not looked for", never "none found".
    recorded: bool
    #: Every file the scan found, whatever the limit and offset.
    total: int
    counts: LinkedFileCounts
    limit: int
    offset: int
    files: list[LinkedFileRow]


_SEVERE_SQL = " OR ".join(
    f"f.failed_checks LIKE '%\"{check}\"%'" for check in sorted(SEVERE_CHECKS)
)

_SHOWN_STATUS_SQL = "CASE WHEN f.status = 'pending' THEN 'could_not_check' ELSE f.status END"


def scan_recorded_linked_files(config_json: str | None) -> bool:
    """Whether a scan's stored config says it looked for linked files."""
    try:
        config = json.loads(config_json or "{}")
    except (TypeError, ValueError):
        return False
    return isinstance(config, dict) and config.get("linked_files_enabled") is True


def display_name(url: str, first_link_text: str | None) -> str:
    """The file's name as the list shows it.

    The last part of its address when that looks like a file name
    ("annual-report.pdf"), since that is what a person saving the file sees.
    Otherwise (a Google address, ``download?id=7``) the first link's text,
    and the address itself as the last resort.
    """
    try:
        last = unquote(urlsplit(url).path.rsplit("/", 1)[-1]).strip()
    except ValueError:
        last = ""
    if last and "." in last.strip("."):
        return last[:200]
    if first_link_text and first_link_text.strip():
        return first_link_text.strip()[:200]
    return url


def document_counts(conn: sqlite3.Connection, scan_id: int) -> LinkedFileCounts:
    """How many files of ``scan_id`` have each status.

    Read by the Documents tab and by the document check's row in "What was
    checked", so the two always say the same numbers.
    """
    counts = LinkedFileCounts()
    for row in conn.execute(
        f"SELECT {_SHOWN_STATUS_SQL} AS shown, COUNT(*) FROM linked_files f "  # noqa: S608 - fixed SQL
        "WHERE f.scan_id = ? GROUP BY shown",
        (scan_id,),
    ):
        setattr(counts, str(row[0]), int(row[1]))
    return counts


def list_scan_documents(
    conn: sqlite3.Connection,
    scan_id: int,
    *,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
) -> ScanDocumentsResponse:
    """One bounded page of the files ``scan_id``'s pages link to, in report order.

    ``limit`` is clamped to 1..``MAX_LIMIT`` and ``offset`` to 0 or more, so
    a caller outside FastAPI's validation cannot load a whole scan at once.
    The caller checks that the scan exists.
    """
    limit = max(1, min(int(limit), MAX_LIMIT))
    offset = max(0, int(offset))
    scan = conn.execute("SELECT config_json FROM scans WHERE id = ?", (scan_id,)).fetchone()
    recorded = scan is not None and scan_recorded_linked_files(scan[0])

    counts = document_counts(conn, scan_id)
    files = _file_rows(conn, scan_id, limit=limit, offset=offset)
    return ScanDocumentsResponse(
        scan_id=scan_id,
        recorded=recorded,
        total=counts.total,
        counts=counts,
        limit=limit,
        offset=offset,
        files=files,
    )


def _file_rows(
    conn: sqlite3.Connection,
    scan_id: int,
    *,
    limit: int,
    offset: int,
    file_id: int | None = None,
) -> list[LinkedFileRow]:
    """Files of ``scan_id`` in report order; only ``file_id`` when it is given."""
    rows = conn.execute(
        f"""
        SELECT f.id, f.url, f.file_type, f.off_site, {_SHOWN_STATUS_SQL} AS shown,
               CASE WHEN f.status = 'pending' THEN 'not_checked' ELSE f.reason END AS reason,
               f.failed_checks, f.http_status, f.is_form, f.page_count,
               (SELECT COUNT(DISTINCT r.page_id) FROM linked_file_refs r
                 WHERE r.file_id = f.id AND r.scan_id = f.scan_id) AS referring,
               f.thumbnail_hash IS NOT NULL AS has_thumbnail,
               -- Rows checked before migration 0045 were PDFs: nothing
               -- else was checked then.
               CASE WHEN f.status IN ('mostly_sure', 'not_sure')
                    THEN COALESCE(f.checked_as, 'pdf') END AS checked_as,
               f.checks_run, f.file_created_at, f.file_modified_at
          FROM linked_files f
         WHERE f.scan_id = ? AND (? IS NULL OR f.id = ?)
         ORDER BY CASE {_SHOWN_STATUS_SQL}
                    WHEN 'mostly_sure' THEN 0 WHEN 'not_sure' THEN 1 ELSE 2 END,
                  referring DESC,
                  COALESCE(f.is_form, 0) DESC,
                  CASE WHEN {_SEVERE_SQL} THEN 1 ELSE 0 END DESC,
                  f.url COLLATE NOCASE ASC,
                  f.id ASC
         LIMIT ? OFFSET ?
        """,  # noqa: S608 - only fixed strings are interpolated
        (scan_id, file_id, file_id, limit, offset),
    ).fetchall()

    first_texts = _first_link_texts(conn, scan_id, file_id)
    copies = _first_copies(conn, scan_id)
    copy_ids = {copies[int(row[0])] for row in rows if int(row[0]) in copies}
    copy_names = _names(conn, scan_id, copy_ids)
    files = []
    for row in rows:
        first = copies.get(int(row[0]))
        checked_as = row[12]
        found = json.loads(row[6] or "[]")
        # A PDF stores the checks it was given (migration 0048); every other
        # file, and a PDF checked before then, ran all the checks for its kind.
        run = json.loads(row[13]) if row[13] is not None else list(checks_for(checked_as))
        if row[2] in GOOGLE_EXPORTS:
            # Google's .docx and .pptx exports never carry a document title,
            # and the author cannot set one, so the check is left out for
            # them rather than listed on every Google row as a possible
            # problem no one can fix (the developer's decision, 2026-11-18).
            found = [check for check in found if check != "no_title"]
            run = [check for check in run if check != "no_title"]
        files.append(
            LinkedFileRow(
                file_id=int(row[0]),
                url=str(row[1]),
                name=display_name(str(row[1]), first_texts.get(int(row[0]))),
                same_as=(
                    SameFile(file_id=first, name=copy_names[first])
                    if first is not None and first in copy_names
                    else None
                ),
                file_type=row[2],
                off_site=bool(row[3]),
                status=row[4],
                reason=row[5],
                failed_checks=[check for check in found if counts(checked_as, check)],
                possible_problems=[check for check in found if not counts(checked_as, check)],
                checked_as=checked_as,
                checks_run=run,
                http_status=row[7],
                is_form=None if row[8] is None else bool(row[8]),
                page_count=row[9],
                referring_page_count=int(row[10]),
                has_thumbnail=bool(row[11]),
                created_at=row[14],
                modified_at=row[15],
            )
        )
    return files


def thumbnail_hash(
    conn: sqlite3.Connection, scan_id: int, file_id: int, *, small: bool = False
) -> str | None:
    """A first-page picture of one file of ``scan_id``; None if it has none.

    Looked up by the file and its report, never by a hash the browser
    sends, so one report's address cannot reach another report's picture.
    """
    column = "thumbnail_small_hash" if small else "thumbnail_hash"
    row = conn.execute(
        f"SELECT {column} FROM linked_files WHERE id = ? AND scan_id = ?",  # noqa: S608 - fixed names
        (file_id, scan_id),
    ).fetchone()
    return None if row is None or row[0] is None else str(row[0])


#: Google files Axcess checks as the Word or PowerPoint file Google exports.
GOOGLE_EXPORTS = frozenset({"google_doc", "google_slides"})


def _first_copies(conn: sqlite3.Connection, scan_id: int) -> dict[int, int]:
    """Each file that has an earlier file with the same bytes: ``id -> first id``."""
    first: dict[str, int] = {}
    out: dict[int, int] = {}
    for file_id, digest in conn.execute(
        "SELECT id, sha256 FROM linked_files WHERE scan_id = ? AND sha256 IS NOT NULL ORDER BY id",
        (scan_id,),
    ):
        if digest in first:
            out[int(file_id)] = first[digest]
        else:
            first[str(digest)] = int(file_id)
    return out


def _names(conn: sqlite3.Connection, scan_id: int, file_ids: set[int]) -> dict[int, str]:
    """The names of ``file_ids`` of ``scan_id``, as the list shows them."""
    out: dict[int, str] = {}
    for file_id in file_ids:
        row = conn.execute(
            "SELECT url FROM linked_files WHERE id = ? AND scan_id = ?", (file_id, scan_id)
        ).fetchone()
        if row is not None:
            texts = _first_link_texts(conn, scan_id, file_id)
            out[file_id] = display_name(str(row[0]), texts.get(file_id))
    return out


def _first_link_texts(
    conn: sqlite3.Connection, scan_id: int, file_id: int | None
) -> dict[int, str]:
    """Each file's first link text, in page address order: what names a file
    whose address has no file name (a Google document). Every file of the
    scan, or only ``file_id``."""
    rows = conn.execute(
        """
        SELECT file_id, link_text FROM (
            SELECT r.file_id, r.link_text,
                   ROW_NUMBER() OVER (
                       PARTITION BY r.file_id
                       ORDER BY p.url_normalized COLLATE NOCASE, r.how, r.link_text, r.id
                   ) AS n
              FROM linked_file_refs r
              JOIN pages p ON p.id = r.page_id AND p.scan_id = r.scan_id
             WHERE r.scan_id = ? AND (? IS NULL OR r.file_id = ?)
        ) WHERE n = 1
        """,
        (scan_id, file_id, file_id),
    ).fetchall()
    return {int(row[0]): str(row[1] or "") for row in rows}


#: Elements of one page marked for one file. A page that links to one file
#: more often than this is marked only this many times.
MAX_PLACES = 50


class ElementPlaceModel(BaseModel):
    """The ``index``th of ``total`` elements a plain tag selector matches.

    The inspector's ``ElementPlace``: it outlines that element only when its
    own count of ``selector`` is ``total``.
    """

    selector: str
    index: int
    total: int


class DocumentOnPage(BaseModel):
    """Where one file of a report is reached on one page of that report."""

    file_id: int
    page_id: int
    name: str
    #: How the page reaches the file, as the Documents table lists it.
    refs: list[LinkedFileRef]
    #: False when the scan kept no copy of the page, so nothing can be marked.
    saved_copy: bool
    #: Each link, frame, object or embed in the saved copy that reaches the
    #: file, in page order: the elements the scan counted for it.
    places: list[ElementPlaceModel]


def document_on_page(
    conn: sqlite3.Connection, scan_id: int, file_id: int, page_id: int
) -> DocumentOnPage | None:
    """The elements of ``page_id``'s saved copy that reach ``file_id``.

    None unless the file and the page both belong to ``scan_id`` and the
    page reaches the file: one report's file is never looked up through
    another report, and a page that does not link to a file is never
    searched for it.

    The saved copy is read with the scan's own rules
    (:func:`audit.linked_files.discovery.resolve` and the tags
    :func:`~audit.linked_files.discovery.find_links` reads), so an element
    is marked exactly when the scan counted it. A link that appeared only
    after a click is not in the copy and gets no place; the refs say so.
    """
    from selectolax.parser import HTMLParser

    from audit.evaluation import saved_copy
    from audit.extractor.places import Places
    from audit.linked_files.discovery import nodes_reaching

    file_row = conn.execute(
        "SELECT url FROM linked_files WHERE id = ? AND scan_id = ?", (file_id, scan_id)
    ).fetchone()
    if file_row is None:
        return None
    page_row = conn.execute(
        "SELECT url_normalized, title FROM pages WHERE id = ? AND scan_id = ?",
        (page_id, scan_id),
    ).fetchone()
    if page_row is None:
        return None
    file_url = str(file_row[0])
    ref_rows = conn.execute(
        """
        SELECT how, link_text, revealed_by FROM linked_file_refs
         WHERE file_id = ? AND page_id = ? AND scan_id = ?
         ORDER BY how, link_text, id
         LIMIT ?
        """,
        (file_id, page_id, scan_id, MAX_REFS_SHOWN),
    ).fetchall()
    if not ref_rows:
        return None
    refs = [
        LinkedFileRef(
            page_id=page_id,
            page_url=str(page_row[0]),
            page_title=page_row[1],
            how=row[0],
            link_text=str(row[1] or ""),
            revealed_by=row[2],
        )
        for row in ref_rows
    ]
    name = display_name(file_url, refs[0].link_text)

    saved = saved_copy(conn, page_id)
    if saved is None:
        return DocumentOnPage(
            file_id=file_id, page_id=page_id, name=name, refs=refs, saved_copy=False, places=[]
        )
    body, base_url = saved
    places: list[ElementPlaceModel] = []
    try:
        tree = HTMLParser(body)
    except Exception:
        tree = None
    if tree is not None:
        counter = Places(tree)
        for node, tag in nodes_reaching(tree, base_url, file_url):
            place = counter.of(node, tag)
            if place is not None:
                places.append(
                    ElementPlaceModel(selector=place.selector, index=place.index, total=place.total)
                )
            if len(places) >= MAX_PLACES:
                break
    return DocumentOnPage(
        file_id=file_id, page_id=page_id, name=name, refs=refs, saved_copy=True, places=places
    )


class StateLinksModel(BaseModel):
    """A saved page state, and the links to the file a click shows in it."""

    state_key: str
    #: Each link the page hid when it loaded and this state shows, as the
    #: inspector finds it in this state's saved copy.
    places: list[ElementPlaceModel]


class DocumentLinkStates(BaseModel):
    """Which page states of one page show links to a file the page hid at page load.

    The inspector, opened from the document, offers only these states and
    marks only these links (:func:`audit.linked_files.hidden_links.finish_states`).
    """

    file_id: int
    page_id: int
    #: False when page load could not be checked; the inspector then offers
    #: every state, as it did before.
    checked: bool
    states: list[StateLinksModel]
    #: Links hidden at page load that no saved page state shows.
    never_shown: int
    #: Saved page states that could not be checked.
    unchecked_states: int


class PageHiddenLinksModel(BaseModel):
    """How many of one page's links to the file its saved copy hides."""

    page_id: int
    #: Links to the file in the page's saved copy (the inspector's count).
    links: int
    #: How many are hidden when the page loads; null when the page was not checked.
    hidden: int | None
    #: How many of the hidden ones a screen reader can still read.
    screen_reader: int | None = None
    #: Why they are hidden: keys of ``audit/rules/hidden_at_load.js``
    #: ("display-none", "visibility-hidden", "clipped", ...), each once.
    causes: list[str] = []


class DocumentHiddenLinksResponse(BaseModel):
    """For the pages asked about, which links to one file are hidden.

    Only pages of this report that reach the file are answered
    (:func:`audit.linked_files.hidden_links.hidden_links`).
    """

    scan_id: int
    file_id: int
    pages: list[PageHiddenLinksModel]


#: Pages listed on one document's page. A file linked from more pages than
#: this lists this many, and says how many there are in all.
MAX_DOCUMENT_PAGES = 2000


class DocumentRefWay(BaseModel):
    """One way a page reaches the file: a link, a revealed link, a frame…"""

    how: RefKind
    #: The link's accessible name, or the frame's or embed's title.
    link_text: str
    #: The control a reader presses before the link exists, if any.
    revealed_by: str | None


class DocumentPage(BaseModel):
    """One page of the report the file appears on, and every way it does."""

    page_id: int
    page_url: str
    page_title: str | None
    ways: list[DocumentRefWay]


class ScanDocumentResponse(BaseModel):
    """One file of a report, for its own page in the Documents tab."""

    scan_id: int
    file: LinkedFileRow
    #: Every page the file appears on, in address order, at most
    #: ``MAX_DOCUMENT_PAGES``; ``file.referring_page_count`` is the total.
    pages: list[DocumentPage]


def get_scan_document(
    conn: sqlite3.Connection, scan_id: int, file_id: int
) -> ScanDocumentResponse | None:
    """One file of ``scan_id`` and the pages it appears on; None if not this report's."""
    found = _file_rows(conn, scan_id, limit=1, offset=0, file_id=file_id)
    if not found:
        return None
    rows = conn.execute(
        """
        SELECT r.page_id, p.url_normalized, p.title, r.how, r.link_text, r.revealed_by
          FROM linked_file_refs r
          JOIN pages p ON p.id = r.page_id AND p.scan_id = r.scan_id
         WHERE r.scan_id = ? AND r.file_id = ?
           AND r.page_id IN (
               SELECT DISTINCT r2.page_id FROM linked_file_refs r2
                 JOIN pages p2 ON p2.id = r2.page_id AND p2.scan_id = r2.scan_id
                WHERE r2.scan_id = ? AND r2.file_id = ?
                ORDER BY p2.url_normalized COLLATE NOCASE, r2.page_id
                LIMIT ?
           )
         ORDER BY p.url_normalized COLLATE NOCASE, r.page_id, r.how, r.link_text, r.id
        """,
        (scan_id, file_id, scan_id, file_id, MAX_DOCUMENT_PAGES),
    ).fetchall()
    pages: list[DocumentPage] = []
    for row in rows:
        way = DocumentRefWay(how=row[3], link_text=str(row[4] or ""), revealed_by=row[5])
        if pages and pages[-1].page_id == int(row[0]):
            pages[-1].ways.append(way)
        else:
            pages.append(
                DocumentPage(
                    page_id=int(row[0]), page_url=str(row[1]), page_title=row[2], ways=[way]
                )
            )
    return ScanDocumentResponse(scan_id=scan_id, file=found[0], pages=pages)
