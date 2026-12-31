"""Which links to a document a page's saved copy hides when it loads.

The Documents tab's page table says, beside a page's links to a file, when
those links are hidden on the page: most often a document linked from a
closed site-wide menu, which shows the link only after someone opens it.
The page inspector already says so for the link it is on ("No box. It was
hidden in this saved copy (display: none)."); this gives the table the same
answer without opening the inspector.

How. Nothing about a link's visibility is stored by the scan, and CSS decides
it, so the saved copy is drawn again in a local browser:

* The saved page (``pages.rendered_html``) with the CSS the scan saved for it
  (:func:`audit.web.page_inspector.saved_styles_css`) in place of the page's
  own stylesheets, as the inspector shows it.
* Every network request blocked and the page's scripts off, so no site is
  contacted and nothing the page runs can change the answer. Fonts and
  images do not load; they cannot change ``display``.
* At the scan's own window size (1440 by 900), so a menu that is hidden only
  on a phone is judged as the scan saw it.
* The links counted are the ones the inspector marks
  (:func:`audit.linked_files.discovery.elements_reaching`), and each is
  judged by the one rule for "hidden" that the inspector runs too,
  ``audit/rules/hidden_at_load.js``: hidden when a person cannot see it on
  the page as it loaded, whatever the cause (``display: none``,
  ``visibility: hidden``, a closed ``<details>``, clipped by ``overflow:
  hidden``, off the screen, ``opacity: 0``, 1 pixel or smaller), and
  whether a screen reader can still read it. The file is read here and run
  as it is, so the two cannot drift apart.

Each page is drawn once for every file it links to, and the answers are kept
in memory for as long as the server runs (an answer for one saved copy never
changes). Nothing is written to the database.

When. Opening a report starts :func:`start_warm`: it draws every page of the
report that links to a file, in address order, as many at a time as the
report's Workers setting, so the table has its answers ready. A table request
for pages not drawn yet draws them itself, waiting at most for one batch of
the warm-up. Opening another report stops the warm-up of the first; going
back picks up where it stopped, since drawn pages are remembered.

A page is not checked, and the table says nothing, when the scan kept no copy
of it, kept no CSS for it (the page's own stylesheets would have to load from
the live site), the report is login-protected (the inspector refuses those
too), or the browser cannot run. Never a guess.
"""

from __future__ import annotations

import asyncio
import functools
import gzip
import json
import re
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from importlib import resources
from typing import Any

from audit.blob_store import BlobStore
from audit.html_tree import HTMLParser
from audit.linked_files.discovery import elements_reaching
from audit.logging import get_logger

log = get_logger(__name__)

#: Pages one request may ask about: the largest page of a table.
MAX_PAGES_PER_REQUEST = 50
#: Links checked for one file on one page, as many as the inspector marks.
MAX_LINKS_PER_FILE = 50
#: Answers kept in memory, oldest dropped first.
MAX_CACHED = 50_000
#: Time one saved copy may take to draw.
_PAGE_TIMEOUT_MS = 15_000
#: The Workers setting of a report that predates it.
_DEFAULT_WORKERS = 8

_MARK = "data-axcess-doc-link"
# The order the rule checks its causes in (hidden_at_load.js).
_CAUSE_ORDER = (
    "display-none",
    "closed-details",
    "visibility-hidden",
    "clipped",
    "off-screen",
    "transparent",
    "tiny",
)

#: The one rule for "hidden" (see the module docstring), shared with the inspector.
RULE_FILE = "hidden_at_load.js"
# The file's last statement; everything before it runs as a function body.
_EXPORT_LINE = re.compile(r"^export \{[^}]*\};?\s*\Z", re.MULTILINE)


@functools.cache
def measure_script() -> str:
    """The rule file as a function Playwright can run on the drawn copy.

    It takes the mark attribute and returns, for each marked link, its file
    id and the rule's verdict. The file's one ``export { ... }`` line is
    removed; the page's scripts are off, so it cannot be loaded as a module.
    """
    source = (resources.files("audit.rules") / RULE_FILE).read_text(encoding="utf-8")
    body, found = _EXPORT_LINE.subn("", source)
    if found != 1:
        raise RuntimeError(f"{RULE_FILE} must end with one export {{ ... }} line")
    return (
        "(mark) => {\n"
        + body
        + "\nreturn withoutMotion(document, '*', () => "
        + "Array.from(document.querySelectorAll(`[${mark}]`))"
        + ".map((el) => [el.getAttribute(mark), hiddenAtLoad(el)]));\n}"
    )


#: Opens a new database connection; the warm-up closes each one it opens.
ConnectFactory = Callable[[], sqlite3.Connection]


@dataclass(frozen=True)
class PageHiddenLinks:
    """How many of one page's links to a file are hidden in its saved copy."""

    page_id: int
    #: Links to the file in the saved copy (the inspector's count).
    links: int
    #: How many of them are hidden when the page loads; None when the page
    #: could not be checked.
    hidden: int | None
    #: How many of the hidden ones a screen reader can still read.
    screen_reader: int | None = None
    #: The rule's causes for the hidden ones, each once, in the rule's order.
    causes: tuple[str, ...] = ()


@dataclass
class _Tally:
    """One file's links on one drawn page, as the rule judged them."""

    hidden: int = 0
    screen_reader: int = 0
    causes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Report:
    scan_id: int
    #: The report's start time: SQLite can give a deleted report's id to a
    #: new one, and this tells them apart in the memory.
    stamp: str
    workers: int


# Report, its start time, file and page.
_Key = tuple[int, str, int, int]


@dataclass(frozen=True)
class _PageJob:
    """One saved copy to draw, with its links to every file marked."""

    page_id: int
    html: str
    #: Links marked per file id.
    links: dict[int, int]


@dataclass(frozen=True)
class Gathered:
    """What :func:`gather` read for one file: answers known, and copies to draw."""

    report: _Report
    file_id: int
    known: list[PageHiddenLinks]
    jobs: list[_PageJob] = field(default_factory=list)


_cache: OrderedDict[_Key, PageHiddenLinks] = OrderedDict()
# The warm-up and the table's requests read pages in threads of their own.
_cache_lock = threading.Lock()
# One drawing at a time: the warm-up takes it per batch, so a table request
# waits for one batch at most. The machine may also be running a scan.
_lock = asyncio.Lock()
_warm: dict[str, Any] = {"task": None, "report": None}
# Reports whose warm-up reached the end, by id and start time.
_warmed: set[tuple[int, str]] = set()


def prepare(
    body: bytes, base_url: str, files: Mapping[str, int], css: str
) -> tuple[str, dict[int, int]]:
    """The saved copy ready to draw, with its links to ``files`` marked.

    ``files`` maps each file's address to its id; a link is marked with the
    id of the file it reaches. Scripts and ``<noscript>`` are removed (the
    inspector removes ``<noscript>`` too; with scripts off a browser would
    show it), and the page's own stylesheets are replaced by the saved
    ``css``, last in ``<head>`` where the page's own CSS ended. Returns the
    HTML and how many links were marked per file id.
    """
    tree = HTMLParser(body)
    counts: dict[int, int] = {}
    for node, _tag, url in elements_reaching(tree, base_url):
        file_id = files.get(url)
        if file_id is None or counts.get(file_id, 0) >= MAX_LINKS_PER_FILE:
            continue
        node.attrs[_MARK] = str(file_id)
        counts[file_id] = counts.get(file_id, 0) + 1
    return _ready(tree, css), counts


def _ready(tree: HTMLParser, css: str) -> str:
    """The marked copy as HTML to draw: no scripts, the saved CSS in place of the page's."""
    tree.strip_tags(["script", "noscript", "style"])
    for link in tree.css("link"):
        if "stylesheet" in (link.attributes.get("rel") or "").lower().split():
            link.decompose()
    for meta in tree.css("meta"):
        if (meta.attributes.get("http-equiv") or "").lower() == "content-security-policy":
            meta.decompose()
    html = tree.html or ""
    # That writes every doctype as "<!DOCTYPE html>". An older one has a
    # browser lay the page out by older rules, as it did in the scan, so the
    # page's own goes first: a browser reads only the first one.
    doctype = tree.root
    while doctype is not None and doctype.tag != "-doctype":
        doctype = doctype.prev
    if doctype is not None:
        html = (doctype.html_pretty(full_doctype=True) or "") + html
    # ``</style`` inside the CSS would end the element early; in CSS, ``\/``
    # is the same character as ``/``.
    style = "<style>" + css.replace("</style", "<\\/style") + "</style>"
    close = html.lower().find("</head>")
    return html[:close] + style + html[close:] if close != -1 else style + html


def _report(conn: sqlite3.Connection, scan_id: int) -> _Report | None:
    row = conn.execute(
        "SELECT started_at, config_json FROM scans WHERE id = ?", (scan_id,)
    ).fetchone()
    if row is None:
        return None
    try:
        workers = int(json.loads(row[1] or "{}").get("workers") or _DEFAULT_WORKERS)
    except (ValueError, TypeError, AttributeError):
        workers = _DEFAULT_WORKERS
    return _Report(scan_id=scan_id, stamp=str(row[0]), workers=max(1, workers))


def _key(report: _Report, file_id: int, page_id: int) -> _Key:
    return (report.scan_id, report.stamp, file_id, page_id)


def _remember(key: _Key, answer: PageHiddenLinks) -> None:
    with _cache_lock:
        _cache[key] = answer
        _cache.move_to_end(key)
        while len(_cache) > MAX_CACHED:
            _cache.popitem(last=False)


def _remembered(key: _Key) -> PageHiddenLinks | None:
    with _cache_lock:
        answer = _cache.get(key)
        if answer is not None:
            _cache.move_to_end(key)
        return answer


def _page_files(conn: sqlite3.Connection, scan_id: int, page_id: int) -> dict[str, int]:
    """Every file of the report the page reaches, address to id."""
    rows = conn.execute(
        "SELECT DISTINCT f.url, f.id FROM linked_file_refs r "
        "JOIN linked_files f ON f.id = r.file_id AND f.scan_id = r.scan_id "
        "WHERE r.scan_id = ? AND r.page_id = ?",
        (scan_id, page_id),
    ).fetchall()
    return {str(url): int(file_id) for url, file_id in rows}


def _read_page(
    conn: sqlite3.Connection, blob_store: BlobStore, report: _Report, page_id: int
) -> _PageJob | None:
    """The page's saved copy ready to draw, or None when there is nothing to draw.

    Files on the page that cannot be checked (no saved copy or CSS, or no
    link to them in the copy, such as one that appears only after a click)
    are remembered as not checked here, so they are not read again.
    """
    from audit.web.page_inspector import InspectionUnavailableError, saved_styles_css

    files = _page_files(conn, report.scan_id, page_id)
    if not files:
        return None

    def unchecked(file_ids: Sequence[int]) -> None:
        for file_id in file_ids:
            _remember(_key(report, file_id, page_id), PageHiddenLinks(page_id, 0, None))

    row = conn.execute(
        "SELECT rendered_html, final_url, url_normalized FROM pages WHERE id = ? AND scan_id = ?",
        (page_id, report.scan_id),
    ).fetchone()
    if row is None:
        return None
    try:
        if row[0] is None:
            raise OSError("no saved copy")
        # CSS first: a login-protected report is refused here, before the
        # copy is read.
        css, _etag = saved_styles_css(conn, blob_store, scan_id=report.scan_id, page_id=page_id)
        body = gzip.decompress(row[0])
    except (InspectionUnavailableError, OSError, EOFError):
        unchecked(list(files.values()))
        return None
    html, counts = prepare(body, str(row[1] or row[2]), files, css)
    unchecked([file_id for file_id in files.values() if file_id not in counts])
    if not counts:
        return None
    return _PageJob(page_id=page_id, html=html, links=counts)


def gather(
    conn: sqlite3.Connection,
    blob_store: BlobStore,
    scan_id: int,
    file_id: int,
    page_ids: Sequence[int],
) -> Gathered | None:
    """Read what the check needs for one file; None if the file is not this report's.

    The answers already known, and the saved copies still to draw, so the
    database is not held open while a browser draws them (:func:`finish`).
    Only pages of ``scan_id`` that reach ``file_id`` (a row in
    ``linked_file_refs`` for that exact scan, file and page) are answered;
    any other page id is left out, so one report's pages are never read
    through another's file. At most :data:`MAX_PAGES_PER_REQUEST` pages.
    """
    if (
        conn.execute(
            "SELECT 1 FROM linked_files WHERE id = ? AND scan_id = ?", (file_id, scan_id)
        ).fetchone()
        is None
    ):
        return None
    report = _report(conn, scan_id)
    if report is None:
        return None
    known: list[PageHiddenLinks] = []
    jobs: list[_PageJob] = []
    for page_id in dict.fromkeys(page_ids[:MAX_PAGES_PER_REQUEST]):
        key = _key(report, file_id, page_id)
        cached = _remembered(key)
        if cached is not None:
            known.append(cached)
            continue
        reaches = conn.execute(
            "SELECT 1 FROM linked_file_refs WHERE scan_id = ? AND file_id = ? AND page_id = ? "
            "LIMIT 1",
            (scan_id, file_id, page_id),
        ).fetchone()
        if reaches is None:
            continue
        job = _read_page(conn, blob_store, report, page_id)
        if job is not None and file_id in job.links:
            jobs.append(job)
        elif (answer := _remembered(key)) is not None:
            known.append(answer)
    return Gathered(report=report, file_id=file_id, known=known, jobs=jobs)


async def _draw_marks(
    copies: Sequence[tuple[int, str]], workers: int, browser: Any = None
) -> dict[int, list[tuple[str, dict[str, Any]]] | None]:
    """The rule's verdict on every marked link, per copy id; None for a copy
    that could not be drawn.

    ``copies`` are (id, HTML) pairs, drawn ``workers`` at a time (the
    report's Workers setting). Uses ``browser`` when given, else starts one.
    """
    if browser is None:
        from playwright.async_api import async_playwright

        async with async_playwright() as pw:
            own = await pw.chromium.launch(headless=True)
            try:
                return await _draw_marks(copies, workers, own)
            finally:
                await own.close()

    from audit.crawler.js_fetcher import _DEFAULT_VIEWPORT as SCAN_VIEWPORT

    context = await browser.new_context(
        java_script_enabled=False, offline=True, viewport=SCAN_VIEWPORT
    )
    await context.route("**/*", lambda route: route.abort())
    slots = asyncio.Semaphore(max(1, workers))
    script = measure_script()

    async def one(copy_id: int, html: str) -> list[tuple[str, dict[str, Any]]] | None:
        async with slots:
            page = await context.new_page()
            try:
                await page.set_content(html, wait_until="load", timeout=_PAGE_TIMEOUT_MS)
                marks = await page.evaluate(script, _MARK)
            except Exception as exc:  # one copy must not stop the rest
                log.warning("hidden_links.page_failed", copy=copy_id, error=type(exc).__name__)
                return None
            finally:
                await page.close()
        return [
            (str(mark), verdict)
            for mark, verdict in marks
            if isinstance(verdict, dict) and mark is not None
        ]

    try:
        results = await asyncio.gather(*(one(copy_id, html) for copy_id, html in copies))
    finally:
        await context.close()
    return {copy_id: result for (copy_id, _), result in zip(copies, results, strict=True)}


async def _draw(
    jobs: Sequence[_PageJob], workers: int, browser: Any = None
) -> dict[int, dict[int, _Tally] | None]:
    """What the rule found per page and file id; None for a page that could not be drawn."""
    drawn = await _draw_marks([(job.page_id, job.html) for job in jobs], workers, browser)
    out: dict[int, dict[int, _Tally] | None] = {}
    for job in jobs:
        marks = drawn.get(job.page_id)
        if marks is None:
            out[job.page_id] = None
            continue
        tallies = {file_id: _Tally() for file_id in job.links}
        for mark, verdict in marks:
            tally = tallies.get(int(mark)) if mark.isdigit() else None
            if tally is None or verdict.get("hidden") is not True:
                continue
            tally.hidden += 1
            if verdict.get("screenReader") is True:
                tally.screen_reader += 1
            for cause in verdict.get("causes") or []:
                if isinstance(cause, str) and cause not in tally.causes:
                    tally.causes.append(cause)
        out[job.page_id] = tallies
    return out


def _answer(job: _PageJob, file_id: int, tallies: dict[int, _Tally] | None) -> PageHiddenLinks:
    links = job.links.get(file_id, 0)
    if tallies is None:
        return PageHiddenLinks(job.page_id, links, None)
    tally = tallies.get(file_id, _Tally())
    order = list(_CAUSE_ORDER)
    return PageHiddenLinks(
        job.page_id,
        links,
        tally.hidden,
        tally.screen_reader,
        tuple(sorted(tally.causes, key=lambda c: order.index(c) if c in order else len(order))),
    )


def _store(report: _Report, job: _PageJob, tallies: dict[int, _Tally] | None) -> None:
    """Remember a drawn page's answers. A page that failed is not remembered,
    so a later request tries again."""
    if tallies is None:
        return
    for file_id in job.links:
        _remember(_key(report, file_id, job.page_id), _answer(job, file_id, tallies))


async def finish(gathered: Gathered) -> list[PageHiddenLinks]:
    """Draw the copies :func:`gather` read and answer every page it accepted."""
    known = list(gathered.known)
    if not gathered.jobs:
        return known
    async with _lock:
        try:
            counts = await _draw(gathered.jobs, gathered.report.workers)
        except Exception as exc:  # no browser: the table simply shows no labels
            log.warning("hidden_links.browser_failed", error=type(exc).__name__)
            counts = {}
    for job in gathered.jobs:
        result = counts.get(job.page_id)
        _store(gathered.report, job, result)
        known.append(_answer(job, gathered.file_id, result))
    return known


def _pages_to_warm(conn: sqlite3.Connection, report: _Report) -> list[int]:
    """Every page of the report that links to a file, by address."""
    rows = conn.execute(
        "SELECT DISTINCT r.page_id, p.url_normalized FROM linked_file_refs r "
        "JOIN pages p ON p.id = r.page_id AND p.scan_id = r.scan_id "
        "WHERE r.scan_id = ? ORDER BY p.url_normalized, r.page_id",
        (report.scan_id,),
    ).fetchall()
    return [int(row[0]) for row in rows]


def _drawn(conn: sqlite3.Connection, report: _Report, page_id: int) -> bool:
    files = _page_files(conn, report.scan_id, page_id)
    return all(_key(report, file_id, page_id) in _cache for file_id in files.values())


async def _launch() -> tuple[Any, Any]:
    """A Playwright driver and a browser, for a warm-up that draws many batches."""
    from playwright.async_api import async_playwright

    playwright = await async_playwright().start()
    try:
        return playwright, await playwright.chromium.launch(headless=True)
    except BaseException:
        await playwright.stop()
        raise


async def warm_report(connect: ConnectFactory, blob_store: BlobStore, scan_id: int) -> None:
    """Draw every page of the report that links to a file, so the table is ready.

    In batches of the report's Workers setting, taking the drawing lock per
    batch so a table request never waits for more than one. One browser for
    the whole warm-up, started only when a page needs drawing.
    """

    # Reading is done in a thread, as a slow disk otherwise holds up every
    # answer of the server, the screens' own files included: 12 to 37 s for
    # the first page of a large report (2026-12-30).
    def plan() -> tuple[_Report | None, list[int]]:
        with closing(connect()) as conn:
            report = _report(conn, scan_id)
            return report, _pages_to_warm(conn, report) if report is not None else []

    def read(report: _Report, page_ids: Sequence[int]) -> list[_PageJob]:
        with closing(connect()) as conn:
            return [
                job
                for page_id in page_ids
                if not _drawn(conn, report, page_id)
                and (job := _read_page(conn, blob_store, report, page_id)) is not None
            ]

    report, pages = await asyncio.to_thread(plan)
    if report is None or not pages or (report.scan_id, report.stamp) in _warmed:
        return
    playwright: Any = None
    browser: Any = None
    try:
        for start in range(0, len(pages), report.workers):
            jobs = await asyncio.to_thread(read, report, pages[start : start + report.workers])
            if not jobs:
                continue
            if browser is None:
                playwright, browser = await _launch()
            async with _lock:
                counts = await _draw(jobs, report.workers, browser)
            for job in jobs:
                _store(report, job, counts.get(job.page_id))
        _warmed.add((report.scan_id, report.stamp))
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # the table still checks its own pages
        log.warning("hidden_links.warm_failed", scan_id=scan_id, error=type(exc).__name__)
    finally:
        if browser is not None:
            await browser.close()
        if playwright is not None:
            await playwright.stop()


async def start_warm(connect: ConnectFactory, blob_store: BlobStore, scan_id: int) -> None:
    """Start :func:`warm_report` for ``scan_id`` in the background, once.

    Called when a report opens. Does nothing when that report's warm-up is
    already running; stops another report's warm-up first (the reader moved
    on, and one drawing at a time is enough on this machine).
    """
    task: asyncio.Task[None] | None = _warm["task"]
    if task is not None and not task.done():
        if _warm["report"] == scan_id:
            return
        task.cancel()
    _warm["report"] = scan_id
    _warm["task"] = asyncio.create_task(warm_report(connect, blob_store, scan_id))


# -- Which page states show a link the page hid when it loaded -----------------
#
# The page inspector, opened from a document, offers only the page states in
# which a click shows a link to the document that the page hid as it loaded
# ("After clicking 'Students'" opens the menu that holds one "Building Maps"
# link), and marks only those links there. A state that leaves the links as
# they were would only repeat page load. Each copy (page load and every saved
# state) is drawn with its own saved CSS and judged by the same rule.

#: Saved page states read for one page.
MAX_STATES = 50


@dataclass(frozen=True)
class _CopyLink:
    """One link to the file in one saved copy."""

    #: Where the inspector finds it in that copy: (tag, index, total).
    place: tuple[str, int, int]
    #: The same link in another copy: its tag, its words, and which one of
    #: the links with that tag and those words it is, in page order.
    key: tuple[str, str, int]


@dataclass(frozen=True)
class StateLinks:
    """A page state, and the links to the file a click shows in it."""

    state_key: str
    places: tuple[tuple[str, int, int], ...]


@dataclass(frozen=True)
class LinkStates:
    """Which saved page states show the links the page hid when it loaded."""

    #: False when page load itself could not be checked: nothing is known.
    checked: bool
    #: Only the states that show at least one such link, in the scan's order.
    states: tuple[StateLinks, ...] = ()
    #: Links hidden at page load that no saved state shows.
    never_shown: int = 0
    #: Saved states that could not be checked (no saved copy or CSS, or the
    #: browser could not draw them).
    unchecked_states: int = 0


@dataclass(frozen=True)
class _Copy:
    copy_id: int
    #: "" for page load.
    state_key: str
    html: str
    links: tuple[_CopyLink, ...]


@dataclass(frozen=True)
class GatheredStates:
    """What :func:`gather_states` read: the copies to draw, or the answer already known."""

    key: _Key
    workers: int
    known: LinkStates | None = None
    copies: tuple[_Copy, ...] = ()
    unchecked: int = 0


_states_cache: OrderedDict[_Key, LinkStates] = OrderedDict()


def prepare_links(
    body: bytes, base_url: str, file_url: str, css: str
) -> tuple[str, list[_CopyLink]]:
    """One saved copy ready to draw, with its links to ``file_url`` marked by number.

    Each link's place is counted as the inspector counts it
    (:class:`audit.extractor.places.Places`), before anything is removed.
    """
    from collections import Counter

    from audit.extractor.places import Places
    from audit.linked_files.discovery import nodes_reaching

    tree = HTMLParser(body)
    counter = Places(tree)
    seen: Counter[tuple[str, str]] = Counter()
    links: list[_CopyLink] = []
    for node, tag in nodes_reaching(tree, base_url, file_url):
        place = counter.of(node, tag)
        if place is None:
            continue
        words = " ".join((node.text() or "").split())[:200]
        nth = seen[(tag, words)]
        seen[(tag, words)] += 1
        node.attrs[_MARK] = str(len(links))
        links.append(_CopyLink((place.selector, place.index, place.total), (tag, words, nth)))
        if len(links) >= MAX_LINKS_PER_FILE:
            break
    return _ready(tree, css), links


def gather_states(
    conn: sqlite3.Connection, blob_store: BlobStore, scan_id: int, file_id: int, page_id: int
) -> GatheredStates | None:
    """Read every saved copy of the page; None unless the page of ``scan_id`` reaches the file."""
    from audit.web.page_inspector import InspectionUnavailableError, saved_styles_css

    file_row = conn.execute(
        "SELECT url FROM linked_files WHERE id = ? AND scan_id = ?", (file_id, scan_id)
    ).fetchone()
    reaches = conn.execute(
        "SELECT 1 FROM linked_file_refs WHERE scan_id = ? AND file_id = ? AND page_id = ? LIMIT 1",
        (scan_id, file_id, page_id),
    ).fetchone()
    report = _report(conn, scan_id)
    if file_row is None or reaches is None or report is None:
        return None
    key = _key(report, file_id, page_id)
    known = _states_cache.get(key)
    if known is not None:
        return GatheredStates(key=key, workers=report.workers, known=known)
    page = conn.execute(
        "SELECT rendered_html, final_url, url_normalized FROM pages WHERE id = ? AND scan_id = ?",
        (page_id, scan_id),
    ).fetchone()
    if page is None or page[0] is None:
        return GatheredStates(key=key, workers=report.workers, known=LinkStates(checked=False))
    base_url = str(page[1] or page[2])
    bodies: list[tuple[str, bytes | None]] = [("", page[0])]
    has_states = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'page_dom_states'"
    ).fetchone()
    if has_states:
        bodies += [
            (str(row[0]), row[1] if row[2] == "gzip" else None)
            for row in conn.execute(
                "SELECT state_key, dom, encoding FROM page_dom_states WHERE page_id = ? "
                "ORDER BY rowid LIMIT ?",
                (page_id, MAX_STATES),
            )
        ]
    copies: list[_Copy] = []
    unchecked = 0
    for copy_id, (state_key, raw) in enumerate(bodies):
        try:
            if raw is None:
                raise OSError("no saved copy")
            css, _etag = saved_styles_css(
                conn, blob_store, scan_id=scan_id, page_id=page_id, state_key=state_key
            )
            body = gzip.decompress(raw)
        except (InspectionUnavailableError, OSError, EOFError):
            if state_key == "":
                return GatheredStates(
                    key=key, workers=report.workers, known=LinkStates(checked=False)
                )
            unchecked += 1
            continue
        html, links = prepare_links(body, base_url, str(file_row[0]), css)
        copies.append(_Copy(copy_id, state_key, html, tuple(links)))
    return GatheredStates(
        key=key, workers=report.workers, copies=tuple(copies), unchecked=unchecked
    )


async def finish_states(gathered: GatheredStates) -> LinkStates:
    """Draw the copies and say which states show the links page load hid."""
    if gathered.known is not None:
        return gathered.known
    async with _lock:
        try:
            drawn = await _draw_marks(
                [(copy.copy_id, copy.html) for copy in gathered.copies if copy.links],
                gathered.workers,
            )
        except Exception as exc:  # no browser: the inspector offers what it did before
            log.warning("hidden_links.browser_failed", error=type(exc).__name__)
            return LinkStates(checked=False)

    def shown(copy: _Copy) -> dict[int, bool] | None:
        if not copy.links:
            return {}
        marks = drawn.get(copy.copy_id)
        if marks is None:
            return None
        return {
            int(mark): verdict.get("hidden") is not True
            for mark, verdict in marks
            if mark.isdigit()
        }

    load = gathered.copies[0] if gathered.copies and gathered.copies[0].state_key == "" else None
    load_shown = shown(load) if load is not None else None
    if load is None or load_shown is None:
        return LinkStates(checked=False)
    hidden_at_load = {link.key for n, link in enumerate(load.links) if not load_shown.get(n, False)}
    at_load = {link.key for link in load.links}
    states: list[StateLinks] = []
    shown_somewhere: set[tuple[str, str, int]] = set()
    unchecked = gathered.unchecked
    for copy in gathered.copies[1:]:
        verdicts = shown(copy)
        if verdicts is None:
            unchecked += 1
            continue
        places = []
        for n, link in enumerate(copy.links):
            if verdicts.get(n) and (link.key in hidden_at_load or link.key not in at_load):
                places.append(link.place)
                shown_somewhere.add(link.key)
        if places:
            states.append(StateLinks(copy.state_key, tuple(places)))
    answer = LinkStates(
        checked=True,
        states=tuple(states),
        never_shown=len(hidden_at_load - shown_somewhere),
        unchecked_states=unchecked,
    )
    _states_cache[gathered.key] = answer
    while len(_states_cache) > MAX_CACHED:
        _states_cache.popitem(last=False)
    return answer


def clear_cache() -> None:
    """Forget every answer, and stop a warm-up (for tests)."""
    _cache.clear()
    _states_cache.clear()
    _warmed.clear()
    task: asyncio.Task[None] | None = _warm["task"]
    if task is not None and not task.done():
        task.cancel()
    _warm["task"] = None
    _warm["report"] = None
