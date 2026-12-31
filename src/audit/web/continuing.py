"""Continuing a report: the pages and documents it missed.

Since 2026-12-18 (the developer's decision) **Continue scan** carries on
any report that missed something, not only one cut off when Axcess closed:
pages over its page limit, pages not reached before it was stopped, pages
beyond its link depth, and documents over its document limit, not checked
before it ended, or whose download timed out. The person chooses, in the
Continue scan dialog, whether to visit pages, check documents or both, and
the limits for this run (:class:`ContinueScanRequest`); every other setting
stays the report's own, because its evidence so far was gathered with
them. What a report missed is :class:`ContinueOptions`. Each run is
recorded (``audit.db.scan_runs``), because each has its own limits.

Since 2026-12-19 (the developer's choice) a run can sign in to Google for
Google files, as New scan's "Sign in to Google for Google files" does: the
continue route opens the Google window and keeps the run waiting
(:class:`ContinueAfterSignIn`), and "I'm signed in to Google, continue
scan" starts it with that sign-in. The run then also checks the Google
files that needed a sign-in (``linked_files.count_needing_google``). The
report is from then on one made with a sign-in, for programs
(``program_access``), as a scan signed in to Google always is.

Since 2026-12-19 (the developer's decision: "continue scan needs to readjust
the page limit") a run's page limit starts high enough for every page
waiting (:func:`starting_page_limit`), in the dialog and for a request that
leaves it out, so "131 pages not visited yet, continue scan" visits them
rather than the report's 30. A scan never visits past its own page limit:
the pages a sitemap lists past it stay "found, not visited" for this.

Since 2026-12-19 (the developer's decision) the run also tries again the
pages the report saved as not loaded, when trying again may help: no
answer, a "not now" answer, or a bot check (``load_problems``). The dialog
lists every page that was not scanned by reason (:class:`NotScannedCount`),
and the run can use another "Scanning browser window" than the report's
(``browser_window``): a window on screen may get past a bot check that
stopped a hidden one. Only the window changes; every check stays the same.

Stopping is still not pausing: Stop empties the queue, and nothing carries
a stopped report on unless someone asks with Continue scan. The pages it
missed are found again from ``crawl_known_urls``, not from a kept queue.

The rest of this note is about "Not finished", which the Reports list
still shows by itself (:func:`can_continue`).

A scan ends ``interrupted`` in two ways, and they mean different things:

- **Stopped.** A person pressed Stop. Stopping is not pausing: the queue of
  waiting addresses is emptied and the report stays as it is.
- **Not finished.** Axcess closed (or crashed) mid-scan. The addresses it
  had still to visit stay in the queue, so the same report can carry on.

The queue is what tells them apart (``WORK_WAITING_SQL``).

Since 2026-12-22 (the developer's choice) a scan cut off when Axcess closed
carries on by itself when Axcess opens, before the scans waiting in line
(:func:`carry_on`, ``audit.web.scan_queue``). Quitting is not how a scan is
stopped, and the scans behind it start by themselves. Three kinds need a
person and wait for **Continue scan** (:func:`sign_in_needed`): a sign-in
scan and one signed in to Google, whose window opens again, and one whose
start address had a password, which is asked for again.

No other scan continues a report without being asked. Until
2026-11-20, starting any new scan of the same address quietly continued
the last unfinished report instead of making a new one: "Scan again" from
report #70 gave back report #71, three days old and made by an older
build. A new scan now always makes a new report (the developer's decision,
2026-11-20).

A sign-in scan's signed-in browser closes with it (``resumable: false`` in
its settings), so until 2026-12-22 its report could not be continued. Now
Continue scan opens the sign-in window again, and the run starts once the
person has signed in (the developer's request). The scan stays
``resumable: false``: that says no crawl may take the report over without a
sign-in, and marks it as made with one (``program_access``). A report of the
protected workflow still cannot be continued.

A report whose start address had a ``user:password@`` can be continued, but
Axcess does not keep that password after a scan (review M5, 2026-12-04;
``audit.crawler.start_sign_in``), so Continue scan asks for it again
(:class:`ContinueScanRequest`) and is refused without it.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from audit.crawler.load_problems import (
    CONTINUE_TRIES_AGAIN_SQL,
    PageReason,
    continue_tries_again,
    page_reason,
)
from audit.crawler.orchestrator import (
    WORK_WAITING_SQL,
    CrawlConfig,
    queue_half_checked_pages,
    queue_missed_pages,
    retry_failed_pages,
)
from audit.crawler.page_progress import half_checked_pages
from audit.crawler.render_detect import BotCheckService
from audit.crawler.start_sign_in import StartSignIn, sign_in_for
from audit.db import crawl_coverage, queue, scan_runs, sitemap_places
from audit.db.linked_files import (
    MISSED_REASONS,
    count_needing_google,
    downloads_since,
    reopen_for_continuing,
)
from audit.db.reports import scan_coverage
from audit.web.scan_settings import PUBLIC_MAX_PAGES, limit_refusal, snapshot_from_config

#: New scan's "Scanning browser window" choices (``browserWindow`` in
#: scanPolicy.ts).
BrowserWindow = Literal["hidden", "shown", "minimized"]

_CONTINUABLE_SQL = f"status = 'interrupted' AND {WORK_WAITING_SQL}"


def _has_protected_scans(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'protected_scans'"
    ).fetchone()
    return row is not None


def _can_run_here(conn: sqlite3.Connection) -> bool:
    """Whether the database has what a Continue scan needs (migration 0054).
    A database from before it can still be read, and its reports open."""
    row = conn.execute(
        "SELECT 1 FROM pragma_table_info('pages') WHERE name = 'load_problem'"
    ).fetchone()
    return row is not None


def _query(conn: sqlite3.Connection, extra: str = "") -> str:
    protected = (
        " AND NOT EXISTS (SELECT 1 FROM protected_scans p WHERE p.scan_id = scans.id)"
        if _has_protected_scans(conn)
        else ""
    )
    return f"SELECT id FROM scans WHERE {_CONTINUABLE_SQL}{protected}{extra}"  # noqa: S608


def continuable_ids(conn: sqlite3.Connection) -> set[int]:
    """Every report that is not finished and can be continued."""
    return {int(row[0]) for row in conn.execute(_query(conn))}


def can_continue(conn: sqlite3.Connection, scan_id: int) -> bool:
    """Whether ``scan_id`` is a report that is not finished and can be continued."""
    return conn.execute(_query(conn, " AND id = ?"), (scan_id,)).fetchone() is not None


def stored_user_agent(config_json: str | bytes | None) -> tuple[str | None, str | None]:
    """The browser name a scan sent, and the choice it came from, as stored.

    Continuing keeps the exact string the report started with, including one
    the person typed, which New scan never fills back in (``scan_settings``).
    It stays on the server.
    """
    try:
        stored: Any = json.loads(config_json or "{}")
    except (TypeError, ValueError):
        return None, None
    if not isinstance(stored, dict):
        return None, None
    agent = stored.get("user_agent")
    choice = stored.get("user_agent_choice")
    return (
        agent if isinstance(agent, str) and agent else None,
        choice if isinstance(choice, str) and choice else None,
    )


def with_stored_user_agent(
    config: CrawlConfig, config_json: str | bytes | None, *, server_user_agent: str
) -> CrawlConfig:
    """``config`` sending the same browser name the report started with."""
    agent, choice = stored_user_agent(config_json)
    if agent is None:
        return config
    chosen = agent != server_user_agent
    return replace(
        config,
        user_agent=agent,
        # robots.txt is matched against Axcess's own name whatever is sent,
        # as for a new scan (``scan_settings.build_crawl_config``).
        robots_user_agent=server_user_agent if chosen else None,
        user_agent_choice=choice if chosen else None,
    )


class ContinueScanRequest(BaseModel):
    """``POST /api/scans/{id}/continue``: what this run does, and the start
    address's sign-in, given again for a report that had one.

    Every field may be left out: the run then visits the pages and checks
    the documents the report missed, with the report's own limits, except
    the page limit, which starts where the dialog starts it
    (:func:`starting_page_limit`).
    """

    model_config = ConfigDict(extra="forbid")

    # Bounded like a header value; a site's password is never this long.
    user_name: str | None = Field(default=None, max_length=1024)
    password: str | None = Field(default=None, max_length=1024)
    #: Visit the pages the report found and did not visit.
    visit_pages: bool = True
    #: Check the documents the report did not get to.
    check_documents: bool = True
    # The run's limits. Left out: the report's own (the page limit:
    # :func:`starting_page_limit`). Checked by :func:`choice_refusal` with
    # New scan's own bounds and words.
    # ``max_pages`` counts the pages this run adds, as the crawl counts it.
    max_pages: int | None = None
    all_pages: bool = False
    max_depth: int | None = None
    max_documents: int | None = None
    all_documents: bool = False
    #: Sign in to Google first, for the Google files (New scan's "Sign in to
    #: Google for Google files"). Needs ``check_documents``.
    google_sign_in: bool = False
    #: Where the browser that loads the pages is for this run. Left out:
    #: the report's own. Only for a run that visits pages.
    browser_window: BrowserWindow | None = None


#: Shown when a run would visit no page and check no document.
NOTHING_CHOSEN = "Choose pages, documents or both to continue the scan."
#: Shown when the Google sign-in is asked for without the documents.
GOOGLE_NEEDS_DOCUMENTS = (
    "Sign in to Google for Google files needs “Check the documents not checked yet”. "
    "Turn that on, or turn the Google sign-in off."
)


def choice_refusal(request: ContinueScanRequest | None) -> tuple[list[str], str] | None:
    """``(fields, message)`` when the run would do nothing or a limit is out
    of range, else None."""
    if request is None:
        return None
    if not (request.visit_pages or request.check_documents):
        return ["visit_pages", "check_documents"], NOTHING_CHOSEN
    if request.google_sign_in and not request.check_documents:
        return ["google_sign_in"], GOOGLE_NEEDS_DOCUMENTS
    refused = limit_refusal(
        {
            "max_pages": request.max_pages,
            "max_depth": request.max_depth,
            "max_documents": request.max_documents,
        }
    )
    if refused is not None:
        return [refused[0]], refused[1]
    return None


def visits_pages(request: ContinueScanRequest | None) -> bool:
    """Whether the run visits pages (it does unless the person said not to)."""
    return request is None or request.visit_pages


def starting_page_limit(report_limit: int | None, pages_left: int) -> int | None:
    """Where a continued run's page limit starts: high enough for the pages left.

    The report's own page limit, raised to ``pages_left`` (the pages waiting
    within its link depth and the ones tried again), up to New scan's
    maximum. Never lower than the report's own: the run also visits the pages
    it finds on the way, as the report's runs did. None, no limit, when the
    report had none.
    """
    if report_limit is None:
        return None
    return min(max(report_limit, pages_left), PUBLIC_MAX_PAGES)


def apply_starting_page_limit(
    form: dict[str, Any], request: ContinueScanRequest | None, options: ContinueOptions | None
) -> None:
    """Start the run's page limit where the dialog starts it, in ``form``.

    So a request that leaves the limit out (the command, an agent) gets what
    the dialog would have shown. Before :func:`apply_choices`, which puts
    the person's own choice over it. A run that visits no page keeps the
    report's page limit (see there).
    """
    if options is None or not visits_pages(request) or form.get("max_pages") is None:
        return
    form["max_pages"] = options.max_pages


def apply_choices(form: dict[str, Any], request: ContinueScanRequest | None) -> None:
    """Put the person's limits for this run over the report's own, in ``form``.

    A limit for a part the run leaves out is not applied: a run that only
    checks documents keeps the report's page limit and link depth, so the
    report still says what its pages were visited with.
    """
    if request is None:
        return
    if request.visit_pages:
        if request.all_pages:
            form["max_pages"] = None
        elif request.max_pages is not None:
            form["max_pages"] = request.max_pages
        if request.max_depth is not None:
            form["max_depth"] = request.max_depth
        if request.browser_window is not None:
            # As New scan's form sends it (``browserWindowPatch``).
            form["show_browser"] = request.browser_window != "hidden"
            form["minimize_browser"] = request.browser_window == "minimized"
    if request.check_documents:
        if request.all_documents:
            form["max_documents"] = None
        elif request.max_documents is not None:
            form["max_documents"] = request.max_documents


#: Shown when a report that had a sign-in is continued without one.
SIGN_IN_NEEDED = (
    "This report's start address had a user name and password. Axcess does "
    "not keep them after a scan. Enter them again to continue the scan."
)


def had_start_sign_in(config_json: str | bytes | None) -> bool:
    """Whether the report's start address had a ``user:password@``."""
    try:
        stored: Any = json.loads(config_json or "{}")
    except (TypeError, ValueError):
        return False
    return isinstance(stored, dict) and stored.get("start_address_sign_in") is True


#: What a person must sign in to before a report can be continued.
SignInNeeded = Literal["site", "google", "address"]


def made_with_site_sign_in(config_json: str | bytes | None) -> bool:
    """Whether a sign-in scan made the report (its browser closed with it)."""
    return _stored(config_json).get("resumable", True) is False


def sign_in_needed(config_json: str | bytes | None) -> SignInNeeded | None:
    """Why a cut-off scan cannot carry on by itself: a sign-in to the site,
    or to Google, in a window, or the start address's user name and
    password. None when it can."""
    if made_with_site_sign_in(config_json):
        return "site"
    if _stored(config_json).get("google_sign_in") is True:
        return "google"
    return "address" if had_start_sign_in(config_json) else None


def sign_in_to_continue(
    seed_url: str, config_json: str | bytes | None, request: ContinueScanRequest | None
) -> StartSignIn | str | None:
    """The sign-in to continue with, ``None`` when the report had none, or
    the refusal message when it had one and none was given.

    A sign-in sent for a report that had none is ignored: the report goes on
    as it started, and nothing is sent to the site that it did not get
    before.
    """
    if not had_start_sign_in(config_json):
        return None
    if request is None or not (request.user_name or request.password):
        return SIGN_IN_NEEDED
    return sign_in_for(seed_url, username=request.user_name or "", password=request.password or "")


# ------------------------------------------------- what a report missed


class DepthCount(BaseModel):
    """Pages found this many clicks from the start page."""

    depth: int
    pages: int


class MissedDocuments(BaseModel):
    """Documents the report did not get to, by reason."""

    #: Over the scan's "Maximum documents to download".
    limit: int
    #: Not checked before the scan ended, or the check ran into an error.
    not_checked: int
    #: The download got no answer in time.
    timed_out: int
    #: Waiting to be checked when Axcess closed mid-scan.
    waiting: int
    #: Google files that need a Google sign-in. Only a run signed in to
    #: Google checks them again.
    google_sign_in: int = 0


class NotScannedCount(BaseModel):
    """Pages the report saved but could not scan, for one reason."""

    reason: PageReason
    #: Whose bot check, for ``bot_check`` when the page named it.
    bot_check: BotCheckService | None = None
    pages: int
    #: Whether Continue scan tries these pages again
    #: (``load_problems.continue_tries_again``).
    tried_again: bool


class ContinueOptions(BaseModel):
    """What Continue scan can add to one report, and its starting limits."""

    #: Made by a sign-in scan: its signed-in browser closed with it, so the
    #: run opens the sign-in window again before it starts.
    site_sign_in: bool
    #: Found within the link depth and not visited: over the page limit, or
    #: not reached before the scan ended.
    pages_waiting: int
    #: Pages tried again with the pages: those whose checks failed, and those
    #: saved as not loaded where trying again may help (no answer, a "not
    #: now" answer, a bot check).
    pages_failed: int
    #: In the report, and the scan stopped before their last check. The run does only
    #: the checks that are left (``audit.crawler.page_progress``).
    pages_half_checked: int = 0
    #: Every page saved but not scanned, by reason, most first; tried again
    #: or not.
    pages_not_scanned: list[NotScannedCount] = Field(default_factory=list)
    #: The report's latest "Scanning browser window", where the dialog's
    #: choice starts.
    browser_window: BrowserWindow = "hidden"
    #: Sitemaps the report's pages point to that no run read yet (stopped,
    #: over the sitemap caps or time limit): the run reads them first, and
    #: finds the pages they list (``sitemap_places``). 0 for a report made
    #: before they were kept; its run finds them in its saved pages.
    sitemaps_not_read: int = 0
    #: Found beyond the link depth, by depth. A deeper "Maximum link depth"
    #: adds the pages at each depth it reaches.
    pages_beyond_depth: list[DepthCount]
    documents: MissedDocuments
    #: Whether the report checked documents at all.
    documents_checked: bool
    #: Whether the report was signed in to Google for its Google files.
    google_sign_in_used: bool
    #: Where the dialog's limits start. None: no limit. The page limit is
    #: the report's latest, raised to the pages waiting
    #: (:func:`starting_page_limit`); the others are the report's latest.
    max_pages: int | None
    max_depth: int
    max_documents: int | None
    #: The start address had a user name and password, which Axcess does
    #: not keep; continuing asks for them again.
    sign_in_needed: bool

    def missed(self) -> int:
        """Everything the report missed, whatever the run's limits."""
        documents = self.documents
        return (
            self.pages_waiting
            + self.pages_failed
            + self.pages_half_checked
            + self.sitemaps_not_read
            + sum(count.pages for count in self.pages_beyond_depth)
            + documents.limit
            + documents.not_checked
            + documents.timed_out
            + documents.waiting
            + documents.google_sign_in
        )


#: How a report can end and still be continued.
_ENDED = ("completed", "interrupted", "failed")


def _stored(config_json: str | bytes | None) -> dict[str, Any]:
    try:
        stored: Any = json.loads(config_json or "{}")
    except (TypeError, ValueError):
        return {}
    return stored if isinstance(stored, dict) else {}


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _is_protected(conn: sqlite3.Connection, scan_id: int) -> bool:
    if not _has_protected_scans(conn):
        return False
    row = conn.execute("SELECT 1 FROM protected_scans WHERE scan_id = ?", (scan_id,)).fetchone()
    return row is not None


def _missed_pages(
    conn: sqlite3.Connection, scan_id: int, max_depth: int
) -> tuple[int, list[DepthCount]]:
    """Pages found and not visited: within ``max_depth``, and by depth beyond it.

    A report from before migration 0051 kept no list of the pages it found;
    only the addresses still waiting in its queue are known.
    """
    if not crawl_coverage.has_known(conn, scan_id):
        row = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE state IN ('pending', 'leased') "
            "AND json_extract(payload_json, '$.scan_id') = ?",
            (scan_id,),
        ).fetchone()
        return int(row[0]), []
    within = 0
    beyond: dict[int, int] = {}
    for page in crawl_coverage.unvisited_pages(conn, scan_id=scan_id):
        if page.min_depth <= max_depth:
            within += 1
        else:
            beyond[page.min_depth] = beyond.get(page.min_depth, 0) + 1
    return within, [DepthCount(depth=d, pages=n) for d, n in sorted(beyond.items())]


def _missed_documents(conn: sqlite3.Connection, scan_id: int) -> MissedDocuments:
    counts = {"limit": 0, "not_checked": 0, "timed_out": 0, "waiting": 0}
    rows = conn.execute(
        "SELECT status, reason, COUNT(*) AS n FROM linked_files WHERE scan_id = ? "
        "AND (status = 'pending' OR (status = 'could_not_check' AND reason IN (?, ?, ?))) "
        "GROUP BY status, reason",
        (scan_id, "not_checked", *MISSED_REASONS),
    ).fetchall()
    for row in rows:
        key = "waiting" if row["status"] == "pending" else str(row["reason"])
        counts[key] += int(row["n"])
    return MissedDocuments(**counts, google_sign_in=count_needing_google(conn, scan_id))


def _not_scanned(conn: sqlite3.Connection, scan_id: int) -> list[NotScannedCount]:
    """The report's saved pages that were not scanned, counted by reason."""
    counts: dict[tuple[str, str | None], NotScannedCount] = {}
    rows = conn.execute(
        "SELECT status_code, load_problem, bot_check, COUNT(*) AS n FROM pages "
        "WHERE scan_id = ? AND (status_code IS NULL OR status_code >= 400 "
        "OR load_problem IS NOT NULL) GROUP BY status_code, load_problem, bot_check",
        (scan_id,),
    ).fetchall()
    for row in rows:
        reason = page_reason(row["status_code"], row["load_problem"])
        if reason is None:
            continue
        bot = row["bot_check"] if reason == "bot_check" else None
        again = continue_tries_again(row["status_code"], row["load_problem"])
        key = (reason, bot)
        found = counts.get(key)
        if found is None:
            counts[key] = NotScannedCount(
                reason=reason, bot_check=bot, pages=int(row["n"]), tried_again=again
            )
        else:
            # One reason, several codes (500 and 503): tried again if any is.
            found.pages += int(row["n"])
            found.tried_again = found.tried_again or again
    return sorted(counts.values(), key=lambda count: (-count.pages, count.reason))


def _pages_tried_again(conn: sqlite3.Connection, scan_id: int) -> set[str]:
    """Pages Continue scan tries again: failed checks and saved pages
    (``orchestrator.retry_failed_pages``), each address once."""
    rows = conn.execute(
        "SELECT json_extract(payload_json, '$.url') AS url "  # noqa: S608 - no input in it
        "FROM jobs "
        "WHERE state = 'failed' "
        "AND json_extract(payload_json, '$.scan_id') = ? "
        # "+": from idx_pages_loading, not in address order from each page's own row.
        "UNION SELECT +p.url_normalized FROM pages p WHERE p.scan_id = ? AND "
        + CONTINUE_TRIES_AGAIN_SQL,
        (scan_id, scan_id),
    ).fetchall()
    return {str(row["url"]) for row in rows}


def _browser_window(show_browser: bool, minimize_browser: bool) -> BrowserWindow:
    if not show_browser:
        return "hidden"
    return "minimized" if minimize_browser else "shown"


def continue_options(conn: sqlite3.Connection, scan: Mapping[str, Any]) -> ContinueOptions | None:
    """What Continue scan can add to ``scan``; None while it runs, for a
    protected report, for a report that has not ended, and in a database
    too old to continue one in."""
    scan_id = int(scan["id"])
    if str(scan["status"]) not in _ENDED or not _can_run_here(conn) or _is_protected(conn, scan_id):
        return None
    config_json = scan.get("config_json")
    settings = snapshot_from_config(
        scan_id=scan_id, seed_url=str(scan["seed_url"]), config_json=config_json
    ).settings
    waiting, beyond = _missed_pages(conn, scan_id, settings.max_depth)
    tried_again = _pages_tried_again(conn, scan_id)
    failed = len(tried_again)
    half_checked = len(set(half_checked_pages(conn, scan_id)) - tried_again)
    return ContinueOptions(
        site_sign_in=made_with_site_sign_in(config_json),
        pages_waiting=waiting,
        pages_failed=failed,
        pages_half_checked=half_checked,
        pages_not_scanned=_not_scanned(conn, scan_id),
        browser_window=_browser_window(settings.show_browser, settings.minimize_browser),
        sitemaps_not_read=sitemap_places.count_not_read(conn, scan_id),
        pages_beyond_depth=beyond,
        documents=_missed_documents(conn, scan_id),
        documents_checked=not settings.skip_documents,
        google_sign_in_used=settings.google_sign_in,
        max_pages=starting_page_limit(
            None if settings.all_pages else settings.max_pages, waiting + failed + half_checked
        ),
        max_depth=settings.max_depth,
        max_documents=None if settings.all_documents else settings.max_documents,
        sign_in_needed=had_start_sign_in(config_json),
    )


def can_continue_report(conn: sqlite3.Connection, scan: Mapping[str, Any]) -> bool:
    """Whether Continue scan may carry ``scan`` on: it is not finished, or it
    missed pages or documents."""
    if can_continue(conn, int(scan["id"])):
        return True
    options = continue_options(conn, scan)
    return options is not None and options.missed() > 0


def _pages_finished_since(conn: sqlite3.Connection, scan_id: int, started_at: object) -> int:
    """How many pages a run that began at ``started_at`` finished.

    A page is saved before its last checks, so one still in the queue was
    cut off: the next run visits it again and counts it then. Counted here
    as well, it took two places in the page limit, and was never finished
    when it was the limit's last page.
    """
    row = conn.execute(
        "SELECT COUNT(*) FROM pages WHERE scan_id = ? "
        "AND datetime(fetched_at) >= datetime(?) AND url_normalized NOT IN ("
        "SELECT json_extract(payload_json, '$.url') FROM jobs "
        "WHERE state IN ('pending', 'leased') AND json_extract(payload_json, '$.scan_id') = ?)",
        (scan_id, str(started_at), scan_id),
    ).fetchone()
    return int(row[0])


def carry_on(
    conn: sqlite3.Connection,
    scan: Mapping[str, Any],
    *,
    check_documents: bool = True,
    crashed: bool = False,
) -> ContinueScanRequest | None:
    """What the scan cut off when Axcess closed does when it carries on by
    itself: the rest of the run that was cut off, within what that run's
    limits had left. None when it must not: it needs a person
    (:func:`sign_in_needed`), or has nothing left within its limits.

    ``check_documents``: whether the run was checking documents; a person
    can leave them out of a Continue scan. ``crashed``: Axcess did not quit
    but died. A run that finished no page before that does not carry on, so a
    page that makes Axcess crash cannot do it again at every start.
    """
    scan_id = int(scan["id"])
    config_json = scan.get("config_json")
    if (
        str(scan["status"]) != "interrupted"
        or _is_protected(conn, scan_id)
        or sign_in_needed(config_json) is not None
    ):
        return None
    runs = scan_runs.rows(conn, scan_id)
    if not runs:
        return None
    run = runs[-1]
    finished = _pages_finished_since(conn, scan_id, run["started_at"])
    if crashed and finished == 0:
        return None
    # A run's limit is null for no limit, and 0 when it visits no page.
    pages_left = None if run["max_pages"] is None else int(run["max_pages"]) - finished
    visit = can_continue(conn, scan_id) and (pages_left is None or pages_left > 0)
    documents = check_documents and _stored(config_json).get("linked_files_enabled") is True
    documents_left = None
    if documents and run["max_documents"] is not None:
        documents_left = int(run["max_documents"]) - downloads_since(
            conn, scan_id, run["started_at"]
        )
        documents = documents_left > 0
    if not visit:
        missed = _missed_documents(conn, scan_id)
        if not documents or missed.waiting + missed.not_checked == 0:
            return None
    return ContinueScanRequest(
        visit_pages=visit,
        check_documents=documents,
        all_pages=visit and pages_left is None,
        max_pages=pages_left if visit else None,
        max_depth=run["max_depth"] if visit else None,
        all_documents=documents and documents_left is None,
        max_documents=documents_left if documents else None,
    )


@dataclass(frozen=True)
class ContinueAfterSignIn:
    """A continued run waiting for its sign-in, to the site or to Google:
    what the sign-in keeps (``PendingSignIn.payload``) in place of a new
    scan's ``CrawlConfig``, until "I'm signed in, continue scan".
    """

    scan_id: int
    request: ContinueScanRequest | None
    config: CrawlConfig

    @classmethod
    def waiting(
        cls, scan_id: int, request: ContinueScanRequest | None, config: CrawlConfig
    ) -> ContinueAfterSignIn:
        """Kept without the start address's user name and password, which
        only ``config`` needs, for the crawl."""
        kept = request and request.model_copy(update={"user_name": None, "password": None})
        return cls(scan_id=scan_id, request=kept, config=config)


class RunPrepared(BaseModel):
    """What was put back in the queue for a continued run (for the log)."""

    run: int
    #: Pages the crawl was loading when Axcess closed (``queue.release_scan``).
    pages_released: int
    pages_queued: int
    failed_pages_retried: int
    #: Pages the scan stopped in the middle of.
    half_checked_pages: int
    documents_reopened: int


def prepare_run(
    conn: sqlite3.Connection,
    scan: Mapping[str, Any],
    request: ContinueScanRequest | None,
    config: CrawlConfig,
) -> RunPrepared:
    """Close the report's latest run, queue what the person chose, and mark
    the report running. ``config`` is the run's own (its limits applied).

    The run that ends gets the ending the report shows now, before its row
    reads "running" again (``scan_runs.close_latest``).
    """
    scan_id = int(scan["id"])
    coverage = scan_coverage(conn, scan, page_count=int(scan.get("page_count") or 0))
    if scan_runs.has_table(conn) and not coverage.runs:
        # A report made by a path that recorded no run: its first run is
        # recorded now, with the limits it ran with, so the next is its own.
        stored = _stored(scan.get("config_json"))
        scan_runs.begin(
            conn,
            scan_id,
            max_pages=coverage.page_limit,
            max_depth=coverage.depth_limit,
            max_documents=_int(stored.get("max_documents")),
        )
    ended = coverage.runs[-1].ended if coverage.runs else coverage.ended
    scan_runs.close_latest(conn, scan_id, ended="stopped" if ended == "running" else ended)
    # Before anything is queued, and also when the run visits no page: the
    # report has ended, so no worker holds these pages any more, and a page
    # left leased cannot be queued again (its dedupe key is taken).
    released = queue.release_scan(conn, scan_id)
    pages = failed = half_checked = documents = 0
    if config.visit_pages:
        failed = retry_failed_pages(conn, scan_id)
        half_checked = queue_half_checked_pages(conn, scan_id)
        pages = queue_missed_pages(conn, scan_id, max_depth=config.max_depth)
    if request is None or request.check_documents:
        documents = reopen_for_continuing(conn, scan_id, google_sign_in=config.google_sign_in)
    conn.execute(
        "UPDATE scans SET status = 'running', finished_at = NULL, failure_reason = NULL "
        "WHERE id = ?",
        (scan_id,),
    )
    run = len(scan_runs.rows(conn, scan_id)) + 1
    return RunPrepared(
        run=run,
        pages_released=released,
        pages_queued=pages,
        failed_pages_retried=failed,
        half_checked_pages=half_checked,
        documents_reopened=documents,
    )
