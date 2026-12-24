"""Record a crawl's linked files as it runs, and check each one as it is found.

Since 2026-11-17 "PDF" below stands for every file Axcess checks: PDFs,
Word (.docx) and PowerPoint (.pptx) files, and Google Docs and Slides
(downloaded as the .docx or .pptx Google exports). The bytes decide which
check reads a file (``office_check.sniff``), not its address.

One :class:`LinkedFileTracker` per crawl. The orchestrator calls it at three
points, and nothing else in the crawl changes:

``record_page``
    For every HTML page that loaded: each link, frame, object and embed in
    its saved HTML, plus the links the interaction probe saw appear after a
    click. An address that names a file by itself (``formats.classify_url``)
    is recorded with the page as a reference.
``record_response``
    For every address the crawler itself fetched: if the server answered
    with a file's Content-Type, the address is a linked file even though
    nothing in it said so. The pages that linked to it earlier were held in
    memory (``_candidates``) and become its references now. If it is a PDF
    the crawler fetched without a browser, the PDF is checked from that same
    response, so the site is not asked for it twice.
``queue_page``
    Right after ``record_page``: every PDF that page reaches and that is not
    checked yet is queued to be downloaded once and checked, in the
    background. The page does not wait: its worker goes on to the next page
    while the downloads (``DOWNLOAD_CONCURRENCY`` at a time) work through
    the PDFs of the pages before it, so a page with many new PDFs never
    holds up the crawl (the developer's request, 2026-11-14). That covers
    every PDF a page reaches: on the site or on another host (Google Drive,
    Box, a partner's site), by a link, a link that appears after a click, or
    a frame, object or embed. The crawl does not fetch a link whose address
    names a document (``_enqueue_children`` in the orchestrator), so the site
    is asked for each PDF once, here. A PDF linked from many pages is
    downloaded with the first of them; the others find it checked. One file
    per address, robots.txt and the crawl's rate limit honoured, links from
    the file never followed.
``check_pending``
    After the last page: first the queued downloads still running
    (``drain``), then anything still waiting, such as a file found by its
    Content-Type after its pages were recorded. A stop cancels
    the queued downloads (``cancel_background``).

Downloading during the crawl, not after it (2026-11-14): measured on
hr.umich.edu with a 50-page cap, PDFs left to a pass after the last page
added 55 s, all of it the site's rate limit (2 requests a second), while
the rate limit had room to spare during the page crawl. In the background
the downloads use that room.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import hashlib
import sqlite3
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Protocol

import httpx

from audit import check_log
from audit.crawler import url_policy
from audit.db import linked_files as store
from audit.db.schema import write_batch
from audit.linked_files import formats
from audit.linked_files.discovery import FoundLink, find_links, resolve
from audit.linked_files.fetch import MAX_FILE_BYTES, FetchedFile, FileFetcher, fetch_file
from audit.linked_files.google import DOWNLOAD_URL as DRIVE_DOWNLOAD_URL
from audit.linked_files.google import (
    ButtonDownload,
    export_address,
    fetch_drive_file,
    fetch_export,
)
from audit.linked_files.office_check import OfficeCheck, check_office, sniff
from audit.linked_files.pdf_check import PdfCheck, check_pdf
from audit.linked_files.thumbnail import first_page_jpegs
from audit.logging import get_logger
from audit.scan_defaults import SCAN_DEFAULTS

if TYPE_CHECKING:
    from audit.analyzer.interaction.base import RevealedLink
    from audit.blob_store import BlobStore
    from audit.crawler.rate_limit import HostLimiter
    from audit.crawler.robots import RobotsChecker
    from audit.crawler.url_policy import HostScope
    from audit.linked_files.google_session import DatesRead

log = get_logger(__name__)


class GoogleFiles(Protocol):
    """A scan's Google sign-in, as the tracker uses it (2026-11-26).

    ``linked_files.google_session.GoogleBrowserSession`` is the real one.
    The crawl hands it to the tracker and closes it when it ends; nothing
    else in the crawl touches it, and none of the page checks' browsers is
    it or shares its context (the developer's rule, 2026-11-26).
    """

    @property
    def active(self) -> bool: ...

    def allow_file(self, url: str) -> bool: ...

    async def fetch_export(self, address: str) -> FetchedFile: ...

    async def fetch_drive(self, url: str) -> FetchedFile: ...

    async def read_dates(self, url: str) -> DatesRead: ...

    async def close(self) -> None: ...


@dataclass(frozen=True)
class _Downloads:
    """How the tracker downloads a PDF: the crawl's client, limits and rules."""

    client: httpx.AsyncClient
    limiter: HostLimiter
    robots: RobotsChecker
    ignore_robots: bool
    blocked_url_patterns: tuple[str, ...]
    excluded_scopes: tuple[str, ...]
    # Where first-page pictures go; None draws none (the scan chose not to
    # store rendered pages, and a picture of a document is the same kind of
    # stored copy).
    thumbnails: BlobStore | None = None
    # A sign-in scan's download, through the signed-in browser
    # (``SignedInFileFetcher``); None downloads with ``client``.
    fetch: FileFetcher | None = None
    # A Drive file's fallback: press its download button in a browser
    # (``google.download_with_button``); None leaves the fallback out.
    drive_button: ButtonDownload | None = None
    # The scan's Google sign-in (``GoogleFiles``), in a public or a sign-in
    # scan; None downloads Google files as before: with ``client`` in a
    # public scan, with ``fetch`` in a sign-in scan.
    google: GoogleFiles | None = None
    # The scan's ``ConnectionWatch.wait_if_lost``: after a download that got
    # no answer, True once the lost connection is back, so the file is
    # downloaded again; None records the failure at once, as before.
    wait_if_lost: Callable[[], Awaitable[bool]] | None = None


#: Download outcomes that got no answer from a server, the ones a lost
#: connection gives (``_lost_connection``).
_NO_ANSWER = frozenset({"broken_link", "timed_out"})

#: Documents downloaded per scan when the scan does not say: New scan's
#: default for "Maximum documents to download" (``max_documents``), which a
#: person can change or turn off with "Download every document it finds"
#: (2026-12-18, the developer's request). The ones the crawler fetched
#: itself are checked from its response and do not count.
DEFAULT_MAX_DOWNLOADS: int = SCAN_DEFAULTS["max_documents"]
#: Downloads at once when the scan does not say. A scan passes its own
#: number of workers (the developer's choice, 2026-11-30), so the document
#: check keeps up with the pages that find the files. Each host is still
#: limited by the crawl's own limiter (requests per second, per host).
DOWNLOAD_CONCURRENCY = 4
#: Longest the checks may take on one PDF. pypdf is pure Python, so a hostile
#: file can be slow; past this the file is "timed out" and the crawl moves on.
CHECK_TIMEOUT_S = 20.0
#: Longest the app waits for a first-page picture. PDFium is fast on a
#: normal page; past this the file simply has no picture.
THUMBNAIL_TIMEOUT_S = 10.0
#: References held in memory while waiting to learn whether an address is a
#: file (see the module docstring), across the whole crawl.
MAX_HELD_REFS = 100_000


class LinkedFileTracker:
    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        scan_id: int,
        scope: HostScope,
        allow_subdomains: bool,
        protected: bool = False,
        concurrency: int = DOWNLOAD_CONCURRENCY,
        max_downloads: int | None = DEFAULT_MAX_DOWNLOADS,
    ) -> None:
        self._conn = conn
        #: The most documents this scan downloads; None downloads every one.
        self._max_downloads = max_downloads
        #: A sign-in scan: the log leaves out file addresses (check_log).
        self._protected = protected
        #: Files whose "could not check" reason is already in the log, so a
        #: file linked from many pages is logged once.
        self._logged: set[int] = set()
        self._scan_id = scan_id
        self._scope = scope
        self._site = replace(scope, path_prefix="/")
        self._allow_subdomains = allow_subdomains
        self._by_content_type = store.content_type_files(conn, scan_id)
        self._candidates: dict[str, list[tuple[int, FoundLink]]] = {}
        self._held = 0
        self._downloads: _Downloads | None = None
        # Shared by check_page and check_pending: the download cap counts
        # across the whole scan, and a file being checked for one page is
        # awaited, not downloaded again, by another.
        self._started = 0
        self._semaphore = asyncio.Semaphore(max(1, concurrency))
        self._in_flight: dict[int, asyncio.Task[None]] = {}
        # One task per page whose PDFs are being checked; see queue_page.
        self._background: set[asyncio.Task[None]] = set()
        # PDFs being read now, by SHA-256, so a copy waits for the first read.
        self._reading: dict[str, asyncio.Future[None]] = {}

    def attach_downloads(
        self,
        *,
        client: httpx.AsyncClient,
        limiter: HostLimiter,
        robots: RobotsChecker,
        ignore_robots: bool,
        blocked_url_patterns: Sequence[str],
        excluded_scopes: Sequence[str],
        thumbnails: BlobStore | None = None,
        fetch: FileFetcher | None = None,
        drive_button: ButtonDownload | None = None,
        google: GoogleFiles | None = None,
        wait_if_lost: Callable[[], Awaitable[bool]] | None = None,
    ) -> None:
        """What ``check_page`` downloads with: the crawl's own client and limits.

        ``fetch`` replaces the download itself (a sign-in scan's signed-in
        browser); the rate limit, robots.txt and the scan-wide cap still apply.
        ``google`` downloads Google Docs, Slides and Drive files through the
        person's Google sign-in and reads each Google file's dates after the
        checks (``check_pending``). In a sign-in scan it sits beside ``fetch``
        (2026-11-26): Google files go through ``google``, every other file
        through ``fetch`` as before, and ``client`` downloads nothing.
        ``wait_if_lost`` holds a download that got no answer while the scan's
        connection is lost, and downloads it again once it is back
        (``audit.crawler.connection``).
        """
        self._downloads = _Downloads(
            client=client,
            limiter=limiter,
            robots=robots,
            ignore_robots=ignore_robots,
            blocked_url_patterns=tuple(blocked_url_patterns),
            excluded_scopes=tuple(excluded_scopes),
            thumbnails=thumbnails,
            fetch=fetch,
            drive_button=drive_button,
            google=google,
            wait_if_lost=wait_if_lost,
        )

    # -- while the crawl runs ---------------------------------------------

    def record_page(
        self,
        *,
        page_id: int,
        base_url: str,
        body: bytes,
        revealed: Sequence[RevealedLink] = (),
    ) -> None:
        """Record every file this page reaches. Never raises into the crawl."""
        try:
            found = find_links(body, base_url)
            in_html = {link.url for link in found}
            for item in revealed:
                url = resolve(base_url, item.url)
                # A link already in the saved page is an ordinary link; the
                # click only showed something that was there all along.
                if url is None or url in in_html:
                    continue
                found.append(
                    FoundLink(
                        url=url, how="revealed_link", text=item.name, revealed_by=item.revealed_by
                    )
                )
            with write_batch(self._conn, immediate=True):  # it reads, then writes
                for link in found:
                    self._record_link(page_id, link)
        except (sqlite3.Error, ValueError) as exc:
            log.warning("linked_files.page_failed", page_id=page_id, error_type=type(exc).__name__)

    def _record_link(self, page_id: int, link: FoundLink) -> None:
        file_type = formats.classify_url(link.url)
        if file_type is not None:
            file_id = self._upsert(link.url, file_type, formats.found_by_for_url(link.url))
        else:
            known = self._by_content_type.get(link.url)
            if known is None:
                self._hold(page_id, link)
                return
            file_id = known
        self._add_ref(file_id, page_id, link)

    def _hold(self, page_id: int, link: FoundLink) -> None:
        # Only addresses the crawler may fetch can turn out to be files by
        # Content-Type; anything else would wait here for nothing.
        if not url_policy.is_in_scope(
            link.url, self._scope, allow_subdomains=self._allow_subdomains
        ):
            return
        if self._held >= MAX_HELD_REFS:
            return
        self._candidates.setdefault(link.url, []).append((page_id, link))
        self._held += 1

    def _upsert(self, url: str, file_type: formats.FileType, found_by: formats.FoundBy) -> int:
        off_site = not url_policy.is_in_scope(
            url, self._site, allow_subdomains=self._allow_subdomains
        )
        file_id = store.upsert_file(
            self._conn,
            scan_id=self._scan_id,
            url=url,
            file_type=file_type,
            found_by=found_by,
            off_site=off_site,
        )
        if file_id not in self._logged:
            status, reason = formats.initial_status(file_type)
            if status == "could_not_check" and reason is not None:
                self._log_not_checked(file_id, url, store.CheckResult(status, reason))
        return file_id

    def _add_ref(self, file_id: int, page_id: int, link: FoundLink) -> None:
        store.add_ref(
            self._conn,
            scan_id=self._scan_id,
            file_id=file_id,
            page_id=page_id,
            how=link.how,
            link_text=link.text,
            revealed_by=link.revealed_by,
        )

    async def record_response(
        self,
        *,
        url: str,
        status_code: int,
        content_type: str,
        body: bytes,
        complete: bool,
    ) -> None:
        """The crawler fetched ``url`` itself; record it if it is a file.

        ``complete`` says ``body`` is the server's own bytes, whole: a
        response fetched without a browser and not cut at the crawler's body
        limit. Only then is a PDF checked from it; otherwise it waits for
        ``check_pending`` to download it.
        """
        try:
            by_url = formats.classify_url(url)
            by_type = formats.classify_content_type(content_type)
            file_type = by_url or by_type
            if file_type is None:
                return
            found_by = formats.found_by_for_url(url) if by_url else "content_type"
            with write_batch(self._conn, immediate=True):  # it reads, then writes
                file_id = self._upsert(url, file_type, found_by)
                if found_by == "content_type":
                    self._by_content_type[url] = file_id
                    for page_id, link in self._candidates.pop(url, []):
                        self._held -= 1
                        self._add_ref(file_id, page_id, link)
            if store.file_status(self._conn, scan_id=self._scan_id, file_id=file_id) != "pending":
                return
            if status_code >= 400:
                self._store(
                    file_id,
                    store.CheckResult(
                        "could_not_check",
                        "http_error",
                        http_status=status_code,
                        content_type=content_type,
                    ),
                )
                return
            if not complete:
                return
            # The crawler's fetcher cuts a body at the same limit, so a body
            # that reached it was cut: the file is too large to check.
            if len(body) >= MAX_FILE_BYTES:
                fetched = FetchedFile("too_large", status_code, content_type)
            else:
                fetched = FetchedFile("ok", status_code, content_type, body)
            await self._check_fetched(file_id, fetched)
        except (sqlite3.Error, ValueError) as exc:
            log.warning("linked_files.response_failed", error_type=type(exc).__name__)

    # -- after the last page ----------------------------------------------

    def queue_page(self, page_id: int, done: Callable[[bool], None] | None = None) -> None:
        """Start checking the PDFs ``page_id`` reaches that are not checked yet.

        Returns at once: the checks run in the background, and ``done`` is
        called with True when they end (False if they fail or are stopped),
        for the progress page's "Document check". Never raises; before
        ``attach_downloads`` it only calls ``done``.
        """
        downloads = self._downloads
        try:
            pending = (
                store.pending_files_for_page(self._conn, self._scan_id, page_id)
                if downloads is not None
                else []
            )
        except sqlite3.Error as exc:
            log.warning("linked_files.page_check_failed", error_type=type(exc).__name__)
            if done is not None:
                done(False)
            return
        if not pending or downloads is None:
            if done is not None:
                done(True)
            return

        async def run() -> None:
            ok = False
            try:
                await self._check_all(pending, downloads)
                ok = True
            finally:
                if done is not None:
                    done(ok)

        task = asyncio.ensure_future(run())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def drain(self) -> None:
        """Wait for every page's queued PDF checks (after the last page)."""
        while self._background:
            await asyncio.gather(*list(self._background), return_exceptions=True)

    async def cancel_background(self) -> None:
        """Stop the queued PDF checks and wait for them to end: the scan was stopped or failed."""
        tasks = list(self._background) + list(self._in_flight.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def check_pending(
        self,
        *,
        client: httpx.AsyncClient,
        limiter: HostLimiter,
        robots: RobotsChecker,
        ignore_robots: bool,
        blocked_url_patterns: Sequence[str],
        excluded_scopes: Sequence[str],
    ) -> None:
        """Wait for the queued checks, then download and check every PDF still waiting.

        Bounded; never raises."""
        downloads = self._downloads or _Downloads(
            client=client,
            limiter=limiter,
            robots=robots,
            ignore_robots=ignore_robots,
            blocked_url_patterns=tuple(blocked_url_patterns),
            excluded_scopes=tuple(excluded_scopes),
        )
        try:
            await self.drain()
            pending = store.pending_files(self._conn, self._scan_id)
            if pending:
                log.info("linked_files.checking", files=len(pending))
            await self._check_all(pending, downloads)
            # After every download, so a file the export already dated is
            # not opened again, and before anything is closed as not checked.
            # In public and sign-in scans alike (2026-11-26).
            if downloads.google is not None:
                await self._read_google_dates(downloads, downloads.google)
        finally:
            # A stop or a fault leaves nothing silently pending: the report
            # says the scan stopped before the file was checked.
            unchecked = store.mark_unchecked(self._conn, self._scan_id)
            if unchecked:
                check_log.not_run(
                    "documents",
                    scope="scan",
                    reason=_REASON_LOG_TEXT["not_checked"],
                    files=unchecked,
                )

    async def _check_all(self, pending: Sequence[tuple[int, str]], downloads: _Downloads) -> None:
        tasks: list[asyncio.Task[None]] = []
        for file_id, url in pending:
            task = self._in_flight.get(file_id)
            if task is None:
                task = asyncio.ensure_future(self._check_one(file_id, url, downloads))
                self._in_flight[file_id] = task
                task.add_done_callback(functools.partial(self._done, file_id))
            tasks.append(task)
        if not tasks:
            return
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, asyncio.CancelledError):
                raise result
            # Every failure is logged with what it said, not only its type:
            # a file whose check failed stays "not checked", and the log is
            # the only place the reason is kept. Only the type was logged
            # for a database error until 2026-11-17, which hid a missing
            # column for a whole scan (migration 0043).
            if isinstance(result, BaseException):
                log.warning(
                    "linked_files.check_failed",
                    error_type=type(result).__name__,
                    error=str(result)[:300],
                )

    def _done(self, file_id: int, _task: asyncio.Task[None]) -> None:
        self._in_flight.pop(file_id, None)

    async def _check_one(self, file_id: int, url: str, downloads: _Downloads) -> None:
        if self._max_downloads is not None and self._started >= self._max_downloads:
            self._store(file_id, store.CheckResult("could_not_check", "limit"))
            return
        if url_policy.is_blocked(url, downloads.blocked_url_patterns) or url_policy.is_excluded(
            url, downloads.excluded_scopes
        ):
            self._store(file_id, store.CheckResult("could_not_check", "blocked"))
            return
        # A Google Drive file, in a public scan: Google's download address,
        # not the link (google.fetch_drive_file). robots.txt is asked about
        # that address, the one actually downloaded from. Google's says
        # "Disallow: /" there (2026-11-16), so a scan that follows robots.txt
        # lists Drive files as not checked, and one set to ignore it
        # downloads them (the developer's decision, 2026-11-16). A sign-in
        # scan without a Google sign-in keeps its own fetcher, which
        # downloads from any public site, other sites included (2026-11-30).
        # A Google Doc or Slides deck: the Word or PowerPoint file Google
        # exports (google.export_address), and robots.txt is asked about
        # that address; Google's allows /document and /presentation
        # (2026-11-16). One with no export address (a copy published to the
        # web) is not a file Axcess can download.
        file_type = formats.classify_url(url)
        export = None
        if file_type in {"google_doc", "google_slides"}:
            export = export_address(url)
            if export is None:
                self._store(file_id, store.CheckResult("could_not_check", "google_file"))
                return
        self._started += 1
        # A scan signed in to Google (2026-11-26; public scans, then sign-in
        # scans too): a Doc, Slides deck or Drive file is downloaded through
        # that sign-in instead, from the same address and under the same
        # robots.txt answer as a public scan's. Every other file goes as
        # before: ``client`` in a public scan, the site's own signed-in
        # fetcher (``fetch``) in a sign-in scan. Once the sign-in is lost
        # (``active`` false), Google files go as before too. The Google
        # session paces itself, one download at a time, so it does not hold
        # one of the shared download slots while it waits.
        google = downloads.google
        via_google = (
            google is not None
            and google.active
            and (file_type == "google_drive" or export is not None)
        )
        drive = file_type == "google_drive" and (downloads.fetch is None or via_google)
        target = DRIVE_DOWNLOAD_URL if drive else export or url
        gate: contextlib.AbstractAsyncContextManager[object] = (
            contextlib.nullcontext() if via_google else self._semaphore
        )
        async with gate:
            # Again from robots.txt when the connection was lost and is back:
            # a robots.txt asked for while it was down failed, which allows
            # everything, and is read again now (RobotsChecker.forget_failed).
            while True:
                if not downloads.ignore_robots and not await downloads.robots.allowed(target):
                    self._store(file_id, store.CheckResult("could_not_check", "robots"))
                    return
                async with downloads.limiter.throttle(target):
                    if via_google and google is not None and google.active:
                        fetched = await (
                            google.fetch_drive(url) if drive else google.fetch_export(target)
                        )
                    elif downloads.fetch is not None:
                        # A sign-in scan: the site's signed-in browser, never
                        # an anonymous request, also for a Google file whose
                        # Google sign-in was lost (a Drive file by its link,
                        # as before).
                        fetched = await downloads.fetch(
                            url if file_type == "google_drive" else target
                        )
                    elif drive:
                        fetched = await fetch_drive_file(
                            downloads.client, url, button=downloads.drive_button
                        )
                    elif export is not None:
                        fetched = await fetch_export(downloads.client, export)
                    else:
                        fetched = await fetch_file(downloads.client, url)
                if not await self._lost_connection(fetched, downloads):
                    break
            await self._check_fetched(file_id, fetched)

    @staticmethod
    async def _lost_connection(fetched: FetchedFile, downloads: _Downloads) -> bool:
        """True, once the connection is back, when ``fetched`` got no answer
        because the scan's connection was lost: the caller downloads again.

        Only a download with no HTTP status is checked against the site (a
        broken link, a timeout). An HTTP error came back from the server,
        so it is the file's own. Before 2026-12-11 a PDF a page was still
        downloading when the Wi-Fi dropped stayed "could not check" for good.
        """
        if downloads.wait_if_lost is None or fetched.outcome not in _NO_ANSWER:
            return False
        return await downloads.wait_if_lost()

    async def _read_google_dates(self, downloads: _Downloads, google: GoogleFiles) -> None:
        """Read each Google Doc, Sheet and Slides file's dates from Google's screen.

        Only files with no date at all; the days Google's File > Details
        shows go in only where the file gave none (``store.set_file_dates``).
        One read per Google file ID, however many addresses link to it, and
        each page address asked of robots.txt like any download. At most
        ``MAX_DATE_FILES`` per scan. Logs counts only, never an address.
        """
        from audit.linked_files.google_session import (
            MAX_DATE_FILES,
            file_page_url,
            google_file_key,
        )

        by_id: dict[str, tuple[str, list[int]]] = {}
        for file_id, url in store.google_files_without_dates(self._conn, self._scan_id):
            key = google_file_key(url)
            if key is None:
                continue
            kind, google_id = key
            if google_id in by_id:
                by_id[google_id][1].append(file_id)
            else:
                by_id[google_id] = (file_page_url(kind, google_id), [file_id])
        if not by_id:
            return
        opened = found = no_date = robots = 0
        for page_url, file_ids in list(by_id.values())[:MAX_DATE_FILES]:
            if not google.active:
                break
            if not downloads.ignore_robots and not await downloads.robots.allowed(page_url):
                robots += 1
                continue
            google.allow_file(page_url)
            async with downloads.limiter.throttle(page_url):
                read = await google.read_dates(page_url)
            if read.outcome == "lost":
                break
            if read.outcome != "dates":
                no_date += 1
                continue
            opened += 1
            if not read.dates.found:
                no_date += 1
                continue
            found += 1
            with write_batch(self._conn):
                for file_id in file_ids:
                    store.set_file_dates(
                        self._conn,
                        scan_id=self._scan_id,
                        file_id=file_id,
                        created=read.dates.created,
                        modified=read.dates.modified,
                    )
        log.info(
            "linked_files.google_dates",
            files=len(by_id),
            opened=opened,
            dated=found,
            no_date=no_date,
            robots=robots,
            capped=max(0, len(by_id) - MAX_DATE_FILES),
        )
        if opened and not found:
            log.warning(
                "linked_files.google_dates_none_found",
                opened=opened,
                message=(
                    "No dates found in Google's File, Details for any file opened. "
                    "Google's screen may have changed."
                ),
            )

    # -- shared -----------------------------------------------------------

    async def _check_fetched(self, file_id: int, fetched: FetchedFile) -> None:
        if fetched.outcome != "ok":
            self._store(
                file_id,
                store.CheckResult(
                    "could_not_check",
                    _FETCH_REASON[fetched.outcome],
                    http_status=fetched.http_status,
                    content_type=fetched.content_type,
                ),
            )
            return
        body = fetched.body
        digest = hashlib.sha256(body).hexdigest()
        downloaded = store.CheckResult(
            "could_not_check",
            "not_a_pdf",
            http_status=fetched.http_status,
            content_type=fetched.content_type,
            byte_size=len(body),
            sha256=digest,
        )
        # The bytes decide which check reads the file, not the address: a
        # Drive file can be any type, and a link named .docx can lead to a
        # PDF or to a web page.
        kind = sniff(body)
        if kind in _NOT_READ:
            self._store(file_id, replace(downloaded, reason=_NOT_READ[kind]))
            return
        # The same bytes at another address, already checked: the same
        # result, without reading the file again. The link stays the file's
        # identity (one row per address); the hash only spots copies, which
        # the Documents tab then marks "Same file as …". The download still
        # happened: a hash needs the bytes.
        # A copy being read right now (its download finished first, at
        # another address): wait for that read, then reuse its result, so
        # the bytes are read once even when two copies arrive together.
        other = self._reading.get(digest)
        if other is not None:
            with contextlib.suppress(Exception):
                await asyncio.shield(other)
        copy = store.checked_copy(self._conn, scan_id=self._scan_id, sha256=digest, file_id=file_id)
        if copy is not None:
            self._store(
                file_id,
                replace(
                    downloaded,
                    status=copy.status,
                    reason=None,
                    failed_checks=copy.failed_checks,
                    checks_run=copy.checks_run,
                    is_form=copy.is_form,
                    page_count=copy.page_count,
                    thumbnail_hash=copy.thumbnail_hash,
                    thumbnail_small_hash=copy.thumbnail_small_hash,
                    checked_as=copy.checked_as,
                    file_created_at=copy.file_created_at,
                    file_modified_at=copy.file_modified_at,
                ),
            )
            return
        mine: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._reading[digest] = mine
        try:
            if kind == "pdf":
                await self._check_pdf(file_id, body, downloaded)
            elif kind in ("docx", "pptx"):
                await self._check_office(file_id, body, kind, downloaded)
        finally:
            if self._reading.get(digest) is mine:
                del self._reading[digest]
            if not mine.done():
                mine.set_result(None)

    async def _check_pdf(self, file_id: int, body: bytes, downloaded: store.CheckResult) -> None:
        try:
            result: PdfCheck = await asyncio.wait_for(
                asyncio.to_thread(check_pdf, body), timeout=CHECK_TIMEOUT_S
            )
        except TimeoutError:
            self._store(file_id, replace(downloaded, reason="timed_out"))
            return
        if result.outcome != "checked":
            self._store(file_id, replace(downloaded, reason=_CHECK_REASON[result.outcome]))
            return
        large, small = await self._thumbnails(body)
        self._store(
            file_id,
            replace(
                downloaded,
                # Every PDF check proves a barrier on its own (pdf_check.py).
                status="mostly_sure" if result.failed else "not_sure",
                reason=None,
                failed_checks=result.failed,
                checks_run=result.checks_run,
                is_form=result.is_form,
                page_count=result.page_count,
                thumbnail_hash=large,
                thumbnail_small_hash=small,
                checked_as="pdf",
                file_created_at=result.dates.created,
                file_modified_at=result.dates.modified,
            ),
        )

    async def _check_office(
        self,
        file_id: int,
        body: bytes,
        kind: formats.CheckedAs,
        downloaded: store.CheckResult,
    ) -> None:
        """A Word or PowerPoint file: ``office_check``. No first-page picture:
        Axcess has nothing that draws one."""
        try:
            result: OfficeCheck = await asyncio.wait_for(
                asyncio.to_thread(check_office, body, kind), timeout=CHECK_TIMEOUT_S
            )
        except TimeoutError:
            self._store(file_id, replace(downloaded, reason="timed_out"))
            return
        if result.outcome != "checked":
            self._store(file_id, replace(downloaded, reason="damaged"))
            return
        self._store(
            file_id,
            replace(
                downloaded,
                status=result.status,
                reason=None,
                failed_checks=result.failed,
                page_count=result.page_count,
                checked_as=kind,
                file_created_at=result.dates.created,
                file_modified_at=result.dates.modified,
            ),
        )

    async def _thumbnails(self, body: bytes) -> tuple[str | None, str | None]:
        """Draw and keep the first page of a PDF the check could read.

        Before its result is stored, so a copy that waits for this read
        (``_reading``) finds the pictures with the result and reuses them.
        The (large, small) hashes; (None, None) when there is no picture.
        """
        blobs = self._downloads.thumbnails if self._downloads else None
        if blobs is None:
            return None, None
        try:
            pictures = await asyncio.wait_for(
                asyncio.to_thread(first_page_jpegs, body), timeout=THUMBNAIL_TIMEOUT_S
            )
        except TimeoutError:
            return None, None
        if pictures is None:
            return None, None
        try:
            large, _ = await asyncio.to_thread(blobs.store, pictures.large, "image/jpeg")
            small, _ = await asyncio.to_thread(blobs.store, pictures.small, "image/jpeg")
        except OSError as exc:
            log.warning("linked_files.thumbnail_not_saved", error_type=type(exc).__name__)
            return None, None
        return large, small

    def _store(self, file_id: int, result: store.CheckResult) -> None:
        store.set_result(self._conn, scan_id=self._scan_id, file_id=file_id, result=result)
        if result.status == "could_not_check" and file_id not in self._logged:
            self._log_not_checked(file_id, None, result)

    def _log_not_checked(self, file_id: int, url: str | None, result: store.CheckResult) -> None:
        """Log why one file could not be checked, once per file.

        The report's Documents tab shows the same reason in its own words
        (``linkedFileReasonText``). What the site or the file caused is a
        warning; what Axcess does by design (a type it does not check, the
        download cap, robots.txt) is ``info``.
        """
        self._logged.add(file_id)
        reason = result.reason or "not_checked"
        if url is None:
            row = self._conn.execute(
                "SELECT url FROM linked_files WHERE id = ?", (file_id,)
            ).fetchone()
            url = str(row[0]) if row else None
        check_log.not_run(
            "documents",
            scope="file",
            url=url,
            protected=self._protected,
            chosen=reason in _BY_DESIGN,
            reason=_reason_log_text(reason, result.http_status),
            reason_code=reason,
        )


#: Bytes no check reads, and the reason each gets. ``not_a_pdf`` is any
#: answer that is not a file Axcess checks (a web page, an image); the
#: report words it by the type the link named (``linkedFileReasonText``).
_NOT_READ: dict[str, formats.Reason] = {
    # An Excel file, here or kept in Drive: identified, checked once Axcess
    # checks that format.
    "office_other": "type_not_checked_yet",
    "encrypted": "password",
    "old_office": "old_format",
    "unknown": "not_a_pdf",
}


#: Why a file could not be checked, for the log (``check.not_run``). The
#: report words each one for its readers (``linkedFileReasonText``).
_REASON_LOG_TEXT: dict[str, str] = {
    "type_not_checked_yet": "Axcess does not check this file type yet.",
    "old_format": "An old Office format, which Axcess does not check.",
    "google_file": (
        "Axcess cannot download this Google file (a Google Sheet, or a copy published to the web)."
    ),
    "broken_link": "The address could not be reached.",
    "http_error": "The site answered with an error.",
    "password": "The file needs a password to open.",
    "too_large": (
        f"The file is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB, the most Axcess downloads."
    ),
    "timed_out": "The download took too long.",
    "not_a_pdf": (
        "The link did not lead to a file Axcess checks (the site sent a web page or other content)."
    ),
    "damaged": "The file is damaged and could not be read.",
    "robots": "The site's robots.txt does not allow downloading it.",
    "blocked": (
        "The address is excluded from this scan, or it is one the scan may not load "
        "(a private network address, or an unsafe redirect in a sign-in scan)."
    ),
    "limit": "The scan already downloaded as many documents as it was set to.",
    "not_checked": "The scan stopped before these documents were checked.",
}

#: Reasons Axcess chose by design, logged as ``info`` rather than a warning.
_BY_DESIGN = frozenset({"type_not_checked_yet", "old_format", "google_file", "robots", "limit"})


def _reason_log_text(reason: str, http_status: int | None) -> str:
    if reason == "http_error" and http_status in {401, 403}:
        return f"The file needs a sign-in (HTTP {http_status})."
    if reason == "http_error" and http_status is not None:
        return f"The site answered with an error (HTTP {http_status})."
    return _REASON_LOG_TEXT.get(reason, f"Could not check it ({reason}).")


_FETCH_REASON: dict[str, formats.Reason] = {
    "http_error": "http_error",
    "broken_link": "broken_link",
    "too_large": "too_large",
    "timed_out": "timed_out",
    # Refused by the scan's address rules: a private or loopback address
    # (``ScanAddressRule`` in a public scan), or an unsafe redirect too in a
    # sign-in scan.
    "blocked": "blocked",
}
_CHECK_REASON: dict[str, formats.Reason] = {
    "password": "password",
    "not_a_pdf": "not_a_pdf",
    "damaged": "damaged",
}
