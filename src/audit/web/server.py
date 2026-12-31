"""Review UI backend, FastAPI JSON API + the React SPA shell.

All UI is served by the React bundle under ``/app/``; every data route
lives under ``/api/*``. The legacy Jinja/HTMX server-rendered pages have
been removed, this module is now the JSON surface, the SPA shell, blob
serving, and exports. Every request first passes the access gate in
``audit.web.access``.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import gzip
import json
import math
import re
import shutil
import sqlite3
import threading
from collections.abc import Callable, Coroutine, Iterator, Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING, Annotated, Any, Literal, cast
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import BackgroundTasks, Body, FastAPI, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)
from fastapi.staticfiles import StaticFiles
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    ValidationError,
    field_validator,
    model_validator,
)
from starlette.background import BackgroundTask
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from audit import __version__, coverage_matrix, evaluation, occurrence_reviews, terminal_command
from audit.ai.manager import AIManager
from audit.ai.model_client import (
    ModelEndpoint,
    ModelServiceError,
    endpoint_from_settings,
    loopback_url,
    make_model_client,
    open_model_http_client,
)
from audit.ai.state import AIConfig, ai_enabled, initialize_preferences, model_service
from audit.ai.state import effective_settings as effective_ai_settings
from audit.ai.state import load_config as load_ai_config
from audit.ai.state import semantic_model as ai_semantic_model
from audit.analyzer.alfa import availability as alfa_availability
from audit.analyzer.focus.probe import MAX_FOCUSABLE
from audit.analyzer.model_registry import get_pick
from audit.analyzer.semantic.registry import supported_criteria
from audit.blob_store import BlobStore
from audit.config import Settings, get_settings
from audit.crawler import bot_check_pause, live_progress, url_policy
from audit.crawler.js_fetcher import JsFetcher
from audit.crawler.orchestrator import (
    CrawlConfig,
    CrawlSummary,
    PageChecks,
    run_crawl,
)
from audit.crawler.search import SearchConfig, search_url_allowed
from audit.crawler.start_sign_in import strip_userinfo
from audit.crawler.user_agent import chosen_user_agent
from audit.db.reports import end_scan, scan_coverage
from audit.db.schema import MAX_STATUS_CHANGES, connect
from audit.element_words import MAX_TITLE_LENGTH
from audit.exports.audit_report import render_audit_report
from audit.exports.collector import DEFAULT_UI_BASE, ExportScan, collect_scan
from audit.exports.csv_export import render_csv
from audit.exports.fix_brief import render_fix_brief
from audit.exports.its_review import render_its_review
from audit.exports.jira_export import render_jira_csv
from audit.exports.json_export import render_json
from audit.exports.lsa_report import render_lsa_report
from audit.exports.markdown_report import render_markdown
from audit.exports.redaction import redact_export, scan_locators
from audit.image_addresses import address_sql, fill_older_reports, first_address_sql
from audit.labels import (
    CHECK_LABEL,
    CLICK_THROUGH,
    CLICK_THROUGH_STATE,
    click_through_states,
)
from audit.linked_files import hidden_links as hidden_links_module
from audit.linked_files.google_session import GoogleBrowserSession
from audit.logging import configure_logging, get_logger
from audit.protected.crypto import DeterministicLocalKms, ProtectedVault
from audit.protected.egress import may_hold_secret
from audit.protected.models import ProtectedScanStatus, normalize_exact_https_origin
from audit.protected.repository import (
    ProtectedDataError,
    destroy_protected_scan_key,
    get_protected_scan,
    purge_expired_protected_data,
    recover_stale_protected_run_leases,
)
from audit.protected.session import ManualAuthenticationSession
from audit.protected.vaults import resolve_configured_protected_vault
from audit.repeat_groups import (
    MAX_CONFIRMED_PROBLEMS,
    ConfirmedProblem,
    confirmed_problems,
    likeliest_first,
    with_words,
)
from audit.scan_defaults import SIGN_IN_DEFAULTS
from audit.suggest import repo as suggestion_repo
from audit.suggest import service as suggest_service
from audit.suggest.models import (
    FeedbackUpdate,
    OccurrenceKind,
    SuggestionAvailability,
    SuggestionCreate,
    SuggestionRecord,
)
from audit.suggest.provider import OllamaSuggestionProvider
from audit.suggest.provider import Provider as SuggestionProvider
from audit.suggest.queue import SuggestionWorker
from audit.suggest.verify import AxeFragmentVerifier
from audit.suggest.verify import Verifier as SuggestionVerifier
from audit.synthesizer.diff import compute_diff
from audit.terminal_command import TerminalCommandChange
from audit.wcag_version import (
    DEFAULT_WCAG_VERSION,
    WCAG_VERSIONS,
    WcagVersion,
    is_wcag_version,
    stored_wcag_version,
)
from audit.web import (
    alt_check_all,
    image_inventory,
    linked_files_queries,
    local_sign_in,
    pages_queries,
    program_access,
    security_log,
    start_address,
)
from audit.web.access import (
    HIDDEN_REPORTS_HEADER,
    PROGRAM_SCOPE_KEY,
    SAFE_METHODS,
    AccessGate,
    AccessPolicy,
    authority_hostname,
    is_loopback_host,
)
from audit.web.ai_api import build_ai_router
from audit.web.blob_response import blob_serving
from audit.web.comparison import (
    MAX_PAGE_SIZE,
    Category,
    ComparisonError,
    ComparisonResponse,
    Pipeline,
    SiteHistory,
    compare_reports,
    has_other_report,
    previous_scan_id,
    report_host_pattern,
    report_site,
    site_history,
)
from audit.web.continuing import (
    ContinueAfterSignIn,
    ContinueScanRequest,
    had_start_sign_in,
    sign_in_needed,
)
from audit.web.coverage_checks import CoverageChecksResponse, coverage_checks
from audit.web.coverage_status import ROADMAP, SHIPPED, roadmap_counts
from audit.web.export_options import ExportOptions, PanelFormat, build_export_options
from audit.web.export_readiness import (
    IncompleteEvaluationExportError,
    PublicExportReadiness,
    assess_public_export_readiness,
    label_draft_export,
    public_export_filename,
)
from audit.web.issue_share import IssueShareError, IssueShareResponse, issue_share
from audit.web.launch import take_launch_key
from audit.web.linked_files_queries import (
    DocumentHiddenLinksResponse,
    DocumentLinkStates,
    DocumentOnPage,
    ElementPlaceModel,
    LinkedFileCounts,
    PageHiddenLinksModel,
    ScanDocumentResponse,
    ScanDocumentsResponse,
    StateLinksModel,
    document_counts,
    scan_recorded_linked_files,
)
from audit.web.local_sign_in import (
    SIGN_IN_KEEP_MINUTES,
    EndedReason,
    PendingSignIn,
    SignInInProgressError,
    SignInRegistry,
)
from audit.web.open_links import add_open_link_routes
from audit.web.pages_queries import ScanPagesResponse
from audit.web.program_access import ProgramAccess
from audit.web.protected_api import build_protected_router
from audit.web.protected_auth import (
    require_protected_identity,
    require_protected_report_owner,
    require_same_origin,
)
from audit.web.scan_queue import (
    MAX_WAITING,
    ScanQueue,
    ScanQueueView,
    WaitingAdded,
    WaitingFullError,
    WaitingScan,
    WaitingUnavailableError,
    config_for,
)
from audit.web.scan_settings import (
    MAX_DOCUMENTS,
    MIN_LIMIT,
    ScanFormSettings,
    build_crawl_config,
    new_scan_form,
)
from audit.web.security_log import SecurityLog

log = get_logger(__name__)
#: A scan that signs in to Google, refused before its window opens while
#: another scan runs or waits (``audit.web.scan_queue``).
_SIGN_IN_NO_WAITING = (
    "A scan is already running. A scan that uses a sign-in does not wait in line. Start "
    "this scan when no scan is running or waiting."
)
#: How long quitting waits for a running scan to stop and close its browser
#: (``_stop_running_crawl``). The desktop backend gives up on the whole
#: shutdown a little after this (``audit.desktop_server``).
CRAWL_STOP_TIMEOUT_S = 15.0

_STATUS_OPTIONS = (
    "new",
    "reviewing",
    "in_progress",
    "remediated",
    "accepted_risk",
    "false_positive",
)
_CLASSIFICATION_OPTIONS = (
    "essential",
    "informational",
    "logo",
    "decorative",
    "no_meaningful_text",
)
_SEVERITY_OPTIONS = ("critical", "major", "minor", "info")
_DESTRUCTIVE_TRANSITIONS = {"accepted_risk", "false_positive", "remediated"}
_PAGE_SIZE = 50
_CONTENT_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


class ElementToInclude(BaseModel):
    """The occurrences on one more element of the page, which a "yes" includes."""

    model_config = ConfigDict(extra="forbid")

    a11y_finding_ids: list[int] = Field(
        default_factory=list, max_length=occurrence_reviews.MAX_REPEATS_PER_SAVE
    )
    page_image_ids: list[int] = Field(
        default_factory=list, max_length=occurrence_reviews.MAX_REPEATS_PER_SAVE
    )


class OccurrenceReviewRequest(BaseModel):
    """A person's review of the occurrences on one circled element."""

    model_config = ConfigDict(extra="forbid")

    a11y_finding_ids: list[int] = Field(
        default_factory=list, max_length=occurrence_reviews.MAX_OCCURRENCES_PER_SAVE
    )
    page_image_ids: list[int] = Field(
        default_factory=list, max_length=occurrence_reviews.MAX_OCCURRENCES_PER_SAVE
    )
    #: None: not checked yet. "report": a confirmed problem. "repeat": the
    #: same as one already confirmed. "not_a_problem": also sets the status
    #: "Not a problem". Leave it out to save the notes only and keep each
    #: occurrence's answer, as the inspector does while a person types.
    decision: occurrence_reviews.Decision | None = None
    #: Leave out (or null) to keep each occurrence's notes, as putting an
    #: answer back does.
    notes: str | None = Field(default=None, max_length=occurrence_reviews.MAX_NOTES_LENGTH)
    #: What to call a confirmed problem. "" goes back to the element's own words.
    title: str | None = Field(default=None, max_length=MAX_TITLE_LENGTH)
    #: For "repeat": which confirmed problem it is the same as (its ``id``). Several
    #: for an image with several files, which has a problem for each.
    repeat_of: (
        int | Annotated[list[int], Field(max_length=occurrence_reviews.MAX_REPEATS_PER_SAVE)] | None
    ) = None
    #: Others on this page that a "yes" includes, as repeats of the problem.
    repeat_elements: list[ElementToInclude] = Field(
        default_factory=list, max_length=occurrence_reviews.MAX_REPEATS_PER_SAVE
    )


class OccurrenceReviewResponse(BaseModel):
    """The review as stored: notes and title are trimmed and redacted.

    That of the first occurrence the save named. ``named`` has each one's.
    """

    id: int
    decision: occurrence_reviews.Decision | None
    notes: str
    title: str
    repeat_of: int | None
    updated_at: str
    #: Each occurrence that the save named, as it is stored now, changed or not.
    named: list[occurrence_reviews.ReviewedOccurrence]
    #: Those it was asked to include and left alone: their element had an answer by then.
    kept: list[occurrence_reviews.ReviewedOccurrence]
    #: Every review in the report that this save changed, the ones it named
    #: included.
    changed: list[occurrence_reviews.ReviewChange]
    #: Where the repeats of a problem that it took back went, and how many.
    moved: list[occurrence_reviews.MovedRepeats]


class PageReviewsResponse(BaseModel):
    """The reviews on one page, as they are stored now."""

    reviews: list[occurrence_reviews.ReviewedOccurrence]


class ConfirmedProblemsResponse(BaseModel):
    """What the occurrences of one issue type can be repeats of, on every page."""

    #: The part that was asked for. The total counts them all.
    confirmed: list[ConfirmedProblem]
    total_confirmed: int


class UndoReviewRequest(BaseModel):
    """What to put back: each review that a save changed, and what it said before."""

    model_config = ConfigDict(extra="forbid")

    #: At most ``MAX_STATUS_CHANGES``. ``undo_save`` counts them, so that a
    #: person who has more reads why.
    changed: list[occurrence_reviews.ToPutBack]


class UndoReviewResponse(BaseModel):
    """What the undo did."""

    #: Every review in the report that it changed.
    changed: list[occurrence_reviews.ReviewChange]
    #: Those that got another answer, or another status, since. They keep it.
    kept: list[occurrence_reviews.ReviewedOccurrence]


#: As the form says it, for a program that sends another address.
_SIGN_IN_ADDRESS = (
    "The address of a scan with a sign-in must start with https:// and be a public website's, "
    "with no user name or password and nothing after a ? or #."
)


class LocalLoginScanRequest(BaseModel):
    """Local-only manual-login scan input, never credentials or browser state."""

    # Each setting's default is in ``audit.scan_defaults``, with the reasons;
    # the form reads the same file.
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    seed_url: str = Field(min_length=12, max_length=2048)
    # For an address with wildcards that names no one site: the site to start
    # at, and to sign in on (``audit.web.start_address``).
    start_at: str = Field(default="", max_length=2048)
    approved_auth_origins: tuple[str, ...] = Field(default=(), max_length=32)
    authorization_acknowledged: bool
    max_pages: int = Field(default=SIGN_IN_DEFAULTS["max_pages"], ge=1, le=10_000)
    # "Scan every page it finds": no page limit. ``max_pages`` then only
    # keeps the form's value. Offered in sign-in scans since 2026-11-16
    # (the developer's decision: the sign-in form offers every setting the
    # public form does).
    all_pages: bool = SIGN_IN_DEFAULTS["all_pages"]
    max_depth: int = Field(default=SIGN_IN_DEFAULTS["max_depth"], ge=1, le=20)
    rps: float = Field(default=SIGN_IN_DEFAULTS["rps"], ge=0.1, le=5.0)
    # "Pages at once (workers)": one signed-in tab per worker. Each tab after
    # the first holds a copy of the sign-in.
    workers: int = Field(default=SIGN_IN_DEFAULTS["workers"], ge=1, le=8)
    show_browser: bool = SIGN_IN_DEFAULTS["show_browser"]
    # "Open but minimized" (2026-12-14): with ``show_browser``, the scan
    # stays in the browser the person signed in to, kept minimized.
    minimize_browser: bool = SIGN_IN_DEFAULTS["minimize_browser"]
    whole_host: bool = SIGN_IN_DEFAULTS["whole_host"]
    # The settings below joined the sign-in scan on 2026-11-16, so its form
    # offers every setting the public form does (the developer's decision).
    # Before that a sign-in scan stayed on the exact host, ignored
    # robots.txt, always rendered, always ran the focus and page code
    # checks, never ran the AI review, the visual check or the form error
    # check, and always sent Axcess's own browser name.
    include_subdomain: bool = SIGN_IN_DEFAULTS["include_subdomain"]
    ignore_robots: bool = SIGN_IN_DEFAULTS["ignore_robots"]
    # Load each page's code without running its scripts, through the
    # signed-in browser's own request client (its cookies), never an
    # anonymous request (``AuthenticatedStaticFetcher``).
    static_only: bool = SIGN_IN_DEFAULTS["static_only"]
    skip_focus: bool = SIGN_IN_DEFAULTS["skip_focus"]
    skip_markup: bool = SIGN_IN_DEFAULTS["skip_markup"]
    # The document check, through the signed-in browser (2026-11-16).
    skip_documents: bool = SIGN_IN_DEFAULTS["skip_documents"]
    # "Sign in to Google for Google files" (2026-11-26): after the site
    # sign-in, a second, separate Google window. Its session is used by the
    # document check alone, for Google files; needs the document check.
    google_sign_in: bool = SIGN_IN_DEFAULTS["google_sign_in"]
    # "Maximum documents to download" and "Download every document it finds"
    # (2026-12-18), as in a public scan: the sign-in form offers every
    # setting the public form does.
    max_documents: int = Field(
        default=SIGN_IN_DEFAULTS["max_documents"], ge=MIN_LIMIT, le=MAX_DOCUMENTS
    )
    all_documents: bool = SIGN_IN_DEFAULTS["all_documents"]
    skip_semantic: bool = SIGN_IN_DEFAULTS["skip_semantic"]
    skip_visual: bool = SIGN_IN_DEFAULTS["skip_visual"]
    skip_forms: bool = SIGN_IN_DEFAULTS["skip_forms"]
    send_empty_forms: bool = SIGN_IN_DEFAULTS["send_empty_forms"]
    let_buttons_send: bool = SIGN_IN_DEFAULTS["let_buttons_send"]
    user_agent_choice: str | None = SIGN_IN_DEFAULTS["user_agent_choice"]
    user_agent: str | None = Field(default=None, max_length=1024)
    scan_engine: Literal["axe", "alfa", "both"] = SIGN_IN_DEFAULTS["scan_engine"]
    axe_level: Literal["A", "AA", "AAA"] = SIGN_IN_DEFAULTS["axe_level"]
    wcag_version: WcagVersion = SIGN_IN_DEFAULTS["wcag_version"]
    skip_interaction: bool = SIGN_IN_DEFAULTS["skip_interaction"]
    skip_keyboard: bool = SIGN_IN_DEFAULTS["skip_keyboard"]
    skip_responsive: bool = SIGN_IN_DEFAULTS["skip_responsive"]
    skip_ocr: bool = SIGN_IN_DEFAULTS["skip_ocr"]
    skip_vlm: bool = SIGN_IN_DEFAULTS["skip_vlm"]
    skip_rendered_storage: bool = SIGN_IN_DEFAULTS["skip_rendered_storage"]
    image_analysis_acknowledged: bool = False
    search: SearchConfig | None = None

    @field_validator("approved_auth_origins")
    @classmethod
    def normalize_auth_origins(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        normalized = tuple(normalize_exact_https_origin(value) for value in values)
        if len(set(normalized)) != len(normalized):
            raise ValueError("sign-in origins contain duplicates")
        return normalized

    #: Where an address with wildcards starts (``start_address``); the
    #: endpoint settles its www. fallback. Never posted.
    _start: start_address.StartChoice | None = PrivateAttr(default=None)

    @property
    def start_choice(self) -> start_address.StartChoice | None:
        return self._start

    @model_validator(mode="after")
    def validate_local_login_scope(self) -> LocalLoginScanRequest:
        if not self.authorization_acknowledged:
            raise ValueError("Confirm that the site owner allows this accessibility scan.")
        # An address with wildcards: the sign-in and the scan start at one
        # real site, and every check below reads that site's address.
        start = start_address.read_start_address(self.seed_url, self.start_at)
        if start is not None:
            self._start = start
            self.seed_url = start.seed_url
            self.include_subdomain = self.include_subdomain or start.subdomains
        try:
            parsed = urlsplit(self.seed_url)
            _ = normalize_exact_https_origin(f"{parsed.scheme}://{parsed.netloc}")
        except ValueError as exc:
            raise ValueError(_SIGN_IN_ADDRESS) from exc
        if (
            parsed.scheme.lower() != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(_SIGN_IN_ADDRESS)
        if not self.skip_vlm and self.skip_ocr:
            raise ValueError("The AI image check needs the check that reads text in images.")
        if self.google_sign_in and self.skip_documents:
            # Only the document check uses the Google sign-in; without it a
            # Google window would open for nothing.
            raise ValueError(
                "Sign in to Google for Google files needs the check of the documents "
                "the pages link to. Turn that check on, or turn off the Google sign-in."
            )
        from audit.web.scan_settings import user_agent_refusal

        refusal_ua = user_agent_refusal(
            {"user_agent_choice": self.user_agent_choice, "user_agent": self.user_agent}
        )
        if refusal_ua is not None:
            raise ValueError(refusal_ua[1])
        if (not self.skip_ocr or not self.skip_vlm) and not self.image_analysis_acknowledged:
            raise ValueError(
                "Confirm that Axcess may save images from signed-in pages, and their text, on "
                "this computer."
            )
        if self.search:
            # Name the single setting at fault. The combined message could
            # not distinguish an unusable engine from a page URL outside the
            # scan scope, and both were reported the same way.
            refusal = _search_setup_refusal(
                self.search,
                seed_url=self.seed_url,
                whole_host=self.whole_host,
                signed_in=True,
            )
            if refusal:
                raise ValueError(refusal)
        return self

    @property
    def target_origin(self) -> str:
        parsed = urlsplit(self.seed_url)
        return normalize_exact_https_origin(f"{parsed.scheme}://{parsed.netloc}")

    @property
    def chosen_user_agent(self) -> str | None:
        """The browser name to send, or None for Axcess's own."""
        return chosen_user_agent(
            {"user_agent_choice": self.user_agent_choice, "user_agent": self.user_agent}
        )


@dataclass
class _LocalLoginRun:
    """One sign-in scan, from "I'm signed in, start scan" until it ends.

    Before that press the sign-in is a ``PendingSignIn`` in the sign-in
    registry, with no scan row; this run exists only once the scan does.
    """

    scan_id: int
    session: ManualAuthenticationSession
    status: str = "verifying_authentication"
    error: str | None = None
    browser_backgrounded: bool = False
    # "Open but minimized": the scan runs in the signed-in window, kept
    # minimized. Closing that window still stops the scan, so the progress
    # page keeps its note, in other words.
    browser_minimized: bool = False
    # A Continue scan's run: the report held pages before it.
    continued: bool = False
    task: asyncio.Task[Any] | None = None
    # "Sign in to Google for Google files" (2026-11-26): the Google
    # sign-in, a browser of its own, handed to the document check only
    # (``run_crawl(google_files=...)``), never to ``session`` or the page
    # checks. None without the switch.
    google: GoogleBrowserSession | None = None


# A sign-in ID as ``SignInRegistry`` issues it (``secrets.token_urlsafe``).
_SIGN_IN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
# How often, at most, the server checks a closed sign-in window's clock when
# no page is asking. Pages that poll also check it on every request.
_SIGN_IN_WATCH_S = 5.0
_SIGN_IN_FAILED_MESSAGE = (
    "Axcess could not open the sign-in window. Check the website address and "
    "that Chromium for Playwright is installed, then try again."
)
_SIGN_IN_ENDED_MESSAGE: dict[str, str] = {
    "expired": (
        f"Your sign-in was kept for {SIGN_IN_KEEP_MINUTES} minutes without use, so Axcess "
        "forgot it. Open the browser to sign in again."
    ),
    "cancelled": "This sign-in was cancelled. Open the browser to sign in again.",
    "failed": _SIGN_IN_FAILED_MESSAGE,
}


class SignInGoogleStep(BaseModel):
    """The Google window of a sign-in scan with "Sign in to Google for Google
    files" (2026-11-26): its state only. Never session data, no address the
    browser visited, no account name."""

    status: Literal["opening_browser", "awaiting_authentication", "failed"]
    window_open: bool = False
    error: str | None = None


class LocalSignInResponse(BaseModel):
    """A sign-in in progress, before any scan exists. Never session data.

    ``site`` is the host being signed in to and ``settings`` the New scan
    form's own fields (the same allow-list as ``/api/scans/{id}/settings``),
    so the form can be refilled. No URL the browser visited, no cookie, no
    storage, no credential.
    """

    sign_in_id: str
    status: Literal["opening_browser", "awaiting_authentication", "cancelled", "expired", "failed"]
    site: str | None = None
    window_open: bool = False
    error: str | None = None
    keep_minutes: int = SIGN_IN_KEEP_MINUTES
    forget_in_seconds: int | None = None
    already_waiting: bool = False
    settings: ScanFormSettings | None = None
    # The report this sign-in continues (Continue scan, 2026-12-22); None for
    # a new scan. New scan leaves such a sign-in to that report's dialog.
    continues_report: int | None = None
    # The Google step, once "next: sign in to Google" was pressed; None
    # before that and in a scan without the Google sign-in.
    google: SignInGoogleStep | None = None


# Google sign-in for a public scan's Google files (2026-11-26), before the
# scan exists. Its words, in one place so the tests can pin them.
_GOOGLE_NOT_SIGNED_IN = (
    "Google says you are not signed in yet. Finish signing in in the Google window, then try again."
)
# A closed Google window is reopened like a closed site sign-in window
# (2026-11-26): the same answers as ``api_reopen_local_sign_in``, for Google.
_GOOGLE_ALREADY_OPEN = "The Google window is already open."
_GOOGLE_REOPEN_FAILED = (
    "Axcess could not reopen the Google window. Your Google sign-in is still kept. "
    "Try again, or start the scan."
)
_GOOGLE_OPEN_FAILED = (
    "Axcess could not open the Google window. Check that Chromium for Playwright is "
    "installed, then try again."
)
_GOOGLE_LOCAL_ONLY = (
    "Google sign-in works only on the computer that runs Axcess: the Google window opens there."
)
# The same, for the Google step of a sign-in scan (2026-11-26), whose cancel
# button is "Cancel sign-in": it ends the site sign-in and the Google one.
_SIGN_IN_GOOGLE_FIRST = "Sign in to Google first."
_SIGN_IN_GOOGLE_OPENING = "Wait for the Google window to open, then sign in to Google."
_SIGN_IN_GOOGLE_HANDOVER_FAILED = (
    "Axcess could not move your Google sign-in to the scan. It signed out of Google and "
    "deleted that browser's data. Your sign-in to the site is still kept. Sign in to "
    "Google again, then start the scan."
)
_SIGN_IN_GOOGLE_NOT_ASKED = (
    "This scan does not sign in to Google. To check Google files with a Google sign-in, "
    "cancel this sign-in and turn on Sign in to Google for Google files."
)


class GoogleSignInResponse(BaseModel):
    """A Google sign-in in progress, before its public scan exists.

    Never session data: no cookie, no address the browser visited, no
    account name. ``settings`` are the New scan form's own fields, so the
    form can be refilled.
    """

    sign_in_id: str
    status: Literal["opening_browser", "awaiting_authentication", "cancelled", "expired", "failed"]
    window_open: bool = False
    error: str | None = None
    keep_minutes: int = SIGN_IN_KEEP_MINUTES
    already_waiting: bool = False
    settings: ScanFormSettings | None = None
    #: The report this sign-in continues (Continue scan, 2026-12-19); None
    #: for a new scan. Its ``settings`` are then None: nothing refills New scan.
    continues_report: int | None = None


class CurrentGoogleSignInResponse(BaseModel):
    """``GET /api/google-sign-ins/current``: the waiting Google sign-in, if any.

    The same answer, for the same reason, as ``CurrentLocalSignInResponse``:
    New scan returns to a sign-in still waiting after the person left it.
    """

    sign_in: GoogleSignInResponse | None


class CurrentLocalSignInResponse(BaseModel):
    """``GET /api/local-sign-ins/current``: the waiting sign-in, if any."""

    sign_in: LocalSignInResponse | None


class _ProtectedRequestBodyTooLargeError(Exception):
    """Stop parsing a protected request once its streaming body cap is exceeded."""


class _ProtectedRequestBodyLimitMiddleware:
    """Bound protected HTTP bodies before FastAPI/Pydantic buffers them.

    The protected browser and companion endpoints authenticate inside their
    route handlers. FastAPI normally reads a typed body *before* calling that
    handler, so a handler-level length check cannot prevent an unauthenticated
    chunked request from consuming process memory. This outer ASGI middleware
    rejects known oversized ``Content-Length`` values and counts every body
    chunk before it reaches the framework parser.
    """

    def __init__(self, app: ASGIApp, *, db_path: Path, max_body_bytes: int) -> None:
        self.app = app
        self.db_path = db_path
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not _is_protected_request_path(
            scope["path"], self.db_path, scope
        ):
            await self.app(scope, receive, send)
            return

        declared_length = _request_content_length(scope)
        if declared_length is not None:
            if declared_length < 0:
                await _send_protected_request_error(
                    scope,
                    receive,
                    send,
                    status_code=400,
                    detail="Invalid protected request length.",
                )
                return
            if declared_length > self.max_body_bytes:
                await _send_protected_request_error(
                    scope,
                    receive,
                    send,
                    status_code=413,
                    detail="Protected request body is too large.",
                )
                return

        received_bytes = 0
        too_large = False

        async def limited_receive() -> Message:
            nonlocal received_bytes, too_large
            message = await receive()
            if message["type"] == "http.request":
                received_bytes += len(message.get("body", b""))
                if received_bytes > self.max_body_bytes:
                    too_large = True
                    raise _ProtectedRequestBodyTooLargeError
            return message

        try:
            await self.app(scope, limited_receive, send)
        except Exception:
            # Asked of the flag, not of the exception's type: Starlette's
            # middleware layers pass it on inside an ExceptionGroup (seen with
            # 1.10), and the answer was then a 500.
            if not too_large:
                raise
            # This occurs while FastAPI is trying to parse a request body, so
            # no endpoint response has started yet. Return a fixed error which
            # cannot echo a target URL, pairing code, or JSON fragment.
            await _send_protected_request_error(
                scope,
                receive,
                send,
                status_code=413,
                detail="Protected request body is too large.",
            )


def _request_content_length(scope: Scope) -> int | None:
    """Parse one unambiguous ASGI Content-Length value, if supplied.

    A duplicate or malformed value is invalid rather than an excuse to defer
    all bounds to a potentially unbounded body stream.
    """

    values = [
        value for name, value in scope.get("headers", []) if name.lower() == b"content-length"
    ]
    if not values:
        return None
    try:
        decoded = [value.decode("ascii") for value in values]
        if len(set(decoded)) != 1:
            return -1
        length = int(decoded[0])
    except (UnicodeDecodeError, ValueError):
        return -1
    return length if length >= 0 else -1


async def _send_protected_request_error(
    scope: Scope,
    receive: Receive,
    send: Send,
    *,
    status_code: int,
    detail: str,
) -> None:
    """Emit a fixed, non-cacheable error without consuming an oversized body."""

    response = JSONResponse(
        {"detail": detail},
        status_code=status_code,
        headers={
            "Cache-Control": "no-store, private, max-age=0",
            "Pragma": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )
    await response(scope, receive, send)


class EvaluationUpdate(BaseModel):
    """Editable expert-review metadata; crawler evidence remains immutable."""

    model_config = ConfigDict(extra="forbid")

    target_standard: str | None = Field(default=None, max_length=64)
    target_level: Literal["A", "AA", "AAA"] | None = None
    purpose: str | None = Field(default=None, max_length=4000)
    scope_included: str | None = Field(default=None, max_length=12000)
    scope_excluded: str | None = Field(default=None, max_length=12000)
    sample_description: str | None = Field(default=None, max_length=12000)
    reviewer: str | None = Field(default=None, max_length=256)
    methods_note: str | None = Field(default=None, max_length=12000)
    limitations: str | None = Field(default=None, max_length=12000)
    status: Literal["draft", "in_progress", "completed"] | None = None


class ManualCheckUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: Literal["not_started", "pass", "fail", "not_tested", "needs_follow_up"]
    rationale: str = Field(default="", max_length=12000)


class ManualEvidenceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str = Field(min_length=1, max_length=12000)
    page_id: int | None = Field(default=None, ge=1)
    evidence_url: str = Field(default="", max_length=4096)


class GzippedJsonResponse(JSONResponse):
    """``JSONResponse`` that gzips bodies above a size floor.

    Used only by the Page/DOM inspector, whose rendered-DOM payload can be
    several megabytes of highly compressible HTML inside JSON, gzip cuts
    the transfer several-fold. The floor keeps tiny responses (and the CPU
    spent re-encoding them) off the table. ``mtime=0`` keeps the encoding
    deterministic. Everything else, serialization, content-length, status,
    and background handling, stays exactly as ``JSONResponse`` does it.
    """

    min_body_bytes: int = 1024

    def __init__(
        self,
        content: Any,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
        media_type: str | None = None,
        background: BackgroundTask | None = None,
        *,
        accept_gzip: bool = True,
        min_body_bytes: int = 1024,
    ) -> None:
        self.accept_gzip = accept_gzip
        self.min_body_bytes = min_body_bytes
        self._was_gzipped = False
        super().__init__(content, status_code, headers, media_type, background)

    def render(self, content: Any) -> bytes:
        body = super().render(content)
        if self.accept_gzip and self.status_code == 200 and len(body) >= self.min_body_bytes:
            self._was_gzipped = True
            return gzip.compress(body, compresslevel=6, mtime=0)
        return body

    def init_headers(self, headers: Mapping[str, str] | None = None) -> None:
        super().init_headers(headers)
        if self._was_gzipped:
            self.raw_headers.append((b"content-encoding", b"gzip"))
            self.raw_headers.append((b"vary", b"Accept-Encoding"))


_EXPORT_RENDERERS: dict[str, Any] = {
    "csv": render_csv,
    "json": render_json,
    "jira": render_jira_csv,
    "markdown": render_markdown,
    # `audit`, `xlsx` and `its` are rendered via a special-case branch in the
    # route handler because they need the live `conn` (not just the collector
    # result) to build their issue tables. The entries here exist only so
    # the format-validation check (`fmt in _EXPORT_RENDERERS`) accepts them;
    # the values are unused for those formats.
    "audit": render_audit_report,
    # The LSA audit report: the College of LSA's audit workbook, filled in.
    "xlsx": render_lsa_report,
    # The U-M ITS Accessibility Team's Technical Review template, filled in.
    "its": render_its_review,
    # The coding-agent fix brief also needs the live `conn` (it reads the
    # issue list), so it has its own branch in `render_public_export`.
    "brief": render_fix_brief,
}
_EXPORT_MEDIA_TYPES = {
    "csv": "text/csv; charset=utf-8",
    "json": "application/json; charset=utf-8",
    "jira": "text/csv; charset=utf-8",
    "markdown": "text/markdown; charset=utf-8",
    "audit": "text/markdown; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "its": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "brief": "text/markdown; charset=utf-8",
}
_EXPORT_EXTENSIONS = {
    "csv": "csv",
    "json": "json",
    "jira": "jira.csv",
    "markdown": "md",
    "audit": "audit.md",
    "xlsx": "xlsx",
    "its": "its.xlsx",
    "brief": "fix-brief.md",
}
#: Formats that are always redacted, whatever the ``redact`` query asks: the
#: fix brief is made to be handed to a coding agent, so it never carries the
#: unredacted evidence.
_ALWAYS_REDACTED_FORMATS = frozenset({"brief"})

_BASE_DIR = Path(__file__).resolve().parent
_FRONTEND_DIST = _BASE_DIR / "frontend" / "dist"
# Favicon lives under frontend/public/ as the source of truth (Vite copies it
# verbatim into dist/ on build). We resolve at request time rather than import
# time so a fresh build is picked up without restarting the server, and so
# tests that haven't run `npm run build` still get a 200 from the public copy.
_FAVICON_PUBLIC = _BASE_DIR / "frontend" / "public" / "favicon.svg"
_FAVICON_DIST = _FRONTEND_DIST / "favicon.svg"


def _favicon_path() -> Path:
    """Return the deployed favicon if a build exists, else the source copy."""
    return _FAVICON_DIST if _FAVICON_DIST.is_file() else _FAVICON_PUBLIC


def _protected_scan_capability(
    settings: Settings,
    vault: ProtectedVault | None,
) -> tuple[bool, str | None]:
    """Return a non-secret deployment readiness summary for manual sign-in scans."""
    if not settings.protected_scans_enabled:
        return False, "Protected sign-in scanning is not enabled on this Axcess server."

    proxy_ready = bool(settings.protected_proxy_hmac_secret.get_secret_value().strip())
    agent_proxy_ready = bool(settings.protected_agent_proxy_hmac_secret.get_secret_value().strip())
    try:
        parsed = urlsplit(settings.protected_public_origin.strip())
        _ = parsed.port  # Validate an explicitly supplied port.
        origin_ready = (
            parsed.scheme.lower() == "https"
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and parsed.path in {"", "/"}
            and not parsed.query
            and not parsed.fragment
        )
    except ValueError:
        origin_ready = False
    vault_ready = vault is not None and vault.supports_irreversible_scan_key_destruction
    if not (proxy_ready and agent_proxy_ready and origin_ready and vault_ready):
        return (
            False,
            "Protected sign-in scanning is enabled but its identity, companion, or "
            "managed-key deployment setup is incomplete.",
        )
    return True, None


# Plain-language names for the request fields the scan forms expose. A
# dotted path is accurate but "search.fields.0.value" is not what the form
# calls the box the auditor typed into, and naming the wrong thing is how a
# search term ended up in the "Search page URL" field in the first place.
_REQUEST_FIELD_LABELS: dict[str, str] = {
    "url": "Starting URL",
    "seed_url": "Starting URL",
    "scan_engine": "Engine",
    "search": "Search-driven pages",
    "search.confirmed": "Search authorization checkbox",
    "search.page_url": "Search page URL",
    "search.fields": "Search fields",
    "search.fields.by": "Search field match type",
    "search.fields.target": "Search field label or selector",
    "search.fields.value": "Search field value",
    "search.fields.kind": "Search field type",
    "search.submit.target": "Search button label or selector",
    "search.next_button.target": "Next results button label or selector",
    "search.results_selector": "Search result CSS selector",
    "search.max_results": "Maximum results",
    "search.max_result_pages": "Maximum result pages",
    "search.timeout_ms": "Search timeout",
}


def _search_setup_refusal(
    search: SearchConfig,
    *,
    seed_url: str,
    whole_host: bool,
    static_only: bool = False,
    signed_in: bool = False,
) -> str:
    """Return the one setting that makes a configured search unusable.

    Each cause has its own fix, and they are not interchangeable: an
    out-of-scope page URL is corrected in a different box from Fast scan.
    Returns an empty string when the setup is usable. Alfa alone may search
    in either scan type since 2026-11-23: it checks the crawler's own tab.
    """

    if static_only:
        return (
            "Search-driven pages: unavailable in static-only mode, "
            "because searching needs Axcess' browser."
        )
    if not search_url_allowed(search, seed_url, whole_host=whole_host):
        return (
            "Search page URL: must be a full http:// or https:// address inside this "
            "scan's scope, or blank to search the starting page. Search words belong "
            "in a search field value, not here."
        )
    if signed_in and search.page_url and may_hold_secret(url_policy.normalize(search.page_url)):
        # Said here, before the person signs in. The scan opens no such page
        # (``create_shared_js_fetcher``), so it would search nothing. The starting page is
        # fine: the scan takes such a part out of its address (``enter_scan_mode``).
        return (
            "Search page URL: a sign-in scan opens no address with a part such as "
            "?state= or ?token=, which can hold a secret. Leave that part out, or leave "
            "this blank to search the starting page."
        )
    return ""


def _validation_error_body(
    exc: RequestValidationError | ValidationError, *, prefix: str = ""
) -> dict[str, Any]:
    """Name the setting that failed without echoing what was submitted.

    FastAPI's default 422 embeds the rejected ``input``. For these forms that
    input is the whole scan request, and the browser client then truncates
    the body to a couple of hundred characters, which is exactly long enough
    to lose the field name and keep the payload. Pydantic's ``msg`` is
    generated from the schema, never from the value, so it is safe to return;
    ``input`` and ``ctx`` are dropped.
    """

    messages: list[str] = []
    fields: list[str] = []
    for error in exc.errors()[:3]:
        location = [
            str(item)
            for item in error.get("loc", ())
            if item not in {"body", "query", "path", "header", "cookie"}
        ]
        # ``prefix`` names the sub-model when a nested config is validated on
        # its own, so its errors still read as "Search page URL" rather than
        # the bare "page_url" the sub-model reports.
        location = [*prefix.split("."), *location] if prefix else location
        path = ".".join(item for item in location if not item.isdigit())
        index = next((int(item) for item in location if item.isdigit()), None)
        label = _REQUEST_FIELD_LABELS.get(path, path or "Request")
        if index is not None:
            label = f"{label} #{index + 1}"
        detail = str(error.get("msg") or "is not valid").removeprefix("Value error, ")
        if error.get("type") == "extra_forbidden":
            # The reported case: a browser tab newer than the server process,
            # which had started before the setting existed and does not reload.
            detail += ", this Axcess server does not know this setting; restart it."
        messages.append(f"{label}: {detail}"[:200])
        if path:
            fields.append(path)
    if not messages:
        messages.append("Request: the submitted settings are not valid.")
    remaining = len(exc.errors()) - len(messages)
    if remaining > 0:
        messages.append(f"({remaining} more problem{'' if remaining == 1 else 's'})")
    return {"error": " ".join(messages), "fields": fields}


def create_app(
    db_path: Path | None = None,
    blob_dir: Path | None = None,
    *,
    protected_vault: ProtectedVault | None = None,
    suggestion_provider: SuggestionProvider | None = None,
    suggestion_verifier: SuggestionVerifier | None = None,
) -> FastAPI:
    """Build the FastAPI app. Accepts overrides so tests can point at tmp paths."""
    base_settings = get_settings()
    initialize_preferences(
        base_settings, existing_install=(db_path or base_settings.db_path).exists()
    )
    # The desktop AI setup (if any) chooses the Ollama address and models.
    # ``settings`` is rebound when that setup changes, so every route below
    # reads the current choice.
    settings = effective_ai_settings(base_settings)
    resolved_db = db_path or settings.db_path
    slow_request_ms = settings.slow_request_ms
    resolved_blob = blob_dir or settings.blob_dir
    blob_store = BlobStore(resolved_blob)
    resolved_protected_vault = _resolve_protected_vault(settings, protected_vault)

    app = FastAPI(title="Axcess", version=__version__)

    @app.exception_handler(RequestValidationError)
    async def _protected_validation_error(
        request: Request, exc: RequestValidationError
    ) -> Response:
        """Do not reflect protected input in framework-generated 422 JSON.

        FastAPI's normal validation response includes the invalid ``input``
        value. For a protected route that can be a pairing code, a target URL
        with a capability parameter, or an attempted form value. Return one
        fixed message instead, while leaving public API validation ergonomics
        unchanged.
        """

        if _is_protected_request_path(request.url.path, resolved_db, request.scope):
            return JSONResponse(
                {"detail": "Invalid protected request."},
                status_code=422,
                headers={
                    "Cache-Control": "no-store, private, max-age=0",
                    "Pragma": "no-cache",
                    "X-Content-Type-Options": "nosniff",
                },
            )
        return JSONResponse(_validation_error_body(exc), status_code=422)

    # The access gate (``audit.web.access``: loopback Host, Origin, token)
    # is added last, just before ``return app``, so it is the outermost
    # layer and nothing else runs for a refused request.

    # React bundle lives under /app/. The asset paths (/app/assets/…) are
    # served by Vite's hashed output directly from dist/; the SPA shell
    # (index.html) is served for every /app/* route so React Router can
    # handle client-side navigation. Mounted conditionally so tests that
    # don't need the bundle don't require a prior `npm run build`.
    _frontend_assets = _FRONTEND_DIST / "assets"
    if _frontend_assets.is_dir():
        app.mount(
            "/app/assets",
            StaticFiles(directory=_frontend_assets),
            name="app-assets",
        )

    # Self-hosted fonts live beside the hashed assets and need their own mount:
    # without one they fall through to the /app/{path} catch-all below, which
    # answers every unknown path with index.html. The browser then receives
    # HTML where a woff2 should be, the @font-face fails to parse, and the UI
    # silently renders in the fallback stack -- a 200 response the whole way,
    # so nothing looks broken except the typeface.
    _frontend_fonts = _FRONTEND_DIST / "fonts"
    if _frontend_fonts.is_dir():
        app.mount(
            "/app/fonts",
            StaticFiles(directory=_frontend_fonts),
            name="app-fonts",
        )

    # Single running crawl at a time. Tracked here (not in the DB) because
    # "running" in the scans table can be stale after a server restart.
    crawl_state: dict[str, asyncio.Task[Any] | int | None] = {
        "task": None,
        "scan_id": None,
    }
    # About the running scan: whether it checks documents (a Continue scan can
    # leave them out), for carrying it on if Axcess quits; and whether it was
    # itself carried on when Axcess opened, for the Reports bar.
    crawl_facts = {"check_documents": True, "carried_on": False}
    # The scans waiting for this one to end (audit.web.scan_queue): New scan
    # and Continue scan wait here instead of being refused, and the next
    # starts when the running scan ends. In the database, so the line is
    # kept when Axcess quits, with the scan that was running first; its first
    # scan starts when Axcess opens
    # (``_start_kept_waiting_scans``).
    scan_queue = ScanQueue(lambda: connect(resolved_db))
    app.state.scan_queue = scan_queue
    # The reference crawler's useful interaction is deliberately small: open
    # a visible browser, wait for the auditor, then crawl with that exact
    # authenticated context. Keep those local sessions in process memory so
    # a password, OTP, cookie, or reusable Playwright state never crosses the
    # HTTP boundary or reaches SQLite.
    local_login_runs: dict[int, _LocalLoginRun] = {}
    # Sign-ins before "I'm signed in, start scan": memory only, one at a
    # time, outside the crawl lock. See audit.web.local_sign_in. The limit is
    # read here, not bound at import, so a test can shorten it.
    sign_ins: SignInRegistry[ManualAuthenticationSession] = SignInRegistry(
        keep_for_s=local_sign_in.SIGN_IN_KEEP_SECONDS
    )
    app.state.local_sign_ins = sign_ins
    sign_in_watch: dict[str, asyncio.Task[None] | None] = {"task": None}
    # Google sign-ins for a public scan's Google files (2026-11-26): the same
    # rules (memory only, one at a time, forgotten 30 minutes after the
    # window closes), a registry of their own. ``google_session_factory``
    # lets a test hand in a fake; None makes a real GoogleBrowserSession.
    google_sign_ins: SignInRegistry[GoogleBrowserSession] = SignInRegistry(
        keep_for_s=local_sign_in.SIGN_IN_KEEP_SECONDS
    )
    app.state.google_sign_ins = google_sign_ins
    app.state.google_session_factory = None
    google_watch: dict[str, asyncio.Task[None] | None] = {"task": None}

    # Startup sweep: any scan left in 'running' when the server boots is
    # stale by definition, its live asyncio task is gone. Flip those to
    # 'interrupted' so they don't pollute the UI or block "single crawl
    # at a time" gating for new submissions.
    for cut_off in _sweep_stale_running_scans(resolved_db):
        # Axcess died during this scan instead of quitting: it carries on too.
        with contextlib.suppress(sqlite3.Error):
            _carry_on_first(resolved_db, scan_queue, cut_off, crashed=True)
    # A waiting scan whose start address had a user name and password cannot
    # start: the password was in the last process's memory only. Axcess
    # deletes those when it quits; this catches a quit that did not get to.
    forgotten_at_boot = scan_queue.forget_unstartable()
    if forgotten_at_boot:
        log.info("web.boot_forgot_waiting_scans", count=forgotten_at_boot)

    def get_conn() -> sqlite3.Connection:
        conn = connect(resolved_db)
        if program_access.sign_in_reports_hidden.get():
            program_access.hide_sign_in_reports(conn)
        return conn

    # Clean up expired protected evidence at application start. Crypto-erasure
    # fails closed: when due records exist, the vault must revoke their
    # per-scan key before ciphertext metadata can be removed. A database
    # created before the protected migration is simply awaiting `make migrate`.
    try:
        with get_conn() as cleanup_conn:
            purge_expired_protected_data(cleanup_conn, vault=resolved_protected_vault)
    except sqlite3.OperationalError:
        pass
    except ProtectedDataError:
        # A due protected report with a missing, rotated, or non-revocable
        # vault must remain encrypted and unavailable.  Do not turn that
        # protected maintenance fault into an outage for the public workbench;
        # the retention worker will retry after the operator restores the
        # scan-bound KMS configuration.  Keep the log deliberately free of
        # KMS/provider exception text.
        log.warning("protected.retention_purge_unavailable")

    # Crypto-erasure cannot depend on a subsequent browser visit.  Keep a
    # small in-process retention worker for the single-host application and
    # repeat the purge at a bounded cadence.  The repository operation is
    # idempotent; an installation awaiting migration simply has nothing to
    # purge.  Production deployments should also run their normal scheduled
    # maintenance, but this closes the continuously-running local/LAN gap.
    retention_task: asyncio.Task[None] | None = None

    async def _protected_retention_worker() -> None:
        while True:
            await asyncio.sleep(60)
            try:
                with get_conn() as cleanup_conn:
                    expired_runs = recover_stale_protected_run_leases(cleanup_conn)
                    for scan_id in expired_runs:
                        end_scan(cleanup_conn, scan_id, "interrupted", keep_finished_at=True)
                    purge_expired_protected_data(cleanup_conn, vault=resolved_protected_vault)
            except sqlite3.OperationalError:
                # Protected migration not yet applied; regular public scans
                # remain usable and the next interval will retry.
                continue
            except Exception as exc:  # pragma: no cover - defensive scheduler guard
                # A provider exception can include endpoint names or other
                # sensitive diagnostics.  The durable audit row records the
                # report lifecycle; process logs need only say maintenance
                # should be investigated.
                log.warning(
                    "protected.retention_purge_failed",
                    error_type=type(exc).__name__,
                )

    @app.on_event("startup")
    async def _configure_scan_logging() -> None:
        """Send scan logs to a file the auditor can actually reach.

        A desktop scan runs inside Electron, where stderr goes nowhere the
        user can see. Without this the only record of a failed scan was what
        could be reconstructed from database rows afterwards.
        """
        log_path = configure_logging(log_dir=get_settings().log_dir)
        if log_path is not None:
            get_logger(__name__).info("logging.file_ready", path=str(log_path))

    # Reports from before Axcess saved the address each page has for an image
    # get it from their pages' saved code (audit/image_addresses.py). That runs
    # beside the server, so the app opens at once. Until a report is done, its
    # images are shown with the address they had before.
    stop_filling = threading.Event()
    address_fill: asyncio.Task[None] | None = None

    @app.on_event("startup")
    async def _fill_image_addresses() -> None:
        nonlocal address_fill
        stop_filling.clear()
        address_fill = asyncio.create_task(
            asyncio.to_thread(fill_older_reports, get_conn, stop_filling)
        )

    @app.on_event("shutdown")
    async def _stop_filling_image_addresses() -> None:
        """Quitting Axcess stops it after a few pages. The next start does the rest."""
        stop_filling.set()
        if address_fill is not None:
            with contextlib.suppress(Exception):
                await address_fill

    @app.on_event("startup")
    async def _start_protected_retention_worker() -> None:
        nonlocal retention_task
        if retention_task is None or retention_task.done():
            retention_task = asyncio.create_task(_protected_retention_worker())

    @app.on_event("shutdown")
    async def _stop_running_crawl() -> None:
        """Quitting Axcess stops a running scan and closes its browsers.

        It has to happen here, while the event loop still runs everything.
        Left to ``asyncio.run``'s final sweep, the crawl was cancelled in the
        same breath as Playwright's own connection task, so a worker waiting
        on the browser waited forever: the process never exited, and its
        Playwright driver and Chromium windows were left running for hours
        after the desktop app closed (2026-11-20). Stopped here, the crawl's
        own cleanup closes the browser, and the report is left "Not
        finished". It then goes to the front of the line and carries on when
        Axcess opens again, unless it needs a person to sign in: then it
        waits for Continue scan (the developer's choice, 2026-12-22).

        The line is closed first, so the stopped scan's end starts none of
        the waiting scans. They stay in the database and the first starts
        when Axcess opens again; only those that need a password, which
        Axcess holds in memory only, are deleted (``ScanQueue.close``).
        """
        try:
            kept, forgotten = scan_queue.close()
        except sqlite3.Error as exc:
            # Closed all the same (``close`` closes before it writes): the
            # running scan is still stopped below.
            log.warning("web.shutdown_waiting_scans_failed", error=str(exc))
        else:
            if kept or forgotten:
                log.info("web.shutdown_waiting_scans", kept=kept, forgotten=forgotten)
        task = crawl_state.get("task")
        if not isinstance(task, asyncio.Task) or task.done():
            return
        scan_id = _running_scan_id()
        with contextlib.closing(connect(resolved_db)) as conn:
            row = conn.execute("SELECT status FROM scans WHERE id = ?", (scan_id,)).fetchone()
        # Not one a person just stopped, whose crawl is still winding down.
        cut_off = row is not None and row["status"] == "running"
        log.info("web.shutdown_stopping_crawl", scan_id=scan_id)
        task.cancel()
        done, _ = await asyncio.wait({task}, timeout=CRAWL_STOP_TIMEOUT_S)
        if not done:
            # Still "running" in the database: the next start marks it, and
            # carries it on from there.
            log.warning("web.shutdown_crawl_did_not_stop", timeout_s=CRAWL_STOP_TIMEOUT_S)
        elif cut_off and scan_id is not None:
            try:
                _carry_on_first(
                    resolved_db,
                    scan_queue,
                    scan_id,
                    check_documents=crawl_facts["check_documents"],
                )
            except sqlite3.Error as exc:
                log.warning("web.carry_on_not_saved", scan_id=scan_id, error=str(exc))

    @app.on_event("shutdown")
    async def _end_waiting_sign_ins() -> None:
        """Quitting Axcess ends a waiting sign-in at once. Memory only."""
        watcher = sign_in_watch.get("task")
        if watcher is not None and not watcher.done():
            watcher.cancel()
        await sign_ins.close_all()
        # A waiting Google sign-in: signed out, its browser data deleted. A
        # running scan's is closed by the crawl (_stop_running_crawl).
        google_watcher = google_watch.get("task")
        if google_watcher is not None and not google_watcher.done():
            google_watcher.cancel()
        await google_sign_ins.close_all()

    @app.on_event("shutdown")
    async def _stop_protected_retention_worker() -> None:
        nonlocal retention_task
        if retention_task is None:
            return
        retention_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await retention_task
        retention_task = None

    # AI fix suggestions: one background worker, started only when an
    # administrator has turned the feature on. With it off, nothing talks
    # to the model and no task runs.
    suggestion_state: dict[str, Any] = {"worker": None, "provider": suggestion_provider}

    async def _start_worker() -> None:
        if not settings.suggestions_enabled:
            return
        provider = suggestion_state["provider"]
        if provider is None:
            endpoint = endpoint_from_settings(settings)
            client = open_model_http_client(endpoint)
            suggestion_state["client"] = client
            provider = OllamaSuggestionProvider(
                client,
                base_url=endpoint.base_url,
                timeout_s=settings.suggestion_timeout_s,
                backend=endpoint.backend,
                temperature=settings.suggestion_temperature,
            )
            suggestion_state["provider"] = provider
        worker = SuggestionWorker(
            db_path=resolved_db,
            blob_dir=resolved_blob,
            provider=provider,
            verifier=suggestion_verifier or AxeFragmentVerifier(),
            text_model=settings.suggestion_text_model,
            vision_model=settings.suggestion_vision_model,
            timeout_s=settings.suggestion_timeout_s,
        )
        suggestion_state["worker"] = worker
        worker.start()

    async def _stop_worker() -> None:
        worker = suggestion_state.get("worker")
        if worker is not None:
            await worker.stop()
            suggestion_state["worker"] = None
        client = suggestion_state.pop("client", None)
        if client is not None:
            await client.aclose()
            suggestion_state["provider"] = suggestion_provider

    @app.on_event("startup")
    async def _start_suggestion_worker() -> None:
        await _start_worker()

    @app.on_event("shutdown")
    async def _stop_suggestion_worker() -> None:
        await _stop_worker()

    def _scan_row_running(conn: sqlite3.Connection) -> bool:
        return (
            conn.execute("SELECT 1 FROM scans WHERE status = 'running' LIMIT 1").fetchone()
            is not None
        )

    def _protected_scan_running(conn: sqlite3.Connection) -> bool:
        return (
            _protected_scan_table_exists(conn)
            and conn.execute(
                "SELECT 1 FROM protected_scans WHERE protection_status = 'running' "
                "OR (run_lease_id IS NOT NULL "
                "AND julianday(run_lease_expires_at) > julianday('now')) LIMIT 1"
            ).fetchone()
            is not None
        )

    def _scan_running_now() -> bool:
        """Whether any scan is running, by the same checks as ``_ai_busy_reason``."""
        task = crawl_state.get("task")
        if isinstance(task, asyncio.Task) and not task.done():
            return True
        with get_conn() as conn:
            return _scan_row_running(conn) or _protected_scan_running(conn)

    def _crawl_running() -> bool:
        task = crawl_state.get("task")
        return isinstance(task, asyncio.Task) and not task.done()

    def _scan_busy() -> bool:
        """Whether a new scan must wait: one runs, or others wait already.
        The line is checked too so that nothing passes the scans waiting in
        the moment between a scan's end and the next one's start."""
        return _crawl_running() or bool(scan_queue)

    def _running_scan_id() -> int | None:
        scan_id_val = crawl_state.get("scan_id")
        return int(scan_id_val) if _crawl_running() and isinstance(scan_id_val, int) else None

    def _launch(scan_id: int, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        """Run ``work`` as the one running scan. Every scan starts here, so
        each one's end starts the next waiting scan (``_start_next_waiting``).

        The end runs in an empty context, not the request's that started the
        scan: that request's security event and program access are over.
        """
        crawl_state["scan_id"] = scan_id
        crawl_facts.update(check_documents=True, carried_on=False)
        task = asyncio.create_task(work)
        crawl_state["task"] = task
        task.add_done_callback(_start_next_waiting, context=contextvars.Context())
        return task

    def _run_continued(
        config: CrawlConfig, prepared: Any, *, google: GoogleBrowserSession | None = None
    ) -> None:
        """Run a continued report's prepared run (``continuing.prepare_run``).
        ``config`` carries the report's number (``scan_id``)."""
        scan_id = int(config.scan_id or 0)
        log.info(
            "web.scan_continued",
            scan_id=scan_id,
            google_sign_in=google is not None,
            **prepared.model_dump(),
        )
        _launch(scan_id, _run_background_crawl(resolved_db, config, google_files=google))

    def _continue_config(
        conn: sqlite3.Connection, scan: dict[str, Any], body: ContinueScanRequest | None
    ) -> CrawlConfig | JSONResponse:
        """A continued run's settings: the report's own, with the limits and
        choices ``body`` gives, or the refusal of ``body``. The one builder
        for Continue scan's route and a Continue scan that waited in line
        (``_start_waiting``), so both run the same way."""
        from audit.web import continuing, scan_settings

        scan_id = int(scan["id"])
        refused = continuing.choice_refusal(body)
        if refused is not None:
            return JSONResponse({"error": refused[1], "fields": refused[0]}, status_code=422)
        sign_in = continuing.sign_in_to_continue(
            str(scan["seed_url"]), scan.get("config_json"), body
        )
        if isinstance(sign_in, str):
            return JSONResponse(
                {"error": sign_in, "fields": ["user_name", "password"]}, status_code=422
            )
        snapshot = scan_settings.snapshot_from_config(
            scan_id=scan_id,
            seed_url=str(scan["seed_url"]),
            config_json=scan.get("config_json"),
        )
        form: dict[str, Any] = snapshot.settings.model_dump()
        form["search"] = snapshot.settings.search
        if form.pop("all_pages"):
            form["max_pages"] = None
        if form.pop("all_documents"):
            form["max_documents"] = None
        # The stored seed: the report goes on under its own address. It
        # carries no user:password@ (migration 0052); the sign-in, when
        # the report had one, was just given again.
        form["url"] = str(scan["seed_url"])
        # A Google sign-in ends (signed out, deleted) with the run it was
        # for; this run signs in to Google again only when asked.
        form["google_sign_in"] = bool(body and body.google_sign_in)
        # This run's limits: the page limit starts where the dialog
        # starts it, then the person's own choices.
        continuing.apply_starting_page_limit(form, body, continuing.continue_options(conn, scan))
        continuing.apply_choices(form, body)
        site_sign_in = continuing.made_with_site_sign_in(scan.get("config_json"))
        if site_sign_in:
            # The report's own sign-in scan settings, with the AI service on
            # this computer only, as when it started.
            local_model = _local_login_model_endpoint(settings)
            refused_ai = _sign_in_ai_refusal(settings, local_model, skip_vlm=form["skip_vlm"])
            if refused_ai is not None:
                return JSONResponse({"error": refused_ai}, status_code=409)
            built = _as_sign_in_scan(
                build_crawl_config(form, settings, model_endpoint=local_model or _LOOPBACK_OLLAMA),
                static_only=form["static_only"],
                skip_ocr=form["skip_ocr"],
                skip_rendered_storage=form["skip_rendered_storage"],
            )
        else:
            built = build_crawl_config(form, settings)
        config = continuing.with_stored_user_agent(
            built,
            scan.get("config_json"),
            server_user_agent=settings.user_agent,
        )
        config = replace(
            config,
            scan_id=scan_id,
            start_sign_in=sign_in,
            visit_pages=continuing.visits_pages(body),
        )
        if body is not None and body.google_sign_in and not config.google_sign_in:
            # The report did not check documents, so this run checks none.
            return JSONResponse(
                {
                    "error": "This report did not check documents, so it has no Google "
                    "files to check.",
                    "fields": ["google_sign_in"],
                },
                status_code=422,
            )
        return config

    def _prepare_continue(
        scan_id: int, request: ContinueScanRequest | None, config: CrawlConfig
    ) -> Any | None:
        """Check a report again just before its continued run starts, and
        prepare the run (``continuing.prepare_run``). None when it was
        deleted, or has nothing left to scan, since the person asked: a run
        that waited for a Google sign-in or in line."""
        from audit.web import continuing

        with get_conn() as conn:
            row = conn.execute("SELECT * FROM scans WHERE id = ?", (scan_id,)).fetchone()
            scan = dict(row) if row is not None else None
            if scan is None or not continuing.can_continue_report(conn, scan):
                return None
            return continuing.prepare_run(conn, scan, request, config)

    def _start_waiting(entry: WaitingScan) -> bool:
        """Start one waiting scan, its settings built now from the choices
        it stored, as its route builds a scan started at once. False when
        it can no longer start: its start address's password is gone, or
        the report it continues was deleted, has nothing left to scan, or
        refuses its choices now."""
        from audit.web import continuing

        if entry.continues_report is None:
            sign_in = scan_queue.start_sign_in(entry)
            if entry.start_address_sign_in and sign_in is None:
                log.info("web.waiting_scan_dropped", waiting_id=entry.id, reason="sign_in_gone")
                return False
            config = config_for(entry, settings, start_sign_in=sign_in)
            scan_id = _prepare_scan_row(resolved_db, config)
            log.info("web.waiting_scan_started", waiting_id=entry.id, scan_id=scan_id)
            config = replace(config, scan_id=scan_id)
            _launch(scan_id, _run_background_crawl(resolved_db, config))
            return True
        scan_id = entry.continues_report
        request = scan_queue.continue_request(entry)
        with get_conn() as conn:
            row = conn.execute("SELECT * FROM scans WHERE id = ?", (scan_id,)).fetchone()
            scan = dict(row) if row is not None else None
            built = (
                _continue_config(conn, scan, request)
                if scan is not None and continuing.can_continue_report(conn, scan)
                else None
            )
        prepared = (
            _prepare_continue(scan_id, request, built) if isinstance(built, CrawlConfig) else None
        )
        if not isinstance(built, CrawlConfig) or prepared is None:
            log.info("web.waiting_scan_dropped", waiting_id=entry.id, scan_id=scan_id)
            return False
        log.info("web.waiting_scan_started", waiting_id=entry.id, scan_id=scan_id)
        _run_continued(built, prepared)
        crawl_facts.update(
            check_documents=request is None or request.check_documents,
            carried_on=entry.carries_on,
        )
        return True

    def _start_next_waiting(ended: asyncio.Task[Any] | None) -> None:
        """A scan ended (finished, stopped, failed or cancelled), or Axcess
        opened (``ended`` None): start the first waiting scan that can
        start. Nothing when another scan has already taken its place, or
        when Axcess is quitting (the line is closed then)."""
        if crawl_state.get("task") is not ended:
            return
        while (entry := scan_queue.next()) is not None:
            try:
                if _start_waiting(entry):
                    return
            except Exception as exc:
                # The next waiting scan starts in its place.
                log.warning("web.waiting_scan_failed_to_start", waiting_id=entry.id, error=str(exc))

    @app.on_event("startup")
    async def _start_kept_waiting_scans() -> None:
        """Axcess opened: the first scan in line starts. That is the scan
        that was running when it quit, carried on, then the ones waiting
        behind it (the developer's choice, 2026-12-22). In an empty context, as at a
        scan's end (``_launch``). A database that cannot be read now does
        not stop Axcess opening: the line waits for the next scan's end."""
        try:
            contextvars.Context().run(_start_next_waiting, None)
        except sqlite3.Error as exc:
            log.warning("web.waiting_scans_not_started", error=str(exc))

    def _add_waiting(add: Callable[[], WaitingScan]) -> JSONResponse:
        """Put a scan in the line with ``add`` (``ScanQueue.add_new`` or
        ``add_continue``), and answer as ``WaitingAdded`` (202): nothing has
        started, so there is no report number yet. Refused as before the
        line ("A scan is already running.") when no scan can wait."""
        try:
            entry = add()
        except WaitingUnavailableError:
            return JSONResponse(
                {"error": "A scan is already running.", "running_scan_id": _running_scan_id()},
                status_code=409,
            )
        except WaitingFullError:
            return JSONResponse(
                {
                    "error": f"{MAX_WAITING} scans are already waiting. Wait for one to "
                    "start, or cancel one on Reports, then try again.",
                    "running_scan_id": _running_scan_id(),
                },
                status_code=409,
            )
        security_log.note(waiting=entry.id)
        if not entry.made_with_sign_in:
            security_log.note(address=security_log.site(entry.address))
        log.info(
            "web.scan_waiting",
            waiting_id=entry.id,
            continues_report=entry.continues_report,
            place=len(scan_queue),
        )
        answer = WaitingAdded(waiting=scan_queue.view(entry))
        return JSONResponse(answer.model_dump(), status_code=202)

    def _sign_in_busy_text(kept: str) -> str | None:
        """Why a scan that uses a sign-in cannot start now, or None when it
        can. It does not wait in line: its sign-in waits in a window for a
        person (``audit.web.scan_queue``). ``kept``: what Axcess kept for
        later, "your sign-in" or "your Google sign-in"."""
        if not _scan_busy():
            return None
        when = "no scan is running or waiting" if scan_queue else "that scan finishes"
        return (
            "A scan is already running. A scan that uses a sign-in does not wait in line. "
            f"Axcess has kept {kept}, so you can start this scan when {when}."
        )

    # "Suggest alt text for all images" (the report's Images tab): one run
    # at a time for this process, started only by a person's button. It
    # waits while a scan runs, because a scan's own AI checks use the same
    # local model. The checker and the timeout are read for each image, so
    # the run follows the settings the app has now. The routes are beside
    # the Images tab's other routes, below.
    alt_runner = alt_check_all.AltCheckAllRunner(
        connect=get_conn,
        blob_store=blob_store,
        get_factory=lambda: app.state.alt_checker_factory,
        get_timeout_s=lambda: settings.alt_check_timeout_s,
        scan_running=_scan_running_now,
    )

    @app.on_event("shutdown")
    async def _stop_alt_check_all() -> None:
        """Quitting Axcess stops the run. The answers written so far are saved."""
        await alt_runner.stop()

    # Desktop AI setup. Only the desktop app has it: a server install keeps
    # the AI settings its administrator chose in the environment.
    ai_state: dict[str, Any] = {"manager": None, "loop": None}
    ai_mutation_lock = asyncio.Lock()

    def _work_in_progress() -> bool:
        """Whether this server is doing something a person started and would
        lose if it ended now: a scan, a scan waiting in line, a sign-in
        waiting in its window, an AI answer being written, or an AI
        download. A server started without a
        window (``audit.desktop_server``, ``--stop-when-idle``) ends only when
        this is false and nobody has asked it anything for a while."""
        tasks = (crawl_state.get("task"), sign_in_watch.get("task"), google_watch.get("task"))
        if any(isinstance(task, asyncio.Task) and not task.done() for task in tasks):
            return True
        if scan_queue:
            return True
        worker = suggestion_state.get("worker")
        if worker is not None and worker.busy:
            return True
        manager = ai_state.get("manager")
        return bool(manager is not None and manager.installer.running)

    app.state.work_in_progress = _work_in_progress

    def _ai_busy_reason() -> str | None:
        task = crawl_state.get("task")
        if isinstance(task, asyncio.Task) and not task.done():
            return "Finish or stop the current scan before changing AI settings."
        worker = suggestion_state.get("worker")
        if worker is not None and worker.busy:
            return "Wait for the current AI answer to finish before changing AI settings."
        # The run reads the checker for each image. Changing the model under
        # it would mix two models' answers in one run and could stop the
        # service it is talking to.
        alt_run_scan_id = alt_runner.active_scan_id
        if alt_run_scan_id is not None:
            return (
                f"Stop suggesting alt text for report #{alt_run_scan_id}, or wait for it to "
                "finish, before changing AI settings. The Stop button is in that report's "
                "Images tab."
            )
        with get_conn() as conn:
            if suggestion_repo.table_exists(conn) and suggestion_repo.queue_length(conn):
                return "Finish or cancel waiting AI answers before changing AI settings."
            if _scan_row_running(conn):
                return "Finish or stop the current scan before changing AI settings."
            if _protected_scan_running(conn):
                return "Finish or stop the protected scan before changing AI settings."
        return None

    def _private_ai_service_stopped() -> bool:
        """Whether the desktop app's own AI service is the model and is not running."""
        manager = ai_state.get("manager")
        return (
            manager is not None
            and (ai_config := load_ai_config(settings)) is not None
            and ai_config.source == "private"
            and not manager.runtime.running()
        )

    async def _apply_ai_setup() -> None:
        nonlocal settings
        previous = settings
        next_settings = effective_ai_settings(base_settings)
        try:
            await _stop_worker()
            settings = next_settings
            # The Images tab's alt text check follows AI features too.
            app.state.alt_checker_factory = _alt_checker_factory_for(settings)
            await _start_worker()
        except (Exception, asyncio.CancelledError):
            # Do not leave a half-applied setting after a worker failure or
            # an expired settings request. The caller rolls back the file.
            settings = previous
            await _stop_worker()
            await _start_worker()
            raise

    def _ai_changed(_config: AIConfig | None) -> None:
        # Called from the setup thread; the worker lives on the event loop.
        loop = ai_state["loop"]
        if loop is not None and loop.is_running():
            # This callback runs in a thread. Do not report an updated choice
            # before the event loop has applied it and replaced the worker.
            change = asyncio.run_coroutine_threadsafe(_apply_ai_setup(), loop)
            try:
                change.result(timeout=30)
            except TimeoutError:
                change.cancel()
                raise

    if base_settings.desktop:
        ai_state["manager"] = AIManager(base_settings, _ai_changed, busy_reason=_ai_busy_reason)

    async def _serialize_desktop_ai_changes(request: Request, call_next):  # type: ignore[no-untyped-def]
        # Serialize admission, not the scan itself: a setting cannot change
        # between checking a request and queueing its model/crawl work.
        related = request.url.path.startswith(
            ("/api/ai", "/api/scans", "/api/local-login-scans", "/api/protected", "/api/agents")
        )
        releases_work = request.url.path.startswith("/api/agents/") and request.url.path.endswith(
            "/work"
        )
        # Copying your own model file can take minutes and only adds a
        # checked file to the AI folder; switching to it (".../use") is
        # serialized like every other AI change.
        if request.method == "PUT" and request.url.path == "/api/ai/my-models":
            related = False
        # Stopping "suggest alt text for all images" queues no work and
        # changes no setting. Behind this lock it would wait a minute or
        # more for a one-image check to finish before it could stop the run.
        if request.method == "POST" and request.url.path.endswith("/images/alt-check-all/cancel"):
            related = False
        if (
            base_settings.desktop
            and related
            and (request.method in {"POST", "PUT", "DELETE"} or releases_work)
        ):
            async with ai_mutation_lock:
                return await call_next(request)
        return await call_next(request)

    async def _start_ai_runtime() -> None:
        ai_state["loop"] = asyncio.get_running_loop()
        manager = ai_state["manager"]
        if manager is not None:
            # In the background: the private service loads both models
            # before it counts as started, which can take a while, and the
            # app should open at once. Until it is ready, AI requests fail
            # closed (``private_runtime_socket``) and say the service is
            # not running.
            ai_state["startup"] = asyncio.create_task(asyncio.to_thread(manager.startup))

    async def _stop_ai_runtime() -> None:
        manager = ai_state["manager"]
        if manager is not None:
            # Stopping also ends a start that is still loading models.
            await asyncio.to_thread(manager.shutdown)
            startup = ai_state.get("startup")
            if startup is not None:
                with contextlib.suppress(Exception):
                    await startup

    if ai_state["manager"] is not None:
        app.middleware("http")(_serialize_desktop_ai_changes)
        app.router.add_event_handler("startup", _start_ai_runtime)
        app.router.add_event_handler("shutdown", _stop_ai_runtime)
        # A router has its own prefix. The logs name a request by its route,
        # and since FastAPI 0.137 that leaves out a prefix given here.
        app.include_router(build_ai_router(ai_state["manager"]))

    @app.middleware("http")
    async def _require_protected_scan_access(request: Request, call_next):  # type: ignore[no-untyped-def]
        """Gate legacy evidence routes when their scan belongs to protected mode.

        The protected router performs its own browser/agent checks.  This
        middleware prevents an older public route (detail, issue, manual
        evidence, export, etc.) from becoming a token-only bypass.
        """
        path = request.url.path
        if path.startswith("/api/protected-scans") or path.startswith("/api/agents"):
            return await call_next(request)
        # FastAPI/Pydantic accepts signed and whitespace-padded integers for
        # an ``int`` path parameter.  Never let a non-canonical spelling skip
        # the database-backed protected-report lookup in this middleware.
        # Reject it before endpoint parsing instead of trying to guess which
        # permissive representation the framework will coerce.
        if _has_noncanonical_legacy_identifier(path):
            return JSONResponse(
                {"detail": "Not found"},
                status_code=404,
                headers={
                    "Cache-Control": "no-store, private, max-age=0",
                    "Pragma": "no-cache",
                    "X-Content-Type-Options": "nosniff",
                },
            )
        scan_id = _protected_scan_id_for_request(path)
        if scan_id is None:
            scan_id = _protected_finding_scan_id(path, resolved_db)
        protected_owner = (
            _protected_scan_owner(resolved_db, scan_id) if scan_id is not None else None
        )
        if protected_owner is not None:
            try:
                identity = require_protected_identity(request, settings)
                require_protected_report_owner(identity, authorized_by=protected_owner)
                if request.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
                    require_same_origin(request, settings)
            except HTTPException as exc:
                return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        from_program = bool(request.scope.get(PROGRAM_SCOPE_KEY))
        if not from_program or program_access.load(settings).sign_in_reports:
            return await call_next(request)
        if scan_id is not None:
            with contextlib.closing(connect(resolved_db)) as conn:
                refused = program_access.made_with_sign_in(conn, scan_id)
            if refused:
                return JSONResponse({"error": program_access.REFUSED_MESSAGE}, status_code=403)
        hidden = program_access.sign_in_reports_hidden.set(request.method in SAFE_METHODS)
        try:
            return await call_next(request)
        finally:
            program_access.sign_in_reports_hidden.reset(hidden)

    def _refuse_sign_in_occurrences(
        conn: sqlite3.Connection,
        request: Request,
        finding_ids: list[int],
        *,
        table: Literal["findings", "page_a11y_findings"],
    ) -> None:
        """The same rule for the bulk routes, whose body names the occurrences."""
        if (
            request.scope.get(PROGRAM_SCOPE_KEY)
            and not program_access.load(settings).sign_in_reports
            and program_access.any_made_with_sign_in(conn, finding_ids, table=table)
        ):
            raise HTTPException(status_code=403, detail=program_access.REFUSED_MESSAGE)

    @app.get("/api/program-access")
    def api_program_access() -> ProgramAccess:
        """May the command and AI agents use reports made with a sign-in?"""
        return program_access.load(settings)

    @app.put("/api/program-access")
    def api_set_program_access(request: Request, body: ProgramAccess) -> ProgramAccess:
        """The person's choice. A program cannot give itself this."""
        if request.scope.get(PROGRAM_SCOPE_KEY):
            raise HTTPException(status_code=403, detail=program_access.ONLY_IN_APP_MESSAGE)
        program_access.save(settings, body)
        security_log.note(sign_in_reports=body.sign_in_reports)
        log.info("program_access.changed", sign_in_reports=body.sign_in_reports)
        return body

    @app.get("/api/terminal-command")
    def api_terminal_command() -> terminal_command.TerminalCommand:
        """Is the axcess command in the person's terminal? Installed app only."""
        return terminal_command.status()

    @app.put("/api/terminal-command")
    def api_set_terminal_command(
        request: Request, body: TerminalCommandChange
    ) -> terminal_command.TerminalCommand:
        """Add the command to the person's terminal, or take it out. A program
        cannot add itself (``audit.terminal_command``)."""
        if request.scope.get(PROGRAM_SCOPE_KEY):
            raise HTTPException(status_code=403, detail=terminal_command.ONLY_IN_APP_MESSAGE)
        try:
            changed = terminal_command.change(body.added)
        except terminal_command.TerminalCommandError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        security_log.note(terminal_command=body.added)
        log.info("terminal_command.changed", added=body.added)
        return changed

    @app.middleware("http")
    async def _prevent_protected_response_caching(request: Request, call_next):  # type: ignore[no-untyped-def]
        """Keep protected API responses out of browsers and intermediary caches.

        This applies to the one-time pairing-code/work-item endpoints as well
        as the legacy scan routes guarded above. A reverse proxy must still be
        configured not to log response bodies, but the application does not
        leave cache behavior to an upstream default.
        """

        protected_path = _is_protected_request_path(request.url.path, resolved_db, request.scope)
        response = await call_next(request)
        if protected_path:
            response.headers["Cache-Control"] = "no-store, private, max-age=0"
            response.headers["Pragma"] = "no-cache"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.middleware("http")
    async def _log_slow_requests(request: Request, call_next):  # type: ignore[no-untyped-def]
        """Log any HTTP request that takes longer than the threshold.

        There was no way to notice a slow endpoint here: nothing timed a
        request, so a projection that grew quadratic with a report's size
        looked exactly like a fast one until somebody waited for it.

        Every request, not only ``/api``. Blob serving is a real latency
        source -- an evidence page asks for one screenshot per thumbnail,
        and resolving each to its finding was a full table scan until
        migration 0029 -- so excluding it would hide the thing most worth
        watching. Static SPA assets are timed too and simply never cross
        the threshold.

        Logs only above ``AUDIT_SLOW_REQUEST_MS`` so an ordinary session
        stays quiet and the line means something when it appears. Set the
        threshold to 0 to time every request, which turns this into a full
        request log for an investigation.

        The route template is logged, not the path: ``/api/scans/{scan_id}``
        groups a report's requests together, and a raw path on the protected
        routes would put a scan id in the log for every request to it.
        """
        started = perf_counter()
        response = await call_next(request)
        elapsed_ms = (perf_counter() - started) * 1000.0
        if elapsed_ms >= slow_request_ms:
            route = request.scope.get("route")
            log.warning(
                "http.slow_request",
                method=request.method,
                route=getattr(route, "path", None) or "unmatched",
                status=response.status_code,
                duration_ms=round(elapsed_ms, 1),
            )
        return response

    # ``add_middleware`` inserts this outer ASGI guard ahead of the
    # decorator-based middleware above. It must see raw body chunks before
    # FastAPI can deserialize an unauthenticated protected request.
    app.add_middleware(
        _ProtectedRequestBodyLimitMiddleware,
        db_path=resolved_db,
        max_body_bytes=settings.protected_request_body_max_bytes,
    )

    app.include_router(
        build_protected_router(
            get_conn=get_conn,
            settings=settings,
            vault=resolved_protected_vault,
        )
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/favicon.svg")
    @app.get("/favicon.ico")
    @app.get("/app/favicon.svg")
    def favicon() -> Response:
        """Serve the brand favicon as SVG.

        Three paths because browsers, tooling, and Vite are inconsistent:

        * ``/favicon.svg``, modern browsers honor the ``<link rel="icon">``
          tag in the Jinja base template.
        * ``/favicon.ico``, devtools, screenshot pipelines, and a handful
          of older clients still poke this URL from the root regardless of
          the link tag. Every browser we care about accepts an SVG payload
          at the ``.ico`` path.
        * ``/app/favicon.svg``, the SPA's index.html ships with
          ``base: "/app/"`` (vite.config.ts), so Vite rewrites
          ``href="/favicon.svg"`` to ``href="/app/favicon.svg"`` at build
          time. We mirror the route under that prefix so the SPA tab
          icon resolves without an extra static mount or a build hack.

        All three URLs return the same SVG with ``image/svg+xml``. One
        source file, three callable paths.
        """
        return FileResponse(_favicon_path(), media_type="image/svg+xml")

    # ---------------------------------------------------------------- /api
    # JSON surface for the React SPA. Mirrors the Jinja routes below.
    # Kept inline here (rather than split into api.py) so the closure
    # can share `crawl_state`, `resolved_db`, and helpers.

    @app.get("/api/scans")
    def api_list_scans() -> JSONResponse:
        from audit.web.continuing import continuable_ids

        with get_conn() as conn:
            rows = _public_scan_rows(conn)
            unfinished = continuable_ids(conn)
            headers = _hidden_reports_headers(conn)
        return JSONResponse(
            [_scan_row_to_summary(r, can_continue=int(r["id"]) in unfinished) for r in rows],
            headers=headers,
        )

    @app.get("/api/sites")
    def api_list_sites(counts: bool = Query(default=True)) -> JSONResponse:
        """Public reports grouped by site, for the Reports list.

        ``counts=false`` leaves the issue counts null and answers at once.
        """
        from audit.web import sites
        from audit.web.continuing import continuable_ids

        with get_conn() as conn:
            unfinished = continuable_ids(conn)
            groups = sites.group_scans(
                conn,
                (
                    _scan_row_to_summary(r, can_continue=int(r["id"]) in unfinished)
                    for r in _public_scan_rows(conn)
                ),
                counts=counts,
            )
            headers = _hidden_reports_headers(conn)
        return JSONResponse([group.model_dump(mode="json") for group in groups], headers=headers)

    @app.get("/api/scans/{scan_id:int}/issue-counts")
    def api_scan_issue_counts(scan_id: int) -> JSONResponse:
        """One report's two issue counts, for the Reports list.

        Fetched when a site's list of scans is opened, not with ``/api/sites``:
        counting means building the issue list, and the site list is fetched
        every few seconds while a scan runs.
        """
        from audit.web import sites

        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            counts = sites.report_counts(conn, scan_id)
        return JSONResponse(counts.model_dump())

    @app.get("/api/scans/{scan_id:int}")
    def api_scan_detail(scan_id: int, background: BackgroundTasks) -> JSONResponse:
        from audit.web.continuing import can_continue, continue_options

        with get_conn() as conn:
            scan = _load_scan_or_404(conn, scan_id)
            if scan["status"] != "running":
                # Every screen of a report reads this first, so the report's
                # Documents answers start drawing as soon as it opens (see
                # audit.linked_files.hidden_links). After the reply; a
                # report that is still saving pages waits until it ends.
                background.add_task(hidden_links_module.start_warm, get_conn, blob_store, scan_id)
            if scan["status"] != "completed":
                # ``scans.page_count`` is written when a crawl finishes, so
                # for a scan that is running, stopped or failed it can lag
                # behind the pages already saved. Count them here so no view
                # reads a stale 0. A completed scan keeps its stored count.
                scan["page_count"] = _saved_page_count(conn, scan_id)
            protection = _get_protected_scan_compat(conn, scan_id=scan_id)
            breakdown = _severity_breakdown(conn, scan_id)
            prev = previous_scan_id(conn, scan)
            other_reports = prev is not None or has_other_report(conn, scan)
            blocked = _detect_blocked_scan(conn, scan_id, scan)
            coverage = scan_coverage(conn, scan, page_count=int(scan.get("page_count") or 0))
            progress = (
                _scan_progress(
                    conn,
                    scan_id,
                    # The running run's own: a continued run's page limit
                    # counts the pages it adds (migration 0053).
                    page_limit=coverage.run_page_limit(),
                    pages_saved=coverage.pages_this_run(),
                )
                if scan["status"] == "running"
                else None
            )
            method_coverage = _scan_method_coverage(conn, scan_id)
            unfinished = can_continue(conn, scan_id)
            continuing = continue_options(conn, scan)
        payload: dict[str, Any] = {
            **_scan_row_to_summary(scan, can_continue=unfinished),
            "error_count": int(scan.get("error_count") or 0),
            "by_severity": {level: int(breakdown.get(level, 0)) for level in _SEVERITY_OPTIONS},
            "previous_scan_id": prev,
            # Another report of the same site, earlier or later: the report
            # then offers Compare reports. ``previous_scan_id`` is only the
            # earlier one, which a site's first report never has.
            "has_other_reports": other_reports,
            # How much of the site this scan covered, as facts: pages found,
            # pages visited, the limits chosen, how it ended, and why the
            # pages found were not visited (``coverage.unvisited``, from
            # audit.db.crawl_coverage). This replaces the old "partial
            # report" label for a stopped scan.
            "coverage": coverage.model_dump(),
            # What Continue scan can add: the pages and documents this
            # report missed, by reason, and the limits it starts from
            # (audit.web.continuing). None while it runs.
            "continuing": None if continuing is None else continuing.model_dump(),
            "blocked": blocked,
            "progress": progress,
            # Axe counters denormalized on scans for cheap reads. The SPA
            # detail page uses them to label the "WCAG findings" CTA with
            # the count without a join.
            "axe_pages_scanned": int(scan.get("axe_pages_scanned") or 0),
            "axe_violations_total": int(scan.get("axe_violations_total") or 0),
            "alfa_pages_scanned": int(scan.get("alfa_pages_scanned") or 0),
            "alfa_failed_total": int(scan.get("alfa_failed_total") or 0),
            "alfa_cant_tell_total": int(scan.get("alfa_cant_tell_total") or 0),
            "failure_reason": (
                str(scan.get("failure_reason")) if scan.get("failure_reason") else None
            ),
            # What Axcess wants a reader of this report to know about how it
            # was made (migration 0039). None when there is nothing to say.
            "scan_note": str(scan.get("scan_note")) if scan.get("scan_note") else None,
            # Coverage truth: which detection methods were on for this
            # scan (derived from config_json + counters). Lets the UI
            # show when a scan was a partial / static-only run.
            "methods_used": _methods_used(scan, method_coverage),
            # The WCAG version this scan was audited against. A scan stored
            # before the setting existed ran 2.2 and reads as 2.2.
            "wcag_version": stored_wcag_version(scan.get("config_json")),
        }
        if protection is not None:
            # The middleware has already required a verified proxy identity
            # for this scan. Keep the legacy response useful to existing UI
            # code without ever putting key material, evidence, or agent
            # enrollment data into it.
            payload["protection"] = _protected_summary(protection)
        return JSONResponse(payload)

    @app.get("/api/scans/{scan_id:int}/settings")
    def api_scan_settings(scan_id: int) -> JSONResponse:
        """The settings a scan ran with, for New scan to start again from.

        Built from an allow-list (see ``audit.web.scan_settings``): scan
        settings only, never sign-in state or confirmations. A report from
        the protected workflow is refused; its settings belong to that
        workflow's own draft, not to this form.
        """
        from audit.web import scan_settings

        with get_conn() as conn:
            scan = _load_scan_or_404(conn, scan_id)
            protected = _get_protected_scan_compat(conn, scan_id=scan_id) is not None
        if protected:
            raise HTTPException(
                status_code=409,
                detail="Settings from a protected report cannot be reused in New scan.",
            )
        snapshot = scan_settings.snapshot_from_config(
            scan_id=int(scan["id"]),
            seed_url=str(scan["seed_url"]),
            config_json=scan.get("config_json"),
        )
        return JSONResponse(snapshot.model_dump(mode="json"), headers={"Cache-Control": "no-store"})

    @app.get("/api/capabilities/alfa")
    def api_alfa_capability() -> JSONResponse:
        """Expose only local runner readiness for the new-scan form."""
        state = alfa_availability()
        return JSONResponse({"available": state.available, "reason": state.reason})

    @app.get("/api/capabilities/local-analysis")
    async def api_local_analysis_capability() -> JSONResponse:
        """Report bundled OCR and local Ollama readiness without model downloads.

        Merely opening the scan form must never pull a model or start an
        analyzer.  This endpoint performs one short read-only Ollama tags
        request and returns only model names/sizes already present locally.
        """

        if settings.desktop and not ai_enabled(settings):
            reason = "AI features are off. Turn them on in Settings > AI features."
            chosen = ai_semantic_model(settings)
            return JSONResponse(
                {
                    "ai_enabled": False,
                    "ocr": {
                        "available": shutil.which("tesseract") is not None,
                        "engine": "Tesseract 5",
                        "language": settings.ocr_language,
                        "bundled_in_desktop": bool(shutil.which("tesseract")),
                    },
                    "ollama": {"reachable": False, "service": model_service(settings)},
                    "vision": {
                        "available": False,
                        "model": settings.vlm_model,
                        "installed_size_bytes": None,
                        "reason": reason,
                    },
                    "semantic": {
                        "available": False,
                        "models": [chosen] if chosen else [],
                        "ready_models": [],
                        "missing_models": [],
                        "checks_per_page": len(supported_criteria()),
                        "reason": reason,
                    },
                }
            )

        installed: dict[str, int] = {}
        # Named for Ollama in the response; it means "the model service".
        ollama_reachable = False
        endpoint = endpoint_from_settings(settings)
        try:
            async with open_model_http_client(endpoint, timeout=2.0) as client:
                served = await make_model_client(
                    endpoint.backend, client, base_url=endpoint.base_url
                ).ready_models()
            for model in served:
                installed[model.name] = model.size_bytes or 0
            ollama_reachable = True
        except ModelServiceError:
            pass

        def installed_size(model: str) -> int | None:
            for candidate in (model, f"{model}:latest"):
                if candidate in installed:
                    return installed[candidate]
            return None

        vision_model = settings.vlm_model
        vision_size = installed_size(vision_model)
        chosen_semantic = ai_semantic_model(settings)
        semantic_models = (
            [chosen_semantic]
            if chosen_semantic
            else sorted({get_pick(sc).primary for sc in supported_criteria()})
        )
        semantic_ready = [model for model in semantic_models if installed_size(model) is not None]
        semantic_missing = [model for model in semantic_models if model not in semantic_ready]

        return JSONResponse(
            {
                **({"ai_enabled": True} if settings.desktop else {}),
                "ocr": {
                    "available": shutil.which("tesseract") is not None,
                    "engine": "Tesseract 5",
                    "language": settings.ocr_language,
                    "bundled_in_desktop": bool(shutil.which("tesseract")),
                },
                "ollama": {"reachable": ollama_reachable, "service": model_service(settings)},
                "vision": {
                    "available": vision_size is not None,
                    "model": vision_model,
                    "installed_size_bytes": vision_size,
                    "reason": (
                        None
                        if vision_size is not None
                        else (
                            _model_missing_reason(settings, [vision_model])
                            if ollama_reachable
                            else _service_down_reason(settings)
                        )
                    ),
                },
                "semantic": {
                    "available": ollama_reachable and not semantic_missing,
                    "models": semantic_models,
                    "ready_models": semantic_ready,
                    "missing_models": semantic_missing,
                    "checks_per_page": len(supported_criteria()),
                    "reason": (
                        None
                        if ollama_reachable and not semantic_missing
                        else (
                            _model_missing_reason(settings, semantic_missing)
                            if ollama_reachable
                            else _service_down_reason(settings)
                        )
                    ),
                },
            }
        )

    @app.get("/api/capabilities/protected-scans")
    def api_protected_scan_capability(request: Request) -> JSONResponse:
        """Describe manual sign-in readiness without exposing deployment secrets."""
        available, reason = _protected_scan_capability(
            settings,
            resolved_protected_vault,
        )
        local_available, local_reason = _local_login_capability(request)
        return JSONResponse(
            {
                "available": available,
                "reason": reason,
                "local_available": local_available,
                "local_reason": local_reason,
                "authentication": "manual",
                "supported_sign_in": ["password", "mfa"],
                "requirements": [
                    "U-M-approved identity-aware proxy",
                    "scan-bound companion mTLS certificate",
                    "managed per-report key revocation",
                ],
            }
        )

    def _sign_in_form_settings(config: CrawlConfig) -> ScanFormSettings:
        """The New scan form's fields for a waiting sign-in, by allow-list."""
        from audit.crawler.orchestrator import config_json_for_scan
        from audit.web.scan_settings import snapshot_from_config

        return snapshot_from_config(
            scan_id=0, seed_url=config.seed_url, config_json=config_json_for_scan(config)
        ).settings

    def _sync_sign_in_window(pending: PendingSignIn[ManualAuthenticationSession]) -> None:
        """Bring the registry in line with the session's own window state."""
        if pending.status != "awaiting_authentication":
            return
        open_now = bool(pending.session.window_open)
        if open_now and not pending.window_open:
            sign_ins.window_opened(pending.id)
        elif not open_now and pending.window_open:
            sign_ins.window_closed(pending.id)
        # The Google window, when the sign-in has one (2026-11-26).
        second = pending.second
        if second is not None and second.status == "awaiting_authentication":
            google_open = bool(getattr(second.session, "window_open", False))
            if google_open != second.window_open:
                sign_ins.second_window_changed(pending.id, google_open)

    async def _refresh_sign_in() -> None:
        current = sign_ins.current()
        if current is not None:
            _sync_sign_in_window(current)
        await sign_ins.expire_due()

    def _sign_in_state(
        pending: PendingSignIn[ManualAuthenticationSession], *, already_waiting: bool = False
    ) -> LocalSignInResponse:
        left = sign_ins.seconds_left(pending.id)
        return LocalSignInResponse(
            sign_in_id=pending.id,
            status=pending.status,
            site=pending.site,
            window_open=pending.window_open,
            forget_in_seconds=None if left is None else math.ceil(left),
            already_waiting=already_waiting,
            settings=_sign_in_form_settings(_sign_in_config(pending)),
            continues_report=_continued_report(pending.payload),
            google=_sign_in_google_step(pending),
        )

    def _sign_in_config(pending: PendingSignIn[ManualAuthenticationSession]) -> CrawlConfig:
        """The settings the scan behind a site sign-in will run with."""
        payload = pending.payload
        config = payload.config if isinstance(payload, ContinueAfterSignIn) else payload
        return cast(CrawlConfig, config)

    def _continued_report(payload: Any) -> int | None:
        """The report a sign-in continues; None for a new scan."""
        return payload.scan_id if isinstance(payload, ContinueAfterSignIn) else None

    def _sign_in_google_step(
        pending: PendingSignIn[ManualAuthenticationSession],
    ) -> SignInGoogleStep | None:
        """The Google window's state, never its session (2026-11-26)."""
        second = pending.second
        if second is None:
            return None
        return SignInGoogleStep(
            status=second.status, window_open=second.window_open, error=second.error
        )

    def _ended_sign_in_state(sign_in_id: str, reason: EndedReason) -> LocalSignInResponse:
        return LocalSignInResponse(
            sign_in_id=sign_in_id,
            status=reason,
            error=_SIGN_IN_FAILED_MESSAGE if reason == "failed" else None,
        )

    def _sign_in_json(state: LocalSignInResponse, status_code: int = 200) -> JSONResponse:
        return JSONResponse(
            state.model_dump(mode="json"),
            status_code=status_code,
            headers={"Cache-Control": "no-store"},
        )

    def _sign_in_or_ended(sign_in_id: str) -> LocalSignInResponse:
        pending = sign_ins.get(sign_in_id) if _SIGN_IN_ID_RE.fullmatch(sign_in_id) else None
        if pending is not None:
            return _sign_in_state(pending)
        reason = sign_ins.ended_reason(sign_in_id)
        if reason is not None:
            return _ended_sign_in_state(sign_in_id, reason)
        raise HTTPException(status_code=404, detail="This sign-in has ended.")

    def _waiting_sign_in_or_error(sign_in_id: str) -> PendingSignIn[ManualAuthenticationSession]:
        pending = sign_ins.get(sign_in_id) if _SIGN_IN_ID_RE.fullmatch(sign_in_id) else None
        if pending is not None:
            return pending
        reason = sign_ins.ended_reason(sign_in_id)
        raise HTTPException(
            status_code=404,
            detail=_SIGN_IN_ENDED_MESSAGE.get(reason or "", "This sign-in has ended."),
        )

    def _watch_sign_in_expiry() -> None:
        task = sign_in_watch.get("task")
        if task is not None and not task.done():
            return
        sign_in_watch["task"] = asyncio.create_task(_sign_in_expiry_loop())

    async def _sign_in_expiry_loop() -> None:
        """Forget a sign-in on time even when no page is asking about it."""
        while (current := sign_ins.current()) is not None:
            left = sign_ins.seconds_left(current.id)
            await asyncio.sleep(
                _SIGN_IN_WATCH_S if left is None else min(_SIGN_IN_WATCH_S, max(left, 0.05))
            )
            await _refresh_sign_in()

    async def _open_local_sign_in(pending: PendingSignIn[ManualAuthenticationSession]) -> None:
        """Open the sign-in window; a failure ends the sign-in, recording nothing."""
        try:
            await pending.session.start()
        except asyncio.CancelledError:
            raise
        except Exception:
            # The exception can carry a private URL; log only that it failed.
            log.warning("web.local_sign_in_open_failed")
            this_task = asyncio.current_task()
            if this_task in pending.tasks:
                pending.tasks.remove(this_task)
            await sign_ins.fail(pending.id)
            return
        sign_ins.window_opened(pending.id)

    @app.post("/api/local-login-scans", status_code=201, response_model=LocalSignInResponse)
    async def api_create_local_login_scan(
        request: Request, body: LocalLoginScanRequest
    ) -> JSONResponse:
        """Open a headed, memory-only sign-in browser on the Axcess computer.

        This creates a sign-in in progress, not a scan: no ``scans`` row, no
        Reports entry, and no crawl lock. The scan row is created, and the
        crawl started, by ``POST /api/local-sign-ins/{id}/start``. Only one
        sign-in waits at a time; asking again returns the one that waits
        (200, ``already_waiting``) and never opens a second browser.

        This is the direct local equivalent of the reference crawler's
        ``requires login`` mode. Unlike that implementation it does not use a
        marker file or serialize ``storageState``; the session keeps the
        signed-in state in memory only.
        """

        _require_local_login_request(request, mutation=True)
        # AI features off (desktop setting): no image analysis by a model.
        if not ai_enabled(settings) and not body.skip_vlm:
            raise HTTPException(409, "AI features are off. Turn them on in Settings > AI features.")
        waiting = await _site_sign_in_waiting(None)
        if waiting is not None:
            return waiting

        local_model = _local_login_model_endpoint(settings)
        refused_ai = _sign_in_ai_refusal(settings, local_model, skip_vlm=body.skip_vlm)
        if refused_ai is not None:
            return JSONResponse({"error": refused_ai}, status_code=400)

        if body.scan_engine in {"alfa", "both"}:
            alfa_state = alfa_availability()
            if not alfa_state.available:
                return JSONResponse(
                    {
                        "error": alfa_state.reason
                        or "Siteimprove Alfa is not installed on this Axcess computer."
                    },
                    status_code=400,
                )

        # The browser name the person chose, sent while signing in and while
        # scanning, so a site that ties a session to the browser sees one
        # name throughout. robots.txt rules are still matched against
        # Axcess's own name, as in a public scan.
        login_user_agent = body.chosen_user_agent
        start = body.start_choice
        if start is not None:
            # *.bus.umich.edu's www. fallback: a name lookup only, so no
            # request leaves the signed-in browser (audit.web.start_address).
            try:
                start = await start_address.settle_start(start)
            except start_address.StartAddressError as exc:
                return JSONResponse({"error": str(exc), "fields": [exc.field]}, status_code=422)
            body.seed_url = start.seed_url
        config = start_address.with_start(_sign_in_crawl_config(body, settings, local_model), start)
        return _open_site_sign_in(
            config,
            payload=config,
            seed_url=body.seed_url,
            target_origin=body.target_origin,
            auth_origins=body.approved_auth_origins,
            user_agent=login_user_agent or settings.user_agent,
        )

    async def _site_sign_in_waiting(report: int | None) -> JSONResponse | None:
        """The answer when a site sign-in waits already, since Axcess keeps
        one at a time: that one, when it is for the same purpose (a new scan,
        or continuing ``report``), else a refusal that says where it is, so
        "start" never begins a scan the person did not ask for here."""
        await _refresh_sign_in()
        existing = sign_ins.current()
        if existing is None:
            return None
        other = _continued_report(existing.payload)
        if other == report:
            _sync_sign_in_window(existing)
            return _sign_in_json(_sign_in_state(existing, already_waiting=True))
        return JSONResponse(
            {
                "error": (
                    f"A sign-in to continue report #{other} is in progress. "
                    "Continue or cancel it from that report first."
                )
                if other is not None
                else (
                    "A sign-in for a new scan is in progress. Start or cancel it on New scan first."
                )
            },
            status_code=409,
            headers={"Cache-Control": "no-store"},
        )

    def _open_site_sign_in(
        config: CrawlConfig,
        *,
        payload: CrawlConfig | ContinueAfterSignIn,
        seed_url: str,
        target_origin: str,
        auth_origins: tuple[str, ...],
        user_agent: str,
    ) -> JSONResponse:
        """Open the sign-in window for a new sign-in scan or a Continue scan
        of one's report (``payload``), and keep it waiting (201)."""
        session = ManualAuthenticationSession(
            seed_url=seed_url,
            approved_target_origins=(target_origin,),
            approved_auth_origins=auth_origins,
            user_agent=user_agent,
            # A local human-controlled login may cross dynamically assigned
            # public SSO/MFA origins. Scan mode still tightens to the exact
            # target origin before any page evidence is collected.
            allow_any_public_auth_origin=True,
            minimize_window=config.browser_minimized,
        )
        try:
            pending = sign_ins.add(
                site=urlsplit(seed_url).hostname or target_origin,
                session=session,
                payload=payload,
            )
        except SignInInProgressError as exc:
            return _sign_in_json(_sign_in_state(exc.existing, already_waiting=True))
        sign_in_id = pending.id
        session.on_window_change(
            lambda is_open: (
                sign_ins.window_opened(sign_in_id)
                if is_open
                else sign_ins.window_closed(sign_in_id)
            )
        )
        pending.tasks.append(asyncio.create_task(_open_local_sign_in(pending)))
        _watch_sign_in_expiry()
        return _sign_in_json(_sign_in_state(pending), status_code=201)

    @app.get("/api/local-sign-ins/current", response_model=CurrentLocalSignInResponse)
    async def api_current_local_sign_in(request: Request) -> JSONResponse:
        """The sign-in waiting on this computer, so New scan can return to it."""

        _require_local_login_request(request, mutation=False)
        await _refresh_sign_in()
        current = sign_ins.current()
        payload = CurrentLocalSignInResponse(
            sign_in=_sign_in_state(current) if current is not None else None
        )
        return JSONResponse(payload.model_dump(mode="json"), headers={"Cache-Control": "no-store"})

    @app.get("/api/local-sign-ins/{sign_in_id}", response_model=LocalSignInResponse)
    async def api_local_sign_in_status(request: Request, sign_in_id: str) -> JSONResponse:
        """One sign-in's state, or the one word for why it ended."""

        _require_local_login_request(request, mutation=False)
        await _refresh_sign_in()
        return _sign_in_json(_sign_in_or_ended(sign_in_id))

    async def _open_sign_in_google(
        pending: PendingSignIn[ManualAuthenticationSession], session: GoogleBrowserSession
    ) -> None:
        """Open the sign-in's Google window; a failure keeps the site sign-in."""
        try:
            await session.start()
        except asyncio.CancelledError:
            raise
        except Exception:
            # The session closed itself (signed out, profile deleted); its
            # exception is not logged, as for the public Google window.
            log.warning("web.local_sign_in_google_open_failed")
            this_task = asyncio.current_task()
            if this_task in pending.tasks:
                pending.tasks.remove(this_task)
            with contextlib.suppress(Exception):
                await session.close()
            sign_ins.second_failed(pending.id, _GOOGLE_OPEN_FAILED)
            return
        sign_ins.second_opened(pending.id)

    @app.post("/api/local-sign-ins/{sign_in_id}/google", response_model=LocalSignInResponse)
    async def api_open_local_sign_in_google(request: Request, sign_in_id: str) -> JSONResponse:
        """ "I'm signed in to the site, next: sign in to Google" (2026-11-26).

        Opens a second, separate Google window, a ``GoogleBrowserSession``
        with its own Playwright and profile, never a tab of the site's
        browser, and ties it to this sign-in. Checks nothing about Google and
        leaves the site's sign-in and window as they are. Only for a sign-in
        whose settings have "Sign in to Google for Google files". A second
        press while a Google window opens or waits gives back the same
        state; after a failed one it opens a new window.
        """

        _require_local_login_request(request, mutation=True)
        await _refresh_sign_in()
        pending = _waiting_sign_in_or_error(sign_in_id)
        if not _sign_in_config(pending).google_sign_in:
            raise HTTPException(status_code=409, detail=_SIGN_IN_GOOGLE_NOT_ASKED)
        if pending.status != "awaiting_authentication":
            raise HTTPException(
                status_code=409,
                detail="Wait for the sign-in window to open, and sign in to the site first.",
            )
        if pending.second is not None and pending.second.status != "failed":
            return _sign_in_json(_sign_in_state(pending))
        session = _google_session_factory()
        sign_ins.attach_second(pending.id, session)
        pending_id = pending.id
        session.on_window_change(
            lambda is_open: sign_ins.second_window_changed(pending_id, is_open)
        )
        pending.tasks.append(asyncio.create_task(_open_sign_in_google(pending, session)))
        return _sign_in_json(_sign_in_state(pending))

    async def _google_ready_for_scan(
        pending: PendingSignIn[ManualAuthenticationSession],
    ) -> JSONResponse | None:
        """The Google step's checks before a start (2026-11-26); None when ready.

        Refused with the sign-in kept: no Google window yet, still opening,
        or Google says it is not signed in. A closed Google window is not
        refused (2026-11-26): the session asks Google through a hidden
        browser on the same profile. Asks Google nothing about the site
        sign-in, and the site session nothing about Google.
        """
        second = pending.second
        if second is None or second.status == "failed":
            return _google_error(_SIGN_IN_GOOGLE_FIRST, 409)
        if second.status != "awaiting_authentication":
            return _google_error(_SIGN_IN_GOOGLE_OPENING, 409)
        session = cast(GoogleBrowserSession, second.session)
        try:
            signed_in = await session.is_signed_in()
        except Exception:
            signed_in = False
        if not signed_in:
            return _google_error(_GOOGLE_NOT_SIGNED_IN, 409)
        return None

    @app.post("/api/local-sign-ins/{sign_in_id}/start")
    async def api_start_local_sign_in_scan(request: Request, sign_in_id: str) -> JSONResponse:
        """ "I'm signed in, start scan": create the scan row and start the crawl.

        The crawl lock is taken here and only here. If another scan is
        running, the start is refused and the sign-in stays waiting, so the
        person can start once that scan finishes.

        With "Sign in to Google for Google files" (2026-11-26) this is "I'm
        signed in to Google, start scan": refused, with the sign-in kept,
        until the Google window has opened and Google says it is signed in
        (asked in a hidden browser when the window is closed). Then the
        Google window, if open, is closed and its profile reopened headless
        (``enter_scan_mode``), and the scan starts with the site session as
        before and the Google session for the document check only.
        """

        _require_local_login_request(request, mutation=True)
        await _refresh_sign_in()
        pending = _waiting_sign_in_or_error(sign_in_id)
        if pending.status != "awaiting_authentication":
            raise HTTPException(
                status_code=409,
                detail=(
                    "Wait for the sign-in window to open, and sign in, before you start the scan."
                ),
            )

        def busy() -> JSONResponse | None:
            refused = _sign_in_busy_text("your sign-in")
            if refused is None:
                return None
            return JSONResponse(
                {"error": refused, "running_scan_id": _running_scan_id()},
                status_code=409,
                headers={"Cache-Control": "no-store"},
            )

        if (running := busy()) is not None:
            return running
        with_google = _sign_in_config(pending).google_sign_in
        google: GoogleBrowserSession | None = None
        if with_google:
            if (refused := await _google_ready_for_scan(pending)) is not None:
                return refused
            # Asking Google took a moment: the sign-in may have ended, or
            # another scan started, meanwhile.
            pending = _waiting_sign_in_or_error(sign_in_id)
            if (running := busy()) is not None:
                return running
            second = pending.second
            if second is None or second.status != "awaiting_authentication":
                return _google_error(_SIGN_IN_GOOGLE_FIRST, 409)
            google = cast(GoogleBrowserSession, second.session)
            # The Google window closes and its profile reopens headless,
            # before the site sign-in is handed over: a failure here keeps
            # the site sign-in waiting, with the Google one closed.
            try:
                await google.enter_scan_mode()
            except Exception:
                log.warning("web.local_sign_in_google_handover_failed")
                with contextlib.suppress(Exception):
                    await google.close()
                sign_ins.second_failed(pending.id, _SIGN_IN_GOOGLE_HANDOVER_FAILED)
                return _google_error(_SIGN_IN_GOOGLE_HANDOVER_FAILED, 503)
            # Ended (cancel, expiry) or beaten to the crawl lock while the
            # Google window moved: the Google sign-in is not kept.
            if sign_ins.get(pending.id) is None:
                with contextlib.suppress(Exception):
                    await google.close()
                raise HTTPException(status_code=404, detail="This sign-in has ended.")
            if (running := busy()) is not None:
                with contextlib.suppress(Exception):
                    await google.close()
                sign_ins.second_failed(pending.id, _SIGN_IN_GOOGLE_HANDOVER_FAILED)
                return running
        taken = sign_ins.take(pending.id)
        if taken is None:  # pragma: no cover - checked just above, same event-loop turn
            if google is not None:
                with contextlib.suppress(Exception):
                    await google.close()
            raise HTTPException(status_code=404, detail="This sign-in has ended.")
        config = _sign_in_config(taken)
        continued = taken.payload if isinstance(taken.payload, ContinueAfterSignIn) else None
        try:
            if continued is None:
                # A new sign-in scan always gets a fresh report and job
                # frontier, even when the auditor scans the same URL again.
                scan_id = _prepare_scan_row(resolved_db, config)
            else:
                # The report is checked again: it may have been deleted, or
                # continued another way, while the person signed in.
                scan_id = continued.scan_id
                prepared = _prepare_continue(scan_id, continued.request, config)
                if prepared is None:
                    raise HTTPException(
                        status_code=409,
                        detail=f"Report #{scan_id} has nothing left to scan now, or was "
                        "deleted. Axcess closed the sign-in window and forgot your sign-in.",
                    )
                log.info("web.scan_continued", scan_id=scan_id, **prepared.model_dump())
        except BaseException:
            # With the Google sign-in, a start that fails after the hand-over
            # ends both sign-ins: nothing will run to close them (Google is
            # signed out and its data deleted). So does a report that can no
            # longer be continued. Otherwise as before.
            if google is not None:
                with contextlib.suppress(Exception):
                    await google.close()
            if google is not None or continued is not None:
                with contextlib.suppress(Exception):
                    await taken.session.close()
            raise
        # Hand the crawler the row rather than letting it search: an
        # unresumable row is invisible to seed-based discovery, including its
        # own run's.
        config = replace(config, scan_id=scan_id)
        run = _LocalLoginRun(
            scan_id=scan_id,
            session=taken.session,
            google=google,
            continued=continued is not None,
        )
        local_login_runs[scan_id] = run
        run.task = _launch(
            scan_id, _run_local_login_background(resolved_db, resolved_blob, config, run)
        )
        return JSONResponse(
            {
                "scan_id": scan_id,
                "status": run.status,
                "error": None,
                "browser_backgrounded": False,
                "browser_minimized": False,
                "continued": continued is not None,
            },
            status_code=201,
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/local-sign-ins/{sign_in_id}/reopen", response_model=LocalSignInResponse)
    async def api_reopen_local_sign_in(request: Request, sign_in_id: str) -> JSONResponse:
        """Open a new sign-in window from the kept sign-in, on the last page."""

        _require_local_login_request(request, mutation=True)
        await _refresh_sign_in()
        pending = _waiting_sign_in_or_error(sign_in_id)
        if pending.status != "awaiting_authentication":
            raise HTTPException(status_code=409, detail="Wait for the sign-in window to open.")
        if pending.window_open:
            raise HTTPException(status_code=409, detail="The sign-in window is already open.")
        # Reopening restarts the clock: stopped now, from zero if this fails.
        sign_ins.reopening(pending.id)
        try:
            await pending.session.reopen_window()
        except Exception:
            log.warning("web.local_sign_in_reopen_failed")
            if sign_ins.get(pending.id) is not None:
                sign_ins.window_closed(pending.id)
                return JSONResponse(
                    {
                        "error": (
                            "Axcess could not reopen the sign-in window. Your sign-in is "
                            "still kept. Try again, or start the scan."
                        )
                    },
                    status_code=503,
                    headers={"Cache-Control": "no-store"},
                )
        if sign_ins.get(pending.id) is not None:
            sign_ins.window_opened(pending.id)
        return _sign_in_json(_sign_in_or_ended(pending.id))

    @app.post("/api/local-sign-ins/{sign_in_id}/google/reopen", response_model=LocalSignInResponse)
    async def api_reopen_local_sign_in_google(request: Request, sign_in_id: str) -> JSONResponse:
        """Reopen a closed Google window of a sign-in scan (2026-11-26).

        As ``api_reopen_local_sign_in`` does for the site's window: a new
        visible Google window from the same profile, where the Google
        sign-in is kept. The sign-in's one clock stops while it opens and
        restarts if it fails; the site's window is left as it is.
        """

        _require_local_login_request(request, mutation=True)
        await _refresh_sign_in()
        pending = _waiting_sign_in_or_error(sign_in_id)
        second = pending.second
        if second is None or second.status == "failed":
            return _google_error(_SIGN_IN_GOOGLE_FIRST, 409)
        if second.status != "awaiting_authentication":
            return _google_error(_SIGN_IN_GOOGLE_OPENING, 409)
        if second.window_open:
            return _google_error(_GOOGLE_ALREADY_OPEN, 409)
        session = cast(GoogleBrowserSession, second.session)
        sign_ins.reopening(pending.id)
        try:
            await session.reopen_window()
        except Exception:
            log.warning("web.local_sign_in_google_reopen_failed")
            if sign_ins.get(pending.id) is not None and pending.second is second:
                sign_ins.second_reopen_failed(pending.id)
                return _google_error(_GOOGLE_REOPEN_FAILED, 503)
        if sign_ins.get(pending.id) is not None and pending.second is second:
            sign_ins.second_window_changed(pending.id, True)
        return _sign_in_json(_sign_in_or_ended(pending.id))

    @app.post("/api/local-sign-ins/{sign_in_id}/cancel", response_model=LocalSignInResponse)
    async def api_cancel_local_sign_in(request: Request, sign_in_id: str) -> JSONResponse:
        """Close every sign-in window, erase the kept sign-in, record nothing."""

        _require_local_login_request(request, mutation=True)
        if _SIGN_IN_ID_RE.fullmatch(sign_in_id) and await sign_ins.cancel(sign_in_id):
            return _sign_in_json(_ended_sign_in_state(sign_in_id, "cancelled"))
        return _sign_in_json(_sign_in_or_ended(sign_in_id))

    @app.get("/api/local-login-scans/{scan_id:int}")
    async def api_local_login_scan_status(request: Request, scan_id: int) -> JSONResponse:
        """Return operational state only; never browser URLs or session data."""

        _require_local_login_request(request, mutation=False)
        run = local_login_runs.get(scan_id)
        if run is not None:
            return JSONResponse(
                {
                    "scan_id": scan_id,
                    "status": run.status,
                    "error": run.error,
                    "browser_backgrounded": run.browser_backgrounded,
                    "browser_minimized": run.browser_minimized,
                },
                headers={"Cache-Control": "no-store"},
            )
        with get_conn() as conn:
            row = conn.execute("SELECT status FROM scans WHERE id = ?", (scan_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Login scan not found.")
        status = str(row["status"])
        return JSONResponse(
            {
                "scan_id": scan_id,
                "status": (
                    status if status in {"completed", "failed", "interrupted"} else "interrupted"
                ),
                "error": (
                    None
                    if status == "completed"
                    else (
                        "The in-memory login browser is no longer available. "
                        "Start a new login scan."
                    )
                ),
                "browser_backgrounded": False,
                "browser_minimized": False,
            },
            headers={"Cache-Control": "no-store"},
        )

    # -- Google sign-in for a public scan's Google files (2026-11-26) ------
    #
    # Opened by ``POST /api/scans`` with ``google_sign_in`` on: no scan row
    # until "I'm signed in to Google, start scan". The session and its
    # safeguards live in audit.linked_files.google_session; these routes
    # only open, start and end it, and hand it to the crawl, which gives it
    # to the document check alone.

    def _google_session_factory() -> GoogleBrowserSession:
        factory = getattr(app.state, "google_session_factory", None)
        return factory() if factory is not None else GoogleBrowserSession()

    def _sync_google_window(pending: PendingSignIn[GoogleBrowserSession]) -> None:
        if pending.status != "awaiting_authentication":
            return
        open_now = bool(pending.session.window_open)
        if open_now and not pending.window_open:
            google_sign_ins.window_opened(pending.id)
        elif not open_now and pending.window_open:
            google_sign_ins.window_closed(pending.id)

    async def _refresh_google_sign_in() -> None:
        current = google_sign_ins.current()
        if current is not None:
            _sync_google_window(current)
        await google_sign_ins.expire_due()

    def _google_state(
        pending: PendingSignIn[GoogleBrowserSession], *, already_waiting: bool = False
    ) -> GoogleSignInResponse:
        payload = pending.payload
        continuing_run = payload if isinstance(payload, ContinueAfterSignIn) else None
        return GoogleSignInResponse(
            sign_in_id=pending.id,
            status=pending.status,
            window_open=pending.window_open,
            already_waiting=already_waiting,
            settings=None if continuing_run else _sign_in_form_settings(payload),
            continues_report=continuing_run.scan_id if continuing_run else None,
        )

    def _google_json(state: GoogleSignInResponse, status_code: int = 200) -> JSONResponse:
        return JSONResponse(
            state.model_dump(mode="json"),
            status_code=status_code,
            headers={"Cache-Control": "no-store"},
        )

    def _google_error(message: str, status_code: int) -> JSONResponse:
        return JSONResponse(
            {"error": message}, status_code=status_code, headers={"Cache-Control": "no-store"}
        )

    def _google_or_ended(sign_in_id: str) -> GoogleSignInResponse:
        pending = google_sign_ins.get(sign_in_id) if _SIGN_IN_ID_RE.fullmatch(sign_in_id) else None
        if pending is not None:
            return _google_state(pending)
        reason = google_sign_ins.ended_reason(sign_in_id)
        if reason is not None:
            return GoogleSignInResponse(
                sign_in_id=sign_in_id,
                status=reason,
                error=_GOOGLE_OPEN_FAILED if reason == "failed" else None,
            )
        raise HTTPException(status_code=404, detail="This Google sign-in has ended.")

    def _local_only(request: Request) -> JSONResponse | None:
        """The Google window opens on the Axcess computer: loopback only."""
        try:
            _require_local_login_request(request, mutation=True)
        except HTTPException:
            return _google_error(_GOOGLE_LOCAL_ONLY, 403)
        return None

    def _watch_google_expiry() -> None:
        task = google_watch.get("task")
        if task is not None and not task.done():
            return
        google_watch["task"] = asyncio.create_task(_google_expiry_loop())

    async def _google_expiry_loop() -> None:
        while (current := google_sign_ins.current()) is not None:
            left = google_sign_ins.seconds_left(current.id)
            await asyncio.sleep(
                _SIGN_IN_WATCH_S if left is None else min(_SIGN_IN_WATCH_S, max(left, 0.05))
            )
            await _refresh_google_sign_in()

    async def _open_google_window(pending: PendingSignIn[GoogleBrowserSession]) -> None:
        try:
            await pending.session.start()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.warning("web.google_sign_in_open_failed")
            this_task = asyncio.current_task()
            if this_task in pending.tasks:
                pending.tasks.remove(this_task)
            await google_sign_ins.fail(pending.id)
            return
        google_sign_ins.window_opened(pending.id)

    async def _open_google_sign_in(
        request: Request, config: CrawlConfig | ContinueAfterSignIn
    ) -> JSONResponse:
        """Open the Google window for a public scan, or for a continued run
        of a report (``ContinueAfterSignIn``); the scan starts later.

        Axcess keeps one Google sign-in at a time. One already waiting for
        the same purpose (a new scan, or the same report) is given back; one
        for another purpose is not, so "start" can never begin a scan the
        person did not ask for here (2026-12-19).
        """
        refused = _local_only(request)
        if refused is not None:
            return refused
        await _refresh_google_sign_in()
        existing = google_sign_ins.current()
        if existing is not None:
            _sync_google_window(existing)
            other = _continued_report(existing.payload)
            if other != _continued_report(config):
                return _google_error(
                    (
                        f"A Google sign-in to continue report #{other} is in progress. "
                        "Continue or cancel it from that report first."
                    )
                    if other is not None
                    else (
                        "A Google sign-in for a new scan is in progress. "
                        "Start or cancel it on New scan first."
                    ),
                    409,
                )
            return JSONResponse(
                {
                    "google_sign_in": _google_state(existing, already_waiting=True).model_dump(
                        mode="json"
                    )
                },
                headers={"Cache-Control": "no-store"},
            )
        session = _google_session_factory()
        try:
            pending = google_sign_ins.add(site=session.site, session=session, payload=config)
        except SignInInProgressError as exc:  # pragma: no cover - checked just above
            return JSONResponse(
                {
                    "google_sign_in": _google_state(exc.existing, already_waiting=True).model_dump(
                        mode="json"
                    )
                }
            )
        sign_in_id = pending.id
        session.on_window_change(
            lambda is_open: (
                google_sign_ins.window_opened(sign_in_id)
                if is_open
                else google_sign_ins.window_closed(sign_in_id)
            )
        )
        pending.tasks.append(asyncio.create_task(_open_google_window(pending)))
        _watch_google_expiry()
        return JSONResponse(
            {"google_sign_in": _google_state(pending).model_dump(mode="json")},
            status_code=202,
            headers={"Cache-Control": "no-store"},
        )

    # Before ``/{sign_in_id}``, which would otherwise take "current" for an id.
    @app.get("/api/google-sign-ins/current", response_model=CurrentGoogleSignInResponse)
    async def api_current_google_sign_in(request: Request) -> JSONResponse:
        """The Google sign-in waiting on this computer, so New scan can return
        to it, as ``/api/local-sign-ins/current`` does for a site sign-in."""
        try:
            _require_local_login_request(request, mutation=False)
        except HTTPException:
            return _google_error(_GOOGLE_LOCAL_ONLY, 403)
        await _refresh_google_sign_in()
        current = google_sign_ins.current()
        payload = CurrentGoogleSignInResponse(
            sign_in=_google_state(current) if current is not None else None
        )
        return JSONResponse(payload.model_dump(mode="json"), headers={"Cache-Control": "no-store"})

    @app.get("/api/google-sign-ins/{sign_in_id}", response_model=GoogleSignInResponse)
    async def api_google_sign_in_status(request: Request, sign_in_id: str) -> JSONResponse:
        """One Google sign-in's state, or the one word for why it ended."""
        try:
            _require_local_login_request(request, mutation=False)
        except HTTPException:
            return _google_error(_GOOGLE_LOCAL_ONLY, 403)
        await _refresh_google_sign_in()
        return _google_json(_google_or_ended(sign_in_id))

    @app.post("/api/google-sign-ins/{sign_in_id}/start")
    async def api_start_google_sign_in_scan(request: Request, sign_in_id: str) -> JSONResponse:
        """ "I'm signed in to Google, start scan": check, hand over, start.

        Refused, with the sign-in kept, while the window is still opening,
        while another scan runs, and while Google says the browser is not
        signed in. A closed window is not refused (2026-11-26): Google is
        asked through a hidden browser on the same profile. Then the window,
        if open, is closed and the profile reopened headless
        (``enter_scan_mode``; with the window closed, that hidden browser),
        and the crawl starts with the session.
        """
        refused = _local_only(request)
        if refused is not None:
            return refused
        await _refresh_google_sign_in()
        pending = google_sign_ins.get(sign_in_id) if _SIGN_IN_ID_RE.fullmatch(sign_in_id) else None
        if pending is None:
            raise HTTPException(status_code=404, detail="This Google sign-in has ended.")
        if pending.status != "awaiting_authentication":
            return _google_error("Wait for the Google window to open, then sign in.", 409)

        def busy() -> JSONResponse | None:
            refused = _sign_in_busy_text("your Google sign-in")
            return None if refused is None else _google_error(refused, 409)

        if (running := busy()) is not None:
            return running
        try:
            signed_in = await pending.session.is_signed_in()
        except Exception:
            signed_in = False
        if not signed_in:
            return _google_error(_GOOGLE_NOT_SIGNED_IN, 409)
        if (running := busy()) is not None:
            return running
        taken = google_sign_ins.take(pending.id)
        if taken is None:
            raise HTTPException(status_code=404, detail="This Google sign-in has ended.")
        session = taken.session
        try:
            await session.enter_scan_mode()
        except Exception:
            log.warning("web.google_sign_in_handover_failed")
            await session.close()
            return _google_error(
                "Axcess could not move your Google sign-in to the scan. It signed out of "
                "Google and deleted that browser's data. Start the scan again.",
                503,
            )
        if isinstance(taken.payload, ContinueAfterSignIn):
            return await _start_continued_with_google(taken.payload, session)
        config: CrawlConfig = taken.payload
        scan_id = _prepare_scan_row(resolved_db, config)
        config = replace(config, scan_id=scan_id)
        _launch(scan_id, _run_background_crawl(resolved_db, config, google_files=session))
        return JSONResponse(
            {"scan_id": scan_id}, status_code=201, headers={"Cache-Control": "no-store"}
        )

    async def _start_continued_with_google(
        waiting: ContinueAfterSignIn, session: GoogleBrowserSession
    ) -> JSONResponse:
        """Continue the report the Google sign-in was opened for (2026-12-19).

        The report is checked again: it may have been deleted, or continued
        another way, while the person signed in. Then nothing can use the
        sign-in, so it is ended here (sign out, delete), as the crawl would.
        """
        prepared = _prepare_continue(waiting.scan_id, waiting.request, waiting.config)
        if prepared is None:
            with contextlib.suppress(Exception):
                await session.close()
            return _google_error(
                f"Report #{waiting.scan_id} has nothing left to scan now, or was deleted. "
                "Axcess signed out of Google and deleted that browser's data.",
                409,
            )
        return _start_continued_run(waiting.config, prepared, google=session)

    def _start_continued_run(
        config: CrawlConfig,
        prepared: Any,
        *,
        google: GoogleBrowserSession | None = None,
    ) -> JSONResponse:
        """Run a continued report's prepared run (``continuing.prepare_run``)."""
        _run_continued(config, prepared, google=google)
        return JSONResponse({"scan_id": config.scan_id}, status_code=202)

    @app.post("/api/google-sign-ins/{sign_in_id}/reopen", response_model=GoogleSignInResponse)
    async def api_reopen_google_sign_in(request: Request, sign_in_id: str) -> JSONResponse:
        """Reopen a closed Google window, as ``api_reopen_local_sign_in`` does
        for a site's (2026-11-26): the same profile, where the sign-in is
        kept, on Google's sign-in page. The clock stops while it opens and
        restarts from zero if that fails; the sign-in is kept either way."""
        refused = _local_only(request)
        if refused is not None:
            return refused
        await _refresh_google_sign_in()
        pending = google_sign_ins.get(sign_in_id) if _SIGN_IN_ID_RE.fullmatch(sign_in_id) else None
        if pending is None:
            raise HTTPException(status_code=404, detail="This Google sign-in has ended.")
        if pending.status != "awaiting_authentication":
            return _google_error("Wait for the Google window to open.", 409)
        if pending.window_open:
            return _google_error(_GOOGLE_ALREADY_OPEN, 409)
        google_sign_ins.reopening(pending.id)
        try:
            await pending.session.reopen_window()
        except Exception:
            log.warning("web.google_sign_in_reopen_failed")
            if google_sign_ins.get(pending.id) is not None:
                google_sign_ins.window_closed(pending.id)
                return _google_error(_GOOGLE_REOPEN_FAILED, 503)
        if google_sign_ins.get(pending.id) is not None:
            google_sign_ins.window_opened(pending.id)
        return _google_json(_google_or_ended(pending.id))

    @app.post("/api/google-sign-ins/{sign_in_id}/cancel", response_model=GoogleSignInResponse)
    async def api_cancel_google_sign_in(request: Request, sign_in_id: str) -> JSONResponse:
        """Sign out at Google, close the window, delete its data, record nothing."""
        refused = _local_only(request)
        if refused is not None:
            return refused
        if _SIGN_IN_ID_RE.fullmatch(sign_in_id) and await google_sign_ins.cancel(sign_in_id):
            return _google_json(GoogleSignInResponse(sign_in_id=sign_in_id, status="cancelled"))
        return _google_json(_google_or_ended(sign_in_id))

    @app.post("/api/scans")
    async def api_create_scan(
        request: Request, body: Annotated[dict[str, Any], Body()]
    ) -> JSONResponse:
        """Kick off a crawl. Body mirrors the new-scan form fields."""
        desktop_ai_off = settings.desktop and not ai_enabled(settings)
        if desktop_ai_off and any(
            key in body and not bool(body[key]) for key in ("skip_vlm", "skip_semantic")
        ):
            return JSONResponse(
                {"error": "AI features are off. Turn them on in Settings > AI features."},
                status_code=409,
            )
        url = str(body.get("url") or "").strip()
        # An address with wildcards (*.bus.umich.edu) starts at one real
        # site, and adds its pattern to the scope (audit.web.start_address).
        try:
            start = start_address.read_start_address(url, str(body.get("start_at") or ""))
        except start_address.StartAddressError as exc:
            return JSONResponse({"error": str(exc), "fields": [exc.field]}, status_code=422)
        if start is not None:
            url = start.seed_url
        validation_error = _validate_seed_url(url)
        if validation_error is not None:
            return JSONResponse({"error": validation_error}, status_code=400)

        requested_engine = str(body.get("scan_engine") or "").strip().lower()
        # Existing API callers use the pre-selector `skip_axe` field. Preserve
        # that contract when no engine is sent, while making explicit engine
        # selection authoritative for the redesigned form.
        if not requested_engine:
            requested_engine = (
                "alfa" if bool(body.get("skip_axe")) and bool(body.get("alfa_enabled")) else "axe"
            )
        if requested_engine not in {"axe", "alfa", "both"}:
            return JSONResponse(
                {"error": "Scan engine must be axe, alfa, or both."}, status_code=422
            )
        if requested_engine in {"alfa", "both"}:
            alfa_state = alfa_availability()
            if not alfa_state.available:
                return JSONResponse(
                    {
                        "error": alfa_state.reason
                        or "Alfa is not installed. Run `make alfa-install` before selecting it."
                    },
                    status_code=422,
                )
        static_only = bool(
            body.get("static_only") or (body.get("js_eager") is False and "js_eager" in body)
        )
        # One refusal per cause. The combined message could not tell an
        # auditor which of five settings it meant, and the reported failure
        # was a search term typed into the page-URL box, a mistake the
        # message has to name to be worth reading.
        search: SearchConfig | None = None
        if body.get("search"):
            try:
                search = SearchConfig.model_validate(body["search"])
            except ValidationError as exc:
                return JSONResponse(_validation_error_body(exc, prefix="search"), status_code=422)
            refusal = _search_setup_refusal(
                search,
                seed_url=url,
                whole_host=bool(body.get("whole_host")),
                static_only=static_only,
            )
            if refusal:
                return JSONResponse({"error": refusal, "fields": ["search"]}, status_code=422)
        wcag_version = body.get("wcag_version", DEFAULT_WCAG_VERSION)
        if not is_wcag_version(wcag_version):
            return JSONResponse(
                {
                    "error": f"WCAG version must be {' or '.join(WCAG_VERSIONS)}.",
                    "fields": ["wcag_version"],
                },
                status_code=422,
            )
        from audit.web.scan_settings import limit_refusal, user_agent_refusal

        # The browser name sent to the site. A missing choice, or Axcess's
        # own, keeps the server's ``settings.user_agent``.
        ua_refusal = user_agent_refusal(body)
        if ua_refusal is not None:
            field, message = ua_refusal
            return JSONResponse({"error": message, "fields": [field]}, status_code=422)

        # "Scan every page it finds" and "Download every document it finds":
        # no limit, so a max_pages or max_documents sent alongside is the
        # form's hidden value, not a limit to check.
        unlimited = {
            field: None
            for flag, field in (("all_pages", "max_pages"), ("all_documents", "max_documents"))
            if body.get(flag) is True
        }
        limit = limit_refusal({**body, **unlimited})
        if limit is not None:
            field, message = limit
            return JSONResponse({"error": message, "fields": [field]}, status_code=422)

        if start is not None:
            # The name lookup for *.bus.umich.edu's www. fallback, last,
            # once nothing else can refuse the scan.
            try:
                start = await start_address.settle_start(start)
            except start_address.StartAddressError as exc:
                return JSONResponse({"error": str(exc), "fields": [exc.field]}, status_code=422)
            url = start.seed_url
        form = new_scan_form(
            body,
            url=url,
            search=search,
            static_only=static_only,
            scan_engine=requested_engine,
            wcag_version=wcag_version,
        )
        config = start_address.with_start(build_crawl_config(form, settings), start)
        if config.google_sign_in:
            if _scan_busy():
                # Refused before the Google window opens: a scan that signs
                # in to Google does not wait in line (audit.web.scan_queue).
                return JSONResponse(
                    {"error": _SIGN_IN_NO_WAITING, "running_scan_id": _running_scan_id()},
                    status_code=409,
                )
            # No scan yet: the Google window opens first, and the scan starts
            # from "I'm signed in to Google, start scan".
            return await _open_google_sign_in(request, config)
        if _scan_busy():
            # Checked last, after every refusal above, so a mistake in the
            # form is said now and not when the scan's turn comes. The line
            # keeps the choices (form, start), and builds the scan from
            # them again when its turn comes (audit.web.scan_queue).
            return _add_waiting(lambda: scan_queue.add_new(config, form=form, start=start))
        # Always a new report (audit.web.continuing), handed to the crawler
        # by ID so it never goes looking for an older one to continue.
        scan_id = _prepare_scan_row(resolved_db, config)
        config = replace(config, scan_id=scan_id)
        _launch(scan_id, _run_background_crawl(resolved_db, config))
        return JSONResponse({"scan_id": scan_id}, status_code=201)

    @app.post("/api/scans/{scan_id:int}/continue")
    async def api_continue_scan(
        request: Request,
        scan_id: int,
        body: Annotated[ContinueScanRequest | None, Body()] = None,
    ) -> JSONResponse:
        """Continue a report: visit the pages and check the documents it
        missed, and add them to it (``audit.web.continuing``).

        The same report, with the settings it started with, except the
        limits ``body`` gives for this run. It visits the pages it found and
        did not visit, the pages that failed to load, and checks the
        documents it did not get to, unless ``body`` leaves pages or
        documents out. Refused for a report that missed nothing. A sign-in
        scan's report opens the sign-in window again (2026-12-22): the answer
        is that sign-in (``{"local_sign_in": ...}``, 202), and "I'm signed
        in, continue scan" (``/api/local-sign-ins/{id}/start``) starts the
        run. A report whose start
        address had a ``user:password@`` needs it again in ``body`` (review
        M5).

        With ``google_sign_in`` (2026-12-19) nothing starts yet: the Google
        window opens, as for a new scan, and the answer is the Google
        sign-in (``{"google_sign_in": ...}``, 202). "I'm signed in to Google,
        continue scan" (``/api/google-sign-ins/{id}/start``) starts the run.

        While another scan runs (2026-12-19) the run waits in line
        (``audit.web.scan_queue``; ``WaitingAdded``, 202) and is prepared
        when its turn comes, unless it signs in to Google: that is refused.
        """
        from audit.web import continuing

        if _running_scan_id() == scan_id:
            return JSONResponse(
                {"error": f"Report #{scan_id} is being scanned now.", "running_scan_id": scan_id},
                status_code=409,
            )
        if scan_queue.continuing(scan_id) is not None:
            return JSONResponse(
                {
                    "error": f"Report #{scan_id} is already waiting to continue. Reports lists "
                    "the scans that are waiting.",
                    "running_scan_id": _running_scan_id(),
                },
                status_code=409,
            )
        with get_conn() as conn:
            scan = _load_scan_or_404(conn, scan_id)
            if not continuing.can_continue_report(conn, scan):
                return JSONResponse(
                    {
                        "error": "This report has nothing left to scan. "
                        "Use Scan again to make a new report."
                    },
                    status_code=409,
                )
            built = _continue_config(conn, scan, body)
            if isinstance(built, JSONResponse):
                return built
            config = built
            busy = _scan_busy()
            site_sign_in = continuing.made_with_site_sign_in(scan.get("config_json"))
            needs_window = site_sign_in or config.google_sign_in
            if needs_window and busy:
                return JSONResponse(
                    {"error": _SIGN_IN_NO_WAITING, "running_scan_id": _running_scan_id()},
                    status_code=409,
                )
            if not needs_window and not busy:
                prepared = continuing.prepare_run(conn, scan, body, config)
        if site_sign_in:
            # As for a new sign-in scan: only from this computer. Any Google
            # window follows from the same sign-in card.
            _require_local_login_request(request, mutation=True)
            waiting = await _site_sign_in_waiting(scan_id)
            opened = waiting or _open_site_sign_in(
                config,
                payload=ContinueAfterSignIn.waiting(scan_id, body, config),
                seed_url=config.seed_url,
                target_origin=normalize_exact_https_origin(
                    "{0.scheme}://{0.netloc}".format(urlsplit(config.seed_url))
                ),
                auth_origins=(),
                user_agent=config.user_agent,
            )
            if opened.status_code >= 400:
                return opened
            return JSONResponse(
                {"local_sign_in": json.loads(bytes(opened.body))},
                status_code=202,
                headers={"Cache-Control": "no-store"},
            )
        if config.google_sign_in:
            return await _open_google_sign_in(
                request, continuing.ContinueAfterSignIn.waiting(scan_id, body, config)
            )
        if busy:
            # Built again and prepared when its turn comes (``_start_waiting``):
            # until then the report stays as it is.
            return _add_waiting(
                lambda: scan_queue.add_continue(config, scan_id=scan_id, request=body)
            )
        started = _start_continued_run(config, prepared)
        crawl_facts["check_documents"] = body is None or body.check_documents
        return started

    @app.post("/api/scans/{scan_id:int}/cancel")
    async def api_cancel_scan(scan_id: int) -> JSONResponse:
        task = crawl_state.get("task")
        active_scan_id = crawl_state.get("scan_id")
        if isinstance(task, asyncio.Task) and not task.done() and active_scan_id == scan_id:
            # Logged so a scan's "cancelled" end (crawl.ended) can be told
            # from quitting the app (web.shutdown_stopping_crawl).
            log.info("web.scan_stop_requested", scan_id=scan_id)
            task.cancel()
        with get_conn() as conn:
            protected = _get_protected_scan_compat(conn, scan_id=scan_id)
            if protected is not None:
                raise HTTPException(
                    status_code=409,
                    detail="Use the protected report Stop action for an authenticated scan.",
                )
            existing = conn.execute("SELECT status FROM scans WHERE id = ?", (scan_id,)).fetchone()
            if existing is None:
                raise HTTPException(status_code=404, detail="Scan not found")
            running = existing["status"] == "running"
            if running:
                # The page count goes in the same write as the status. Only
                # ``_finalize_scan`` used to set it, once the crawl task had
                # wound down, often 15 seconds later. In between the row said
                # "interrupted, 0 pages", and the stopped-scan page told the
                # reader "No report was produced" over pages it had saved.
                # Before the queue is emptied: the waiting addresses are part
                # of "pages found", the report's own measure of coverage.
                end_scan(conn, scan_id, "interrupted")
                # Both states, for every scan. A leased job is one a worker
                # had checked out when the stop arrived; leaving it behind
                # meant the lease expired, the work became available again,
                # and the next crawl of this seed treated the scan as merely
                # interrupted and resumed it. Stopping is not pausing, so the
                # queue is emptied and what was collected stays as it is.
                conn.execute(
                    "DELETE FROM jobs "
                    "WHERE json_extract(payload_json, '$.scan_id') = ? "
                    "AND state IN ('pending', 'leased')",
                    (scan_id,),
                )
        # ``stopped``: false when there was nothing to stop, so a caller that
        # cannot see the report (``axcess scan stop``) does not claim it did.
        return JSONResponse({"ok": True, "stopped": running})

    @app.post("/api/scans/{scan_id:int}/bot-check/skip")
    async def api_skip_bot_checks(scan_id: int) -> JSONResponse:
        """End a running scan's wait at a bot check, unpassed. The scan goes
        on and does not wait at another (``audit.crawler.bot_check_pause``)."""
        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
        # ``skipped``: false when it was not waiting, as Stop's ``stopped``.
        return JSONResponse({"ok": True, "skipped": bot_check_pause.skip(scan_id)})

    @app.get("/api/scan-queue", response_model=ScanQueueView)
    async def api_scan_queue() -> JSONResponse:
        """The scan running now and the scans waiting to start after it, in
        order (``audit.web.scan_queue``). The app's Reports page, New scan
        and a running scan's page show them; ``axcess scan waiting`` lists
        them. A program not allowed to see sign-in reports does not see
        such a scan, running or waiting (``program_access``)."""
        running_id = _running_scan_id()
        running_address: str | None = None
        if running_id is not None:
            with get_conn() as conn:
                row = conn.execute(
                    "SELECT seed_url, config_json FROM scans WHERE id = ?", (running_id,)
                ).fetchone()
            if row is None:
                running_id = None
            else:
                running_address = strip_userinfo(_report_address(dict(row)))
        view = ScanQueueView(
            running_scan_id=running_id,
            running_address=running_address,
            running_carried_on=running_id is not None and crawl_facts["carried_on"],
            waiting=scan_queue.views(hide_sign_in=program_access.sign_in_reports_hidden.get()),
        )
        return JSONResponse(view.model_dump(), headers={"Cache-Control": "no-store"})

    @app.post("/api/scan-queue/{waiting_id:int}/cancel")
    async def api_cancel_waiting_scan(waiting_id: int) -> JSONResponse:
        """Take a scan out of the line before it starts. It has no report
        yet, so nothing else changes. 404 once it has started, or was
        cancelled already."""
        entry = scan_queue.get(waiting_id)
        hidden = program_access.sign_in_reports_hidden.get()
        if entry is None or (hidden and entry.made_with_sign_in):
            raise HTTPException(
                status_code=404,
                detail="This scan is not waiting any more. It may have started.",
            )
        if not scan_queue.cancel(waiting_id):
            # It started, or was cancelled, since it was read just now.
            raise HTTPException(
                status_code=404,
                detail="This scan is not waiting any more. It may have started.",
            )
        log.info("web.waiting_scan_cancelled", waiting_id=waiting_id, reason="person")
        return JSONResponse({"ok": True, "cancelled": waiting_id})

    @app.delete("/api/scans/{scan_id:int}")
    async def api_delete_scan(scan_id: int) -> JSONResponse:
        """Permanently delete a scan and everything it owns.

        Cascades take care of the obvious children (pages, page_images,
        findings, finding_history) via the FK declarations in
        0001_initial_schema.sql. Two things they don't cover and we have
        to handle ourselves:

        * ``images.first_seen_scan_id`` has no ``ON DELETE`` action, if
          left pointing at a doomed scan, the DELETE FK-violates. We NULL
          it instead of cascading because images are dedupe'd by
          ``content_hash`` and may be referenced by later scans; losing
          the image row would orphan blobs and break diff history.
        * ``jobs`` rows aren't FK-bound (``scan_id`` lives inside
          ``payload_json``), so they need an explicit DELETE keyed on
          ``json_extract``, same trick the cancel endpoint uses.

        We refuse to delete a currently-running scan: the live asyncio
        task would keep writing rows after the DELETE, leaving
        half-resurrected state. Caller must cancel first, then delete.
        """
        task = crawl_state.get("task")
        active_scan_id = crawl_state.get("scan_id")
        if isinstance(task, asyncio.Task) and not task.done() and active_scan_id == scan_id:
            raise HTTPException(
                status_code=409,
                detail="Stop the scan before you delete this report.",
            )
        if alt_runner.active_scan_id == scan_id:
            # The same reason as a running scan: the run would go on writing
            # suggestions for a report that is being deleted.
            raise HTTPException(
                status_code=409,
                detail=(
                    "Stop suggesting alt text for this report before deleting it. "
                    "The Stop button is in the report's Images tab."
                ),
            )
        with get_conn() as conn:
            existing = conn.execute(
                "SELECT id, status FROM scans WHERE id = ?", (scan_id,)
            ).fetchone()
            if existing is None:
                raise HTTPException(status_code=404, detail="Scan not found")
            protected = _get_protected_scan_compat(conn, scan_id=scan_id)
            if protected is not None and protected.protection_status in {
                ProtectedScanStatus.AWAITING_AUTHENTICATION,
                ProtectedScanStatus.RUNNING,
                ProtectedScanStatus.AUTHENTICATION_REQUIRED,
            }:
                raise HTTPException(
                    status_code=409,
                    detail="Stop the protected companion before deleting this report.",
                )
            if protected is not None:
                if resolved_protected_vault is None:
                    # Do not turn an operational KMS misconfiguration into a
                    # misleading "deleted" report while historical database
                    # or WAL copies remain decryptable by a managed KEK.
                    raise HTTPException(
                        status_code=503,
                        detail="Protected report deletion requires its configured key manager.",
                    )
                try:
                    # Production adapters revoke a per-scan KMS key/grant.
                    # This must happen before SQLite cascade deletion so a
                    # backup snapshot cannot later unwrap retained ciphertext.
                    destroy_protected_scan_key(
                        conn,
                        scan_id=scan_id,
                        vault=resolved_protected_vault,
                    )
                except ProtectedDataError as exc:
                    log.warning("protected.scan_key_delete_failed", scan_id=scan_id)
                    raise HTTPException(
                        status_code=503,
                        detail="Protected report deletion could not revoke its evidence key.",
                    ) from exc
            # Belt-and-braces: status can lie if the server crashed mid-run
            # before the startup sweep flipped it to 'interrupted'. The
            # in-memory crawl_state check above is the authoritative gate.
            if existing["status"] == "running" and active_scan_id == scan_id:
                raise HTTPException(
                    status_code=409,
                    detail="Stop the scan before you delete this report.",
                )
            # A Continue scan waiting to add to it has nothing left to add
            # to. Its row goes with the report (ON DELETE CASCADE, migration
            # 0056); read first, so its password in memory goes too.
            waiting = scan_queue.continuing(scan_id)
            with conn:
                conn.execute(
                    "UPDATE images SET first_seen_scan_id = NULL WHERE first_seen_scan_id = ?",
                    (scan_id,),
                )
                conn.execute(
                    "DELETE FROM jobs WHERE json_extract(payload_json, '$.scan_id') = ?",
                    (scan_id,),
                )
                conn.execute("DELETE FROM scans WHERE id = ?", (scan_id,))
        if waiting is not None:
            scan_queue.cancel(waiting.id)
            log.info("web.waiting_scan_cancelled", waiting_id=waiting.id, reason="report deleted")
        return JSONResponse({"ok": True, "deleted_scan_id": scan_id})

    @app.get("/api/scans/{scan_id:int}/evaluation")
    def api_get_evaluation(scan_id: int) -> JSONResponse:
        """Return expert-review metadata without mutating the scan record."""
        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            _deny_legacy_protected_review(conn, scan_id)
            payload = evaluation.get_evaluation(conn, scan_id)
        return JSONResponse(jsonable_encoder(payload))

    @app.put("/api/scans/{scan_id:int}/evaluation")
    def api_put_evaluation(scan_id: int, body: EvaluationUpdate) -> JSONResponse:
        """Persist the human-authored evaluation context for a completed scan."""
        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            _deny_legacy_protected_review(conn, scan_id)
            existing = evaluation.get_evaluation(conn, scan_id)
            changes = body.model_dump(exclude_none=True)
            values = {
                key: str(changes.get(key, existing[key]))
                for key in (
                    "target_standard",
                    "target_level",
                    "purpose",
                    "scope_included",
                    "scope_excluded",
                    "sample_description",
                    "reviewer",
                    "methods_note",
                    "limitations",
                    "status",
                )
            }
            security_log.note(status=values["status"])
            try:
                payload = evaluation.upsert_evaluation(conn, scan_id, values)
            except evaluation.EvaluationCompletionError as exc:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "evaluation_not_ready",
                        "message": "The expert review cannot be complete yet.",
                        "blockers": list(exc.blockers),
                    },
                ) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return JSONResponse(jsonable_encoder(payload))

    @app.get("/api/scans/{scan_id:int}/manual-checks")
    def api_list_manual_checks(scan_id: int) -> JSONResponse:
        """Return the full WCAG 2.2 A/AA expert-review matrix for a report."""
        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            _deny_legacy_protected_review(conn, scan_id)
            payload = {
                "evaluation": evaluation.get_evaluation(conn, scan_id),
                "checks": evaluation.list_manual_checks(conn, scan_id),
            }
        return JSONResponse(jsonable_encoder(payload))

    @app.patch("/api/scans/{scan_id:int}/manual-checks/{criterion_sc}")
    def api_update_manual_check(
        scan_id: int, criterion_sc: str, body: ManualCheckUpdate
    ) -> JSONResponse:
        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            _deny_legacy_protected_review(conn, scan_id)
            security_log.note(result=body.outcome)
            try:
                payload = evaluation.update_manual_check(
                    conn,
                    scan_id=scan_id,
                    criterion_sc=criterion_sc,
                    outcome=body.outcome,
                    rationale=body.rationale,
                )
            except evaluation.EvaluationCompletionError as exc:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "evaluation_not_ready",
                        "message": "The expert review is complete.",
                        "blockers": list(exc.blockers),
                    },
                ) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return JSONResponse(jsonable_encoder(payload))

    @app.post("/api/scans/{scan_id:int}/manual-checks/{criterion_sc}/evidence")
    def api_add_manual_evidence(
        scan_id: int, criterion_sc: str, body: ManualEvidenceCreate
    ) -> JSONResponse:
        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            _deny_legacy_protected_review(conn, scan_id)
            try:
                payload = evaluation.add_manual_evidence(
                    conn,
                    scan_id=scan_id,
                    criterion_sc=criterion_sc,
                    note=body.note,
                    page_id=body.page_id,
                    evidence_url=body.evidence_url,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return JSONResponse(jsonable_encoder(payload), status_code=201)

    @app.get("/api/scans/{scan_id:int}/pages", response_model=ScanPagesResponse)
    def api_scan_pages(
        scan_id: int,
        limit: int = Query(default=pages_queries.DEFAULT_LIMIT, ge=1, le=pages_queries.MAX_LIMIT),
        offset: int = Query(default=0, ge=0),
        sort: pages_queries.PageSort = pages_queries.DEFAULT_SORT,
    ) -> ScanPagesResponse:
        """Every page this report visited, one bounded page of rows at a time."""
        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            return pages_queries.list_scan_pages(
                conn, scan_id, limit=limit, offset=offset, sort=sort
            )

    @app.get("/api/scans/{scan_id:int}/pages/export.csv")
    def api_scan_pages_csv(
        scan_id: int,
        request: Request,
        sort: pages_queries.PageSort = pages_queries.DEFAULT_SORT,
    ) -> Response:
        """Every page this report visited as one CSV file, in the list's order.

        A download a person asks for from the Pages visited list. Refused
        like the Images ZIP: for a protected report, whose page addresses and
        titles stay in its store, and while the scan is still running and
        adding pages. A stopped report with saved pages is a report and gets
        its file (AGENTS.md: never refuse an action because a scan stopped).
        """
        from audit.exports.pages_csv import pages_csv_filename, render_pages_csv

        with get_conn() as conn:
            if _get_protected_scan_compat(conn, scan_id=scan_id) is not None:
                raise HTTPException(
                    status_code=403,
                    detail="A protected report's list of pages cannot be downloaded.",
                )
            scan = _load_scan_or_404(conn, scan_id)
            _require_ended_report(scan)
            rows = pages_queries.all_scan_pages(conn, scan_id, sort=sort)
        body = render_pages_csv(
            rows, scan_id=scan_id, app_base_url=f"{str(request.base_url).rstrip('/')}/app"
        )
        return Response(
            content=body,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{pages_csv_filename(scan_id)}"'
            },
        )

    @app.get("/api/scans/{scan_id:int}/documents", response_model=ScanDocumentsResponse)
    def api_scan_documents(
        scan_id: int,
        limit: int = Query(
            default=linked_files_queries.DEFAULT_LIMIT, ge=1, le=linked_files_queries.MAX_LIMIT
        ),
        offset: int = Query(default=0, ge=0),
    ) -> ScanDocumentsResponse:
        """The files this report's pages link to (the Documents tab), in report order."""
        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            return linked_files_queries.list_scan_documents(
                conn, scan_id, limit=limit, offset=offset
            )

    @app.get(
        "/api/scans/{scan_id:int}/documents/{file_id:int}", response_model=ScanDocumentResponse
    )
    def api_scan_document(scan_id: int, file_id: int) -> ScanDocumentResponse:
        """One file of this report and every page it appears on (its own page)."""
        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            found = linked_files_queries.get_scan_document(conn, scan_id, file_id)
        if found is None:
            raise HTTPException(status_code=404, detail="This report has no such document")
        return found

    @app.get("/api/scans/{scan_id:int}/documents/{file_id:int}/thumbnail")
    def api_document_thumbnail(
        scan_id: int, file_id: int, size: Literal["large", "small"] = "large"
    ) -> FileResponse:
        """A JPEG of one file's first page (PDFs the check could read).

        ``size=small`` is the Documents table's picture, ``large`` the one on
        the document's own page.
        """
        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            content_hash = linked_files_queries.thumbnail_hash(
                conn, scan_id, file_id, small=size == "small"
            )
        path = blob_store.path_of(content_hash, "image/jpeg") if content_hash else None
        if path is None or not path.is_file():
            raise HTTPException(status_code=404, detail="This document has no picture")
        # The file never changes (its name is its content hash).
        return FileResponse(
            path,
            media_type="image/jpeg",
            headers={"Cache-Control": "private, max-age=86400"},
        )

    @app.get(
        "/api/scans/{scan_id:int}/documents/{file_id:int}/pages/{page_id:int}",
        response_model=DocumentOnPage,
    )
    def api_document_on_page(scan_id: int, file_id: int, page_id: int) -> DocumentOnPage:
        """Where one file of this report is linked on one of its pages, for the inspector."""
        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            found = linked_files_queries.document_on_page(conn, scan_id, file_id, page_id)
        if found is None:
            raise HTTPException(
                status_code=404, detail="This page of the report does not link to that file"
            )
        return found

    @app.get(
        "/api/scans/{scan_id:int}/documents/{file_id:int}/pages/{page_id:int}/states",
        response_model=DocumentLinkStates,
    )
    async def api_document_link_states(
        scan_id: int, file_id: int, page_id: int
    ) -> DocumentLinkStates:
        """Which saved page states show links to the file that the page hid at page load.

        For the inspector opened from a document: it offers only these
        states. Drawn offline from the saved copies; see
        :mod:`audit.linked_files.hidden_links`.
        """

        def gather(conn: sqlite3.Connection) -> hidden_links_module.GatheredStates | None:
            _load_scan_or_404(conn, scan_id)
            return hidden_links_module.gather_states(conn, blob_store, scan_id, file_id, page_id)

        gathered = await alt_check_all.in_thread(get_conn, gather)
        if gathered is None:
            raise HTTPException(
                status_code=404, detail="This page of the report does not link to that file"
            )
        answer = await hidden_links_module.finish_states(gathered)
        return DocumentLinkStates(
            file_id=file_id,
            page_id=page_id,
            checked=answer.checked,
            states=[
                StateLinksModel(
                    state_key=state.state_key,
                    places=[
                        ElementPlaceModel(selector=tag, index=index, total=total)
                        for tag, index, total in state.places
                    ],
                )
                for state in answer.states
            ],
            never_shown=answer.never_shown,
            unchecked_states=answer.unchecked_states,
        )

    @app.get(
        "/api/scans/{scan_id:int}/documents/{file_id:int}/hidden-links",
        response_model=DocumentHiddenLinksResponse,
    )
    async def api_document_hidden_links(
        scan_id: int,
        file_id: int,
        page: Annotated[list[int], Query(max_length=hidden_links_module.MAX_PAGES_PER_REQUEST)],
    ) -> DocumentHiddenLinksResponse:
        """Which links to one file the asked pages' saved copies hide when they load.

        For the "How it appears" column of the document's page table. Drawn
        in a local browser with no network, from the saved copy and its
        saved CSS, and kept in memory; see :mod:`audit.linked_files.hidden_links`.
        """

        def gather(conn: sqlite3.Connection) -> hidden_links_module.Gathered | None:
            _load_scan_or_404(conn, scan_id)
            return hidden_links_module.gather(conn, blob_store, scan_id, file_id, page)

        gathered = await alt_check_all.in_thread(get_conn, gather)
        if gathered is None:
            raise HTTPException(status_code=404, detail="This report has no such document")
        answers = await hidden_links_module.finish(gathered)
        return DocumentHiddenLinksResponse(
            scan_id=scan_id,
            file_id=file_id,
            pages=[
                PageHiddenLinksModel(
                    page_id=a.page_id,
                    links=a.links,
                    hidden=a.hidden,
                    screen_reader=a.screen_reader,
                    causes=list(a.causes),
                )
                for a in answers
            ],
        )

    @app.get("/api/scans/{scan_id:int}/pages/{page_id:int}")
    def api_page_evidence(scan_id: int, page_id: int) -> JSONResponse:
        """Return page evidence only when the page belongs to this report."""
        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            payload = evaluation.get_page_evidence(conn, scan_id=scan_id, page_id=page_id)
        if payload is None:
            raise HTTPException(status_code=404, detail="Page is not part of this report")
        return JSONResponse(jsonable_encoder(payload))

    @contextlib.contextmanager
    def _saving_reviews(conn: sqlite3.Connection, scan_id: int) -> Iterator[None]:
        """Only for a report that keeps reviews, and with the reason when one is refused."""
        _load_scan_or_404(conn, scan_id)
        if _get_protected_scan_compat(conn, scan_id=scan_id) is not None:
            raise HTTPException(
                status_code=403, detail="Reviews are not kept for protected reports."
            )
        try:
            yield
        except occurrence_reviews.ReviewScopeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except occurrence_reviews.ReviewError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (sqlite3.OperationalError, sqlite3.IntegrityError) as exc:
            # An older table lacks a column, or refuses "not a problem".
            names = ("occurrence_reviews", "decision", "title", "repeat_of", "answer")
            if not any(name in str(exc) for name in names):
                raise
            raise HTTPException(
                status_code=503,
                detail="Database migrations are incomplete. Restart Axcess, or run "
                "`make migrate`, and try again.",
            ) from exc

    @app.get(
        "/api/scans/{scan_id:int}/pages/{page_id:int}/reviews",
        response_model=PageReviewsResponse,
    )
    def api_page_reviews(scan_id: int, page_id: int) -> PageReviewsResponse:
        """This page's reviews alone, which the page inspector asks for again while it is open."""
        with get_conn() as conn, _saving_reviews(conn, scan_id):
            reviews = occurrence_reviews.page_reviews(conn, scan_id=scan_id, page_id=page_id)
        return PageReviewsResponse(reviews=list(reviews))

    @app.get(
        "/api/scans/{scan_id:int}/confirmed-problems", response_model=ConfirmedProblemsResponse
    )
    def api_confirmed_problems(
        scan_id: int,
        issue_key: str,
        page_id: int | None = None,
        limit: int = Query(default=MAX_CONFIRMED_PROBLEMS, ge=1, le=MAX_CONFIRMED_PROBLEMS),
        offset: int = Query(default=0, ge=0),
    ) -> ConfirmedProblemsResponse:
        """One issue type's confirmed problems, for the page inspector each time it lists them.

        Oldest first. For ``page_id``, the likeliest to be repeated there come first
        (``likeliest_first``), because the inspector asks for one part of the list only.

        They are not in the issue type's details. Those take up to 3 seconds on a
        large report, and the screens that show them have no use for this list.

        A protected report keeps no reviews, so it has none. It is not refused:
        `axcess issue show` reads this first, and shows the details for its owner.
        """
        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            confirmed = confirmed_problems(conn, scan_id, issue_key)
            if page_id is not None:
                confirmed = likeliest_first(confirmed, page_id)
            listed = with_words(conn, scan_id, confirmed[offset : offset + limit])
        return ConfirmedProblemsResponse(confirmed=listed, total_confirmed=len(confirmed))

    @app.put(
        "/api/scans/{scan_id:int}/pages/{page_id:int}/review",
        response_model=OccurrenceReviewResponse,
    )
    def api_save_occurrence_review(
        scan_id: int, page_id: int, body: OccurrenceReviewRequest
    ) -> OccurrenceReviewResponse:
        """Save a person's review of the occurrences on one element of this page.

        Any report can be reviewed, finished or not. A protected report is
        refused: its ordinary tables keep only opaque aliases, and notes
        about its pages would be the plaintext evidence they keep out.
        """
        with get_conn() as conn, _saving_reviews(conn, scan_id):
            decision: occurrence_reviews.Decision | occurrence_reviews.Keep | None = (
                body.decision if "decision" in body.model_fields_set else occurrence_reviews.KEEP
            )
            others = [(one.a11y_finding_ids, one.page_image_ids) for one in body.repeat_elements]
            repeats = [number for findings, _ in others for number in findings]
            repeat_images = [number for _, images in others for number in images]
            # An answer can change a status too, so what was answered is recorded.
            security_log.note(
                decision=decision,
                occurrences=body.a11y_finding_ids,
                images_on_page=body.page_image_ids,
                repeat_of=body.repeat_of,
                repeats=repeats,
                repeat_images_on_page=repeat_images,
                # The record keeps only the first 50 numbers of a list.
                repeat_count=len(repeats) + len(repeat_images),
            )
            saved = occurrence_reviews.save_review(
                conn,
                scan_id=scan_id,
                page_id=page_id,
                a11y_finding_ids=body.a11y_finding_ids,
                page_image_ids=body.page_image_ids,
                decision=decision,
                notes=body.notes,
                title=body.title,
                repeat_of=body.repeat_of,
                repeat_elements=others,
            )
        return OccurrenceReviewResponse(**asdict(saved))

    @app.post("/api/scans/{scan_id:int}/reviews/undo", response_model=UndoReviewResponse)
    def api_undo_occurrence_review(scan_id: int, body: UndoReviewRequest) -> UndoReviewResponse:
        """Put back all that one saved review changed, but for what is newer."""
        with get_conn() as conn, _saving_reviews(conn, scan_id):
            security_log.note(review_count=len(body.changed))
            undone = occurrence_reviews.undo_save(conn, scan_id=scan_id, changed=body.changed)
            security_log.note(
                occurrences=[one.a11y_finding_id for one in undone.changed if one.a11y_finding_id],
                images_on_page=[one.page_image_id for one in undone.changed if one.page_image_id],
            )
        return UndoReviewResponse(**asdict(undone))

    def _suggestion_call(fn: Callable[[], SuggestionRecord]) -> SuggestionRecord:
        try:
            return fn()
        except suggest_service.SuggestionRefusedError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.message) from exc

    def _is_protected(conn: sqlite3.Connection, scan_id: int) -> bool:
        return _get_protected_scan_compat(conn, scan_id=scan_id) is not None

    @app.get("/api/suggestions/status")
    async def api_suggestion_status() -> SuggestionAvailability:
        """Whether AI fix suggestions can be used now, and why not if not."""
        conn = get_conn()
        try:
            task = crawl_state.get("task")
            running = isinstance(task, asyncio.Task) and not task.done()
            return await suggest_service.availability(
                conn, settings, suggestion_state["provider"], scan_running=running
            )
        finally:
            conn.close()

    @app.post("/api/scans/{scan_id:int}/suggestions", status_code=202)
    def api_create_suggestion(scan_id: int, body: SuggestionCreate) -> SuggestionRecord:
        """Queue an AI fix suggestion for one occurrence in this report."""
        with get_conn() as conn:
            protected = _is_protected(conn, scan_id)
            record = _suggestion_call(
                lambda: suggest_service.create(
                    conn, settings, scan_id=scan_id, body=body, is_protected=protected
                )
            )
        worker = suggestion_state.get("worker")
        if worker is not None:
            worker.wake()
        return record

    @app.get("/api/scans/{scan_id:int}/suggestions/{suggestion_id:int}")
    def api_get_suggestion(scan_id: int, suggestion_id: int) -> SuggestionRecord:
        with get_conn() as conn:
            protected = _is_protected(conn, scan_id)
            return _suggestion_call(
                lambda: suggest_service.get(
                    conn, scan_id=scan_id, suggestion_id=suggestion_id, is_protected=protected
                )
            )

    @app.get(
        "/api/scans/{scan_id:int}/occurrences/{occurrence_kind}/{occurrence_id:int}/suggestion"
    )
    def api_latest_suggestion(
        scan_id: int, occurrence_kind: OccurrenceKind, occurrence_id: int
    ) -> SuggestionRecord | None:
        """The newest suggestion for one occurrence, or null if none yet."""
        with get_conn() as conn:
            protected = _is_protected(conn, scan_id)
            try:
                return suggest_service.latest(
                    conn,
                    scan_id=scan_id,
                    occurrence_kind=occurrence_kind,
                    occurrence_id=occurrence_id,
                    is_protected=protected,
                )
            except suggest_service.SuggestionRefusedError as exc:
                raise HTTPException(status_code=exc.status, detail=exc.message) from exc

    @app.post("/api/scans/{scan_id:int}/suggestions/{suggestion_id:int}/cancel")
    def api_cancel_suggestion(scan_id: int, suggestion_id: int) -> SuggestionRecord:
        with get_conn() as conn:
            protected = _is_protected(conn, scan_id)
            return _suggestion_call(
                lambda: suggest_service.cancel(
                    conn, scan_id=scan_id, suggestion_id=suggestion_id, is_protected=protected
                )
            )

    @app.post("/api/scans/{scan_id:int}/suggestions/{suggestion_id:int}/feedback")
    def api_suggestion_feedback(
        scan_id: int, suggestion_id: int, body: FeedbackUpdate
    ) -> SuggestionRecord:
        with get_conn() as conn:
            protected = _is_protected(conn, scan_id)
            return _suggestion_call(
                lambda: suggest_service.set_feedback(
                    conn,
                    scan_id=scan_id,
                    suggestion_id=suggestion_id,
                    body=body,
                    is_protected=protected,
                )
            )

    @app.get("/api/scans/{scan_id:int}/pages/{page_id:int}/inspect")
    async def api_page_inspect(
        request: Request,
        scan_id: int,
        page_id: int,
        state: str | None = None,
    ) -> JSONResponse:
        """Rendered page + DOM for the Page/DOM inspector.

        Scan-scoped and read-only on the report: refuses running / failed /
        interrupted scans, login-protected reports, and any target outside the
        scan's recorded scope. Serves the rendered document persisted at scan
        time when present; otherwise (a predating scan, an over-bound page, or
        a scan configured not to store rendered pages) it loads that single
        page once in a throwaway headless Chromium and returns its rendered
        DOM. Nothing is stored by this route, the issue highlight is applied
        client-side as a CSS outline. The only live fetch is of a URL the scan
        already recorded, and this route sits behind the existing
        access-token gate.

        ``?state=`` asks for one of the DOM states the interaction probe
        captured rather than the page as it loaded. The key is compared whole:
        it holds the page's address, the control's element locator and its
        label, so it has no fixed length. Cut at 700 characters, as it was, a
        longer one matched nothing, and the inspector said the report had no
        copy of a page state it had (4 of 1,848 in real reports, 2026-12-23).
        """
        from audit.web.page_inspector import InspectionUnavailableError, inspect_page

        with get_conn() as conn:
            try:
                payload = await inspect_page(
                    conn,
                    scan_id=scan_id,
                    page_id=page_id,
                    user_agent=settings.user_agent,
                    state_key=state or None,
                )
            except InspectionUnavailableError as exc:
                raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        accept_gzip = "gzip" in request.headers.get("accept-encoding", "").lower()
        return GzippedJsonResponse(payload, accept_gzip=accept_gzip)

    @app.get("/api/scans/{scan_id:int}/pages/{page_id:int}/saved-styles.css")
    def api_page_saved_styles(
        request: Request,
        scan_id: int,
        page_id: int,
        state: str | None = None,
        v: str | None = None,
    ) -> Response:
        """The CSS the scan saved for one saved copy, as one stylesheet.

        The Inspector links this from the saved copy instead of the site's own
        stylesheets, so it loads from the review UI's origin and behind the
        same access-token gate as the inspector API. Scoped like ``/inspect``:
        the page must belong to the scan and the rows to that page. The bytes
        are fixed by the stored blob hashes, so the ETag is derived from them
        and the URL the inspect payload gives carries the same version (``v``).
        """
        from audit.web.page_inspector import InspectionUnavailableError, saved_styles_css

        with get_conn() as conn:
            try:
                css, etag = saved_styles_css(
                    conn,
                    blob_store,
                    scan_id=scan_id,
                    page_id=page_id,
                    state_key=state or "",
                )
            except InspectionUnavailableError as exc:
                raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        quoted = f'"{etag}"'
        headers = {
            "ETag": quoted,
            # Private: it is report evidence behind the access gate. Kept
            # without asking again only at the versioned URL; any other URL
            # revalidates, so a re-fetched page cannot keep its old CSS.
            "Cache-Control": (
                "private, max-age=31536000, immutable" if v == etag else "private, no-cache"
            ),
            "X-Content-Type-Options": "nosniff",
        }
        if quoted in [tag.strip() for tag in request.headers.get("if-none-match", "").split(",")]:
            return Response(status_code=304, headers=headers)
        return Response(css, media_type="text/css; charset=utf-8", headers=headers)

    @app.get("/api/scans/{scan_id:int}/findings")
    def api_list_findings(
        scan_id: int,
        severity: str = Query(default=""),
        status: str = Query(default=""),
        classification: str = Query(default=""),
        q: str = Query(default=""),
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=_PAGE_SIZE, ge=1, le=500),
    ) -> JSONResponse:
        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            filters = {
                "severity": severity if severity in _SEVERITY_OPTIONS else "",
                "status": status if status in _STATUS_OPTIONS else "",
                "classification": (
                    classification if classification in _CLASSIFICATION_OPTIONS else ""
                ),
                "q": q,
            }
            findings, total = _query_findings(
                conn, scan_id=scan_id, filters=filters, page=page, size=page_size
            )
        total_pages = max(1, math.ceil(total / page_size))
        return JSONResponse(
            {
                "findings": findings,
                "total": total,
                "page": page,
                "page_size": page_size,
                "total_pages": total_pages,
            }
        )

    @app.get("/api/scans/{scan_id:int}/issues/{issue_key:path}")
    def api_scan_issue_detail(
        scan_id: int,
        issue_key: str,
        sort: str = Query(default="occurrences_desc"),
    ) -> JSONResponse:
        """JSON form of the per-issue detail, used by the SPA."""
        from audit.web import issues as issues_mod

        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            detail = issues_mod.get_issue_detail(conn, scan_id, issue_key, sort=sort)
        if detail is None:
            raise HTTPException(
                status_code=404,
                detail=f"Issue {issue_key!r} not found in scan {scan_id}",
            )
        # asdict converts the IssueRow nested inside the IssueDetail.
        return JSONResponse(asdict(detail))

    @app.get("/api/scans/{scan_id:int}/issues")
    def api_scan_issues(
        scan_id: int,
        conformance: str = Query(default=""),
        responsibility: str = Query(default=""),
        abilities: str = Query(default=""),
        status: str = Query(default=""),
        review_lane: str = Query(default=""),
        finding_type: str = Query(default=""),
        q: str = Query(default=""),
        sort: str = Query(default="priority_desc"),
        numbers: bool = Query(default=True),
    ) -> JSONResponse:
        """JSON form of the unified Issues list, used by the SPA.

        ``numbers=false`` leaves out ``finding_ids`` and ``repeat_finding_ids``,
        which the Issues screen does not use: with 869,672 occurrences they were
        7 MB of 7.2.
        """
        from audit.labels import FINDING_TYPES, REVIEW_LANES
        from audit.web import issues as issues_mod

        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            # One projection per request. The facet counts below describe the
            # whole scan, so this endpoint needs both the filtered and the
            # unfiltered list; building each with its own `list_issues` ran
            # the scan-wide grouping queries twice for one response.
            unfiltered = issues_mod.list_issues(conn, scan_id, numbers=numbers)
            filtered = issues_mod.filter_and_sort(
                unfiltered,
                conformance=_split_csv(conformance),
                responsibility=_split_csv(responsibility),
                abilities=_split_csv(abilities),
                status=status or None,
                search=q or None,
                # Comma-separated like ``conformance``; a single value reads
                # as before, and an unknown one is ignored rather than
                # emptying the table.
                review_lane=[lane for lane in _split_csv(review_lane) if lane in REVIEW_LANES],
                finding_type=[kind for kind in _split_csv(finding_type) if kind in FINDING_TYPES],
                sort=sort,
            )
            review_counts = issues_mod.review_counts(conn, scan_id, unfiltered)
        return JSONResponse(
            {
                "rows": (
                    [asdict(r) for r in filtered]
                    if numbers
                    else [issues_mod.without_numbers(r) for r in filtered]
                ),
                "conformance_counts": issues_mod.conformance_breakdown(unfiltered),
                "responsibility_counts": issues_mod.responsibility_breakdown(unfiltered),
                "abilities_counts": issues_mod.abilities_breakdown(unfiltered),
                "review_lane_counts": issues_mod.review_lane_breakdown(unfiltered),
                "finding_type_counts": issues_mod.finding_type_breakdown(unfiltered),
                "occurrence_counts": {
                    "all_evidence": sum(row.occurrence_count for row in unfiltered),
                    "high_confidence": sum(
                        row.high_confidence_occurrence_count for row in unfiltered
                    ),
                },
                "total_unfiltered": len(unfiltered),
                # What the Issues page shows when it opens (Mostly sure and
                # Measured) and what it leaves one click away. The totals
                # above still describe every row.
                "default_view_counts": issues_mod.default_view_counts(unfiltered),
                # What a person has checked so far, over the whole report: the
                # Export panel's files list only the ones to report.
                "review_counts": review_counts,
            }
        )

    @app.get("/api/scans/{scan_id:int}/a11y/by-rule")
    def api_scan_a11y_by_rule(
        scan_id: int,
        status: str = Query(default=""),
    ) -> JSONResponse:
        """JSON form of the per-rule rollup. Used by the SPA."""
        from audit.web import a11y_queries

        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            coverage = a11y_queries.coverage(conn, scan_id)
            groups = a11y_queries.ids_by_rule(conn, scan_id, status=status if status else None)
        return JSONResponse({"coverage": coverage, "groups": groups})

    @app.get("/api/scans/{scan_id:int}/a11y/by-rule/findings")
    def api_scan_a11y_by_rule_findings(
        scan_id: int,
        ids: Annotated[tuple[int, ...], Query(max_length=pages_queries.MAX_LIMIT)] = (),
    ) -> JSONResponse:
        """One page of a rule's table: the occurrences ``ids`` names, in that order.

        The per-rule rollup has every id of a rule and no rows: with them, a
        large report was 193 MB.
        """
        from audit.web import a11y_queries

        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            rows = a11y_queries.findings_by_id(conn, scan_id, ids)
        return JSONResponse({"findings": rows})

    @app.get("/api/scans/{scan_id:int}/a11y")
    def api_scan_a11y(scan_id: int) -> JSONResponse:
        """Roll-up of source-attributed DOM-engine WCAG findings by SC and level.

        Shape:

            {
                "coverage": {pages_total, axe_pages_scanned, alfa_pages_scanned, ...},
                "by_level": {"A": n, "AA": n, "AAA": n, "best_practice": n},
                "by_impact": {"critical": n, "serious": n, ...},
                "by_status": {"new": n, "reviewing": n, ...},
                "groups": [{ wcag_sc, wcag_level, violation_count,
                             page_count, worst_impact,
                             rules: [{ pipeline, rule_id, impact, help, help_url,
                                       violation_count, page_count }] }]
            }
        """
        from audit.web import a11y_queries

        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            return JSONResponse(
                {
                    "coverage": a11y_queries.coverage(conn, scan_id),
                    "by_level": a11y_queries.by_level(conn, scan_id),
                    "by_impact": a11y_queries.by_impact(conn, scan_id),
                    "by_status": a11y_queries.by_status(conn, scan_id),
                    "groups": a11y_queries.by_sc(conn, scan_id),
                }
            )

    @app.get("/api/scans/{scan_id:int}/a11y/findings")
    def api_scan_a11y_findings(
        scan_id: int,
        wcag_sc: str | None = Query(default=None),
        status: str | None = Query(default=None),
        limit: int = Query(default=200, ge=1, le=1000),
        offset: int = Query(default=0, ge=0),
    ) -> JSONResponse:
        """Drill-down list for a single WCAG SC (or null = best-practice).

        Optional ``status`` filter mirrors the Jinja side, pass a
        status name to hide already-handled findings; omit (or pass
        empty) for all rows.

        ``total`` is how many rows there are in all, whatever the limit:
        the list ended at the 200th, and nothing said so.
        """
        from audit.web import a11y_queries

        criterion = None if wcag_sc == "" else wcag_sc
        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            rows = a11y_queries.findings_for_sc(
                conn,
                scan_id,
                # An empty-string query param means "best-practice (NULL SC)".
                # `None` means "client didn't ask for a drill-down."
                wcag_sc=criterion,
                status=status if status else None,
                limit=limit,
                offset=offset,
            )
            # Every status of this criterion, whatever the filter, for the
            # counts in its status filter.
            counts = a11y_queries.by_status(conn, scan_id, one_sc=True, wcag_sc=criterion)
        # A status that is not one filters nothing, as in the rows.
        total = counts.get(status or "", sum(counts.values()))
        return JSONResponse({"findings": rows, "total": total, "by_status": counts})

    @app.get("/api/findings/{finding_id:int}")
    def api_finding_detail(finding_id: int) -> JSONResponse:
        with get_conn() as conn:
            row = conn.execute(
                f"""
                SELECT f.id, f.scan_id, f.status, f.severity, f.priority_score,
                       f.remediation_hint, f.wcag_criterion,
                       i.id AS image_id, i.content_hash, i.blob_path, i.mime,
                       i.width, i.height, i.has_svg_text,
                       {first_address_sql(conn)} AS src_url_canonical,
                       a.ocr_text, a.ocr_confidence, a.vlm_classification,
                       a.vlm_rationale
                  FROM findings f
                  JOIN images i ON i.id = f.image_id
                  LEFT JOIN analyses a ON a.image_id = i.id
                 WHERE f.id = ?
                 ORDER BY
                    CASE WHEN a.vlm_classification IS NOT NULL THEN 0 ELSE 1 END,
                    a.analyzed_at DESC
                 LIMIT 1
                """,  # noqa: S608, a fixed string
                (finding_id,),
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Finding not found")
            occurrences = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT pi.page_id, pi.alt_text, pi.above_fold,
                           p.url_normalized AS page_url
                      FROM page_images pi
                      JOIN pages p ON p.id = pi.page_id
                     WHERE pi.image_id = ? AND p.scan_id = ?
                     ORDER BY pi.position, pi.id
                    """,
                    (row["image_id"], row["scan_id"]),
                ).fetchall()
            ]
        payload = dict(row)
        payload["has_svg_text"] = bool(payload.get("has_svg_text"))
        payload["occurrences"] = [{**o, "above_fold": bool(o["above_fold"])} for o in occurrences]
        return JSONResponse(payload)

    @app.get("/api/scans/{scan_id:int}/findings/grouped")
    def api_scan_findings_grouped(
        scan_id: int,
        status: str = Query(default=""),
    ) -> JSONResponse:
        """Image findings grouped by ``(classification, alt_adequacy)``.

        Mirrors the Jinja roll-up at ``/scans/{id}/findings/grouped``.
        Each group carries its shared remediation hint, a severity +
        status breakdown, and an ordered list of contained findings
        with their occurrences attached. ``status`` narrows to one
        triage state; empty means all.
        """
        from audit.web import image_findings_queries

        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            cov = image_findings_queries.coverage(conn, scan_id)
            groups = image_findings_queries.grouped_by_remediation(
                conn, scan_id, status=status if status else None
            )
        return JSONResponse({"coverage": cov, "groups": groups})

    # The report's Images tab: every image the scan saw, in three groups, with
    # a verdict on its alt text (audit/web/image_inventory.py). Asking the
    # local model is a separate POST a person makes with a button: for one
    # image (its row's button), or for every image in the report that has no
    # suggestion yet (the tab's "Suggest alt text for all images" button,
    # audit/web/alt_check_all.py, 2026-12-08). Nothing here calls a model on
    # its own, and both buttons go through the same guards and the same
    # one-image check (alt_check_all.check_one).
    # The check sends the saved image, its OCR text and nearby page text to
    # the model, and the Images tab says that stays on this computer. So it
    # runs only against a literal loopback Ollama address, the same rule as
    # sign-in scans; a remote AUDIT_OLLAMA_BASE_URL leaves the check off.
    # An Ollama cloud model (tag "cloud" or "...-cloud") runs on Ollama's
    # servers even through the local daemon, so it leaves the check off too.
    #
    # The model: AUDIT_ALT_CHECK_MODEL when the administrator set one, else
    # in the desktop app the vision model chosen in Settings > AI features
    # (2026-11-16, the developer's request: turning AI features on is how a
    # person turns this check on). With AI features off in the desktop app,
    # the check is off. Worked out again whenever the AI setup changes
    # (_apply_ai_setup), so turning AI features on needs no restart.
    app.state.alt_checker_factory = _alt_checker_factory_for(settings)

    @app.get("/api/scans/{scan_id:int}/images")
    def api_scan_images(
        scan_id: int,
        group: str = Query(default="with_text"),
        verdict: str = Query(default=""),
        q: str = Query(default="", max_length=200),
        limit: int = Query(default=25, ge=1, le=image_inventory.MAX_LIMIT),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ) -> JSONResponse:
        """One page of one group of the report's images, worst verdict first."""
        if group not in image_inventory.GROUPS:
            raise HTTPException(status_code=400, detail="Unknown image group")
        if verdict and verdict not in image_inventory.VERDICTS:
            raise HTTPException(status_code=400, detail="Unknown alt text verdict")
        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            result = image_inventory.list_report_images(
                conn,
                scan_id,
                group=group,
                verdict=verdict or None,
                q=q,
                limit=limit,
                offset=offset,
                check_available=app.state.alt_checker_factory is not None,
            )
        return JSONResponse(result.model_dump())

    @app.get("/api/scans/{scan_id:int}/images/{image_id:int}")
    def api_scan_image(scan_id: int, image_id: int) -> JSONResponse:
        """One image of the report, and every page it appears on."""
        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            detail = image_inventory.get_report_image_detail(
                conn,
                scan_id,
                image_id,
                check_available=app.state.alt_checker_factory is not None,
            )
        if detail is None:
            raise HTTPException(status_code=404, detail="This image is not part of this report.")
        return JSONResponse(detail.model_dump())

    @app.post("/api/scans/{scan_id:int}/images/{image_id:int}/alt-check")
    async def api_check_image_alt(scan_id: int, image_id: int) -> JSONResponse:
        """Ask the local model about one image's alt text, keep and return its answer.

        A person's explicit request from the Images tab. Refused while the
        scan is still running, for a protected scan (its images do not leave
        the protected store), and when no model is set. A timeout or an
        unusable answer saves nothing and says so; the tab keeps working.
        While "suggest alt text for all images" is working, this waits for
        the image that run is on, then takes the model before the run's next
        image.
        """
        with get_conn() as conn:
            scan = _load_scan_or_404(conn, scan_id)
            _require_ended_report(scan)
            target = image_inventory.check_target(conn, scan_id, image_id)
        if _protected_scan_owner(resolved_db, scan_id) is not None:
            raise HTTPException(status_code=403, detail=alt_check_all.PROTECTED_DETAIL)
        if target is None:
            raise HTTPException(status_code=404, detail="This image is not in this report")
        factory = app.state.alt_checker_factory
        if factory is None:
            raise HTTPException(status_code=503, detail=alt_check_all.NO_MODEL_DETAIL)
        if _private_ai_service_stopped():
            # Said plainly, not as "did not give a usable answer": nothing
            # was asked, because the service is not running.
            raise HTTPException(status_code=503, detail=alt_check_all.SERVICE_STOPPED_DETAIL)
        try:
            await alt_runner.check_now(scan_id=scan_id, target=target, factory=factory)
        except alt_check_all.AltCheckError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
        with get_conn() as conn:
            row = image_inventory.get_report_image(conn, scan_id, image_id)
        if row is None:
            raise HTTPException(status_code=404, detail="This image is not in this report")
        return JSONResponse(row.model_dump())

    def _alt_check_all_blocked(
        scan: dict[str, Any], scan_id: int
    ) -> alt_check_all.BlockedReason | None:
        """The one-image check's guards, as the reason a run cannot start.

        In the order ``api_check_image_alt`` applies them, so the two buttons
        refuse the same reports for the same reason.
        """
        if not _is_ended_report(scan):
            return "not_a_report"
        if _protected_scan_owner(resolved_db, scan_id) is not None:
            return "protected"
        if app.state.alt_checker_factory is None:
            return "check_off"
        if _private_ai_service_stopped():
            return "service_stopped"
        return None

    @app.get("/api/scans/{scan_id:int}/images/alt-check-all")
    async def api_alt_check_all_status(scan_id: int) -> JSONResponse:
        """Where "suggest alt text for all images" stands for this report.

        Reads only: how many images a run would cover, whether one is
        working, and how the last one ended. It never starts anything.
        """
        with get_conn() as conn:
            scan = _load_scan_or_404(conn, scan_id)
        status = await alt_runner.status(scan_id, blocked=_alt_check_all_blocked(scan, scan_id))
        return JSONResponse(status.model_dump())

    @app.post("/api/scans/{scan_id:int}/images/alt-check-all", status_code=202)
    async def api_alt_check_all_start(scan_id: int) -> JSONResponse:
        """Start suggesting alt text for every image of this report that has none.

        A person's explicit request from the Images tab, under the one-image
        check's guards. The work goes on in this process after the answer is
        sent; the status route says how far it is. Starting the report that
        is already running changes nothing. Refused while another report's
        run is working, and when no image is left to ask about.
        """
        with get_conn() as conn:
            scan = _load_scan_or_404(conn, scan_id)
        try:
            blocked = _alt_check_all_blocked(scan, scan_id)
            if blocked is not None:
                raise alt_check_all.StartRefusedError(blocked)
            await alt_runner.start(scan_id)
        except alt_check_all.StartRefusedError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
        status = await alt_runner.status(scan_id)
        return JSONResponse(status.model_dump(), status_code=202)

    @app.post("/api/scans/{scan_id:int}/images/alt-check-all/cancel")
    async def api_alt_check_all_cancel(scan_id: int) -> JSONResponse:
        """Stop this report's run. The suggestions written so far stay saved.

        Stopping when nothing is running, or when the run is another
        report's, changes nothing and is not an error.
        """
        with get_conn() as conn:
            scan = _load_scan_or_404(conn, scan_id)
        await alt_runner.stop(scan_id)
        status = await alt_runner.status(scan_id, blocked=_alt_check_all_blocked(scan, scan_id))
        return JSONResponse(status.model_dump())

    @app.get("/api/scans/{scan_id:int}/images/export.zip")
    def api_scan_images_zip(scan_id: int) -> Response:
        """The report's images in folders by group and verdict, with a sheet.

        A download a person asks for from the Images tab. Only for a completed,
        non-protected report: a protected report's images stay in its store.
        Built in a temporary file, not in memory, because a report can hold
        thousands of images; the file is removed once it has been sent.
        """
        import os
        import tempfile

        from audit.exports.images_zip import images_zip_filename, write_images_zip

        if _protected_scan_owner(resolved_db, scan_id) is not None:
            raise HTTPException(
                status_code=403,
                detail="A protected report's images cannot be downloaded.",
            )
        fd, zip_path = tempfile.mkstemp(prefix="axcess-images-", suffix=".zip")
        try:
            with os.fdopen(fd, "wb") as out, get_conn() as conn:
                scan = _load_scan_or_404(conn, scan_id)
                _require_ended_report(scan)
                write_images_zip(
                    conn,
                    scan_id=scan_id,
                    seed_url=str(scan.get("seed_url") or ""),
                    blob_store=blob_store,
                    out=out,
                )
        except BaseException:
            os.unlink(zip_path)
            raise
        return FileResponse(
            zip_path,
            media_type="application/zip",
            filename=images_zip_filename(scan_id),
            background=BackgroundTask(os.unlink, zip_path),
        )

    @app.post("/api/findings/{finding_id:int}/status")
    async def api_set_finding_status(
        finding_id: int, body: Annotated[dict[str, Any], Body()]
    ) -> JSONResponse:
        status = str(body.get("status") or "")
        if status not in _STATUS_OPTIONS:
            raise HTTPException(status_code=400, detail="Unknown status value")
        rationale = body.get("rationale")
        with get_conn() as conn:
            existing = conn.execute(
                "SELECT id FROM findings WHERE id = ?", (finding_id,)
            ).fetchone()
            if existing is None:
                raise HTTPException(status_code=404, detail="Finding not found")
            try:
                security_log.note(status=status)
                updated = occurrence_reviews.set_status(
                    conn,
                    table="findings",
                    finding_ids=[finding_id],
                    status=status,
                    rationale=rationale,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return JSONResponse({"status": status, "updated": updated})

    def _set_many_statuses(
        request: Request, body: dict[str, Any], *, table: occurrence_reviews.StatusTable
    ) -> JSONResponse:
        """Give every occurrence, or image, that ``body`` names one status, or none of them.

        Its routes are not ``async``, so FastAPI runs them in a thread: the
        largest rules take a second, and a running scan needs the event loop.
        """
        status = str(body.get("status") or "")
        if status not in _STATUS_OPTIONS:
            raise HTTPException(status_code=400, detail="Unknown status value")
        rationale = body.get("rationale")
        raw_ids = body.get("finding_ids") or []
        if not isinstance(raw_ids, list):
            raise HTTPException(status_code=400, detail="finding_ids must be a list")
        try:
            finding_ids = [int(x) for x in raw_ids]
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="finding_ids must be integers") from exc
        if len(finding_ids) > MAX_STATUS_CHANGES:
            raise HTTPException(
                status_code=400,
                detail=f"No status was changed. Axcess can change {MAX_STATUS_CHANGES:,} "
                f"at once, and this is {len(finding_ids):,}.",
            )
        with get_conn() as conn:
            _require_protected_bulk_access(conn, request, settings, finding_ids, table=table)
            _refuse_sign_in_occurrences(conn, request, finding_ids, table=table)
            try:
                security_log.note(status=status, numbers=finding_ids, count=len(finding_ids))
                updated = occurrence_reviews.set_status(
                    conn,
                    table=table,
                    finding_ids=finding_ids,
                    status=status,
                    rationale=rationale,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except sqlite3.OperationalError as exc:
                if "a11y_finding_history" not in str(exc):
                    raise
                raise HTTPException(
                    status_code=503,
                    detail="Database migrations are incomplete. Run `make migrate` and retry.",
                ) from exc
        return JSONResponse({"status": status, "updated": updated})

    @app.post("/api/findings/bulk-status")
    def api_bulk_set_finding_status(
        request: Request,
        body: Annotated[dict[str, Any], Body()],
    ) -> JSONResponse:
        """Update many image-of-text findings at once.

        Body: ``{"finding_ids": [1, 2, 3], "status": "accepted_risk"}``.

        Designed for the grouped-by-issue view: every finding in a group
        shares one remediation hint, so the natural operator move is
        "all 96 of these are accepted_risk." A loop of per-row POSTs
        works but burns a request per finding and produces N rerenders;
        one transaction here is the right shape.
        """
        return _set_many_statuses(request, body, table="findings")

    @app.post("/api/a11y-findings/bulk-status")
    def api_bulk_set_a11y_finding_status(
        request: Request,
        body: Annotated[dict[str, Any], Body()],
    ) -> JSONResponse:
        """Update many WCAG axe findings at once. See bulk-findings doc."""
        return _set_many_statuses(request, body, table="page_a11y_findings")

    @app.post("/api/a11y-findings/{finding_id:int}/status")
    async def api_set_a11y_finding_status(
        finding_id: int, body: Annotated[dict[str, Any], Body()]
    ) -> JSONResponse:
        """Update a WCAG axe finding's triage status.

        Mirrors ``api_set_finding_status`` (image-of-text findings) but
        targets ``page_a11y_findings``. We deliberately reuse the same
        status enum so the SPA's StatusChip / shortcuts work without a
        second vocabulary.

        Migration 0019 gives page-scoped findings the same durable status
        decision trail as image findings. Decisive dispositions require a
        bounded rationale; workflow-only transitions remain compatible with
        older callers that send only ``status``.
        """
        status = str(body.get("status") or "")
        if status not in _STATUS_OPTIONS:
            raise HTTPException(status_code=400, detail="Unknown status value")
        rationale = body.get("rationale")
        with get_conn() as conn:
            existing = conn.execute(
                "SELECT scan_id, page_id FROM page_a11y_findings WHERE id = ?", (finding_id,)
            ).fetchone()
            if existing is None:
                raise HTTPException(status_code=404, detail="Finding not found")
            try:
                security_log.note(status=status)
                updated = occurrence_reviews.set_status(
                    conn,
                    table="page_a11y_findings",
                    finding_ids=[finding_id],
                    status=status,
                    rationale=rationale,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except sqlite3.OperationalError as exc:
                if "a11y_finding_history" not in str(exc):
                    raise
                raise HTTPException(
                    status_code=503,
                    detail="Database migrations are incomplete. Run `make migrate` and retry.",
                ) from exc
        # Where the occurrence is, so ``axcess`` can give its in-app address.
        return JSONResponse(
            {
                "status": status,
                "updated": updated,
                "scan_id": int(existing["scan_id"]),
                "page_id": int(existing["page_id"]),
            }
        )

    @app.get("/api/scans/{scan_id:int}/comparison", response_model=ComparisonResponse)
    def api_scan_comparison(
        scan_id: int,
        compare_to: int | None = Query(default=None, ge=1),
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=50, ge=1, le=MAX_PAGE_SIZE),
        category: Category | None = None,
        pipeline: Pipeline | None = None,
    ) -> ComparisonResponse:
        with get_conn() as conn:
            try:
                return compare_reports(
                    conn,
                    scan_id,
                    compare_to=compare_to,
                    page=page,
                    page_size=page_size,
                    category=category,
                    pipeline=pipeline,
                )
            except ComparisonError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.get("/api/scans/{scan_id:int}/history", response_model=SiteHistory)
    def api_scan_history(scan_id: int) -> SiteHistory:
        """Completed reports of this report's site, for the Compare reports trend."""
        with get_conn() as conn:
            try:
                return site_history(conn, scan_id)
            except ComparisonError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.get("/api/scans/{scan_id:int}/diff")
    def api_scan_diff(scan_id: int, compare_to: int = Query(...)) -> JSONResponse:
        with get_conn() as conn:
            _load_scan_or_404(conn, scan_id)
            _load_scan_or_404(conn, compare_to)
            if _get_protected_scan_compat(conn, scan_id=scan_id) or _get_protected_scan_compat(
                conn, scan_id=compare_to
            ):
                raise HTTPException(
                    status_code=403,
                    detail="Protected scans cannot be compared with another report.",
                )
            report = compute_diff(conn, current_scan_id=scan_id, compare_to_scan_id=compare_to)
        return JSONResponse(
            {
                "current_scan_id": scan_id,
                "compare_to_scan_id": compare_to,
                "counts": report.counts,
                "new": [vars(e) for e in report.new],
                "resolved": [vars(e) for e in report.resolved],
                "still_open": [vars(e) for e in report.still_open],
                "status_changed": [vars(e) for e in report.status_changed],
            }
        )

    @app.get("/api/scope-preview")
    def api_scope_preview(
        url: str = Query(default=""),
        whole_host: str = Query(default=""),
        start_at: str = Query(default=""),
    ) -> JSONResponse:
        """What New scan's address will scan, said under the field as it is typed."""
        return JSONResponse(
            start_address.scope_preview(
                url, whole_host=bool(whole_host), start_at=start_at, validate=_validate_seed_url
            )
        )

    @app.get("/api/tracking")
    def api_tracking() -> JSONResponse:
        """Coverage & feature tracker data for the SPA /tracking page.

        Pipeline/roadmap data comes from ``coverage_status``; the per-WCAG
        coverage breakdown comes from the ``coverage_matrix`` (the
        authoritative A/AA source of truth). Both drive the page directly
        so it can't drift from the code.
        """
        counts = roadmap_counts()
        cov = coverage_matrix.summary()
        criteria = [
            {
                "sc": c.sc,
                "name": c.name,
                "level": c.level,
                "method": c.method,
                "pipelines": list(c.pipelines),
                "confidence": c.confidence,
                "automated_check": c.automated_check,
                "manual_check": c.manual_check,
            }
            for c in coverage_matrix.load_matrix()
        ]
        return JSONResponse(
            {
                "shipped": [vars(p) for p in SHIPPED],
                "roadmap": [vars(r) for r in ROADMAP],
                "counts": {
                    "shipped": counts.shipped,
                    "in_progress": counts.in_progress,
                    "planned": counts.planned,
                },
                "coverage": {
                    "total": cov.total,
                    "by_method": cov.by_method,
                    "covered": cov.covered,
                    "manual_only": cov.manual_only,
                    "methods": list(coverage_matrix.METHODS),
                    "method_labels": coverage_matrix.METHOD_LABELS,
                    "method_blurb": coverage_matrix.METHOD_BLURB,
                    "criteria": criteria,
                },
            }
        )

    @app.get("/api/coverage/checks", response_model=CoverageChecksResponse)
    def api_coverage_checks(
        wcag_version: Annotated[WcagVersion, Query(alias="version")] = DEFAULT_WCAG_VERSION,
    ) -> CoverageChecksResponse:
        """What Axcess checks for each WCAG criterion, built from its own code.

        Describes Axcess, not a scan, so it holds no report data
        (audit/web/coverage_checks.py).
        """
        return coverage_checks(wcag_version)

    @app.get("/api/coverage/found", response_model=IssueShareResponse)
    def api_coverage_found(scan_id: int | None = Query(default=None, ge=1)) -> IssueShareResponse:
        """What Axcess found, counted on request from this computer's completed reports.

        Across the most recent completed reports, or one of them. Nothing is
        sent anywhere (audit/web/issue_share.py).
        """
        with get_conn() as conn:
            try:
                return issue_share(conn, scan_id)
            except IssueShareError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        # The React SPA is the only UI. /app/ serves a 503 "build the
        # frontend" notice if the bundle isn't built yet, so it's always
        # the right redirect target.
        return RedirectResponse("/app/", status_code=307)

    @app.get("/app", include_in_schema=False)
    @app.get("/app/", include_in_schema=False)
    @app.get("/app/{path:path}", include_in_schema=False)
    def spa_shell(path: str = "") -> Response:
        """Serve the React bundle's index.html for every /app/* URL.

        Client-side routing means /app/scans/3, /app/findings/7, etc. all
        need to return the same shell HTML; React Router parses the path.
        Static assets requested under /app/assets/* are served by the
        StaticFiles mount above before this catch-all is reached.
        """
        _ = path  # consumed by React Router, not by us
        index = _FRONTEND_DIST / "index.html"
        if not index.exists():
            return HTMLResponse(
                "<p>Frontend bundle not built. Run "
                "<code>cd src/audit/web/frontend && npm install && npm run build</code>.</p>",
                status_code=503,
            )
        # A browser asks for this page each time. With no rule it keeps the page
        # for a tenth of the file's age (Chromium), and the page names the app's
        # files: for days after an update, the old Axcess opened.
        return FileResponse(index, media_type="text/html", headers={"Cache-Control": "no-cache"})

    def collect_public_export_scan(
        conn: sqlite3.Connection, scan_id: int, request: Request
    ) -> ExportScan:
        """Collect a scan for a public export, or refuse the way every export does."""
        if _get_protected_scan_compat(conn, scan_id=scan_id) is not None:
            # Protected output needs an explicit owner-authorized,
            # reviewed-redaction workflow.  The ordinary collectors can
            # never be treated as such a handoff just because the caller
            # has a proxy identity.
            raise HTTPException(
                status_code=403,
                detail="Protected reports require an authorized redacted export workflow.",
            )
        try:
            return collect_scan(conn, scan_id, ui_base_url=str(request.base_url).rstrip("/"))
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    def render_public_export(
        conn: sqlite3.Connection,
        scan: ExportScan,
        fmt: str,
        readiness: PublicExportReadiness,
        *,
        redact: bool = False,
        ui_base_url: str = DEFAULT_UI_BASE,
    ) -> str | bytes:
        """Render one export format, redact it if asked, then label drafts."""
        # The audit-report renderer needs the live connection so it
        # can call the grouping helpers. The other renderers need only
        # `scan`, which reads its occurrences from the same connection.
        rendered: str | bytes
        if fmt == "audit":
            # ``redact`` here and for the workbook: these two write sentences
            # from element code ("text area containing ..."), so they read a
            # redacted copy of the evidence. The pass below cannot find a
            # form value once it is part of a sentence.
            rendered = render_audit_report(scan, conn=conn, redact=redact)
        elif fmt == "xlsx":
            # The LSA audit report. Like the written report it writes
            # sentences from element code, so ``redact`` makes it read a
            # redacted copy of the evidence. ``redact`` also leaves out its
            # pictures, small copies of the images in ``blob_store``; the
            # workbook pass below removes any picture all the same.
            rendered = render_lsa_report(
                scan, conn=conn, redact=redact, ui_base_url=ui_base_url, blob_store=blob_store
            )
        elif fmt == "its":
            # The ITS team's own template. A redacted copy goes through the
            # same workbook pass as the LSA audit report, below. ``redact``
            # here too, because it cuts the names of the clicked controls.
            rendered = render_its_review(scan, conn=conn, redact=redact)
        elif fmt == "brief":
            # Redacted while it is built (scanned values only), so it skips
            # the whole-file pass below.
            rendered = render_fix_brief(scan, conn=conn, ui_base_url=ui_base_url)
        else:
            rendered = _EXPORT_RENDERERS[fmt](scan)
        if redact and fmt not in _ALWAYS_REDACTED_FORMATS:
            # Redaction runs on the finished file, never on stored evidence:
            # the report in the app keeps everything (export-only scope).
            # The scan's element locators are kept whole, so each still
            # finds its element; the notice in the file says so.
            rendered = redact_export(
                rendered, export_format=fmt, locators=scan_locators(scan.element_targets)
            )
        return label_draft_export(rendered, export_format=fmt, readiness=readiness)

    # The Export panel asks this before offering its downloads, so each
    # choice can say how big the file is and whether it will be a draft.
    @app.get("/api/scans/{scan_id:int}/exports", response_model=ExportOptions)
    def export_options(
        request: Request,
        scan_id: int,
        redact: Annotated[
            bool,
            Query(
                description=(
                    "Set to true for a redacted copy: likely private details "
                    "(form values, email addresses, phone numbers, card and ID "
                    "numbers, tokens) are replaced with [redacted]. Best effort."
                )
            ),
        ] = False,
    ) -> ExportOptions:
        """Name, size and draft state of each file the Export panel offers.

        Each file is rendered exactly as the download route renders it, with
        the draft acknowledged as the panel's links acknowledge it, and then
        measured. That costs a full render per format, which is why the panel
        asks only when opened.
        """
        with get_conn() as conn:
            scan = collect_public_export_scan(conn, scan_id, request)
            readiness = assess_public_export_readiness(conn, scan_id, draft_acknowledged=True)

            base_url = str(request.base_url).rstrip("/")

            def render(fmt: PanelFormat) -> str | bytes:
                return render_public_export(
                    conn, scan, fmt, readiness, redact=redact, ui_base_url=base_url
                )

            return build_export_options(
                scan_id,
                readiness,
                extensions=_EXPORT_EXTENSIONS,
                render=render,
                redacted=redact,
            )

    # The SPA's Export panel downloads from this ``/api/*`` route with
    # ``fetch`` (see ``api.downloadExport``); its links keep the same URL as
    # their href, bypassing the React-Router basename.
    @app.get("/api/scans/{scan_id:int}/export/{fmt}")
    def export_scan(
        request: Request,
        scan_id: int,
        fmt: str,
        draft: Annotated[
            str | None,
            Query(
                description=(
                    "Set exactly to 'acknowledged' to download an incomplete "
                    "expert evaluation as a visibly labeled draft."
                )
            ),
        ] = None,
        redact: Annotated[
            bool,
            Query(
                description=(
                    "Set to true for a redacted copy: likely private details "
                    "(form values, email addresses, phone numbers, card and ID "
                    "numbers, tokens) are replaced with [redacted]. Best effort."
                )
            ),
        ] = False,
    ) -> Response:
        """Download a scan export: CSV, JSON, Jira CSV, Markdown, Audit, Excel or fix brief."""
        fmt_lower = fmt.lower()
        if fmt_lower not in _EXPORT_RENDERERS:
            raise HTTPException(status_code=400, detail="Unknown export format")
        with get_conn() as conn:
            scan = collect_public_export_scan(conn, scan_id, request)
            try:
                readiness = assess_public_export_readiness(
                    conn,
                    scan_id,
                    draft_acknowledged=draft == "acknowledged",
                )
            except IncompleteEvaluationExportError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            rendered = render_public_export(
                conn,
                scan,
                fmt_lower,
                readiness,
                redact=redact,
                ui_base_url=str(request.base_url).rstrip("/"),
            )
        redacted = redact or fmt_lower in _ALWAYS_REDACTED_FORMATS
        media = _EXPORT_MEDIA_TYPES[fmt_lower]
        ext = _EXPORT_EXTENSIONS[fmt_lower]
        filename = public_export_filename(scan_id, ext, readiness, redacted=redacted)
        headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
        if readiness.is_draft:
            headers["X-Axcess-Export-State"] = "draft"
        if redacted:
            headers["X-Axcess-Export-Redaction"] = "best-effort"
        return Response(
            content=rendered,
            media_type=media,
            headers=headers,
        )

    @app.get("/blobs/{content_hash}")
    def serve_blob(content_hash: str) -> Response:
        """Serve an image blob by content hash. Hash format is validated."""
        if not _CONTENT_HASH_RE.match(content_hash):
            raise HTTPException(status_code=400, detail="Invalid content hash")
        if program_access.sign_in_reports_hidden.get():
            with get_conn() as conn:
                if not program_access.picture_is_shown(conn, content_hash):
                    raise HTTPException(status_code=404, detail="Blob not found")
        with get_conn() as conn:
            if _protected_scan_table_exists(conn):
                row = conn.execute(
                    """
                    SELECT i.mime, i.blob_path
                      FROM images i
                     WHERE i.content_hash = ? AND i.blob_path IS NOT NULL
                       AND NOT EXISTS (
                           SELECT 1
                             FROM page_images pi
                             JOIN pages p ON p.id = pi.page_id
                             JOIN protected_scans ps ON ps.scan_id = p.scan_id
                            WHERE pi.image_id = i.id
                       )
                    """,
                    (content_hash,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT mime, blob_path FROM images "
                    "WHERE content_hash = ? AND blob_path IS NOT NULL",
                    (content_hash,),
                ).fetchone()
        if row is not None:
            rel_path = row["blob_path"]
            mime = row["mime"] or "application/octet-stream"
        else:
            # Per-finding screenshots live in the same content-addressed store
            # (the after picture in `screenshot_hash`, and for the form error
            # check the before picture in `before_screenshot_hash`, 0035)
            # but have no `images` row: the crawler captures them from the live
            # element, they are not image content extracted from the page. This
            # lookup used to consider `images` only, so every marked screenshot
            # 404'd while its file sat on disk.
            with get_conn() as conn:
                if not _public_report_has_screenshot(conn, content_hash):
                    raise HTTPException(status_code=404, detail="Blob not found")
            # `_store_screenshot` always writes PNG, and the store's layout is
            # derived from the hash, so the path needs no extra column.
            rel_path = f"{content_hash[:2]}/{content_hash}.png"
            mime = "image/png"
        full = blob_store.path_for(rel_path).resolve()
        try:
            full.relative_to(blob_store.root.resolve())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Path outside blob root") from exc
        if not full.exists():
            raise HTTPException(status_code=404, detail="Blob file missing")
        # Only raster images inline; SVG and anything else as a download,
        # never run on this origin (``blob_response``, review H2).
        serving = blob_serving(mime, content_hash)
        return FileResponse(full, media_type=serving.media_type, headers=serving.headers)

    access_policy = AccessPolicy(
        token=settings.access_token.strip(),
        launch_key=take_launch_key(),
        checks_off=settings.test_skip_access_checks,
    )
    add_open_link_routes(app, access_policy)
    # Outermost layer: Starlette runs the middleware added last first.
    app.add_middleware(
        AccessGate,
        policy=access_policy,
        # Not in the test suite, whose requests would fill the developer's own
        # record; the gate's own tests turn both on.
        events=None if access_policy.checks_off else SecurityLog(settings.log_dir),
    )
    return app


def _carry_on_first(
    db_path: Path,
    line: ScanQueue,
    scan_id: int,
    *,
    check_documents: bool = True,
    crashed: bool = False,
) -> None:
    """Put a scan cut off when Axcess closed at the front of the line, unless
    it needs a person or has nothing left to do (``continuing.carry_on``)."""
    from audit.web import continuing

    conn = connect(db_path)
    try:
        row = conn.execute("SELECT * FROM scans WHERE id = ?", (scan_id,)).fetchone()
        request = row and continuing.carry_on(
            conn, dict(row), check_documents=check_documents, crashed=crashed
        )
    finally:
        conn.close()
    if request and line.put_first(
        scan_id=scan_id, address=_report_address(dict(row)), request=request
    ):
        log.info("web.scan_will_carry_on", scan_id=scan_id, crashed=crashed)


def _sweep_stale_running_scans(db_path: Path) -> list[int]:
    """Mark scans left in 'running' as 'interrupted' on server boot.

    A 'running' scan in the DB but no live asyncio task is always stale
    (the task died with the previous process). Returns the scans it
    marked.
    """
    conn = connect(db_path)
    try:
        # A protected browser session only exists in its local companion, so a
        # server restart can never safely resume it.  Preserve the redacted
        # report metadata but require a new manual sign-in.
        with contextlib.suppress(sqlite3.OperationalError):
            conn.execute(
                """
                UPDATE protected_scans
                   SET protection_status = CASE
                           WHEN protection_status IN ('awaiting_authentication', 'running')
                           THEN 'interrupted' ELSE protection_status END,
                       run_lease_id = NULL, run_lease_expires_at = NULL,
                       updated_at = CURRENT_TIMESTAMP
                 WHERE run_lease_id IS NOT NULL OR protection_status = 'running'
                """
            )
        stale = [
            int(row["id"]) for row in conn.execute("SELECT id FROM scans WHERE status = 'running'")
        ]
        # The page count and pages found go with the status, as Stop writes
        # them: an interrupted scan that saved pages is a report.
        for scan_id in stale:
            end_scan(conn, scan_id, "interrupted", keep_finished_at=True)
        swept = len(stale)
        if swept:
            log.info("web.sweep_stale_scans", count=swept)
        return stale
    finally:
        conn.close()


def _resolve_protected_vault(
    settings: Settings, injected: ProtectedVault | None
) -> ProtectedVault | None:
    """Resolve an explicit production vault or an opt-in local dev adapter.

    Protected routes intentionally do not invent a key from the access-token
    or proxy HMAC secret. Production may inject a U-M KMS-backed vault in an
    embedding process or configure its reviewed vault factory; local
    development must explicitly opt into a separate development seed.
    """
    if injected is not None:
        return injected
    configured = resolve_configured_protected_vault(settings)
    if configured is not None:
        return configured
    if not settings.protected_allow_local_kms:
        return None
    seed = settings.protected_local_kms_seed.get_secret_value().encode("utf-8")
    if not seed:
        return None
    return ProtectedVault(
        DeterministicLocalKms(seed, key_id=f"local-dev:{settings.protected_kms_key_id}")
    )


_SCAN_ROUTE_RE = re.compile(r"^/api/scans/(?P<identifier>[^/]+)(?:/|$)")
_FINDING_ROUTE_RE = re.compile(
    r"^/api/(?P<kind>findings|a11y-findings)/(?P<identifier>[^/]+)(?:/|$)"
)
_CANONICAL_POSITIVE_IDENTIFIER_RE = re.compile(r"^[1-9][0-9]*$")


def _protected_scan_id_for_request(path: str) -> int | None:
    match = _SCAN_ROUTE_RE.match(path)
    if match is None:
        return None
    identifier = match.group("identifier")
    return int(identifier) if _is_canonical_positive_identifier(identifier) else None


# Scope key holding this request's already-computed protected-path verdict.
# The ASGI scope is per request and is the same dict object for every
# middleware layer, so a value stored here cannot outlive the request or be
# read by another one. Deliberately not a process-wide cache: a stale
# "not protected" answer would be an authorization failure, not a slow page.
_PROTECTED_PATH_SCOPE_KEY = "axcess.is_protected_path"


def _is_protected_request_path(path: str, db_path: Path, scope: Scope | None = None) -> bool:
    """Return whether a request can carry protected input or report data.

    The dedicated routes are protected before a scan record exists (for
    example draft creation and companion enrollment). Legacy scan/finding
    routes are protected only when their resolved record belongs to the
    protected workflow. Keeping this decision in one helper prevents cache,
    validation, and body-size boundaries from drifting apart.

    Three middleware layers ask this same question about the same request:
    the body-size guard, the access guard and the cache-control guard. Pass
    ``scope`` and the answer is computed once for the request instead of
    opening a fresh database connection on each layer. Omitting ``scope``
    keeps the original uncached behavior.
    """
    if scope is not None:
        cached = scope.get(_PROTECTED_PATH_SCOPE_KEY)
        # Compare the path too: a verdict is only reusable for the path it
        # was computed from, whatever a caller passes in.
        if cached is not None and cached[0] == path:
            return bool(cached[1])

    verdict = _compute_is_protected_request_path(path, db_path)
    if scope is not None:
        scope[_PROTECTED_PATH_SCOPE_KEY] = (path, verdict)
    return verdict


def _compute_is_protected_request_path(path: str, db_path: Path) -> bool:
    """The uncached decision behind :func:`_is_protected_request_path`."""
    if path.startswith(("/api/protected-scans", "/api/agents")):
        return True
    if _has_noncanonical_legacy_identifier(path):
        # The access middleware rejects this before FastAPI can permissively
        # coerce it to an integer. Mark it protected here as well so its fixed
        # error response is never cached and its body is bounded before route
        # dispatch.
        return True
    scan_id = _protected_scan_id_for_request(path)
    if scan_id is None:
        scan_id = _protected_finding_scan_id(path, db_path)
    return scan_id is not None and _protected_scan_owner(db_path, scan_id) is not None


def _protected_finding_scan_id(path: str, db_path: Path) -> int | None:
    """Resolve a direct finding route to its owning scan without leaking it."""
    match = _FINDING_ROUTE_RE.match(path)
    if match is None:
        return None
    identifier = match.group("identifier")
    # ``bulk-status`` is a named collection route, not a malformed finding
    # ID. It is separately guarded from its JSON body before mutation.
    if identifier == "bulk-status" or not _is_canonical_positive_identifier(identifier):
        return None
    finding_id = int(identifier)
    table = "a11y" if match.group("kind") == "a11y-findings" else "image"
    query = (
        "SELECT scan_id FROM page_a11y_findings WHERE id = ?"
        if table == "a11y"
        else "SELECT scan_id FROM findings WHERE id = ?"
    )
    try:
        conn = connect(db_path)
        try:
            row = conn.execute(query, (finding_id,)).fetchone()
            return int(row["scan_id"]) if row is not None else None
        finally:
            conn.close()
    except sqlite3.OperationalError:
        return None


def _is_canonical_positive_identifier(value: str) -> bool:
    """Return whether a route identifier has Axcess's one accepted spelling."""

    return _CANONICAL_POSITIVE_IDENTIFIER_RE.fullmatch(value) is not None


def _has_noncanonical_legacy_identifier(path: str) -> bool:
    """Identify a legacy ID route that must never reach Pydantic coercion.

    Starlette's ``:int`` route converters protect registered endpoints, while
    this guard runs even earlier and covers all raw decoded spellings such as
    ``+7``, ``01``, ``1_0``, and whitespace-padded IDs.  The named collection
    bulk-status routes are intentionally excluded and have their own
    database-backed protected-report barrier.
    """

    scan_match = _SCAN_ROUTE_RE.match(path)
    if scan_match is not None:
        return not _is_canonical_positive_identifier(scan_match.group("identifier"))
    finding_match = _FINDING_ROUTE_RE.match(path)
    if finding_match is None:
        return False
    identifier = finding_match.group("identifier")
    if identifier == "bulk-status":
        return False
    return not _is_canonical_positive_identifier(identifier)


def _protected_scan_owner(db_path: Path, scan_id: int) -> str | None:
    """Return the narrow single-expert ACL subject for a protected scan."""

    try:
        conn = connect(db_path)
        try:
            row = conn.execute(
                "SELECT authorized_by FROM protected_scans WHERE scan_id = ?", (scan_id,)
            ).fetchone()
            return str(row["authorized_by"]) if row is not None else None
        finally:
            conn.close()
    except sqlite3.OperationalError:
        return None


def _require_protected_bulk_access(
    conn: sqlite3.Connection,
    request: Request,
    settings: Settings,
    finding_ids: list[int],
    *,
    table: Literal["findings", "page_a11y_findings"],
) -> None:
    """Require proxy identity when a bulk update includes protected evidence.

    Direct finding routes are covered by the path middleware. Bulk routes do
    not reveal an ID in their path, so they need this database-backed guard
    before their repository mutation. ``table`` is a closed literal rather
    than caller-supplied SQL.
    """
    if not finding_ids:
        return
    # Protected scanning is an optional, later migration. Public finding
    # triage must remain usable while an existing installation is upgraded
    # from the pre-protected schema; there cannot be a protected row to guard
    # when the owning table does not exist yet.
    if not _protected_scan_table_exists(conn):
        return
    ids_json = json.dumps(finding_ids)
    if table == "findings":
        query = """
            SELECT DISTINCT ps.authorized_by
              FROM findings f
              JOIN protected_scans ps ON ps.scan_id = f.scan_id
             WHERE f.id IN (SELECT value FROM json_each(?))
        """
    else:
        query = """
            SELECT DISTINCT ps.authorized_by
              FROM page_a11y_findings f
              JOIN protected_scans ps ON ps.scan_id = f.scan_id
             WHERE f.id IN (SELECT value FROM json_each(?))
        """
    rows = conn.execute(query, (ids_json,)).fetchall()
    if rows:
        identity = require_protected_identity(request, settings)
        for row in rows:
            require_protected_report_owner(identity, authorized_by=str(row["authorized_by"]))
        require_same_origin(request, settings)


def _protected_summary(record: Any) -> dict[str, Any]:
    """Return the non-sensitive protection state embedded in scan detail."""
    return {
        "mode": "protected",
        "status": record.protection_status.value,
        "environment": record.environment.value,
        "data_classification": record.data_classification.value,
        "evidence_available": bool(record.is_evidence_available),
        "cleanup_at": _to_iso_string(record.cleanup_at),
    }


_SCANS_PUBLIC_WITH_STATES = (
    "SELECT id, seed_url, status, page_count, finding_count, "
    "interaction_states_total, axe_pages_scanned, alfa_pages_scanned, "
    "started_at, finished_at, config_json FROM scans "
    "WHERE NOT EXISTS (SELECT 1 FROM protected_scans p WHERE p.scan_id = scans.id) "
    "ORDER BY id DESC"
)
_SCANS_PUBLIC_LEGACY = (
    "SELECT id, seed_url, status, page_count, finding_count, "
    "started_at, finished_at, config_json FROM scans "
    "WHERE NOT EXISTS (SELECT 1 FROM protected_scans p WHERE p.scan_id = scans.id) "
    "ORDER BY id DESC"
)
_SCANS_ALL_WITH_STATES = (
    "SELECT id, seed_url, status, page_count, finding_count, "
    "interaction_states_total, axe_pages_scanned, alfa_pages_scanned, "
    "started_at, finished_at, config_json FROM scans ORDER BY id DESC"
)
_SCANS_ALL_LEGACY = (
    "SELECT id, seed_url, status, page_count, finding_count, "
    "started_at, finished_at, config_json FROM scans ORDER BY id DESC"
)


def _hidden_reports_headers(conn: sqlite3.Connection) -> dict[str, str]:
    """How many reports a list left out, so that a program that may not see
    them does not say "there are no reports"."""
    if not program_access.sign_in_reports_hidden.get():
        return {}
    return {HIDDEN_REPORTS_HEADER: str(program_access.count_sign_in_reports(conn))}


def _public_scan_rows(conn: sqlite3.Connection) -> list[Any]:
    """Every public scan row, newest first."""
    # Written out per schema rather than assembled from fragments: the
    # column list is fixed, so a literal query keeps this obviously free of
    # interpolation. On a database predating migration 0024 the counter is
    # simply not selected, and _scan_row_to_summary reports 0 for the
    # missing key, the truthful answer for a scan that ran before it existed.
    has_states = _scans_have_interaction_columns(conn)
    if _protected_scan_table_exists(conn):
        query = _SCANS_PUBLIC_WITH_STATES if has_states else _SCANS_PUBLIC_LEGACY
    else:
        query = _SCANS_ALL_WITH_STATES if has_states else _SCANS_ALL_LEGACY
    return list(conn.execute(query).fetchall())


def _scans_have_interaction_columns(conn: sqlite3.Connection) -> bool:
    """Return whether ``scans`` carries the interaction counters (0024+).

    Same upgrade-window reasoning as :func:`_protected_scan_table_exists`:
    new application code can briefly run against a database that has not had
    the migration applied yet, and the scan list must degrade to omitting a
    number rather than returning 500 for every report.
    """
    try:
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(scans)")}
    except sqlite3.Error:
        return False
    return "interaction_states_total" in columns


def _protected_scan_table_exists(conn: sqlite3.Connection) -> bool:
    """Return whether the optional protected-scan schema has been installed.

    Protected scanning arrived after the public report workbench. Deployments
    can briefly run new application code against a database that is still at
    migration 0010 (for example, an auto-reloading development server while
    ``make migrate`` is being run). Public report APIs must not turn that
    expected upgrade window into a dashboard-wide 500 response.
    """

    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'protected_scans'"
    ).fetchone()
    return row is not None


def _public_report_has_screenshot(conn: sqlite3.Connection, content_hash: str) -> bool:
    """Whether an occurrence has this screenshot, in a report that is not protected.

    A page's evidence asks for each of its screenshots, so this must not read
    the occurrences of every report. SQLite answers the OR from two indexes,
    one for each side (0029, 0057).
    """
    not_protected = (
        "AND NOT EXISTS (SELECT 1 FROM protected_scans ps WHERE ps.scan_id = p.scan_id)"
        if _protected_scan_table_exists(conn)
        else ""
    )
    found = conn.execute(
        f"""
        SELECT 1
          FROM page_a11y_findings f
          JOIN pages p ON p.id = f.page_id
         WHERE (f.screenshot_hash = ? OR f.before_screenshot_hash = ?)
           {not_protected}
         LIMIT 1
        """,  # noqa: S608, a fixed string or none
        (content_hash, content_hash),
    ).fetchone()
    return found is not None


def _get_protected_scan_compat(conn: sqlite3.Connection, *, scan_id: int) -> Any | None:
    """Read protected metadata without making it mandatory for public scans.

    Absence of the table means the optional feature has never been installed,
    so every existing scan is necessarily public. A *partially* migrated
    protected schema is different: fail closed with an actionable 503 instead
    of either exposing a protected row or leaking SQLite's schema error.
    """

    if not _protected_scan_table_exists(conn):
        return None
    # A deployment interrupted between protected migrations can still serve
    # all public reports. Avoid selecting columns introduced by later
    # protected migrations unless this exact scan is actually protected.
    protected_row = conn.execute(
        "SELECT 1 FROM protected_scans WHERE scan_id = ?", (scan_id,)
    ).fetchone()
    if protected_row is None:
        return None
    try:
        return get_protected_scan(conn, scan_id=scan_id)
    except sqlite3.OperationalError as exc:
        message = str(exc).lower()
        if "no such column" in message or "no such table" in message:
            raise HTTPException(
                status_code=503,
                detail="Database migrations are incomplete. Run `make migrate` and retry.",
            ) from exc
        raise


def _deny_legacy_protected_review(conn: sqlite3.Connection, scan_id: int) -> None:
    """Keep free-text expert-review tables out of protected scan storage.

    ``evaluation_reports`` and ``manual_check_evidence`` are intentionally
    plaintext tables for public reports.  A proxy identity is necessary but
    not sufficient to put protected page details in them.  Protected reports
    use their own outcome-only manual-check API and reviewed encrypted
    artifacts instead.
    """
    if _get_protected_scan_compat(conn, scan_id=scan_id) is not None:
        raise HTTPException(
            status_code=403,
            detail=(
                "Protected reports do not use the legacy free-text evaluation or "
                "manual-evidence workflow."
            ),
        )


def _report_address(row: dict[str, Any]) -> str:
    """The address a report is named by, as it was typed, wildcards included."""
    return start_address.stored_address(str(row["seed_url"]), report_host_pattern(row))[0]


def _scan_row_to_summary(scan: Any, *, can_continue: bool = False) -> dict[str, Any]:
    """Coerce a sqlite3.Row or dict into the ScanSummary JSON shape.

    ``can_continue``: the report is not finished and **Continue scan** may
    carry it on (``audit.web.continuing``).
    """
    row = dict(scan) if not isinstance(scan, dict) else scan
    return {
        "id": int(row["id"]),
        "seed_url": str(row["seed_url"]),
        # The address as it was typed, for every place that names the
        # report: ``https://*.mheducation.com/`` for one whose address had
        # wildcards, which ``seed_url`` (where it started) would name as one
        # site of many. The start address for every other report.
        "address": _report_address(row),
        # The site this report is of, as the Reports list groups and names
        # it (``audit.web.sites``), so the breadcrumb can open that site's
        # row. Sent, not worked out again in the browser: the start
        # address ".../ross-it" is the site ".../ross-it/", and an address
        # with wildcards is its pattern's site (``comparison.site_scope``).
        "site_url": report_site(row),
        "status": str(row["status"]),
        "page_count": int(row.get("page_count") or 0),
        # DOM states reached by operating controls: menus opened, dialogs
        # shown, tabs switched. A page count alone understates an
        # application whose content mostly does not exist until it is used.
        "dom_state_count": int(row.get("interaction_states_total") or 0),
        "finding_count": int(row.get("finding_count") or 0),
        "rule_checks": _rule_checks_run(row),
        "started_at": _to_iso_string(row.get("started_at")),
        "finished_at": _to_iso_string(row.get("finished_at")),
        "can_continue": can_continue,
        # Running, and waiting for its site to answer after the connection
        # was lost (audit.crawler.connection), so the badge can say so
        # rather than "Scanning". In memory, in the process running the
        # crawl; false everywhere else.
        "waiting_for_connection": str(row["status"]) == "running"
        and live_progress.waiting_for_connection(int(row["id"])),
        # The same, waiting for a person to pass a bot check in the scan's
        # window (audit.crawler.bot_check_pause).
        "waiting_for_bot_check": str(row["status"]) == "running"
        and live_progress.waiting_for_bot_check(int(row["id"])),
        # The start address had a user:password@, which Axcess does not keep:
        # Continue scan asks for it again (``audit.web.continuing``).
        "start_address_sign_in": had_start_sign_in(row.get("config_json")),
        # What a person signs in to before Continue scan can carry an
        # unfinished report on, so Reports can say it waits for them.
        "continue_sign_in": sign_in_needed(row.get("config_json")) if can_continue else None,
    }


def _rule_checks_run(row: dict[str, Any]) -> list[str] | None:
    """The rule checks that checked at least one page of this scan, in order.

    From the per-scan page counters, so it says what ran, not what was
    chosen: a check that was on but never reached a page is left out, as
    ``_methods_used`` counts it. ``None`` when the row does not carry the
    counters (a legacy query), so the list can say "Not recorded" rather
    than claim that nothing ran.
    """
    if "axe_pages_scanned" not in row or "alfa_pages_scanned" not in row:
        return None
    return [check for check in ("axe", "alfa") if int(row.get(f"{check}_pages_scanned") or 0) > 0]


def _to_iso_string(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return str(value.isoformat())
    return str(value)


def _validate_seed_url(url: str) -> str | None:
    """Return an error message if ``url`` is unsuitable as a seed, else ``None``."""
    url = (url or "").strip()
    if not url:
        return "Enter a website address."
    try:
        parts = urlsplit(url)
    except ValueError:
        return "The website address is not valid."
    if parts.scheme not in ("http", "https"):
        return "The website address must start with http:// or https://."
    if not parts.hostname:
        return "The website address has no site name, such as www.example.edu."
    return None


# The AI service a sign-in scan names when it uses none: Ollama on this
# computer's loopback address, never another computer.
_LOOPBACK_OLLAMA = ModelEndpoint(backend="ollama", base_url="http://127.0.0.1:11434")


def _sign_in_ai_refusal(
    settings: Settings, local_model: ModelEndpoint | None, *, skip_vlm: bool
) -> str | None:
    """Why a sign-in scan's AI image check cannot run, or None when it can."""
    if skip_vlm:
        return None
    if not ai_enabled(settings):
        return "AI features are off. Turn them on in Settings > AI features."
    if local_model is None:
        return (
            "AI image checks on a signed-in site need the AI service on this "
            "computer: a private connection (UNIX socket) or a literal loopback "
            "address such as http://127.0.0.1:11434."
        )
    return None


def _sign_in_crawl_config(
    body: LocalLoginScanRequest, settings: Settings, local_model: ModelEndpoint | None
) -> CrawlConfig:
    """A sign-in scan's settings: a public scan's (``build_crawl_config``),
    plus only what a sign-in scan does differently.

    Until 2026-12-04 this was a second hand-written copy of every field. It
    had drifted: the AI review ignored the model chosen in AI setup; with
    "Load pages without running scripts" on, Click-Through stayed on with no
    browser to click in; and the local AI checks ran one at a time whatever
    the administrator set. The differences that remain are on purpose.
    """
    form = {
        **body.model_dump(),
        "url": body.seed_url,
        "search": body.search,
        "max_pages": None if body.all_pages else body.max_pages,
        "max_documents": None if body.all_documents else body.max_documents,
    }
    # The AI service on this computer only: signed-in content never goes to
    # another one (``_local_login_model_endpoint``).
    return _as_sign_in_scan(
        build_crawl_config(form, settings, model_endpoint=local_model or _LOOPBACK_OLLAMA),
        static_only=body.static_only,
        skip_ocr=body.skip_ocr,
        skip_rendered_storage=body.skip_rendered_storage,
    )


def _as_sign_in_scan(
    config: CrawlConfig, *, static_only: bool, skip_ocr: bool, skip_rendered_storage: bool
) -> CrawlConfig:
    """``config`` run in a signed-in browser: a new sign-in scan, or a
    Continue scan of one's report."""
    return replace(
        config,
        # Every page renders in the signed-in browser, unless "Load pages
        # without running scripts" is on: then each page's code comes from the
        # signed-in browser's request client (_run_local_login_background),
        # never an anonymous request.
        browser_only=not static_only,
        # The document check downloads through the signed-in browser only
        # (file_fetcher in _run_local_login_background), also when pages load
        # without scripts. Files on other sites are downloaded too, through
        # that browser: its rules allow any public site (the developer's
        # decision, 2026-11-30).
        documents_signed_in=True,
        # Images download through the signed-in browser, never anonymously,
        # and only when the image text check runs.
        image_extraction_enabled=not skip_ocr,
        # A marked element screenshot is post-sign-in content, like the
        # rendered page it is cropped from, so the one "do not store rendered
        # pages" choice governs both, as the Click-Through states' capture
        # does. A public scan keeps its screenshots either way.
        capture_screenshots=not skip_rendered_storage,
        # The signed-in context lives in this process's memory and dies with
        # it, so no crawl can take this scan over without a new sign-in
        # (Continue scan opens one). Say so on the row: an
        # ordinary crawl of the same seed used to adopt it while it was still
        # running, mixing signed-out pages into a signed-in report and
        # rewriting the config that identified it as one.
        resumable=False,
    )


def _prepare_scan_row(db_path: Path, config: CrawlConfig) -> int:
    """Create a new scan row up front so the UI can redirect immediately.

    Always a new report. Until 2026-11-20 this took over the last
    unfinished report of the same address instead, so "Scan again" could
    quietly continue a days-old report made by an older build. Continuing
    is now its own action, **Continue scan** (``audit.web.continuing``).
    The caller hands the row to the crawler (``CrawlConfig.scan_id``), so
    the crawler's own row discovery never runs for a web scan.

    ``run_crawl`` canonicalizes directory-like seeds before discovering its
    row (for example, ``/about`` becomes ``/about/``).  Store that exact
    canonical value here as well, so the report lists under the same
    address the crawler uses.
    """
    from audit.crawler.orchestrator import config_json_for_scan

    seed_url = _canonical_scan_seed(config.seed_url)
    conn = connect(db_path)
    try:
        cur = conn.execute(
            "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'running', ?)",
            (seed_url, config_json_for_scan(config)),
        )
        scan_id = int(cur.lastrowid or 0)
        security_log.note(report=scan_id)
        if not config.documents_signed_in:
            # Behind a sign-in an address can hold details of the session.
            security_log.note(address=security_log.site(seed_url))
        return scan_id
    finally:
        conn.close()


async def _run_background_crawl(
    db_path: Path, config: CrawlConfig, *, google_files: GoogleBrowserSession | None = None
) -> None:
    """Open a private DB connection and run the crawl. Never raises.

    ``google_files``: a public scan's Google sign-in, passed to the crawl for
    the document check, and closed here too (signed out, data deleted) in
    case the crawl failed before its own cleanup.
    """
    log.info("web.crawl_start", seed=config.seed_url)
    conn = connect(db_path)
    try:
        await run_crawl(conn, config, google_files=google_files)
    except Exception as exc:
        # A failure can happen before the durable queue is seeded (for
        # example while starting Playwright or an optional analyzer).  Do not
        # leave the up-front scan row looking "running" forever: that makes a
        # failed startup indistinguishable from a very slow first page.
        log.warning("web.crawl_failed", seed=config.seed_url, error=str(exc))
        # The row this crawl was handed (``_prepare_scan_row``); a caller that
        # handed none gets the newest running row of its address, as before.
        scan_id = config.scan_id
        if scan_id is None:
            row = conn.execute(
                "SELECT id FROM scans WHERE seed_url = ? AND status = 'running' "
                "ORDER BY id DESC LIMIT 1",
                (_canonical_scan_seed(config.seed_url),),
            ).fetchone()
            scan_id = int(row["id"]) if row is not None else None
        if scan_id is not None:
            # The page count goes with the status: a failed scan that saved
            # pages is a report (audit.db.reports), and it says how far it got.
            end_scan(conn, scan_id, "failed", reason=str(exc)[:1000])
    finally:
        conn.close()
        if google_files is not None:
            with contextlib.suppress(Exception):
                await google_files.close()


def _canonical_scan_seed(seed_url: str) -> str:
    """Return the same seed identity used by the crawler orchestrator."""

    return url_policy.normalize(url_policy.normalize_seed_url(seed_url))


def _alt_checker_factory_for(settings: Settings) -> Any:
    """The Images tab's alt text checker for these settings, or None when off.

    The check sends the saved image, its text and nearby page text to the
    model, and the Images tab says that stays on this computer. So it runs
    only on a model service on this computer (``_local_login_model_endpoint``:
    the desktop app's private service, or a literal loopback address) and
    never with an Ollama cloud model (tag "cloud" or "...-cloud"), which runs
    on Ollama's servers even through the local daemon.
    """
    from audit.analyzer.ollama_base import is_cloud_model

    model = settings.alt_check_model.strip()
    if settings.desktop:
        if not ai_enabled(settings):
            return None
        # effective_ai_settings put the AI setup's vision model here when
        # there is one; a model the administrator named still comes first.
        model = model or (
            settings.vlm_model.strip() if load_ai_config(settings) is not None else ""
        )
    if not model or is_cloud_model(model):
        return None
    endpoint = _local_login_model_endpoint(settings)
    if endpoint is None:
        return None
    return _AltCheckerFactory(endpoint, model, settings.alt_check_timeout_s)


@dataclass(frozen=True)
class _AltCheckerFactory:
    """Builds the alt text checker for one model service on this computer."""

    endpoint: ModelEndpoint
    model: str
    timeout_s: float

    def open_client(self) -> httpx.AsyncClient:
        """A client that reaches the service: its socket or routes, or the
        loopback address. Never a proxy (trust_env=False): the image and page
        text must not go through another computer."""
        return open_model_http_client(self.endpoint, trust_env=False)

    def __call__(self, client: httpx.AsyncClient) -> Any:
        from audit.analyzer.vlm.alt_check import OllamaAltChecker

        return OllamaAltChecker(
            client,
            model=self.model,
            base_url=self.endpoint.base_url,
            timeout_s=self.timeout_s,
            backend=self.endpoint.backend,
        )


async def _run_local_login_background(
    db_path: Path,
    blob_dir: Path,
    config: CrawlConfig,
    run: _LocalLoginRun,
) -> None:
    """Run a sign-in scan once the person has pressed "I'm signed in, start scan".

    The sign-in window was opened, and kept, by the sign-in registry flow; it
    may have closed since, in which case the session starts from its kept
    copy of the signed-in state.

    Session material exists only inside ``ManualAuthenticationSession``. The
    user-facing report still stores the rendered accessibility evidence in the
    local Axcess database, but never a password, OTP, cookie, authorization
    header, browser profile, or reusable storage-state object.
    """

    conn: sqlite3.Connection | None = None
    # The page fetcher the crawl builds in the signed-in browser, kept to
    # read its tab pool once the scan ends.
    made: list[JsFetcher] = []
    try:
        run.status = "verifying_authentication"
        if not config.browser_headless and not run.session.window_open:
            # A visible browser was chosen (shown, or kept minimized), and the
            # sign-in window closed before the start. Open a visible window restored from the
            # copy of the sign-in kept in memory; the scan runs there. With
            # the setting off, the headless handoff below reads the kept copy
            # itself.
            await run.session.reopen_window()
        # Sign-in almost always ends somewhere other than where it began: an
        # SSO round trip, then a dashboard or landing page. Start the crawl
        # from where the auditor actually is rather than from the pre-login
        # URL, which for a login handoff is frequently the sign-in page
        # itself, re-fetching it produced a scan of the login form. Scope
        # still derives from the configured seed, and run_crawl falls back to
        # that seed when the landing page sits outside it, so a landing page
        # Axcess cannot use costs the crawl nothing.
        config = replace(config, start_url=run.session.enter_scan_mode())
        if config.browser_headless:
            scan_pages = await run.session.switch_to_headless(config.workers)
            run.browser_backgrounded = True
        else:
            # A visible browser, shown or kept minimized, is the original
            # signed-in browser. Its session is never transferred.
            scan_pages = await run.session.prepare_background_scan_pages(config.workers)
            await run.session.discard_manual_auth_page()
            run.browser_backgrounded = False
            if config.browser_minimized:
                await run.session.keep_minimized(scan_pages)
                run.browser_minimized = True

        # The crawl builds the checks, the same ones a public scan gets
        # (``build_page_checks``); this only says how to open pages: in the
        # signed-in browser's tabs. Until 2026-12-04 this function built its
        # own copy of every check, which had drifted from the public scan's
        # (a page waited up to 10 s to go quiet instead of the scan's 2.5 s;
        # a missing axe bundle failed the whole scan).
        def signed_in_fetcher(checks: PageChecks) -> JsFetcher:
            fetcher = run.session.create_shared_js_fetcher(
                shared_pages=scan_pages, **checks.fetcher_kwargs()
            )
            made.append(fetcher)
            return fetcher

        run.status = "scanning"
        image_downloader = (
            run.session.create_authenticated_image_downloader(BlobStore(blob_dir))
            if config.image_extraction_enabled
            else None
        )
        conn = connect(db_path)
        summary = await run_crawl(
            conn,
            config,
            image_downloader=image_downloader,
            signed_in_fetcher=signed_in_fetcher,
            # "Load pages without running scripts": the page code comes
            # through the signed-in browser, never an anonymous request.
            static_fetcher=(
                None if config.js_eager else run.session.create_authenticated_static_fetcher()
            ),
            # The document check's PDFs, through the signed-in browser too.
            file_fetcher=(
                run.session.create_authenticated_file_fetcher()
                if config.linked_files_enabled
                else None
            ),
            # "Sign in to Google for Google files" (2026-11-26): the Google
            # sign-in, a browser of its own, for the document check's Google
            # files only. None without the switch. The crawl closes it.
            google_files=run.google,
        )
        run.status, run.error = _local_login_completion(summary, continued=run.continued)
        # run_crawl historically records an exhausted queue as completed even
        # when every page job failed.  That is useful for general best-effort
        # crawls, but a login handoff with zero captured pages is not a report.
        # Override the row so the UI explains the failure instead of opening a
        # misleading empty report.
        if run.status != summary.status:
            _finish_local_login_scan(db_path, run.scan_id, run.status, run.error)
    except asyncio.CancelledError:
        run.status = "interrupted"
        _finish_local_login_scan(db_path, run.scan_id, "interrupted")
        raise
    except Exception:
        # Do not surface a browser/target exception: it can contain a private
        # URL, response detail, or text from the authenticated application.
        run.status = "failed"
        run.error = (
            "The local login scan could not continue. Check the approved sign-in "
            "origins and make sure Playwright Chromium is installed."
        )
        _finish_local_login_scan(db_path, run.scan_id, "failed", run.error)
        log.warning("web.local_login_scan_failed", scan_id=run.scan_id)
    finally:
        # The Google sign-in, if any, however the scan ended: signed out at
        # Google and its data deleted. First, so nothing below can skip it;
        # the crawl has usually done it already (``close`` runs once and
        # never raises).
        if run.google is not None:
            with contextlib.suppress(Exception):
                await run.google.close()
        if conn is not None:
            conn.close()
        tab_pool = made[0].tab_pool if made else None
        if tab_pool is not None:
            notes = [tab_fallback_note(tab_pool.size)] if tab_pool.fell_back else []
            if tab_pool.ran_out:
                notes.append(TABS_LOST_NOTE)
            if notes:
                _record_scan_note(db_path, run.scan_id, " ".join(notes))
        await run.session.close()


#: The scan note for a sign-in scan that lost its last tab
#: (``audit.crawler.tab_pool``). Its status says that it ended early, not why.
#: Plain words, no page address, and pages, not tabs, as in the note below.
TABS_LOST_NOTE = (
    "Axcess ended this sign-in scan early, because it could not open any more "
    "signed-in pages. This happens when pages crash or stop answering."
)


def tab_fallback_note(tabs: int) -> str:
    """The scan note for a sign-in scan that fell back to one tab.

    Plain words, no page address (the note is shown and exported with the
    report). Says what happened, what Axcess did about it, and the one
    limit a reader needs: pages already done in another tab were each
    checked for a sign-in page when they loaded, not at every moment after.
    """
    # Says pages, not tabs: the form calls the setting "Pages at once
    # (workers)", and the tabs are how that works, not what the person chose.
    return (
        f"Axcess started this sign-in scan working on {tabs} pages at once. "
        "Partway through, the site signed out part of the scan: a page showed a "
        "sign-in page, but the real page when Axcess loaded it again. Axcess "
        "kept the real page and scanned the rest of the site one page at a time, "
        "which is slower. Every page was checked for a sign-in page when it loaded."
    )


def _record_scan_note(db_path: Path, scan_id: int, note: str) -> None:
    """Write Axcess's own note on a scan row. Never raises."""
    try:
        conn = connect(db_path)
        try:
            conn.execute("UPDATE scans SET scan_note = ? WHERE id = ?", (note, scan_id))
        finally:
            conn.close()
    except Exception:
        log.warning("web.scan_note_not_saved", scan_id=scan_id)


def _local_login_completion(
    summary: CrawlSummary, *, continued: bool = False
) -> tuple[str, str | None]:
    """Translate a crawl result into an honest manual-login UI outcome.

    ``continued``: a Continue scan's run, whose report held pages before it.
    It may add none (it only checks documents), and one that met only sign-in
    pages says so without calling the whole report a login form.
    """

    if summary.pages_fetched == 0 and not continued:
        return (
            "failed",
            "Sign-in succeeded, but Axcess could not scan an application page. "
            "Start a new login scan; if it happens again, check the server log.",
        )
    # Every page turned out to be a sign-in wall. The crawl drained its queue
    # and would otherwise report "completed", a scan of a login form filed as
    # an audit of the application, which is worse than an error because the
    # report looks legitimate. It means the session did not reach the crawl,
    # so the pages tell us nothing about the signed-in product.
    if summary.pages_fetched and summary.pages_auth_wall >= summary.pages_fetched:
        redirected = (
            " The request was redirected away from the page it asked for."
            if summary.pages_redirected
            else ""
        )
        if continued:
            return (
                "failed",
                f"Signed in, but every page this run scanned ({summary.pages_fetched}) was a "
                f"sign-in page, so the session did not carry into the scan.{redirected} "
                "The pages saved before this run are still in the report.",
            )
        return (
            "failed",
            f"Signed in, but every page Axcess scanned ({summary.pages_fetched}) was a "
            f"sign-in page, so the session did not carry into the scan.{redirected} "
            "The report would describe a login form, not the application.",
        )
    if summary.status in {"completed", "failed", "interrupted"}:
        return summary.status, None
    return "failed", "The login scan ended before Axcess could finish the report."


def _service_down_reason(settings: Settings) -> str:
    """Why AI checks cannot run: the service in use is not reachable."""
    service = model_service(settings)
    if service == "private":
        return "The private AI service is not running. Start it in Settings → AI features."
    if service == "llama_cpp":
        return "Axcess cannot reach its AI service. Ask the person who set up Axcess."
    return "Ollama is not running on this computer."


def _model_missing_reason(settings: Settings, models: list[str]) -> str:
    """Why AI checks cannot run: the service lacks a model."""
    service = model_service(settings)
    if service == "private":
        return "The AI models are not downloaded. Download them in Settings → AI features."
    if service == "llama_cpp":
        return "The AI service does not have this model: " + ", ".join(models)
    if len(models) == 1:
        return f"Install the local model with: ollama pull {models[0]}"
    return "Missing local model(s): " + ", ".join(models)


def _local_login_model_endpoint(settings: Settings) -> ModelEndpoint | None:
    """The model service for signed-in content, only if it is on this computer.

    A UNIX socket is a file on this computer, so it is local by
    construction; a TCP address must be a literal loopback address.
    """
    endpoint = endpoint_from_settings(settings)
    if endpoint.routes:
        # Windows private service: every route is a launcher port on
        # 127.0.0.1 that accepts only this Axcess process.
        if all(loopback_url(url) for _, url in endpoint.routes):
            return endpoint
        return None
    if endpoint.socket_path:
        return endpoint
    url = loopback_url(endpoint.base_url)
    if url is None:
        return None
    return ModelEndpoint(endpoint.backend, url)


def _finish_local_login_scan(
    db_path: Path, scan_id: int, status: str, reason: str | None = None
) -> None:
    """Finish a local-login row without retaining target/browser diagnostics.

    ``reason`` is one of Axcess's own sentences for why the scan failed
    (``_local_login_completion``, or the fixed text when the browser could
    not continue), never site content, an address or an exception. Saved as
    the scan's ``failure_reason`` so the scan's own page says it, as for any
    scan, now that New scan opens that page as soon as a sign-in scan starts
    (2026-11-26). Until then it lived only in memory, for New scan's
    in-between panel, and was lost when Axcess restarted.
    """

    conn = connect(db_path)
    try:
        # With its page count and pages found, as every scan ends (end_scan).
        end_scan(conn, scan_id, status, reason=reason or None)
    finally:
        conn.close()


def _local_login_capability(request: Request) -> tuple[bool, str | None]:
    """Expose direct login only to a browser connected over loopback."""

    try:
        _require_local_login_request(request, mutation=False)
    except HTTPException:
        return (
            False,
            "Direct login scanning is available only from this Axcess computer.",
        )
    return True, None


def _require_local_login_request(request: Request, *, mutation: bool) -> None:
    """Reject LAN/proxy use of the intentionally certificate-free local flow."""

    client_host = request.client.host if request.client is not None else ""
    host_header = request.headers.get("host", "")
    host_name = authority_hostname(host_header)
    if not (is_loopback_host(client_host) and is_loopback_host(host_name)):
        raise HTTPException(
            status_code=403,
            detail="Direct login scanning is restricted to this Axcess computer.",
        )
    if not mutation:
        return
    origin = request.headers.get("origin", "")
    if not origin and request.scope.get(PROGRAM_SCOPE_KEY):
        # The ``axcess`` command or an agent's, which the gate let in with its
        # key in a header. The check below is against a page on another website:
        # a browser sends such a page's origin, and never lets it add the
        # header that marks a program (``audit.web.access``).
        return
    try:
        parsed_origin = urlsplit(origin)
        origin_host = parsed_origin.hostname or ""
        origin_authority = parsed_origin.netloc.lower()
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Local request origin is invalid.") from exc
    if (
        parsed_origin.scheme not in {"http", "https"}
        or not is_loopback_host(origin_host)
        or origin_authority != host_header.lower()
    ):
        raise HTTPException(
            status_code=403,
            detail="Direct login scanning requires the same local Axcess origin.",
        )


def _scan_progress(
    conn: sqlite3.Connection,
    scan_id: int,
    *,
    page_limit: int | None = None,
    pages_saved: int = 0,
) -> dict[str, Any]:
    """Live, factual snapshot for the Scan -> Progress experience.

    The crawler cannot know its final page total while it is still following
    links, so this deliberately exposes queue/state counts instead of a made-up
    percentage.  ``stage`` is derived from durable work state: it is safe to
    announce to assistive technology and remains truthful after a page reload.

    ``page_limit`` and ``pages_saved`` let a scan that has reached its page
    limit count as preparing its report. The crawler stops taking pages at
    the limit and leaves the rest of the pages it found waiting in the
    queue (report 78: 5 visited, 71 still waiting), so "nothing waiting"
    alone never came true for it.
    """
    jobs = conn.execute(
        "SELECT state, COUNT(*) AS n FROM jobs "
        "WHERE json_extract(payload_json, '$.scan_id') = ? GROUP BY state",
        (scan_id,),
    ).fetchall()
    job_counts = {r["state"]: int(r["n"]) for r in jobs}
    pending = int(job_counts.get("pending", 0))
    leased = int(job_counts.get("leased", 0))
    completed = int(job_counts.get("completed", 0))
    failed = int(job_counts.get("failed", 0))
    discovered = sum(job_counts.values())
    recent = conn.execute(
        "SELECT url_normalized, status_code, render_mode, fetched_at "
        "FROM pages WHERE scan_id = ? ORDER BY id DESC LIMIT 5",
        (scan_id,),
    ).fetchall()
    # Currently-leased jobs: which URLs are in a worker right now. Useful so
    # the UI can show *what* is in flight, not just the count. Scoped to this
    # scan via json_extract on payload_json so cross-scan jobs don't leak.
    #
    # ``CAST(lease_until AS TEXT)`` defeats SQLite's PARSE_DECLTYPES converter:
    # the queue writes ISO-8601 strings via ``_iso(dt)`` (``2026-04-27T16:48:53
    # +00:00``), but the default ``convert_timestamp`` expects space-separated
    # ``YYYY-MM-DD HH:MM:SS`` and raises ``ValueError`` on the ``T`` form. We
    # don't need the parsed datetime, ``_to_iso_string`` will pass the raw
    # string through unchanged. (We can't use the ``[text]`` colname alias
    # trick because schema.py only opens connections with PARSE_DECLTYPES,
    # not PARSE_COLNAMES.)
    in_flight = conn.execute(
        "SELECT json_extract(payload_json, '$.url') AS url, "
        "       json_extract(payload_json, '$.depth') AS depth, "
        "       attempts, "
        "       CAST(lease_until AS TEXT) AS lease_until "
        "FROM jobs WHERE state = 'leased' "
        "AND json_extract(payload_json, '$.scan_id') = ? "
        "ORDER BY id LIMIT 10",
        (scan_id,),
    ).fetchall()
    waiting = conn.execute(
        "SELECT json_extract(payload_json, '$.url') AS url FROM jobs "
        "WHERE state = 'pending' AND json_extract(payload_json, '$.scan_id') = ? "
        "ORDER BY id LIMIT ?",
        (scan_id, _PROGRESS_WAITING_ROWS),
    ).fetchall()
    image_count = conn.execute(
        "SELECT COUNT(DISTINCT pi.image_id) AS n FROM page_images pi "
        "JOIN pages p ON p.id = pi.page_id WHERE p.scan_id = ?",
        (scan_id,),
    ).fetchone()["n"]
    render_counts = conn.execute(
        "SELECT render_mode, COUNT(*) AS n FROM pages WHERE scan_id = ? GROUP BY render_mode",
        (scan_id,),
    ).fetchall()
    rendered_by_mode = {str(r["render_mode"] or "unknown"): int(r["n"]) for r in render_counts}
    timing = conn.execute(
        "SELECT CAST(MAX(0, (julianday('now') - julianday(MIN(fetched_at))) * 86400) "
        "AS INTEGER) AS observed_seconds FROM pages WHERE scan_id = ?",
        (scan_id,),
    ).fetchone()
    observed_seconds = (
        int(timing["observed_seconds"])
        if timing is not None and timing["observed_seconds"] is not None
        else None
    )
    # Whether the scan waits for its site to answer after the connection was
    # lost (audit.crawler.connection). In memory, in the process running the
    # crawl, like the page checks below. The time it waited is left out of
    # the pace the estimate is based on: a scan that waited an hour for its
    # Wi-Fi would otherwise read as taking an hour more per few pages.
    connection = live_progress.connection(scan_id)
    held = connection is not None and bool(connection["waiting"])
    # The same for a scan that waits for a person to pass a bot check in its
    # window (audit.crawler.bot_check_pause).
    bot_check = live_progress.bot_check(scan_id)
    asking = bot_check is not None and bool(bot_check["waiting"])
    for wait in (connection, bot_check):
        if wait is not None and observed_seconds is not None:
            observed_seconds = max(0, observed_seconds - int(wait["waited_seconds"]))

    if discovered == 0:
        stage = "starting"
    elif held:
        stage = "waiting_for_connection"
    elif asking:
        stage = "waiting_for_bot_check"
    elif leased == 0 and (pending == 0 or (page_limit is not None and pages_saved >= page_limit)):
        # The crawl queue is settled, or the page limit is reached, but the
        # scan row is still running. Either the crawl is still reading the
        # site's sitemaps for pages (it goes on past the page limit, so the
        # pages found do not depend on when the limit was reached), or final
        # synthesis and report materialization are the only remaining work.
        stage = (
            "reading_sitemaps" if live_progress.is_reading_sitemaps(scan_id) else "preparing_report"
        )
    else:
        stage = "scanning"
    eta = _estimate_scan_eta(
        stage=stage,
        completed=completed,
        failed=failed,
        pending=pending,
        leased=leased,
        observed_seconds=observed_seconds,
    )
    return {
        "stage": stage,
        "discovered": int(discovered),
        "completed": completed,
        "pending": pending,
        "leased": leased,
        "failed": failed,
        "images_seen": int(image_count),
        "rendered_pages": pages_queries.opened_in_browser(conn, scan_id),
        "static_pages": int(rendered_by_mode.get("static", 0)),
        "eta": eta,
        # Set only while the scan waits for its site: the site's host, when
        # the connection was lost, and how often the scan checks it, so the
        # page's words ("checks every 10 seconds") follow the code.
        "connection": (
            {
                "host": str(connection["host"]),
                "since": str(connection["since"]),
                "check_every_seconds": round(float(connection["check_every_seconds"])),
            }
            if connection is not None and held
            else None
        ),
        # Set only while the scan waits for a person at a bot check: the page
        # that met it, whose check it is, and since when.
        "bot_check": (
            {
                "url": str(bot_check["url"]),
                "service": bot_check["service"],
                "since": str(bot_check["since"]),
            }
            if bot_check is not None and asking
            else None
        ),
        "recent_pages": [
            {
                "url_normalized": r["url_normalized"],
                "status_code": r["status_code"],
                "render_mode": r["render_mode"],
                # sqlite returns this as a datetime under PARSE_DECLTYPES;
                # JSONResponse can't serialize raw datetimes, coerce here.
                "fetched_at": _to_iso_string(r["fetched_at"]),
            }
            for r in recent
        ],
        "in_flight_pages": [
            {
                "url": str(r["url"]) if r["url"] is not None else "",
                "depth": int(r["depth"]) if r["depth"] is not None else 0,
                "attempts": int(r["attempts"] or 0),
                "lease_until": _to_iso_string(r["lease_until"]),
            }
            for r in in_flight
        ],
        "page_checks": _page_checks(
            scan_id,
            checking=[str(r["url"]) for r in in_flight if r["url"] is not None],
            waiting=[str(r["url"]) for r in waiting if r["url"] is not None],
            recent=[str(r["url_normalized"]) for r in recent],
        ),
    }


# Rows in the progress page's pages-by-checks table, per kind of row.
_PROGRESS_CHECKED_ROWS = 10
_PROGRESS_WAITING_ROWS = 5


def _page_checks(
    scan_id: int, *, checking: list[str], waiting: list[str], recent: list[str]
) -> list[dict[str, Any]]:
    """One row per page for the progress table: pages being checked, then
    the latest checked, then the next few waiting.

    ``checks`` maps each check the crawl follows to its state on that page,
    from ``live_progress``. It is empty when the crawl's process has nothing
    for the page (a command-line scan, or a server restarted mid-scan); the
    row then says only what the queue knows, and never claims a check ran.
    """
    tracked = {entry["url"]: entry for entry in live_progress.snapshot(scan_id)}
    rows: list[dict[str, Any]] = []
    for url in checking:
        entry = tracked.get(url)
        checks = entry["checks"] if entry is not None and not entry["finished"] else {}
        rows.append({"url": url, "state": "checking", "checks": checks})
    shown = set(checking)
    finished = [entry for entry in reversed(tracked.values()) if entry["finished"]]
    if finished:
        for entry in finished:
            if entry["url"] in shown:
                continue
            rows.append({"url": entry["url"], "state": "checked", "checks": entry["checks"]})
            if sum(row["state"] == "checked" for row in rows) >= _PROGRESS_CHECKED_ROWS:
                break
    else:
        # The pages table gets a page's row before its last checks run, so
        # a page still being checked can be among the recent ones.
        rows.extend(
            {"url": url, "state": "checked", "checks": {}} for url in recent if url not in shown
        )
    rows.extend({"url": url, "state": "waiting", "checks": {}} for url in waiting)
    return rows


def _estimate_scan_eta(
    *,
    stage: str,
    completed: int,
    failed: int,
    pending: int,
    leased: int,
    observed_seconds: int | None,
) -> dict[str, Any]:
    """Return a conservative ETA range from observed completed-page pace.

    Crawl scope can expand whenever a page reveals more links, so an exact
    completion time would be misleading. The range covers only work currently
    discovered and widens observed pace substantially to account for slower
    pages and final synthesis. Login time is excluded because measurement
    starts at the first stored page.
    """

    if stage in ("waiting_for_connection", "waiting_for_bot_check"):
        # No estimate while nothing moves: the wait lasts as long as the
        # connection is lost, or until a person passes the check, which
        # nothing here can know.
        return {
            "state": "waiting",
            "min_seconds": None,
            "max_seconds": None,
            "based_on_pages": completed,
        }
    if stage == "reading_sitemaps":
        # Sitemaps have no length known in advance, and no page is being
        # checked to time.
        return {
            "state": "sitemaps",
            "min_seconds": None,
            "max_seconds": None,
            "based_on_pages": completed,
        }
    if stage == "preparing_report":
        return {
            "state": "finalizing",
            "min_seconds": 5,
            "max_seconds": 30,
            "based_on_pages": completed,
        }
    remaining = pending + leased
    settled = completed + failed
    if remaining <= 0:
        return {
            "state": "estimating",
            "min_seconds": None,
            "max_seconds": None,
            "based_on_pages": completed,
        }
    if completed < 2 or observed_seconds is None or observed_seconds <= 0:
        return {
            "state": "estimating",
            "min_seconds": None,
            "max_seconds": None,
            "based_on_pages": completed,
        }

    observed_intervals = max(1, completed - 1)
    seconds_per_page = max(0.5, observed_seconds / observed_intervals)
    baseline = remaining * seconds_per_page
    # A deliberately broad interval: newly discovered pages can still extend
    # the run, and axe/Alfa/OCR costs vary with page complexity.
    eta_min = max(5, round(baseline * 0.65))
    eta_max = max(eta_min + 10, round(baseline * 1.75 + 15))
    return {
        "state": "range",
        "min_seconds": eta_min,
        "max_seconds": eta_max,
        "based_on_pages": settled,
    }


def _detect_blocked_scan(
    conn: sqlite3.Connection, scan_id: int, scan: dict[str, Any]
) -> dict[str, Any] | None:
    """Return a warning payload when a completed crawl looks like it was blocked.

    Two heuristics we trust without false-positiving:

      * The seed URL is present in ``pages`` and its ``status_code`` is not 2xx.
        That's the classic "crawler hit a WAF challenge / 403 / login wall"
        pattern, the crawl completed but found no real content.
      * ``page_count == 1`` AND that page is non-2xx.

    Returns ``{'status_code': int | None, 'title': str | None, 'seed_url': str}``
    when a warning should be shown, or ``None`` to render normally.
    """
    page_count = int(scan.get("page_count") or 0)
    if page_count == 0:
        return None
    seed = str(scan["seed_url"])
    row = conn.execute(
        "SELECT * FROM pages WHERE scan_id = ? AND url_normalized = ? LIMIT 1",
        (scan_id, seed),
    ).fetchone()
    if row is None:
        return None
    # Every column there is: a database from before migration 0054 has no
    # ``load_problem`` or ``bot_check``, and its reports still open.
    page = dict(row)
    code = page["status_code"]
    if code is None:
        return None
    if 200 <= int(code) < 300:
        return None
    # Non-2xx seed: show warning. Include the scan in the signal so the UI can
    # suggest re-running with --use-js / "Use real browser" when relevant.
    # A bot check (Cloudflare's "Just a moment...") is named, so the notice
    # can say what stopped the scan and suggest a window on screen
    # (``load_problems``). Older reports stored none.
    bot_check = page.get("load_problem") == "bot_check"
    return {
        "status_code": int(code),
        "title": page["title"],
        "seed_url": seed,
        "page_count": page_count,
        "bot_check": bot_check,
        "bot_check_service": page["bot_check"] if bot_check else None,
    }


def _state_rule_checks(cfg: Mapping[str, Any]) -> str:
    """Which rule check tools Click-Through ran on each page state, in words.

    Alfa checks page states only when it took its snapshots in the
    crawler's own tab (``alfa_capture``); before 2026-11-23 it never did.
    """
    axe = cfg.get("axe_enabled", True) is not False
    alfa = bool(cfg.get("alfa_enabled")) and cfg.get("alfa_capture") == "crawler_tab"
    if axe and alfa:
        return "the rule checks (axe and Alfa)"
    if alfa:
        return "the rule check (Alfa)"
    return "the rule check (axe)"


def _methods_used(scan: dict[str, Any], coverage: dict[str, int]) -> list[dict[str, Any]]:
    """Describe configured methods and the evidence that they actually ran.

    Selection and completion are deliberately separate. A configured local
    model can be unavailable, and a browser-only probe cannot evaluate a page
    that fell back to static HTML. Older reports without durable method
    counters are labeled unknown instead of having coverage inferred from a
    zero-finding result.
    """
    import json as _json

    try:
        cfg = _json.loads(scan.get("config_json") or "{}")
    except (TypeError, ValueError):
        cfg = {}
    axe_ran_counters = int(scan.get("axe_pages_scanned") or 0) > 0
    alfa_ran_counters = int(scan.get("alfa_pages_scanned") or 0) > 0
    interaction_pages = int(scan.get("interaction_pages_probed") or 0)
    interaction_states = int(scan.get("interaction_states_total") or 0)
    forms_pages = int(scan.get("forms_pages_checked") or 0)
    markup_pages = int(scan.get("markup_pages_checked") or 0)
    focus_pages = int(scan.get("focus_pages_checked") or 0)
    motion_pages = int(scan.get("motion_pages_checked") or 0)
    reading_order_pages = int(scan.get("reading_order_pages_checked") or 0)
    # Scans before migration 0058 kept no counts for these two checks, and the
    # hosted sign-in service still keeps none. Unlike the checks below, a count
    # above zero proves nothing here: a report started before that migration and
    # continued after it counts only its later pages.
    focus_visual_counted = (
        int(cfg.get("focus_visual_coverage_version") or 0) >= 1 and "protected_work_spec" not in cfg
    )
    coverage_version = int(cfg.get("method_coverage_version") or 0)
    scan_status = str(scan.get("status") or "")
    page_count = int(scan.get("page_count") or 0)

    def flag(name: str, default: bool = True) -> bool:
        value = cfg.get(name)
        return bool(value) if value is not None else default

    # A scan that reads pages without a browser first still opens some in one, and
    # runs the browser checks on them.
    rendered = flag("js_eager") or coverage["rendered_pages"] > 0
    method_specs = [
        {
            "key": "search",
            "label": "Site search",
            "enabled": bool(cfg.get("search")),
            "checked_count": coverage.get("search_states", 0),
            "total_count": 0,
            "unit": "state",
            "verb": "checked",
            "description": "Runs the searches you set up and checks the results.",
            "caveat": (
                "Other search words can reach other pages, and these searches "
                "can send data to the site."
            ),
        },
        {
            "key": "rendered",
            "label": "Opened in a browser",
            "enabled": rendered or axe_ran_counters,
            "checked_count": coverage["rendered_pages"],
            "total_count": page_count,
            "unit": "page",
            "verb": "rendered",
            "description": "Opens each page in a real browser, so its scripts run.",
            "caveat": "Opening a page is not a pass.",
        },
        {
            "key": "axe",
            "label": (
                f"{CHECK_LABEL['axe']}, WCAG {stored_wcag_version(cfg)} "
                f"Level {cfg.get('axe_level', 'AA')}"
            ),
            "enabled": (flag("axe_enabled") and rendered) or axe_ran_counters,
            "checked_count": int(scan.get("axe_pages_scanned") or 0),
            "total_count": coverage["rendered_pages"],
            "unit": "page",
            "verb": "checked",
            "description": "Tests each page against rules a computer can check.",
            "caveat": "A page with nothing found can still fail WCAG.",
        },
        {
            "key": "alfa",
            "label": CHECK_LABEL["alfa"],
            "enabled": flag("alfa_enabled", default=False) or alfa_ran_counters,
            "checked_count": int(scan.get("alfa_pages_scanned") or 0),
            "total_count": page_count,
            "unit": "page",
            "verb": "checked",
            "description": (
                "Tests specific accessibility conditions with standard rules "
                "(Accessibility Conformance Testing, ACT)."
            ),
            "caveat": (
                "A failed rule is not proof the page fails WCAG, and a person "
                'reviews each "cannot tell".'
            ),
        },
        {
            "key": "markup",
            "label": CHECK_LABEL["markup"],
            # Scans before migration 0038 never ran it and stored no setting.
            "enabled": (flag("markup_checks_enabled", default=False) and rendered)
            or markup_pages > 0,
            "checked_count": markup_pages,
            "total_count": coverage["rendered_pages"],
            "unit": "page",
            "verb": "checked",
            "description": (
                "Reads each page's code for problems the rule check (axe) misses, such as "
                "a field named only by its placeholder text."
            ),
            # One sentence, as every limit in this table.
            "caveat": (
                "It reads each page only as it loads, not after clicking, and a person "
                "checks its guesses about text that looks like a heading."
            ),
        },
        {
            "key": "image",
            "label": CHECK_LABEL["image"],
            # Reading text in images (OCR) is the check. The vision model only
            # adds to it, on images where text was found, so its setting does
            # not decide this: it once did, and a default scan that had read
            # every image said "Not selected".
            "enabled": flag("ocr_enabled") and flag("image_extraction_enabled"),
            "checked_count": coverage["analyzed_images"],
            "total_count": coverage["discovered_images"],
            "unit": "image",
            "verb": "analyzed",
            # A hosted sign-in scan reads images in memory and saves none of
            # them, so there is nothing to count here.
            "coverage_known": "protected_work_spec" not in cfg,
            "description": "Reads text in images and compares it with the alt text.",
            "caveat": "A person confirms each result.",
        },
        {
            "key": "semantic",
            "label": CHECK_LABEL["semantic"],
            "enabled": flag("semantic_enabled"),
            "checked_count": int(scan.get("semantic_pages_analyzed") or 0),
            "total_count": page_count,
            "unit": "page",
            "verb": "reviewed",
            "coverage_known": coverage_version >= 1,
            "description": (
                "A local AI reads link purpose, headings, labels, and instructions in context."
            ),
            "caveat": "A person confirms each result before it counts.",
        },
        {
            "key": "keyboard",
            "label": CHECK_LABEL["keyboard"],
            # Pre-flip scans never ran it (old default False).
            "enabled": flag("keyboard_probe_enabled", default=False) and rendered,
            "checked_count": int(scan.get("keyboard_pages_probed") or 0),
            "total_count": coverage["rendered_pages"],
            "unit": "page",
            "verb": "checked",
            "coverage_known": coverage_version >= 1,
            "description": "Presses Tab, Shift+Tab and Escape to find places focus gets stuck.",
            "caveat": "It does not replace a full keyboard test by a person.",
        },
        {
            "key": "focus",
            "label": CHECK_LABEL["focus"],
            # Its setting is stored since the check exists: absent, it never ran.
            "enabled": (flag("focus_checks_enabled", default=False) and rendered)
            or focus_pages > 0,
            "checked_count": focus_pages,
            "total_count": coverage["rendered_pages"],
            "unit": "page",
            "verb": "checked",
            "coverage_known": focus_visual_counted,
            "description": (
                "Moves keyboard focus through each page to find controls that a sticky header "
                "or footer hides, and controls that change the Tab order."
            ),
            "caveat": (
                f"It tries up to {MAX_FOCUSABLE} controls on a page, and does not check for a "
                "focus outline, the box that shows where the keyboard is."
            ),
        },
        {
            "key": "responsive",
            "label": CHECK_LABEL["responsive"],
            "enabled": flag("responsive_checks_enabled", default=False) and rendered,
            "checked_count": int(scan.get("responsive_pages_probed") or 0),
            "total_count": coverage["rendered_pages"],
            "unit": "page",
            "verb": "checked",
            "coverage_known": coverage_version >= 1,
            "description": (
                "Checks narrow screens, 200% text, and wider text spacing for cut-off content."
            ),
            "caveat": "A person confirms whether cut-off content is a barrier.",
        },
        {
            "key": "visual",
            "label": CHECK_LABEL["visual"],
            # As for the focus check: absent, it never ran.
            "enabled": (flag("visual_checks_enabled", default=False) and rendered)
            or motion_pages > 0,
            "checked_count": motion_pages,
            "total_count": coverage["rendered_pages"],
            "unit": "page",
            "verb": "checked",
            "coverage_known": focus_visual_counted,
            "description": (
                "Finds video that plays by itself and scrolling text (marquee), and, with the "
                "vision model, compares the reading order on screen with the page code."
            ),
            "caveat": (
                "It does not look for flashing, which can cause seizures, and misses other "
                "movement, such as a carousel."
            ),
        },
        {
            "key": "interaction",
            "label": CLICK_THROUGH,
            "enabled": flag("interaction_checks_enabled", default=False) or interaction_pages > 0,
            "checked_count": interaction_pages,
            "total_count": coverage["rendered_pages"],
            "unit": "page",
            "verb": "checked",
            # Migrated older reports have zero-filled counters. Positive
            # counters prove work; a version marker makes a new zero honest.
            "coverage_known": interaction_pages > 0
            or int(cfg.get("interaction_coverage_version") or 0) >= 1,
            "description": (
                "Opens menus, tabs and dialogs, then runs "
                f"{_state_rule_checks(cfg)} on each {CLICK_THROUGH_STATE}."
                + (
                    " This scan let the buttons it pressed send anything, to reach pages "
                    "that open only that way."
                    if flag("interaction_sends", default=False)
                    else ""
                )
            ),
            # One sentence, as every limit in the report's "What was checked"
            # table; the website's card for this check has the rest (safety
            # blocks, custom controls). A dialog that would not close is also
            # named in the result when it happens.
            "caveat": (
                "It skips risky actions such as payments, may not use every control it "
                "finds, and stops a page when a dialog would not close."
                if int(cfg.get("interaction_safety_version") or 0) >= 1
                else "It skips risky actions and may not reach every control."
            ),
        },
        {
            "key": "forms",
            "label": CHECK_LABEL["forms"],
            # Off unless the scan turned it on (New scan does, by default, for
            # public websites); never in a sign-in scan.
            "enabled": flag("form_error_checks_enabled", default=False) and rendered,
            "checked_count": forms_pages,
            "total_count": coverage["rendered_pages"],
            "unit": "page",
            "verb": "checked",
            # Scans before migration 0036 kept no counts: their zero says
            # nothing, so they say coverage was not recorded.
            "coverage_known": forms_pages > 0
            or int(cfg.get("form_check_coverage_version") or 0) >= 1,
            "description": (
                "Presses each form's submit button once, with nothing typed, and checks "
                "that the form says in words what is wrong."
                + (
                    " This scan let it send a form to the site when every field was "
                    "empty, and check the page the site sent back."
                    if flag("form_send_empty_forms", default=False)
                    else ""
                )
            ),
            # One sentence, as every limit in this table. Which forms it never
            # presses is the safety rule (analyzer/forms/base.skip_reason).
            "caveat": (
                "It never presses sign-in, payment, search or delete forms, checks only "
                "the first step of a form, and a person confirms each result."
            ),
        },
        {
            # Counted from the list the Documents tab shows, so the two agree.
            "key": "documents",
            "label": "Document check",
            # Scans before migration 0039 never ran it and stored no setting. The
            # hosted sign-in service stores the setting, and never runs it.
            "enabled": scan_recorded_linked_files(scan.get("config_json"))
            and "protected_work_spec" not in cfg,
            "checked_count": coverage.get("documents_checked", 0),
            "total_count": coverage.get("documents", 0),
            "unit": "document",
            "verb": "checked",
            "description": (
                "Lists the PDF, Word, Excel and other files the pages link to, and checks PDF, "
                "Word (.docx) and PowerPoint (.pptx) files, Google Docs and Slides."
            ),
            "caveat": (
                "A person must still check each document's reading order, image descriptions "
                "(alt text) and table headers."
            ),
        },
    ]

    for method in method_specs:
        method.setdefault("coverage_known", True)
        method.update(_method_result(method, coverage, scan_status=scan_status))
        if method["key"] == "interaction" and interaction_pages > 0:
            method["result"] = "; ".join(
                [str(method["result"]), *_interaction_clauses(interaction_states, coverage)]
            )
        elif method["key"] == "interaction" and method["state"] == "not_run":
            method["result"] = "Selected, but no page checks were recorded"
        elif method["state"] == "coverage_unknown" and "protected_work_spec" in cfg:
            did = "images it read" if method["key"] == "image" else "pages it checked"
            method["result"] = f"This kind of scan does not record which {did}"
        elif method["key"] == "visual" and method["coverage_known"]:
            method.update(
                _with_reading_order(method, reading_order_pages, vision_model=flag("vlm_enabled"))
            )
        elif method["key"] == "documents" and method["enabled"] and method["checked_count"]:
            clear = coverage.get("documents_with_clear_problems", 0)
            found = (
                f"clear accessibility problems found in {clear}"
                if clear
                else "no clear accessibility problems found"
            )
            method["result"] = f"{method['result']}; {found}"
        elif method["key"] == "forms" and forms_pages > 0:
            method["result"] = "; ".join([str(method["result"]), *_form_clauses(scan)])
        elif (
            method["key"] == "search" and method["enabled"] and coverage.get("search_attention", 0)
        ):
            method["state"] = "partial" if coverage.get("search_states", 0) else "not_run"
            method["result"] = (
                f"{coverage.get('search_states', 0)} result states checked; "
                "search stopped early or found no results. Check the search settings and limits."
            )
    return method_specs


def _form_clauses(scan: dict[str, Any]) -> list[str]:
    """What the form error check did with the forms it found, in counts.

    "2 pages checked" holds for a page whose every form was skipped as a
    sign-in form, and for one whose every form was pressed. These clauses
    separate the two, each from a recorded count (migration 0036).
    """

    def plural(count: int, unit: str) -> str:
        return f"{count} {unit}" if count == 1 else f"{count} {unit}s"

    pressed = int(scan.get("forms_pressed") or 0)
    skipped = int(scan.get("forms_skipped") or 0)
    not_checked = int(scan.get("forms_not_checked") or 0)
    clauses = [f"{plural(pressed, 'form')} pressed"]
    if skipped:
        clauses.append(
            f"{plural(skipped, 'form')} not pressed, such as sign-in, payment or search forms"
        )
    if not_checked:
        one = not_checked == 1
        clauses.append(
            f"{plural(not_checked, 'form')} tried to send {'itself' if one else 'themselves'}, "
            f"so Axcess could not judge {'it' if one else 'them'}"
        )
    return clauses


def _with_reading_order(
    method: dict[str, Any], compared: int, *, vision_model: bool
) -> dict[str, str]:
    """The Motion and reading-order check's state and result, both its parts said.

    ``method`` counts the pages whose motion was checked. The reading order has
    its own count (migration 0058): the model can be off, or fail on a page
    whose motion was checked, and "3 pages checked" alone would claim both.
    """
    state, result = str(method["state"]), str(method["result"])
    if not int(method["checked_count"]) + compared:
        return {"state": state, "result": result}
    if not vision_model:
        off = "reading order not compared, because the vision model was off"
        return {"state": state, "result": f"{result}; {off}"}
    if not int(method["checked_count"]):
        state = "running" if state == "waiting" else "partial"
        result = "0 pages checked for motion"
    elif state == "checked" and compared < int(method["checked_count"]):
        state = "partial"
    pages = "1 page" if compared == 1 else f"{compared} pages"
    return {"state": state, "result": f"{result}; reading order compared on {pages}"}


def _interaction_clauses(states: int, coverage: dict[str, int]) -> list[str]:
    """Say what the control sweep reached, and what it did not.

    "2 pages checked" is true of a page whose every control was refused and
    of one swept to exhaustion. These clauses are what separates them, so
    each is emitted only from a recorded count: an older scan with no
    ledger rows simply says less rather than claiming a zero.
    """

    def plural(count: int, unit: str) -> str:
        return f"{count} {unit}" if count == 1 else f"{count} {unit}s"

    clauses = [click_through_states(states)]
    controls = coverage.get("interaction_controls", 0)
    if controls:
        operated = coverage.get("interaction_operated", 0)
        clauses.append(f"{operated} of {plural(controls, 'control')} operated")
    blocked = coverage.get("interaction_blocked", 0)
    if blocked:
        clauses.append(f"{plural(blocked, 'control')} skipped as unsafe")
    stuck = coverage.get("interaction_dialogs_stuck", 0)
    if stuck:
        # Named separately from the other bounds because it is the only one
        # that is also a defect worth chasing rather than a budget we chose.
        clauses.append(f"{plural(stuck, 'dialog')} would not close, stopping those pages early")
    limited = coverage.get("interaction_limited_pages", 0)
    if limited:
        clauses.append(f"exploration limits reached on {plural(limited, 'page')}")
    return clauses


def _method_result(
    method: dict[str, Any], coverage: dict[str, int], *, scan_status: str
) -> dict[str, str]:
    """Return an honest, plain-language state and count label for one method."""

    if not method["enabled"]:
        return {"state": "not_selected", "result": "Not selected"}
    if not method["coverage_known"]:
        return {
            "state": "coverage_unknown",
            "result": "Coverage not recorded for this older scan",
        }

    checked = int(method["checked_count"] or 0)
    total = int(method["total_count"] or 0)
    unit = str(method["unit"])
    verb = str(method["verb"])
    plural = unit if checked == 1 else f"{unit}s"

    if scan_status == "running":
        if checked == 0:
            return {"state": "waiting", "result": "Selected; waiting to run"}
        return {"state": "running", "result": f"{checked} {plural} {verb} so far"}

    if method["key"] == "image" and total == 0:
        return {"state": "checked", "result": "No images found to analyze"}
    # The document check reads the links of every page that opened, so it ran when
    # none of them leads to a document.
    documents = method["key"] == "documents"
    if documents and total == 0 and coverage.get("opened_pages"):
        return {"state": "checked", "result": "No documents found to check"}
    # A check can run and finish nothing: it could check no document it listed,
    # or found hidden focus and then ran out of time, on every page. That reads
    # "0 of 6 documents checked", not "Did not run".
    unfinished = documents or (method["key"] == "focus" and coverage.get("focus_found"))
    if checked == 0 and not (unfinished and total):
        return {
            "state": "not_run",
            "result": f"Selected, but no completed {verb} work recorded",
        }
    if total > checked:
        total_plural = unit if total == 1 else f"{unit}s"
        return {
            "state": "partial",
            "result": f"{checked} of {total} {total_plural} {verb}",
        }
    return {"state": "checked", "result": f"{checked} {plural} {verb}"}


def _scan_method_coverage(conn: sqlite3.Connection, scan_id: int) -> dict[str, int]:
    """Return scan-scoped, non-inferred counts used by the method ledger."""

    images = conn.execute(
        "SELECT COUNT(DISTINCT pi.image_id) AS discovered, "
        "COUNT(DISTINCT CASE WHEN a.id IS NOT NULL THEN pi.image_id END) AS analyzed "
        "FROM page_images pi "
        "JOIN pages p ON p.id = pi.page_id "
        "LEFT JOIN analyses a ON a.image_id = pi.image_id "
        "WHERE p.scan_id = ?",
        (scan_id,),
    ).fetchone()
    focus_found = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM page_a11y_findings WHERE scan_id = ? AND pipeline = 'focus')",
        (scan_id,),
    ).fetchone()[0]
    documents = LinkedFileCounts()
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='linked_files'"
    ).fetchone():
        documents = document_counts(conn, scan_id)
    # The pages whose links were read: the site sent the page, not an error.
    opened_pages = conn.execute(
        "SELECT COUNT(*) FROM pages WHERE scan_id = ? AND status_code BETWEEN 200 AND 299",
        (scan_id,),
    ).fetchone()[0]
    search_states = 0
    search_attention = 0
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='scan_search_runs'"
    ).fetchone():
        search_row = conn.execute(
            "SELECT SUM(states), SUM(CASE WHEN status != 'completed' THEN 1 ELSE 0 END) "
            "FROM scan_search_runs WHERE scan_id = ?",
            (scan_id,),
        ).fetchone()
        search_states, search_attention = int(search_row[0] or 0), int(search_row[1] or 0)
    # Interaction ledger. Absent for scans written before the table existed;
    # the caller distinguishes "no controls found" from "not recorded" using
    # the config's coverage version rather than reading zero as a fact.
    interaction = {
        "controls": 0,
        "operated": 0,
        "blocked": 0,
        "limited_pages": 0,
        "dialogs_stuck": 0,
    }
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='scan_interaction_runs'"
    ).fetchone():
        row = conn.execute(
            "SELECT SUM(controls_found), SUM(controls_operated), SUM(blocked_controls), "
            "SUM(CASE WHEN limits != '' THEN 1 ELSE 0 END), SUM(dialogs_stuck) "
            "FROM scan_interaction_runs WHERE scan_id = ?",
            (scan_id,),
        ).fetchone()
        interaction = {
            "controls": int(row[0] or 0),
            "operated": int(row[1] or 0),
            "blocked": int(row[2] or 0),
            "limited_pages": int(row[3] or 0),
            "dialogs_stuck": int(row[4] or 0),
        }
    return {
        "search_states": search_states,
        "search_attention": search_attention,
        "focus_found": int(focus_found),
        "documents": documents.total,
        "documents_checked": documents.mostly_sure + documents.not_sure,
        "documents_with_clear_problems": documents.mostly_sure,
        "opened_pages": int(opened_pages),
        "interaction_controls": interaction["controls"],
        "interaction_operated": interaction["operated"],
        "interaction_blocked": interaction["blocked"],
        "interaction_limited_pages": interaction["limited_pages"],
        "interaction_dialogs_stuck": interaction["dialogs_stuck"],
        "pages": _saved_page_count(conn, scan_id),
        "rendered_pages": pages_queries.opened_in_browser(conn, scan_id),
        "discovered_images": int(images["discovered"] or 0),
        "analyzed_images": int(images["analyzed"] or 0),
    }


def _split_csv(value: str) -> list[str]:
    """Comma-separated query param to a clean list. Empty string → []."""
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def _saved_page_count(conn: sqlite3.Connection, scan_id: int) -> int:
    """How many pages this scan has saved so far, counted from ``pages``."""
    row = conn.execute("SELECT COUNT(*) AS n FROM pages WHERE scan_id = ?", (scan_id,)).fetchone()
    return int(row["n"]) if row is not None else 0


def _is_ended_report(scan: dict[str, Any]) -> bool:
    """Whether this scan is a report, not a live crawl.

    A report is a completed scan or one that ended with saved pages, however
    it ended (the rule since 2026-11-14, ``sites.group_scans``). A running
    scan is still adding pages and images.
    """
    ended = scan["status"] != "running"
    return scan["status"] == "completed" or (ended and int(scan.get("page_count") or 0) > 0)


def _require_ended_report(scan: dict[str, Any]) -> None:
    """Guard the Images tab's alt checks and ZIP, and the Pages visited CSV:
    a report, not a live crawl, so a running scan is refused until it ends.
    """
    if not _is_ended_report(scan):
        raise HTTPException(
            status_code=409,
            detail="This works once the scan has ended and saved pages.",
        )


def _load_scan_or_404(conn: sqlite3.Connection, scan_id: int) -> dict[str, Any]:
    # ``SELECT *`` keeps public report browsing compatible while a newly added
    # optional coverage column is being migrated. Accessors below use ``get``
    # and label missing coverage as unknown rather than failing the report.
    row = conn.execute("SELECT * FROM scans WHERE id = ?", (scan_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    return dict(row)


def _severity_breakdown(conn: sqlite3.Connection, scan_id: int) -> dict[str, int]:
    rows = conn.execute(
        "SELECT severity, COUNT(*) AS n FROM findings WHERE scan_id = ? GROUP BY severity",
        (scan_id,),
    ).fetchall()
    return {r["severity"]: int(r["n"]) for r in rows}


def _query_findings(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    filters: dict[str, str],
    page: int,
    size: int,
) -> tuple[list[dict[str, Any]], int]:
    clauses = ["f.scan_id = ?"]
    params: list[Any] = [scan_id]
    if filters["severity"]:
        clauses.append("f.severity = ?")
        params.append(filters["severity"])
    if filters["status"]:
        clauses.append("f.status = ?")
        params.append(filters["status"])
    if filters["classification"]:
        clauses.append("a.vlm_classification = ?")
        params.append(filters["classification"])
    if filters["q"]:
        # The addresses and alt texts the image has on this report's own pages.
        # The image can be in other reports too, with others.
        clauses.append(
            f"""(a.ocr_text LIKE ? OR EXISTS (
                SELECT 1
                  FROM page_images pi
                  JOIN pages p ON p.id = pi.page_id
                 WHERE pi.image_id = i.id AND p.scan_id = f.scan_id
                   AND ({address_sql(conn)} LIKE ? OR pi.alt_text LIKE ?)
            ))"""  # noqa: S608, a fixed string
        )
        like = f"%{filters['q']}%"
        params.extend([like, like, like])
    where = " AND ".join(clauses)

    count_sql = f"""
        SELECT COUNT(DISTINCT f.id) AS n
          FROM findings f
          JOIN images i ON i.id = f.image_id
          LEFT JOIN analyses a ON a.image_id = i.id
         WHERE {where}
    """  # noqa: S608  # `where` built from a closed enum list, not user input
    total = int(conn.execute(count_sql, params).fetchone()["n"])
    offset = (page - 1) * size
    list_sql = f"""
        SELECT DISTINCT f.id, f.severity, f.priority_score, f.status,
               a.vlm_classification, a.ocr_text,
               i.id AS image_id,
               i.src_url_canonical, i.content_hash, i.has_svg_text, i.mime,
               i.width, i.height
          FROM findings f
          JOIN images i ON i.id = f.image_id
          LEFT JOIN analyses a ON a.image_id = i.id
         WHERE {where}
         ORDER BY f.priority_score DESC, f.id ASC
         LIMIT ? OFFSET ?
    """  # noqa: S608
    rows = conn.execute(list_sql, [*params, size, offset]).fetchall()
    samples = _sample_occurrences(
        conn, scan_id=scan_id, image_ids=[int(r["image_id"]) for r in rows]
    )
    findings: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        # Sample occurrence for scannable context on the card. The address
        # shown is the image's address there.
        sample = samples.get(int(r["image_id"]))
        if sample:
            item["src_url_canonical"] = sample["image_url"]
        item["src_url_short"] = _short_url(item["src_url_canonical"])
        item["alt_adequacy"] = None
        item["sample_alt"] = sample["alt_text"] if sample else None
        item["sample_page"] = sample["page_url"] if sample else None
        findings.append(item)
    return findings, total


def _sample_occurrences(
    conn: sqlite3.Connection, *, scan_id: int, image_ids: list[int]
) -> dict[int, dict[str, Any]]:
    """One representative occurrence per image: above the fold, then earliest.

    Replaces a pair of per-row queries. The findings list returns up to 500
    rows, and each one used to cost a lookup of the image id from its
    content hash plus a lookup of the occurrence itself, so a single page of
    results could issue a thousand extra statements. The image id is on the
    row already, from the join the list query performs.
    """
    if not image_ids:
        return {}
    unique_ids = list(dict.fromkeys(image_ids))
    out: dict[int, dict[str, Any]] = {}
    chunk_size = 900  # stay under SQLite's bound-parameter limit
    for start in range(0, len(unique_ids), chunk_size):
        chunk = unique_ids[start : start + chunk_size]
        placeholders = ",".join("?" * len(chunk))
        rows = conn.execute(
            f"""
            SELECT image_id, alt_text, page_url, image_url FROM (
                SELECT pi.image_id, pi.alt_text, p.url_normalized AS page_url,
                       {address_sql(conn)} AS image_url,
                       ROW_NUMBER() OVER (
                           PARTITION BY pi.image_id
                           ORDER BY pi.above_fold DESC, pi.position ASC, pi.id ASC
                       ) AS rank
                  FROM page_images pi
                  JOIN pages p ON p.id = pi.page_id
                  JOIN images i ON i.id = pi.image_id
                 WHERE pi.image_id IN ({placeholders}) AND p.scan_id = ?
            ) WHERE rank = 1
            """,  # noqa: S608, placeholders are bound parameters, not values
            (*chunk, scan_id),
        ).fetchall()
        for row in rows:
            out[int(row["image_id"])] = {
                "alt_text": row["alt_text"],
                "page_url": row["page_url"],
                "image_url": row["image_url"],
            }
    return out


def _pagination(*, page: int, size: int, total: int, filters: dict[str, str]) -> dict[str, Any]:
    total_pages = max(1, math.ceil(total / size))
    base = {k: v for k, v in filters.items() if v}
    prev_qs = urlencode({**base, "page": max(1, page - 1)})
    next_qs = urlencode({**base, "page": min(total_pages, page + 1)})
    return {
        "page": page,
        "total_pages": total_pages,
        "total": total,
        "prev_qs": prev_qs,
        "next_qs": next_qs,
    }


def _short_url(url: str | None) -> str:
    if not url:
        return "n/a"
    if url.startswith("inline-svg://"):
        return "(inline svg)"
    match = re.match(r"^https?://[^/]+(/.*)?$", url)
    if match:
        return match.group(1) or "/"
    return url


# `uvicorn audit.web.server:app` and `from audit.web.server import app` resolve
# the application lazily (PEP 562): the first access builds and caches it. An
# eager module-level `create_app()` meant that merely importing this module --
# pytest collection, `desktop_server --verify-runtime`, an ad-hoc script --
# opened the configured database, swept its running scans to "interrupted",
# and purged expired protected data.
_APP_LOCK = threading.Lock()

if TYPE_CHECKING:
    app: FastAPI
else:

    def __getattr__(name: str) -> FastAPI:
        if name != "app":
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        with _APP_LOCK:
            built = globals().get("app")
            if built is None:
                try:
                    built = create_app()
                except AttributeError as exc:
                    # getattr-based loaders (uvicorn's import_from_string,
                    # `from ... import app`) would report an AttributeError
                    # raised inside create_app as a missing attribute and drop
                    # the real cause.
                    raise RuntimeError("audit.web.server.create_app() failed") from exc
                globals()["app"] = built
            return built
