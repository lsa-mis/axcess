"""On-demand, scan-scoped single-page renderer for the Page/DOM inspector.

The review UI wants to show *the exact page* (rendered HTML) beside *the
loaded DOM* (serialized HTML) without sending the auditor to the live site in
a new tab. Since migration 0027 the crawl persists each page's rendered
document (gzip) in ``pages.rendered_html``, so the inspector serves that
stored capture instantly. When nothing is stored, a scan predating the
column, a too-large/non-HTML page, or a scan configured with
``store_rendered_html=False``, it falls back to re-loading the single page
on demand in a throwaway browser.

Nothing is persisted by this module: the fallback render returns the
rendered HTML transiently, and the highlight ("point at the issue") is
applied client-side as a CSS outline on the returned DOM, there is no
screenshot capture, no blob, no image row, and no persistence of any kind.

This module is deliberately narrow and defensive:

* It re-fetches **one URL the scan already recorded**, never an arbitrary
  URL, never a cross-scan target. The endpoint is keyed by ``scan_id`` +
  ``page_id``, and the page must belong to that scan.
* It refuses anything that would not be a faithful, safe re-render: records
  that belong to a login-protected report (whose session cannot be re-created
  here), and any target URL that falls outside the scan's recorded scope
  (the seed's host, or with the scan's ``allow_subdomains`` setting the
  hosts its stored ``subdomain_rule`` reached, and the hosts its stored
  ``host_pattern`` matches).
* It bounds the work: a navigation/idle timeout and a cap on the serialized
  DOM length (truncated with an honest flag).

The fallback render itself is a throwaway Playwright browser, one page, no
probes, no axe pass, no crawl state. Rendering is explicitly an external
fetch, so this must only ever be reached behind the existing access-token
gate and a non-protected report.
"""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict

from audit import click_paths
from audit.crawler import url_policy
from audit.crawler.scan_browser import guard_page, launch_scan_browser
from audit.crawler.style_snapshot import StoredStyles, concatenate
from audit.crawler.user_agent import chosen_user_agent
from audit.db import repo
from audit.labels import CLICK_THROUGH_STATE
from audit.protected.egress import ScanAddressRule

if TYPE_CHECKING:
    from playwright.async_api import ViewportSize

    from audit.blob_store import BlobStore

# Generous cap so a genuinely large rendered document is still inspectable
# without letting one pathological page feed an unbounded string into the
# browser JSON response.
MAX_INSPECT_DOM_CHARS = 2_000_000

_DEFAULT_VIEWPORT: ViewportSize = {"width": 1440, "height": 900}
_NAV_TIMEOUT_MS = 30_000
_IDLE_TIMEOUT_MS = 8_000


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

# The saved frames sent with one page, in characters of HTML. Each frame is
# already bounded at capture (``audit.crawler.frame_snapshot``); this bounds
# the response, so a page with many large frames cannot send tens of
# megabytes. Frames past it are left out and the inspector shows its note.
MAX_INSPECT_FRAME_CHARS = 8_000_000


class SavedStylesRef(BaseModel):
    """Where a saved copy's CSS is served, and what the inspector checks it by.

    ``url`` is on the review UI's own origin, so the site's CSP, ``crossorigin``,
    ``integrity`` and sign-in cannot stop it loading. ``complete`` is false when
    the scan hit a size bound or could not read a sheet. ``fingerprint`` is the
    computed-style sample taken with the CSS (see
    ``audit.crawler.style_snapshot``).
    """

    model_config = ConfigDict(extra="forbid")

    url: str
    complete: bool
    fingerprint: dict[str, Any]


class SavedFrameOut(BaseModel):
    """One frame's document, saved with the page, and where it sat.

    ``parent_id`` is 0 for a frame in the page itself, otherwise the
    ``frame_id`` of the frame it is inside; ``index`` is which ``<iframe>`` or
    ``<frame>`` it is in that document, in document order, not counting any
    inside ``<noscript>``. ``html`` is untrusted scanned content, like the page.
    """

    model_config = ConfigDict(extra="forbid")

    frame_id: int
    parent_id: int
    index: int
    url: str
    html: str


def _styles_etag(styles: StoredStyles) -> str:
    """A version of the CSS from its blob hashes and media, which fix its bytes."""
    digest = hashlib.sha256()
    for sheet in styles.sheets:
        digest.update(f"{sheet.sha256}\n{sheet.media}\n".encode())
    return digest.hexdigest()[:32]


def _saved_styles(conn: sqlite3.Connection, scan_id: int, page_id: int) -> dict[str, StoredStyles]:
    """Every saved copy's CSS for this page, keyed by state ('' = page load)."""
    if not _table_exists(conn, "saved_copy_styles"):
        return {}
    return repo.saved_copy_styles(conn, scan_id=scan_id, page_id=page_id)


def _styles_ref(
    styles: StoredStyles | None, *, scan_id: int, page_id: int, state_key: str
) -> dict[str, Any] | None:
    if styles is None:
        return None
    query = f"v={_styles_etag(styles)}"
    if state_key:
        query = f"state={quote(state_key, safe='')}&{query}"
    return SavedStylesRef(
        url=f"/api/scans/{scan_id}/pages/{page_id}/saved-styles.css?{query}",
        complete=styles.complete,
        fingerprint=styles.fingerprint,
    ).model_dump()


def saved_styles_css(
    conn: sqlite3.Connection,
    blob_store: BlobStore,
    *,
    scan_id: int,
    page_id: int,
    state_key: str = "",
) -> tuple[str, str]:
    """One saved copy's CSS as one file, and its ETag.

    The sheets are joined in cascade order, each one with media wrapped in
    ``@media``. Authorized like the inspector itself (``_validate``: the page
    must belong to the scan, protected reports are refused), and the rows are
    read for that exact scan and page, so one report can never serve another's
    CSS. Raises :class:`InspectionUnavailableError` (404) when this copy has no
    saved CSS. A sheet whose blob file has gone is left out rather than
    failing the whole file; the inspector's style check then reports the
    difference.
    """
    _validate(conn, scan_id, page_id)
    styles = _saved_styles(conn, scan_id, page_id).get(state_key)
    if styles is None:
        raise InspectionUnavailableError("This saved copy has no saved styles.", status_code=404)
    parts: list[tuple[str, str]] = []
    for sheet in styles.sheets:
        if not _SHA256_RE.match(sheet.sha256):
            continue
        path = blob_store.path_for(f"{sheet.sha256[:2]}/{sheet.sha256}.css")
        try:
            parts.append((path.read_text(encoding="utf-8"), sheet.media))
        except OSError:
            continue
    return concatenate(parts), _styles_etag(styles)


class InspectionUnavailableError(Exception):
    """A refusal that maps to an HTTP status + message in the API layer.

    Distinct from a *render* failure (the page is valid but could not be
    captured): this means the request cannot legitimately be inspected at
    all, so the caller should surface a non-2xx response.
    """

    def __init__(self, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.detail = message


def _is_protected_report(conn: sqlite3.Connection, scan_id: int) -> bool:
    """True when ``scan_id`` belongs to a login-protected report.

    Guarded by a ``sqlite_master`` check because older databases may not have
    the ``protected_scans`` table yet; a missing table means none are
    protected, which is the correct behavior for a public/local install.
    """
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='protected_scans'"
    ).fetchone():
        return False
    return (
        conn.execute(
            "SELECT 1 FROM protected_scans WHERE scan_id = ? LIMIT 1",
            (scan_id,),
        ).fetchone()
        is not None
    )


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    """True when ``table`` is present, for schemas that predate it."""
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?", (table,)
        ).fetchone()
        is not None
    )


def _saved_frames(conn: sqlite3.Connection, scan_id: int, page_id: int) -> list[dict[str, Any]]:
    """The frames saved with the page as it loaded, decoded, within the bound.

    Read for that exact scan and page (``repo.page_frames``), so one report can
    never show another's frames. A frame that will not decode is left out, and
    so is every frame inside it: it would have nowhere to go.
    """
    if not _table_exists(conn, "page_frames"):
        return []
    out: list[dict[str, Any]] = []
    kept = {0}
    total = 0
    for frame in repo.page_frames(conn, scan_id=scan_id, page_id=page_id):
        if frame.parent_id not in kept:
            continue
        html = _decode_stored_html(frame.html)
        if html is None:
            continue
        if total + len(html) > MAX_INSPECT_FRAME_CHARS:
            break
        total += len(html)
        kept.add(frame.frame_id)
        out.append(
            SavedFrameOut(
                frame_id=frame.frame_id,
                parent_id=frame.parent_id,
                index=frame.index,
                url=frame.url,
                html=html,
            ).model_dump()
        )
    return out


def _dom_states(conn: sqlite3.Connection, page_id: int) -> list[dict[str, Any]]:
    """The states captured on this page, in the order the probe reached them.

    Metadata only. The documents are megabytes each and a reviewer looks at one
    at a time, so they are fetched per state rather than shipped together.
    """
    if not _table_exists(conn, "page_dom_states"):
        return []
    rows = conn.execute(
        "SELECT state_key, revealed_by, path_labels FROM page_dom_states "
        "WHERE page_id = ? ORDER BY rowid",
        (page_id,),
    ).fetchall()
    return [
        {
            "state_key": row["state_key"],
            "revealed_by": row["revealed_by"],
            "path_labels": list(click_paths.read(row["path_labels"]) or ()),
        }
        for row in rows
    ]


def _decode_state_html(conn: sqlite3.Connection, page_id: int, state_key: str) -> str | None:
    """The captured markup for one state, or None when it was never stored."""
    if not _table_exists(conn, "page_dom_states"):
        return None
    row = conn.execute(
        "SELECT dom, encoding FROM page_dom_states WHERE page_id = ? AND state_key = ?",
        (page_id, state_key),
    ).fetchone()
    if row is None or row["encoding"] != "gzip":
        return None
    return _decode_stored_html(row["dom"])


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    """True when ``table`` already carries ``column``.

    ``pages.rendered_html`` arrived in migration 0027, and this module is
    reachable from a server running against a database that stopped earlier —
    naming the column unconditionally raised ``OperationalError`` out of the
    route as a 500. A missing column means nothing was stored, which is the
    same state as a scan that opted out of storing, so the caller already
    knows how to fall back.
    """
    return any(
        row["name"] == column for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    )


def _assert_in_scope(
    target_url: str,
    seed_url: str,
    allow_subdomains: bool,
    subdomain_rule: url_policy.SubdomainRule,
    host_pattern: str | None = None,
) -> None:
    """Refuse a target URL that is not within the scan's recorded scope.

    Reconstructs the scope from the scan's own ``seed_url`` and uses the
    same :func:`audit.crawler.url_policy.is_in_scope` the crawler used. The
    scope is built with ``whole_host=True`` so the path-prefix constraint
    cannot over-reject, a page recorded through a client-side redirect may
    legitimately sit outside the seed's literal path prefix, but must still
    live on the same site.
    """
    if not seed_url:
        raise InspectionUnavailableError(
            "This scan has no seed URL to verify scope against.", status_code=409
        )
    try:
        scope = url_policy.build_scope(
            seed_url, whole_host=True, subdomain_rule=subdomain_rule, host_pattern=host_pattern
        )
    except ValueError:
        raise InspectionUnavailableError(
            "This scan has an invalid seed URL.", status_code=409
        ) from None
    if not url_policy.is_in_scope(target_url, scope, allow_subdomains=allow_subdomains):
        raise InspectionUnavailableError(
            "The page is outside this scan's recorded scope.", status_code=409
        )


def _validate(conn: sqlite3.Connection, scan_id: int, page_id: int) -> dict[str, Any]:
    """Load + authorize the request, returning the pieces the renderer needs.

    Raises :class:`InspectionUnavailableError` for any refusal. The returned
    dict carries the scan row, the page row, the resolved target URL, and the
    scope-relevant config so the caller never re-parses JSON.
    """
    scan = conn.execute(
        "SELECT id, status, seed_url, config_json FROM scans WHERE id = ?",
        (scan_id,),
    ).fetchone()
    if scan is None:
        raise InspectionUnavailableError("Scan not found.", status_code=404)
    if _is_protected_report(conn, scan_id):
        raise InspectionUnavailableError(
            "This is a login-protected report and cannot be re-rendered on demand.",
            status_code=409,
        )
    stored_column = "rendered_html" if _has_column(conn, "pages", "rendered_html") else "NULL"
    page = conn.execute(
        # ``stored_column`` is one of two literals chosen above, never input:
        # a column name cannot be a bound parameter, so the alternative is two
        # copies of the same query.
        "SELECT id, url_normalized, title, status_code, render_mode, "  # noqa: S608
        f"{stored_column} AS rendered_html, fetched_at "
        "FROM pages WHERE id = ? AND scan_id = ?",
        (page_id, scan_id),
    ).fetchone()
    if page is None:
        raise InspectionUnavailableError("Page is not part of this report.", status_code=404)

    try:
        config = json.loads(scan["config_json"] or "{}")
    except (ValueError, TypeError):
        config = {}
    allow_subdomains = bool(config.get("allow_subdomains"))
    # Older configs predate the toggle and default to storing.
    store_rendered_html = bool(config.get("store_rendered_html", True))
    seed_url = scan["seed_url"] or config.get("start_url") or ""
    target_url = page["url_normalized"]
    _assert_in_scope(
        target_url,
        seed_url,
        allow_subdomains,
        url_policy.stored_subdomain_rule(config),
        url_policy.stored_host_pattern(config),
    )

    return {
        "scan": scan,
        "page": page,
        "target_url": target_url,
        "seed_url": seed_url,
        # The browser name the scan sent, when New scan chose one. A live
        # render under a different name can be served a different page.
        "user_agent": chosen_user_agent(config),
        "store_rendered_html": store_rendered_html,
        # The start address had a user:password@, which Axcess does not keep
        # after a scan (review M5), so the site cannot be loaded again here.
        "start_address_sign_in": config.get("start_address_sign_in") is True,
    }


#: Why a page of a report whose start address had a sign-in cannot be loaded
#: again when it has no saved copy.
SIGN_IN_NOT_KEPT = (
    "This report has no saved copy of this page, and Axcess cannot load it "
    "again: the site needs the user name and password from the report's start "
    "address, and Axcess does not keep them after a scan."
)


async def _render_page(
    url: str,
    *,
    start_url: str,
    user_agent: str,
    viewport: ViewportSize,
    nav_timeout_ms: int,
    idle_timeout_ms: int,
) -> tuple[dict[str, Any] | None, str | None]:
    """Load ``url`` once in a throwaway headless Chromium.

    It may go only where the scan could: ``start_url`` is the report's start
    address, which decides that (``ScanAddressRule``).

    Returns ``(outcome, error)``. ``outcome`` is ``None`` when navigation or
    content-type makes a faithful capture impossible; the ``error`` string
    explains why and is surfaced to the operator. ``outcome`` carries the
    serialized rendered DOM, the final URL (a page may client-side redirect),
    and the live status code. Nothing is written to disk.
    """
    from playwright.async_api import async_playwright

    try:
        async with async_playwright() as pw:
            browser = await launch_scan_browser(pw)
            try:
                ctx = await browser.new_context(
                    user_agent=user_agent,
                    viewport=viewport,
                    service_workers="block",
                    accept_downloads=False,
                )
                page = await ctx.new_page()
                guard = await guard_page(page, ScanAddressRule(start_url))
                try:
                    resp = await page.goto(url, timeout=nav_timeout_ms, wait_until="load")
                except Exception as exc:
                    return None, guard.refused or f"Could not load the page: {exc}"
                if resp is None:
                    return None, "Browser navigation returned no document response."
                with contextlib.suppress(Exception):
                    await page.wait_for_load_state("networkidle", timeout=idle_timeout_ms)

                content_type = resp.headers.get("content-type", "text/html")
                status = resp.status
                if not (200 <= status < 300) or "text/html" not in content_type:
                    return None, (
                        f"The page returned {status} "
                        f"({content_type.split(';')[0].strip()}), so there is no "
                        "rendered HTML to show."
                    )

                dom = await page.content()
                return (
                    {
                        "dom_html": dom,
                        "final_url": page.url,
                        "status_code": status,
                    },
                    None,
                )
            finally:
                await browser.close()
    except Exception as exc:  # pragma: no cover - unexpected browser error
        return None, f"Inspection failed: {exc}"


def _page_payload(
    page: dict[str, Any], *, captured_at: str | None, saved_copy: bool
) -> dict[str, Any]:
    return {
        "id": page["id"],
        "url": page["url_normalized"],
        "title": page["title"],
        # Status recorded at scan time, the live re-render status is on the
        # render payload, so both are available to the UI.
        "status_code": page["status_code"],
        "render_mode": page["render_mode"],
        "captured_at": captured_at,
        # Whether the page as it loaded can be shown from the report. Without
        # a saved copy, asking for it loads the live site, so the inspector
        # asks for it only when the reader does, never to count what it holds.
        "saved_copy": saved_copy,
    }


def _decode_stored_html(blob: bytes | None) -> str | None:
    """Gunzip a persisted rendered document back to HTML text.

    Returns ``None`` when there is nothing stored or the bytes are not a valid
    gzip stream (e.g. an empty/zero-length page), the caller then falls back
    to an on-demand render.

    A scan now saves every page in UTF-8. Only an older report can hold one as its
    server sent it. In another encoding, its letters show as "\N{REPLACEMENT CHARACTER}"
    here until the site is scanned again. ``html_tree.as_text`` would read that page,
    but misreads one in UTF-8 that has a stray byte and still names another encoding.
    """
    if not blob:
        return None
    try:
        return gzip.decompress(blob).decode("utf-8", errors="replace")
    except Exception:
        return None


def _iso_timestamp(value: Any) -> str | None:
    """Normalize a page ``fetched_at`` value to an ISO-8601 string."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


async def inspect_page(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    page_id: int,
    user_agent: str,
    viewport: ViewportSize | None = None,
    nav_timeout_ms: int = _NAV_TIMEOUT_MS,
    idle_timeout_ms: int = _IDLE_TIMEOUT_MS,
    max_dom_chars: int = MAX_INSPECT_DOM_CHARS,
    state_key: str | None = None,
) -> dict[str, Any]:
    """Serve one scan-scoped page for the Page/DOM inspector.

    Prefers the rendered HTML persisted at scan time (instant, offline, no
    browser); only when that is absent (a scan predating persistence, or a
    too-large/non-HTML page) does it re-render on demand. A valid page whose
    HTML can't be produced returns a ``render.ok: False`` payload (HTTP 200);
    an invalid/non-inspectable request raises
    :class:`InspectionUnavailableError`. Nothing is persisted.

    ``state_key`` asks for one of the DOM states the interaction probe
    captured instead of the page as it loaded. A state that was never captured
    is reported as missing and **never** substituted with a live render: that
    render is the page loading now, which is precisely the state the reviewer
    said they did not want, and passing it off as the dialog they asked for
    would be a more convincing version of the bug this all exists to fix.
    """
    validated = _validate(conn, scan_id, page_id)
    page = validated["page"]
    stored = _decode_stored_html(page["rendered_html"])
    saved = _saved_styles(conn, scan_id, page_id)
    states = [
        state
        | {
            "saved_styles": _styles_ref(
                saved.get(state["state_key"]),
                scan_id=scan_id,
                page_id=page_id,
                state_key=state["state_key"],
            )
        }
        for state in _dom_states(conn, page_id)
    ]
    # The page's own saved CSS, for the copy stored at page load. Never with a
    # live render: that document is the site now, and its CSS is the site's.
    page_styles = _styles_ref(saved.get(""), scan_id=scan_id, page_id=page_id, state_key="")

    if state_key:
        captured = _decode_state_html(conn, page_id, state_key)
        return {
            "page": _page_payload(
                page,
                captured_at=_iso_timestamp(page["fetched_at"]),
                saved_copy=stored is not None,
            ),
            "store_rendered_html": validated["store_rendered_html"],
            "states": states,
            "saved_styles": page_styles,
            "render": (
                _render_payload(
                    ok=True,
                    source="state",
                    final_url=page["url_normalized"],
                    status_code=page["status_code"],
                    dom_html=captured,
                    max_dom_chars=max_dom_chars,
                )
                | {"state_key": state_key}
                if captured is not None
                else {
                    "ok": False,
                    "source": "state",
                    "state_key": state_key,
                    # The reason this report has, not two possible ones. A
                    # scan with "Don't keep a saved copy of each page" saves
                    # no page states either (Click-Through's capture_states
                    # follows store_rendered_html), which report 96 hit
                    # (2026-11-30): the old words named both causes in
                    # developer terms ("declined to store rendered pages",
                    # "markup") and left the reader to guess which applied.
                    "error": (
                        f"This report has no copy of this {CLICK_THROUGH_STATE}. "
                        "Its scan was set to \u201cDon\u2019t keep a saved copy of "
                        "each page\u201d, which also keeps no page states."
                        if not validated["store_rendered_html"]
                        else f"This report has no copy of this {CLICK_THROUGH_STATE}. "
                        "The scan did not save it, or the report was made before "
                        "Axcess saved page states."
                    ),
                }
            ),
        }

    if stored is not None:
        return {
            "page": _page_payload(
                page,
                captured_at=_iso_timestamp(page["fetched_at"]),
                saved_copy=stored is not None,
            ),
            "store_rendered_html": validated["store_rendered_html"],
            "states": states,
            "saved_styles": page_styles,
            # Only the copy stored at page load has frames: states keep none,
            # and a live render is the site now.
            "render": _render_payload(
                ok=True,
                source="stored",
                final_url=page["url_normalized"],
                status_code=page["status_code"],
                dom_html=stored,
                max_dom_chars=max_dom_chars,
            )
            | {"frames": _saved_frames(conn, scan_id, page_id)},
        }

    # ``timezone.utc`` is used over the ``datetime.UTC`` alias because mypy's
    # bundled 3.11 typeshed here does not expose the alias yet.
    captured_at = datetime.now(timezone.utc).isoformat()  # noqa: UP017

    if validated["start_address_sign_in"]:
        # Everything the scan saved (page code, styles, screenshots, page
        # states) was captured with the site's password and still shows. Only
        # this live load cannot happen: the site would answer with its
        # password prompt, and Axcess keeps no password after a scan
        # (review M5, 2026-12-04). Say why instead of showing that prompt as
        # if it were the page.
        return {
            "page": _page_payload(page, captured_at=captured_at, saved_copy=False),
            "store_rendered_html": validated["store_rendered_html"],
            "states": states,
            "saved_styles": None,
            "render": {
                "ok": False,
                "source": "live",
                "error": SIGN_IN_NOT_KEPT,
            },
        }

    outcome, error = await _render_page(
        validated["target_url"],
        start_url=validated["seed_url"],
        user_agent=validated["user_agent"] or user_agent,
        viewport=viewport or _DEFAULT_VIEWPORT,
        nav_timeout_ms=nav_timeout_ms,
        idle_timeout_ms=idle_timeout_ms,
    )

    if outcome is None:
        return {
            "page": _page_payload(page, captured_at=captured_at, saved_copy=False),
            "store_rendered_html": validated["store_rendered_html"],
            "states": states,
            "saved_styles": None,
            "render": {
                "ok": False,
                "source": "live",
                "error": error or "The page could not be rendered.",
            },
        }

    return {
        "page": _page_payload(page, captured_at=captured_at, saved_copy=False),
        "store_rendered_html": validated["store_rendered_html"],
        "states": states,
        "saved_styles": None,
        "render": _render_payload(
            ok=True,
            source="live",
            final_url=outcome["final_url"],
            status_code=outcome["status_code"],
            dom_html=outcome["dom_html"],
            max_dom_chars=max_dom_chars,
        ),
    }


def _render_payload(
    *,
    ok: bool,
    source: str,
    final_url: str | None,
    status_code: int | None,
    dom_html: str | None,
    max_dom_chars: int,
) -> dict[str, Any]:
    """Shape the ``render`` object, truncating the DOM to the honest bound."""
    dom = dom_html or ""
    dom_truncated = len(dom) > max_dom_chars
    if dom_truncated:
        dom = dom[:max_dom_chars]
    return {
        "ok": ok,
        "source": source,
        "final_url": final_url,
        "status_code": status_code,
        "dom_html": dom,
        "dom_chars": max_dom_chars if dom_truncated else len(dom),
        "dom_truncated": dom_truncated,
    }
