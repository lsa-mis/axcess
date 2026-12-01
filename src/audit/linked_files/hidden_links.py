"""Which links to a document a page's saved copy hides (``display: none``).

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
  (:func:`audit.linked_files.discovery.nodes_reaching`), and a link counts as
  hidden by the inspector's own rule (``boxPlace`` in
  ``frontend/src/lib/highlightTargets.ts``): it has no box, and it or an
  element around it is ``display: none``, after any closed ``<details>``
  section around it is opened, as the inspector opens it.

A page is not checked, and the table says nothing, when the scan kept no copy
of it, kept no CSS for it (the page's own stylesheets would have to load from
the live site), the report is login-protected (the inspector refuses those
too), or the browser cannot run. Never a guess.

The answer for one saved copy never changes, so it is kept in memory for as
long as the server runs. Nothing is written to the database.
"""

from __future__ import annotations

import asyncio
import gzip
import sqlite3
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass

from selectolax.parser import HTMLParser

from audit.blob_store import BlobStore
from audit.linked_files.discovery import nodes_reaching
from audit.logging import get_logger

log = get_logger(__name__)

#: Pages one request may ask about: the largest page of a table.
MAX_PAGES_PER_REQUEST = 50
#: Links checked on one page, as many as the inspector marks.
MAX_LINKS_PER_PAGE = 50
#: Answers kept in memory, oldest dropped first.
MAX_CACHED = 20_000
#: Time one saved copy may take to draw.
_PAGE_TIMEOUT_MS = 15_000

_MARK = "data-axcess-doc-link"

# The inspector's rule, run in the drawn copy. First every closed <details>
# around a marked link is opened (unless the link is in its summary), as
# ``openSection`` does; then each link is hidden when it has no box and it or
# an element around it is display: none, as ``notDisplayed`` reads it.
_MEASURE_JS = r"""
(mark) => {
  const links = Array.from(document.querySelectorAll(`[${mark}]`));
  for (const el of links) {
    for (let p = el.parentElement; p; p = p.parentElement) {
      if (p.tagName !== 'DETAILS' || p.hasAttribute('open')) continue;
      const summary = Array.from(p.children).find((c) => c.tagName === 'SUMMARY');
      if (!summary || !summary.contains(el)) p.setAttribute('open', '');
    }
  }
  return links.map((el) => {
    if (el.getClientRects().length > 0) return false;
    for (let n = el; n; n = n.parentElement) {
      if (getComputedStyle(n).display === 'none') return true;
    }
    return false;
  });
}
"""


@dataclass(frozen=True)
class PageHiddenLinks:
    """How many of one page's links to a file are hidden in its saved copy."""

    page_id: int
    #: Links to the file in the saved copy (the inspector's count).
    links: int
    #: How many of them are hidden; None when the page could not be checked.
    hidden: int | None


# Keyed by report, its start time, file and page: SQLite can give a deleted
# report's id to a new one, and the start time tells them apart.
_Key = tuple[int, str, int, int]


@dataclass(frozen=True)
class _Job:
    key: _Key
    page_id: int
    html: str
    links: int


@dataclass(frozen=True)
class Gathered:
    """What :func:`gather` read: answers already known, and copies to draw."""

    known: list[PageHiddenLinks]
    jobs: list[_Job]


_cache: OrderedDict[_Key, PageHiddenLinks] = OrderedDict()
# One check at a time: each draws pages in a browser, and the machine may be
# running a scan.
_lock = asyncio.Lock()


def prepare(body: bytes, base_url: str, file_url: str, css: str) -> tuple[str, int]:
    """The saved copy ready to draw, with its links to ``file_url`` marked.

    Scripts and ``<noscript>`` are removed (the inspector removes
    ``<noscript>`` too; with scripts off a browser would show it), and the
    page's own stylesheets are replaced by the saved ``css``, last in
    ``<head>`` where the page's own CSS ended. Returns the HTML and how many
    links were marked.
    """
    tree = HTMLParser(body)
    count = 0
    for node, _tag in nodes_reaching(tree, base_url, file_url):
        node.attrs[_MARK] = str(count)
        count += 1
        if count >= MAX_LINKS_PER_PAGE:
            break
    tree.strip_tags(["script", "noscript", "style"])
    for link in tree.css("link"):
        if "stylesheet" in (link.attributes.get("rel") or "").lower().split():
            link.decompose()
    for meta in tree.css("meta"):
        if (meta.attributes.get("http-equiv") or "").lower() == "content-security-policy":
            meta.decompose()
    html = tree.html or ""
    # ``</style`` inside the CSS would end the element early; in CSS, ``\/``
    # is the same character as ``/``.
    style = "<style>" + css.replace("</style", "<\\/style") + "</style>"
    close = html.lower().find("</head>")
    html = html[:close] + style + html[close:] if close != -1 else style + html
    return html, count


def gather(
    conn: sqlite3.Connection,
    blob_store: BlobStore,
    scan_id: int,
    file_id: int,
    page_ids: Sequence[int],
) -> Gathered | None:
    """Read what the check needs from the database; None if the file is not this report's.

    The answers already known, and the saved copies still to draw, so the
    database is not held open while a browser draws them (:func:`finish`).
    Only pages of ``scan_id`` that reach ``file_id`` (a row in
    ``linked_file_refs`` for that exact scan, file and page) are answered;
    any other page id is left out, so one report's pages are never read
    through another's file.
    """
    from audit.web.page_inspector import InspectionUnavailableError, saved_styles_css

    file_row = conn.execute(
        "SELECT f.url, s.started_at FROM linked_files f JOIN scans s ON s.id = f.scan_id "
        "WHERE f.id = ? AND f.scan_id = ?",
        (file_id, scan_id),
    ).fetchone()
    if file_row is None:
        return None
    file_url = str(file_row[0])
    stamp = str(file_row[1])
    known: list[PageHiddenLinks] = []
    jobs: list[_Job] = []
    for page_id in dict.fromkeys(page_ids[:MAX_PAGES_PER_REQUEST]):
        key: _Key = (scan_id, stamp, file_id, page_id)
        cached = _cache.get(key)
        if cached is not None:
            _cache.move_to_end(key)
            known.append(cached)
            continue
        reaches = conn.execute(
            "SELECT 1 FROM linked_file_refs WHERE scan_id = ? AND file_id = ? AND page_id = ? "
            "LIMIT 1",
            (scan_id, file_id, page_id),
        ).fetchone()
        if reaches is None:
            continue
        row = conn.execute(
            "SELECT rendered_html, final_url, url_normalized FROM pages "
            "WHERE id = ? AND scan_id = ?",
            (page_id, scan_id),
        ).fetchone()
        if row is None:
            continue
        unchecked = PageHiddenLinks(page_id=page_id, links=0, hidden=None)
        if row[0] is None:
            known.append(_remember(key, unchecked))
            continue
        try:
            body = gzip.decompress(row[0])
            css, _etag = saved_styles_css(conn, blob_store, scan_id=scan_id, page_id=page_id)
        except InspectionUnavailableError:
            # No saved CSS, or a report the inspector refuses (login-protected).
            known.append(_remember(key, unchecked))
            continue
        except (OSError, EOFError):
            known.append(_remember(key, unchecked))
            continue
        html, links = prepare(body, str(row[1] or row[2]), file_url, css)
        if links == 0:
            # Only after a click, or in a frame: nothing in the copy to check.
            known.append(_remember(key, PageHiddenLinks(page_id, 0, None)))
            continue
        jobs.append(_Job(key=key, page_id=page_id, html=html, links=links))
    return Gathered(known=known, jobs=jobs)


def _remember(key: _Key, answer: PageHiddenLinks) -> PageHiddenLinks:
    _cache[key] = answer
    _cache.move_to_end(key)
    while len(_cache) > MAX_CACHED:
        _cache.popitem(last=False)
    return answer


async def _draw(jobs: Sequence[_Job]) -> dict[int, int | None]:
    """Hidden-link counts per page; None for a page that could not be drawn."""
    from playwright.async_api import async_playwright

    from audit.crawler.js_fetcher import _DEFAULT_VIEWPORT as SCAN_VIEWPORT

    counts: dict[int, int | None] = {}
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            context = await browser.new_context(
                java_script_enabled=False, offline=True, viewport=SCAN_VIEWPORT
            )
            await context.route("**/*", lambda route: route.abort())
            for job in jobs:
                page = await context.new_page()
                try:
                    await page.set_content(job.html, wait_until="load", timeout=_PAGE_TIMEOUT_MS)
                    hidden = await page.evaluate(_MEASURE_JS, _MARK)
                    counts[job.page_id] = sum(1 for item in hidden if item is True)
                except Exception as exc:  # one page must not stop the rest
                    log.warning(
                        "hidden_links.page_failed", page_id=job.page_id, error=type(exc).__name__
                    )
                    counts[job.page_id] = None
                finally:
                    await page.close()
        finally:
            await browser.close()
    return counts


async def finish(gathered: Gathered) -> list[PageHiddenLinks]:
    """Draw the copies :func:`gather` read and answer every page it accepted.

    A page the browser could not draw is answered as not checked and not
    remembered, so a later request tries again.
    """
    known = list(gathered.known)
    if not gathered.jobs:
        return known
    async with _lock:
        try:
            counts = await _draw(gathered.jobs)
        except Exception as exc:  # no browser: the table simply shows no labels
            log.warning("hidden_links.browser_failed", error=type(exc).__name__)
            counts = {}
    for job in gathered.jobs:
        hidden = counts.get(job.page_id)
        answer = PageHiddenLinks(page_id=job.page_id, links=job.links, hidden=hidden)
        known.append(_remember(job.key, answer) if hidden is not None else answer)
    return known


def clear_cache() -> None:
    """Forget every answer (for tests)."""
    _cache.clear()
