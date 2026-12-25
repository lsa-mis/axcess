"""Top-level crawl orchestration.

Seed URL → queue → workers → fetch → record page → enqueue in-scope links.
Resumability comes from the SQLite-backed queue: an interrupted crawl leaves
pending jobs behind, and a re-run under the same seed URL reuses the scan row
and drains what's left.

Phase 1 only records pages; image extraction arrives in Phase 2.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import gzip
import json
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from functools import wraps
from typing import Any, Concatenate, ParamSpec, TypeVar
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
import structlog

from audit import check_log
from audit.ai.model_client import Backend, ModelEndpoint, open_model_http_client
from audit.analyzer.alfa import (
    AlfaFinding,
    chromium_executable_path,
)
from audit.analyzer.alfa import availability as alfa_availability
from audit.analyzer.alfa_states import AlfaPageOutcome
from audit.analyzer.alfa_states import settle as settle_alfa
from audit.analyzer.alfa_worker import AlfaWorker
from audit.analyzer.axe import AxeAnalyzer, AxeViolation, bundled_axe_version
from audit.analyzer.axe import Level as AxeLevel
from audit.analyzer.focus import FocusFinding, FocusProbe
from audit.analyzer.forms import ErrorIdentificationProbe, FormFinding
from audit.analyzer.interaction import (
    DEFAULT_BLOCKED_LABELS,
    InteractionProbe,
    RevealedViolation,
    StateCapture,
)
from audit.analyzer.keyboard import KeyboardProbe, KeyboardTrap
from audit.analyzer.markup import MarkupFinding, MarkupProbe
from audit.analyzer.ocr.pool import OcrPool
from audit.analyzer.responsive import ResponsiveFinding, ResponsiveProbe
from audit.analyzer.state_checks import StateFinding
from audit.analyzer.visual import VisualFinding, VisualProbe
from audit.analyzer.vlm.base import VlmProvider
from audit.analyzer.vlm.ollama import OllamaProvider
from audit.analyzer.vlm.vision import OllamaVisionProvider
from audit.blob_store import BlobStore
from audit.config import get_settings
from audit.crawler import live_progress, load_problems, url_policy
from audit.crawler.bot_check_pause import BotCheckPause
from audit.crawler.connection import ConnectionLostError, ConnectionWatch
from audit.crawler.fetcher import FetchError, FetchResult, PageFetcher, StaticFetcher
from audit.crawler.js_fetcher import JsFetcher
from audit.crawler.links import discover_links
from audit.crawler.load_problems import TryPageAgain
from audit.crawler.rate_limit import HostLimiter
from audit.crawler.render_detect import (
    BotCheckService,
    is_challenge_response,
    is_js_only,
)
from audit.crawler.robots import RobotsChecker
from audit.crawler.search import SearchConfig, SearchExplorer, search_url_allowed
from audit.crawler.sitemap import (
    FolderQueue,
    SitemapHints,
    SitemapPlace,
    SitemapReader,
    sitemap_hints,
)
from audit.crawler.start_sign_in import StartSignIn, split_start_address, strip_userinfo
from audit.crawler.stuck_page import PageGivenUpError, TabClosedError
from audit.crawler.style_snapshot import SheetRef, StoredStyles, StyleSnapshot
from audit.crawler.url_policy import (
    HostScope,
    SubdomainRule,
    stored_host_pattern,
    stored_subdomain_rule,
)
from audit.db import crawl_coverage, queue, repo, scan_runs, sitemap_places
from audit.db.reports import end_scan
from audit.db.schema import write_batch
from audit.extractor.downloader import (
    ImageDownloader,
    ImageDownloaderProtocol,
    OncePerScanDownloader,
    RetryingImageDownloader,
)
from audit.extractor.pipeline import OcrConfig, PageExtractionResult, VlmConfig, process_page
from audit.html_tree import HTMLParser, as_text
from audit.labels import CLICK_THROUGH, CLICK_THROUGH_STATES
from audit.linked_files.fetch import FileFetcher
from audit.linked_files.google import download_with_button
from audit.linked_files.tracker import DEFAULT_MAX_DOWNLOADS, GoogleFiles, LinkedFileTracker
from audit.logging import get_logger, shown_line
from audit.protected.egress import (
    ScanAddressRule,
    hide_secrets,
    may_hold_secret,
    without_secrets,
)
from audit.synthesizer.findings import synthesize_findings
from audit.wcag_version import (
    DEFAULT_WCAG_VERSION,
    WCAG_VERSIONS,
    WcagVersion,
    is_wcag_version,
    stored_wcag_version,
)

log = get_logger(__name__)

JOB_KIND = "fetch"
# Longest a wording-check request to the private llama.cpp service may
# take: the same 5 minutes as a fix suggestion (Settings.suggestion_timeout_s).
PRIVATE_AI_TIMEOUT_S = 300.0


@dataclass(frozen=True)
class CrawlConfig:
    seed_url: str
    # Where the crawl *begins*, when that differs from what defines its scope.
    #
    # ``seed_url`` does two jobs: it anchors the scope, and it is the first URL
    # fetched. Manual sign-in splits those apart. An auditor points a scan at
    # an application, signs in through an identity provider, and lands
    # somewhere else entirely, a dashboard, a course page, a post-SSO
    # redirect. The crawl should carry on from where they actually are, but
    # the scope they asked for must not move under them: adopting the landing
    # URL as the seed would re-derive scope from its path and silently narrow
    # the scan (seed ``/courses/123`` + landing ``/courses/123/modules`` would
    # confine the whole crawl to ``/modules/``).
    #
    # So scope always comes from ``seed_url``; only the entry point moves.
    # ``None`` means "start at the seed", which is every unauthenticated crawl.
    start_url: str | None = None
    # ``None`` is no page limit: the crawl ends when it runs out of in-scope
    # pages within ``max_depth`` (New scan's "Scan every page it finds").
    max_pages: int | None = 500
    # False for a Continue scan run that only checks the documents the
    # report missed (audit.web.continuing): no page is queued or visited,
    # the sitemap is not read, and the counts of pages not visited stay as
    # the last run that visited pages left them. Not stored on the scan:
    # it describes one run, and scan_runs records it (max_pages 0).
    visit_pages: bool = True
    max_depth: int = 10
    # Read the site's sitemaps: the ones robots.txt names, then every name in
    # ``sitemap.SITEMAP_NAMES`` in the scan's folder, each folder above it
    # and the root, and, while the crawl runs, where its pages point (a
    # sitemap file a page names, a folder a page names as its site's home)
    # and, last, a few folders found pages are in (``audit.crawler.sitemap``:
    # a sitemap can be in any folder). A page that nothing links to is
    # otherwise invisible to the crawl. Links come first and the sitemap fills in: the sitemap's
    # addresses are recorded when read, and the ones no link reached are
    # queued only when the links run out, in the order the sitemaps list
    # them, counting toward ``max_pages`` like any other page. The pages
    # past the page limit stay "found, not visited" for Continue scan: the
    # developer chose not to visit them past the limit (2026-12-19). The
    # sitemap search itself goes on past the limit, reading sitemaps only,
    # so the pages found do not depend on when the limit was reached
    # (_read_folder_sitemaps).
    # The coverage ticket first queued
    # them right after the starting address; a sitemap longer than the page
    # limit then filled it, and pages found only by links were never visited,
    # so the developer changed the order (2026-11-30). Ignored by a
    # browser-only (signed-in) scan, which makes no anonymous HTTP requests.
    read_sitemaps: bool = True
    allow_subdomains: bool = False
    # Which hosts ``allow_subdomains`` reaches (``url_policy.SubdomainRule``):
    # the start host and the hosts under it. Stored in ``config_json``; a
    # stored scan without it followed the whole registrable domain, and a
    # crawl that takes over an existing row keeps that row's rule, as it
    # keeps its WCAG version.
    subdomain_rule: SubdomainRule = "start_host"
    # A start address with wildcards (``url_policy.AddressPattern``), such as
    # ``*bus.umich.edu``: every host it matches is in scope too. Fixed when
    # the scan starts, like the subdomain rule, and stored in
    # ``config_json``. None for a plain address.
    host_pattern: str | None = None
    rps: float = 2.0
    ignore_robots: bool = False
    # Never fetch a URL containing one of these, case-insensitively. Ported
    # from a11y-crawler, defaults included: an authenticated crawl that
    # follows a "Sign out" link ends its own session, and every page after
    # that is the login screen. The scan still reports as completed, so the
    # failure is silent, which is exactly how it presents in a report.
    blocked_url_patterns: tuple[str, ...] = url_policy.DEFAULT_BLOCKED_URL_PATTERNS
    # Operator-supplied "never visit these" URLs or subtrees. Distinct from
    # the patterns above: entries match exactly, as a path prefix, or as a
    # prefix plus query string.
    excluded_scopes: tuple[str, ...] = ()
    concurrency_per_host: int = 2
    workers: int = 4
    user_agent: str = "axcess/0.1 (+local accessibility audit)"
    # The name robots.txt rules are matched against. None means
    # ``user_agent``. Set to Axcess's own name when the scan sends a
    # browser's name instead (``audit.crawler.user_agent``), so choosing
    # "Chrome" never changes which robots.txt rules apply.
    robots_user_agent: str | None = None
    # Which entry of New scan's browser-name list was chosen; None when the
    # scan kept Axcess's own name or was not started from that form.
    user_agent_choice: str | None = None
    request_timeout_s: float = 30.0
    # OCR, disable with ``ocr_enabled=False`` or by passing ``--skip-ocr`` on the CLI.
    ocr_enabled: bool = True
    ocr_language: str = "eng"
    # OCR reads as many images at once as the scan has workers (``workers``),
    # like every check but the local AI ones (the developer's rule,
    # 2026-11-30). True reads them in this process instead, one at a time,
    # for tests that need the same result every run.
    ocr_in_process: bool = False
    ocr_min_confidence: float = 60.0
    ocr_min_word_count: int = 3
    # VLM, disabled unless Ollama is reachable and the model is loaded.
    vlm_enabled: bool = True
    vlm_model: str = "qwen3-vl:2b-instruct"
    vlm_base_url: str = "http://localhost:11434"
    vlm_prompt_name: str = "classify_v1.txt"
    vlm_concurrency: int = 1
    # Which local model service ``vlm_base_url`` points at, for the image,
    # vision and semantic checks (``audit.ai.model_client``): "ollama" or
    # "llama_cpp". ``model_socket`` set: reach it through that UNIX socket.
    # Not written to ``config_json``; a report records the model names it
    # used, and the service that ran them does not change the stored result.
    model_backend: Backend = "ollama"
    model_socket: str | None = None
    # Windows private service: model name -> its own server's URL.
    model_routes: dict[str, str] | None = None
    # Synthesis of image findings at the end of the crawl. Off only for a
    # caller that runs ``synthesize_findings`` itself later.
    synthesize_enabled: bool = True
    # Explicit override for the diff's ``compare_to`` scan id. ``None`` means
    # auto-discover the most-recent completed scan of the same logical site
    # (matched via :func:`audit.crawler.url_policy.compare_key`).
    compare_to: int | None = None
    # JS rendering. ``js_enabled`` lets the orchestrator start Playwright on
    # demand (when the static fetcher sees a JS-only page or a bot-challenge
    # interstitial). ``js_eager`` renders EVERY page in a real browser and
    # defaults to True: this is an accessibility auditor, and three of the
    # four detection pipelines (axe, keyboard probe, responsive probe) can
    # only see a rendered DOM. The pre-flip default (False) silently
    # produced near-zero axe coverage on static sites, an audit tool must
    # not have a fast path that quietly guts its own audit. Set
    # ``js_eager=False`` (CLI ``--static-only``) for a fast link-inventory
    # crawl when rendered-DOM checks aren't needed.
    js_enabled: bool = True
    js_eager: bool = True
    # How long to keep waiting for network quiet after a page's `load`
    # event, in milliseconds. The wait is a best effort and its timeout is
    # suppressed, so this is a budget, not a deadline: when it expires the
    # already-rendered DOM is used as-is.
    #
    # Was a hard-coded 10s. Any page holding a socket open -- a websocket, a
    # poller, a chat widget, an analytics beacon -- never goes idle, so it
    # spent the entire budget on every page and the crawl paid ten seconds
    # per page for nothing. 2.5s covers ordinary deferred rendering; raise
    # it for an application that genuinely settles late.
    js_idle_timeout_ms: int = 2_500
    # Fetch each page once when the browser is going to render it anyway.
    #
    # With `js_eager` on, the static HTTP response is fetched, its body read,
    # and then discarded in favour of the rendered DOM, so every HTML page
    # costs the target an extra request and a full extra body transfer.
    # Enabling this skips that first fetch and renders directly, which
    # measured about 11% faster over the fixture site with identical
    # findings.
    #
    # Off by default, because it is not free:
    #
    #   * The static fetch is the only request a crawl currently paces. The
    #     per-host limiter has never covered browser renders, so skipping
    #     the static fetch means `rps` and `concurrency_per_host` stop
    #     applying to the default crawl entirely. Moving the render under
    #     the limiter restores the pacing but measured slower than doing
    #     both fetches, because the limiter then gates the expensive step.
    #   * Content type is only knowable after fetching. `_document_url`
    #     below keeps obvious non-documents on the static path, but it is a
    #     heuristic on the URL, so an extensionless PDF still reaches
    #     Playwright.
    #
    # Turn it on for a crawl of a known all-HTML property where the target
    # can take the load; leave it off when politeness settings matter.
    skip_static_when_rendering: bool = False
    # Run Axcess' public Playwright browser in the background by default.
    # Local operators can opt into a headed window to watch page navigation.
    browser_headless: bool = True
    # "Open but minimized" (New scan, 2026-12-14): with the headed window,
    # keep the scan browser's window minimized
    # (``crawler.minimized_browser``). Ignored without the headed window.
    browser_minimized: bool = False
    # Authenticated scans must not make an anonymous HTTP request before the
    # shared browser fetch. When true, every document is retrieved directly
    # through the injected Playwright context.
    browser_only: bool = False
    # Protected direct-login mode can omit image extraction entirely unless
    # the auditor explicitly enables local OCR/image analysis.
    image_extraction_enabled: bool = True
    # Scope: by default, the crawler stays under the seed URL's path prefix
    # (so ``https://example.com/docs/`` only follows ``/docs/*`` links).
    # Set ``whole_host`` to follow every link on the seed host.
    whole_host: bool = False
    # WCAG 2.x AA scan via axe-core. Runs against the rendered DOM, so it
    # requires Playwright, pages fetched statically are skipped (only
    # relevant under ``--static-only``). ``axe_level`` is the WCAG level
    # the rule set is filtered to: "A" (Level A only), "AA" (default, A+AA),
    # or "AAA" (all). Best-practice rules are always included.
    axe_enabled: bool = True
    axe_level: str = "AA"
    # The WCAG version ``axe_level`` is read against, for axe and Alfa
    # alike: "2.1" (default, the current U-M standard) or "2.2". Stored in
    # ``config_json``; a stored scan without it ran 2.2 (see
    # ``audit.wcag_version``), and a crawl that takes over an existing row
    # keeps that row's version rather than this one.
    wcag_version: WcagVersion = DEFAULT_WCAG_VERSION
    # Independent Siteimprove Alfa ACT-rule engine. It is opt-in because it
    # runs a second local-browser capture per page. It can run alongside axe
    # or alone; Axcess still owns scope, page inventory, and evidence storage.
    alfa_enabled: bool = False
    alfa_timeout_s: float = 75.0
    # Per-criterion semantic analyzers (Phase 9+). Each enabled SC runs
    # one LLM call per page; the criteria list is the SCs to evaluate.
    # Default is the Phase 9 wave-1 set (the 10 SCs picked for first
    # build-out). At 10k pages x 10 SCs = ~100k local Ollama calls,
    # roughly 3h on M-series with the 7B model. ``--skip-semantic``
    # disables the whole pass; ``--semantic-criteria 2.4.4,1.3.1``
    # narrows to a subset.
    semantic_enabled: bool = True
    semantic_criteria: tuple[str, ...] = (
        "2.4.4",  # Link Purpose (In Context)
        "2.4.9",  # Link Purpose (Link Only)
        "2.4.6",  # Headings and Labels descriptiveness
        "2.4.10",  # Section Headings
        "2.5.3",  # Label in Name
        "3.3.2",  # Labels or Instructions
        "1.3.5",  # Identify Input Purpose
        "1.3.1",  # Info and Relationships
        "4.1.2",  # Name, Role, Value (semantic)
        "1.1.1",  # Non-text Content descriptiveness
        "1.2.1",  # Audio-only (prerecorded) transcript presence
    )
    semantic_concurrency: int = 1
    # One text model for every semantic check, chosen by the desktop AI
    # setup for this computer's size. ``None`` keeps the per-criterion
    # picks in ``analyzer_models.yaml``.
    semantic_model: str | None = None
    # SC 2.1.2 keyboard-exit probe. Default ON, but intentionally partial:
    # only repeated bidirectional exit failure on the same observable element
    # becomes a review lead. Cost is bounded (≤ max_focusable*2+4 forward
    # presses plus a small reverse confirmation), and the page is already open
    # in Playwright for axe. Disable with ``--skip-keyboard`` when crawl speed
    # matters more than this evidence.
    keyboard_probe_enabled: bool = True
    keyboard_probe_max_focusable: int = 50
    # Responsive/zoom/text-spacing probe (Phase 10). Three dynamic checks
    # on the live page: 320px reflow (SC 1.4.10), ~200% zoom text
    # clipping (SC 1.4.4), and the WCAG text-spacing override
    # (SC 1.4.12). The zoom-lock viewport-meta check is deliberately NOT
    # here, axe's `meta-viewport` rule already covers it. ~1-2s per
    # page; disable with ``--skip-responsive``.
    responsive_checks_enabled: bool = True
    # SC 2.4.11 Focus Not Obscured, live-page focus probe. Deterministic
    # (focuses each element, checks for a sticky/fixed overlay over its
    # centre); no model. Default on; disable with ``--skip-focus``.
    focus_checks_enabled: bool = True
    # Page code check: deterministic questions about the rendered page code
    # that axe-core does not ask (a field named only by its placeholder, a
    # label tied to no field, a title that repeats the text, text styled as
    # a heading). Reads the page right after axe and changes nothing; no
    # model. Default on; disable with ``--skip-markup``.
    markup_checks_enabled: bool = True
    # SC 3.3.1 Error Identification, form error check. Presses each form's
    # submit control once, empty, inside the network guard, and reports a
    # form that detects an error without describing it in text. Off by
    # default until it is validated on real forms
    # (docs/internal/form-error-check.md); public scans only.
    form_error_checks_enabled: bool = False
    # Let that check send a form to the site when every field it can see is
    # empty, and judge the page the site sends back. Off unless the person
    # starting the scan chose it; public scans only. Without it, a form the
    # site checks only on its server is "not checked".
    form_send_empty_forms: bool = False
    # SC 1.3.2 Meaningful Sequence, visual (VLM) probe. Screenshots the page
    # and asks a local vision model whether the visual reading order matches
    # the DOM order. Needs Ollama + a vision model; no-ops cleanly without
    # one. One VLM call per page, so it respects the same vlm_enabled gate.
    # Default on; disable with ``--skip-visual``.
    visual_checks_enabled: bool = True
    # Interaction probe. Clicks the page's controls and re-runs axe on
    # each state a click reveals, so defects inside closed menus,
    # unopened dialogs, and unswitched tabs become visible. Findings
    # persist as ordinary axe rows carrying ``revealed_by``, so the
    # existing (page_id, rule_id, target_hash) uniqueness already stops
    # an unchanged header being reported once per click.
    #
    # On by default. Most of a modern application does not exist until a
    # control is used, menus closed, dialogs unopened, tabs unswitched, so
    # a load-state-only audit reports on a fraction of what a user meets. It
    # is the one pass that operates the page rather than observing it, and it
    # costs an axe run per revealed state, so ``--skip-interaction`` turns it
    # off when crawl time matters more. It never operates a control whose
    # accessible name looks destructive.
    interaction_checks_enabled: bool = True
    interaction_max_clicks: int = 100
    interaction_max_repeated: int = 20
    interaction_max_depth: int = 5
    # Per-finding element screenshots. When on (default), the JS fetcher
    # captures an outlined screenshot of each live-page finding's element
    # at scan time; the orchestrator stores it in the blob store and threads
    # the hash onto the row, so the Excel report can embed the exact spot of
    # each issue. Bounded per page (see ``js_fetcher.MAX_SHOTS_PER_PAGE``);
    # disable with ``--skip-screenshots`` when crawl speed matters more.
    capture_screenshots: bool = True
    # Persist each page's rendered document (gzip) in ``pages.rendered_html``
    # so the Page/DOM inspector opens it instantly instead of re-rendering
    # the live site. Disable to keep the report database smaller; the
    # inspector then always re-renders on demand. Finding evidence,
    # screenshots, and image blobs are unaffected.
    store_rendered_html: bool = True
    # Linked files, the report's Documents tab (``audit.linked_files``):
    # record every PDF, Office or Google file the scanned pages link to,
    # where from, and check each PDF during the crawl, including a PDF on
    # another host (one file, never a crawl of that host).
    linked_files_enabled: bool = True
    # A sign-in scan's document check (2026-11-16): its PDFs are downloaded
    # only through the signed-in browser (``run_crawl``'s ``file_fetcher``),
    # whose egress policy keeps them to the signed-in site. Without that
    # fetcher the check does not run at all, never with anonymous requests.
    # Other browser-only scans (the protected agent pipeline) never run it.
    documents_signed_in: bool = False
    # The scan's choice to sign in to Google for the Google files its pages
    # link to (2026-11-26; public scans, then sign-in scans too). Kept with
    # the scan's settings; the session itself is ``run_crawl``'s
    # ``google_files``, which only the document check uses.
    google_sign_in: bool = False
    # The most documents the document check downloads in this scan
    # (2026-12-18, New scan's "Maximum documents to download"); None downloads
    # every one it finds ("Download every document it finds"). Not a limit
    # on the files recorded: every file found is listed in the report.
    max_documents: int | None = DEFAULT_MAX_DOWNLOADS
    # The row this crawl must write into, when the caller already created it.
    # ``_prepare_scan_row`` and ``_ensure_scan`` each work out "which row is
    # this crawl" from the seed URL, and they do not work it out the same way.
    # A caller that owns a row names it here instead of letting the second
    # guess disagree with the first.
    scan_id: int | None = None
    # May a later crawl of the same seed adopt this row and keep writing into
    # it? True for an ordinary crawl: its frontier lives in the database and is
    # meant to survive a restart. False when the session behind the scan cannot
    # be rebuilt. A manual sign-in holds its credentials in memory only, so a
    # later anonymous run that adopted the row would append signed-out evidence
    # to a signed-in report and overwrite the stored config that said it was
    # one, leaving nothing in the record to show the two had been mixed.
    resumable: bool = True
    search: SearchConfig | None = None
    # The start address's ``user:password@``, in memory only
    # (``audit.crawler.start_sign_in``, review M5). Never written to
    # ``config_json`` or any address, and hidden from ``repr``. Set from a
    # ``seed_url`` that carries one (below), or given again by Continue scan.
    start_sign_in: StartSignIn | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        # Every way a scan is made (the app, a sign-in scan, Continue scan,
        # the ``axcess`` command, a test) passes through here, so the sign-in is
        # taken out of the address once, before anything stores or logs it.
        # The config is frozen; ``object.__setattr__`` is the dataclass way
        # to settle a field while it is being made.
        seed_url, sign_in = split_start_address(self.seed_url)
        if sign_in is not None:
            object.__setattr__(self, "seed_url", seed_url)
            if self.start_sign_in is None:
                object.__setattr__(self, "start_sign_in", sign_in)
        if self.start_url is not None:
            object.__setattr__(self, "start_url", strip_userinfo(self.start_url))
        if self.search is not None and self.search.page_url:
            page_url = strip_userinfo(self.search.page_url)
            if page_url != self.search.page_url:
                object.__setattr__(
                    self, "search", self.search.model_copy(update={"page_url": page_url})
                )
        # Every entry point validates its own input first; this is the
        # backstop that keeps an unknown version out of the engines and out
        # of the stored config.
        if not is_wcag_version(self.wcag_version):
            raise ValueError(f"wcag_version must be one of {', '.join(WCAG_VERSIONS)}")
        if self.subdomain_rule not in ("start_host", "registrable_domain"):
            raise ValueError("subdomain_rule must be start_host or registrable_domain")
        if self.host_pattern is not None:
            # The same reader New scan's address goes through, so a pattern
            # that names anyone's sites (``bus*``) cannot reach a crawl.
            pattern = url_policy.parse_address_pattern(f"https://{self.host_pattern}/")
            if pattern is None or pattern.host_pattern != self.host_pattern:
                raise ValueError("host_pattern must be a site name with a wildcard")


@dataclass
class CrawlSummary:
    scan_id: int
    seed_url: str
    pages_fetched: int = 0
    pages_skipped_robots: int = 0
    errors: int = 0
    images_persisted: int = 0
    svg_text_hits: int = 0
    image_errors: int = 0
    pages_skipped_scope: int = 0
    # Pages whose request was redirected somewhere else.
    pages_redirected: int = 0
    # Pages that turned out to be a sign-in or re-verification wall. Counted,
    # not fatal: a public scan of a login page is legitimate evidence. The
    # login handoff treats it as failure, because there it means the session
    # never reached the crawl.
    pages_auth_wall: int = 0
    # Times a link or queued job was refused by the blocklist. Counts
    # refusals, not distinct URLs: a sign-out control in a shared header is
    # refused once per page that carries it.
    pages_skipped_blocked: int = 0
    # Addresses first learned of from a sitemap.
    pages_from_sitemap: int = 0
    # Fetches that turned out to be a page already recorded under another
    # address (a redirect to it, or the same page by a different letter case
    # or trailing slash). Not stored as a second page.
    pages_duplicate: int = 0
    # Known pages this scan did not visit, by reason. Set when the crawl ends
    # (see ``audit.db.crawl_coverage``).
    unvisited_page_limit: int = 0
    unvisited_depth_limit: int = 0
    unvisited_blocked: int = 0
    unvisited_stopped: int = 0
    ocr_analyzed: int = 0
    ocr_text_candidates: int = 0
    vlm_classified: int = 0
    vlm_errors: int = 0
    semantic_pages_analyzed: int = 0
    semantic_findings_total: int = 0
    axe_pages_scanned: int = 0
    axe_violations_total: int = 0
    alfa_pages_scanned: int = 0
    alfa_failed_total: int = 0
    alfa_cant_tell_total: int = 0
    # Page states a click opened that Alfa checked in the crawler's tab.
    alfa_states_checked: int = 0
    keyboard_pages_probed: int = 0
    keyboard_traps_total: int = 0
    responsive_pages_probed: int = 0
    responsive_findings_total: int = 0
    focus_pages_checked: int = 0
    focus_findings_total: int = 0
    markup_pages_checked: int = 0
    markup_findings_total: int = 0
    form_error_findings_total: int = 0
    motion_pages_checked: int = 0
    reading_order_pages_checked: int = 0
    visual_findings_total: int = 0
    interaction_pages_probed: int = 0
    # DOM states reached across the scan: clicks that changed the page.
    interaction_states_total: int = 0
    interaction_findings_total: int = 0
    findings_written: int = 0
    findings_by_severity: dict[str, int] = field(
        default_factory=lambda: {"critical": 0, "major": 0, "minor": 0, "info": 0}
    )
    compare_to_scan_id: int | None = None
    first_seen: int = 0
    resolved: int = 0
    status: str = "running"
    # Human-readable status reasons collected during the crawl.
    notes: list[str] = field(default_factory=list)


async def run_crawl(
    conn: sqlite3.Connection,
    config: CrawlConfig,
    *,
    http_client: httpx.AsyncClient | None = None,
    js_fetcher: JsFetcher | None = None,
    vlm_provider: VlmProvider | None = None,
    image_downloader: ImageDownloaderProtocol | None = None,
    static_fetcher: PageFetcher | None = None,
    file_fetcher: FileFetcher | None = None,
    google_files: GoogleFiles | None = None,
    signed_in_fetcher: Callable[[PageChecks], JsFetcher] | None = None,
) -> CrawlSummary:
    """Execute (or resume) a crawl for ``config.seed_url``.

    ``signed_in_fetcher`` is how a sign-in scan opens pages: it builds the
    page fetcher in the signed-in browser from the checks this crawl built
    (``build_page_checks``), so a sign-in scan and a public scan run the
    same checks, built the same way.

    ``static_fetcher`` replaces the anonymous static fetch: a sign-in scan
    that loads pages without running scripts passes one that goes through
    the signed-in browser (``AuthenticatedStaticFetcher``). ``file_fetcher``
    does the same for the document check's downloads
    (``SignedInFileFetcher``); a scan with ``documents_signed_in`` must pass
    it.

    ``google_files`` is the scan's Google sign-in (2026-11-26), in a public
    scan or, beside the site's own signed-in browser, in a sign-in scan. It
    is handed to the document check's tracker and to nothing else: the page
    checks and their browsers never see it. The crawl closes it when it
    ends, however it ends (its ``close`` signs out and deletes its data).
    In a sign-in scan it needs the site's ``file_fetcher`` too: every file
    that is not a Google file still downloads through the site's sign-in,
    never anonymously.
    """
    if signed_in_fetcher is not None:
        # The report keeps the whole address of a page, on this computer only. The log is
        # also what a person sends to someone else to look for a fault.
        shown_line.set(hide_secrets)
    if google_files is not None and config.documents_signed_in and file_fetcher is None:
        with contextlib.suppress(Exception):
            await google_files.close()
        raise ValueError("A sign-in scan's Google sign-in needs the signed-in file fetcher")
    if config.documents_signed_in and _linked_files_on(config) and file_fetcher is None:
        raise ValueError("A sign-in scan's document check needs the signed-in file fetcher")
    # Path-auto-slash first (``/bicentennial`` → ``/bicentennial/``), then
    # the canonical normalize pass. Scope then reads the normalized path.
    seed_with_slash = url_policy.normalize_seed_url(config.seed_url)
    normalized_seed = url_policy.normalize(seed_with_slash)

    scan_id = _ensure_scan(conn, normalized_seed, config)
    # A crawl that took over an existing row runs the WCAG version and the
    # subdomain rule that row started with; ``_ensure_scan`` kept them in the
    # stored config. Read them back so every engine below uses the version
    # the report will claim, and the scope covers what the report covered.
    config = _keep_stored_fixed_settings(conn, scan_id, config)
    # Each run keeps its own limits: the page and document limits count one
    # run (``CrawlSummary.pages_fetched`` starts at 0), so a continued
    # report's "How this scan ran" lists them run by run (migration 0053).
    scan_runs.begin(
        conn,
        scan_id,
        max_pages=config.max_pages if config.visit_pages else 0,
        max_depth=config.max_depth,
        max_documents=config.max_documents,
    )
    scope = url_policy.build_scope(
        normalized_seed,
        whole_host=config.whole_host,
        subdomain_rule=config.subdomain_rule,
        host_pattern=config.host_pattern,
    )
    queue.reclaim_expired(conn)
    # Continuing a scan that was cut off mid-run gives its failed pages
    # another go. A failed job keeps its dedupe key, so nothing else ever
    # queues that address again, and every page only linked from it is lost
    # too: scan 71 failed 29 pages as the app restarted, and continuing it
    # finished with 41 fewer pages than a fresh scan (2026-11-20).
    # Only with work still waiting, the same rule ``_ensure_scan`` adopts an
    # interrupted scan by: Stop empties the queue but keeps failed jobs, and
    # a stopped scan taken over by a new run must not start crawling again.
    if config.visit_pages:
        _retry_failed_pages(conn, scan_id)
    # If we're reusing a scan whose queue was built under different scope
    # rules (e.g. path-scope was added after the scan started, or the user
    # re-submitted the seed with a tighter prefix), drop pending jobs that
    # fall outside the current scope. Without this, a resume would spend
    # time leasing + rejecting them at process time.
    _purge_out_of_scope_jobs(
        conn,
        scan_id=scan_id,
        scope=scope,
        allow_subdomains=config.allow_subdomains,
    )
    # An out-of-scope landing page is not usable as an entry point: every job
    # is scope-checked again at lease time, so seeding it would produce a scan
    # that immediately rejects its only URL and reports zero pages. Falling
    # back to the seed keeps that crawl alive, and the warning names the real
    # problem, the configured scope does not cover where sign-in landed.
    entry_url = normalized_seed
    if config.start_url is not None:
        candidate = _signed_in_entry_url(config.start_url)
        if candidate == normalized_seed:
            pass
        elif url_policy.is_in_scope(candidate, scope, allow_subdomains=config.allow_subdomains):
            entry_url = candidate
            log.info("crawl.start_url_adopted", start=candidate)
        else:
            # As where the sign-in landed: the scan may not open what can be a secret.
            entry_url = without_secrets(normalized_seed)
            log.warning(
                "crawl.start_url_out_of_scope",
                hint=(
                    "Sign-in finished outside the scan's scope; starting from the "
                    "configured seed instead. Set the seed to the signed-in area "
                    "to scan it."
                ),
            )
    if config.visit_pages:
        _seed_queue(conn, scan_id, entry_url)
    if config.visit_pages and config.search and config.search.page_url:
        if not search_url_allowed(config.search, config.seed_url, whole_host=config.whole_host):
            raise ValueError("Search page must be inside the scan scope.")
        _seed_queue(conn, scan_id, url_policy.normalize(config.search.page_url))

    # Every log line from this crawl carries its scan id, so one run can be
    # read on its own out of a file that holds several.
    structlog.contextvars.bind_contextvars(scan_id=scan_id)
    log.info(
        "crawl.begin",
        seed=normalized_seed,
        entry=entry_url,
        scope=f"{scope.seed_host}{scope.path_prefix}",
        max_pages=config.max_pages,
        max_depth=config.max_depth,
        workers=config.workers,
        interaction=config.interaction_checks_enabled,
    )

    summary = CrawlSummary(scan_id=scan_id, seed_url=normalized_seed)
    limiter = HostLimiter(rps=config.rps, concurrency_per_host=config.concurrency_per_host)

    # Keeps a scan of a public site off the private network: the HTTP client
    # below and the scan browser both ask it (review H3).
    address_rule = ScanAddressRule(normalized_seed)
    owned_client = http_client is None
    client = http_client or _default_client(config, address_rule)
    robots = RobotsChecker(client, user_agent=config.robots_user_agent or config.user_agent)
    fetcher: PageFetcher = static_fetcher or StaticFetcher(client)
    blob_store = BlobStore(get_settings().blob_dir)
    downloader = image_downloader or ImageDownloader(client, blob_store)
    ocr_pool: OcrPool | None = None
    ocr_config: OcrConfig | None = None
    if config.ocr_enabled:
        ocr_pool = OcrPool(
            lang=config.ocr_language,
            max_workers=0 if config.ocr_in_process else config.workers,
        )
        ocr_config = OcrConfig(
            pool=ocr_pool,
            blob_store=blob_store,
            min_confidence=config.ocr_min_confidence,
            min_word_count=config.ocr_min_word_count,
        )
    model_client = model_http_client(config)
    vlm_config = await _build_vlm(config, model_client, vlm_provider)
    # The checks every page gets, built once for the crawl and the same way
    # for a public scan and a sign-in scan (``build_page_checks``). A
    # sign-in scan passes ``signed_in_fetcher``; its checks keep page
    # details out of the log and its Alfa worker is private.
    checks = await build_page_checks(
        config,
        model_client,
        summary.notes,
        private=signed_in_fetcher is not None,
        alfa_in_tab=config.js_enabled and js_fetcher is None,
    )
    # A bot check is put to the person only where there is a window to answer
    # it in (audit.crawler.bot_check_pause).
    bot_check_pause = None if config.browser_headless else BotCheckPause(scan_id)
    checks = replace(checks, bot_check_pause=bot_check_pause)
    axe_analyzer = checks.axe_analyzer
    alfa_worker = checks.alfa_worker
    interaction_probe = checks.interaction_probe
    visual_probe = checks.visual_probe
    js_holder: _LazyJs | None = None
    if js_fetcher is not None or config.js_enabled:
        js_holder = _LazyJs(
            user_agent=config.user_agent,
            injected=js_fetcher,
            make=signed_in_fetcher,
            checks=checks,
            headless=config.browser_headless,
            minimized=config.browser_minimized,
            tabs=config.workers,
            sign_in=config.start_sign_in,
            address_rule=address_rule,
        )
    # Phase 9+: build the semantic analyzer list once per crawl. The
    # provider holds the shared Ollama semaphore so per-page analyzers
    # don't multiply load on the daemon.
    _semantic_provider, semantic_analyzers = await _build_semantic_analyzers(config, model_client)
    if semantic_analyzers:
        log.info(
            "semantic.enabled",
            count=len(semantic_analyzers),
            criteria=[a.criterion_sc for a in semantic_analyzers],
        )
    connection = ConnectionWatch(
        normalized_seed,
        scan_id=scan_id,
        reached=_has_loaded_page(conn, scan_id),
        # A robots.txt that failed while the connection was down is read
        # again once it is back (RobotsChecker.forget_failed).
        on_back=[robots.forget_failed],
    )
    ctx = _WorkerContext(
        conn=conn,
        config=config,
        scope=scope,
        scan_id=scan_id,
        limiter=limiter,
        robots=robots,
        static=fetcher,
        js=js_holder,
        # An image whose download got no answer because the connection was
        # lost is downloaded again once it is back (audit.crawler.connection).
        # One that is on many pages is downloaded once.
        downloader=OncePerScanDownloader(
            RetryingImageDownloader(downloader, connection.wait_if_lost)
        ),
        blob_store=blob_store,
        ocr=ocr_config,
        vlm=vlm_config,
        in_flight=0,
        summary=summary,
        signed_in=signed_in_fetcher is not None,
        semantic_analyzers=semantic_analyzers,
        linked_files=(
            LinkedFileTracker(
                conn,
                scan_id=scan_id,
                scope=scope,
                allow_subdomains=config.allow_subdomains,
                protected=config.browser_only,
                # As many downloads at once as the scan has workers.
                concurrency=config.workers,
                max_downloads=config.max_documents,
            )
            if _linked_files_on(config)
            else None
        ),
        connection=connection,
        bot_check_pause=bot_check_pause,
    )
    _log_check_plan(
        config,
        axe=axe_analyzer is not None,
        alfa_in_tab=alfa_worker is not None,
        interaction=interaction_probe is not None,
        ocr=ocr_config is not None,
        vlm=vlm_config is not None,
        reading_order=visual_probe is not None and visual_probe.provider is not None,
        semantic=bool(semantic_analyzers),
        documents=ctx.linked_files is not None,
    )

    interrupted = False
    if ctx.linked_files is not None:
        # Each page checks the PDFs it links to (check_page), with the
        # crawl's own client, rate limit and robots rules.
        ctx.linked_files.attach_downloads(
            client=client,
            limiter=limiter,
            robots=robots,
            ignore_robots=config.ignore_robots,
            blocked_url_patterns=config.blocked_url_patterns,
            excluded_scopes=config.excluded_scopes,
            # A picture of each readable PDF's first page, unless the scan
            # chose not to store rendered pages.
            thumbnails=blob_store if config.store_rendered_html else None,
            fetch=file_fetcher,
            # A Drive file whose download address stops giving the file:
            # press its download button in a browser of its own, with the
            # scan's browser name.
            drive_button=functools.partial(download_with_button, user_agent=config.user_agent),
            # The scan's Google sign-in: the document check only.
            google=google_files,
            # A document whose download got no answer because the connection
            # was lost is downloaded again once it is back.
            wait_if_lost=connection.wait_if_lost,
        )
    try:
        try:
            async with asyncio.TaskGroup() as tg:
                if _reads_sitemaps(config):
                    # Cleared before any worker starts, so none passes the
                    # wait before the reader has begun.
                    ctx.sitemap_read.clear()
                    _start_sitemap_reading(ctx, client, normalized_seed)
                    tg.create_task(_read_sitemap_pages(ctx, normalized_seed))
                    if ctx.sitemap_folders is not None:
                        ctx.sitemap_task = tg.create_task(_read_folder_sitemaps(ctx))
                ctx.workers_running = config.workers
                for _ in range(config.workers):
                    tg.create_task(_counted_worker(ctx))
            # After the last page and before synthesis: the PDF checks the
            # pages queued and still running, then anything still waiting.
            # Inside this block so a stop during it is an interrupted scan
            # like any other. Not after the browser closed: the crawl did
            # not reach its last page, and continuing it gets here.
            if ctx.linked_files is not None and not ctx.browser_closed:
                await ctx.linked_files.check_pending(
                    client=client,
                    limiter=limiter,
                    robots=robots,
                    ignore_robots=config.ignore_robots,
                    blocked_url_patterns=config.blocked_url_patterns,
                    excluded_scopes=config.excluded_scopes,
                )
        except* asyncio.CancelledError:
            interrupted = True
    except asyncio.CancelledError:
        interrupted = True
        raise
    finally:
        # A stop or a failure ends the PDF checks the pages queued; the ones
        # not finished stay "not checked" in the report.
        if ctx.linked_files is not None:
            await ctx.linked_files.cancel_background()
        # The document check is over: a Google sign-in signs out at Google
        # and deletes that browser's data now, before the report is put
        # together. Never raises.
        if google_files is not None:
            with contextlib.suppress(Exception):
                await google_files.close()
        if interrupted:
            summary.status = "interrupted"
            summary.notes.append("crawl interrupted")
        elif ctx.browser_closed:
            # Ended as a restart ends it, with the waiting pages still
            # queued, so the scan can be continued (_ensure_scan).
            summary.status = "interrupted"
            summary.notes.append("browser closed")
        elif summary.status == "running":
            summary.status = "completed"
        # Every scan that saved pages gets its report finished, however it
        # ended. Synthesis is idempotent, so a crawl resumed later redoes it.
        if config.synthesize_enabled and summary.pages_fetched > 0:
            try:
                prior = config.compare_to
                if prior is None:
                    prior = _previous_report_scan(conn, normalized_seed, scan_id)
                synth = synthesize_findings(conn, scan_id=scan_id, compare_to=prior)
                summary.findings_written = synth.findings_written
                summary.findings_by_severity = synth.by_severity
                summary.compare_to_scan_id = prior
                summary.first_seen = synth.first_seen
                summary.resolved = synth.resolved
            except Exception as exc:
                log.warning("synthesize.failed", scan_id=scan_id, error=str(exc))
        # A documents-only run learned nothing about the pages, so the
        # counts of pages not visited stay as the last run left them.
        if config.visit_pages:
            _count_unvisited(ctx)
        _finalize_scan(conn, scan_id, summary)
        _log_crawl_ended(
            conn,
            scan_id,
            summary,
            max_pages=config.max_pages,
            cancelled=interrupted,
            browser_closed=ctx.browser_closed,
        )
        live_progress.forget(scan_id)
        if bot_check_pause is not None:
            bot_check_pause.forget()
        if ocr_pool is not None:
            ocr_pool.shutdown()
        if js_holder is not None:
            with contextlib.suppress(Exception):
                await js_holder.shutdown()
        if alfa_worker is not None:
            with contextlib.suppress(Exception):
                await alfa_worker.close()
        if owned_client:
            with contextlib.suppress(Exception):
                await client.aclose()
        with contextlib.suppress(Exception):
            await model_client.aclose()

    return summary


def _signed_in_entry_url(start_url: str) -> str:
    """Canonicalize where sign-in landed, without discarding its fragment.

    ``normalize`` keeps a fragment only when it looks like a hash route,
    ``#/route`` or ``#!/route``, because on an ordinary page ``#section`` is the
    same document and has to dedupe with it. That rule is right for every link
    the crawler discovers and wrong for this one URL: a sign-in that ended on
    ``/#my-courses`` was rewritten to ``/``, which was the application's boot
    screen. It carried no links, so the crawl finished after a single page and
    never reached the signed-in area the auditor was standing in.

    This URL is the one a human chose by being there when they confirmed
    sign-in, so its exact route is evidence rather than a guess about what the
    fragment means. Only the entry point is read this way; links found from it
    normalize as usual, so ``#section`` anchors still dedupe.
    """
    canonical = url_policy.normalize(start_url)
    fragment = urlsplit(start_url.strip()).fragment
    if not fragment or urlsplit(canonical).fragment:
        return canonical
    return urlunsplit(urlsplit(canonical)._replace(fragment=fragment))


def model_http_client(config: CrawlConfig) -> httpx.AsyncClient:
    """The HTTP client the AI checks use, never the crawl's.

    The AI service is on this computer, which is exactly what the crawl's
    client refuses to a public scan (``ScanAddressRule``). Never through a
    proxy either: the images and page text must not leave by one.
    """
    return open_model_http_client(
        ModelEndpoint(
            config.model_backend,
            config.vlm_base_url,
            config.model_socket,
            tuple(sorted((config.model_routes or {}).items())),
        ),
        timeout=config.request_timeout_s,
        trust_env=False,
    )


def _default_client(config: CrawlConfig, address_rule: ScanAddressRule) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=config.request_timeout_s,
        headers={"User-Agent": config.user_agent},
        http2=True,
        max_redirects=10,
        # The start address's sign-in, sent to its own origin only. The
        # same client reaches other hosts (images on a CDN, linked files),
        # which never get it.
        auth=config.start_sign_in.httpx_auth() if config.start_sign_in else None,
        # Pages, robots.txt, sitemaps, images and linked files, and each
        # redirect any of them follows.
        event_hooks={"request": [address_rule.check_request]},
    )


# True for a scan row a later crawl of the same seed is allowed to adopt. Both
# row-discovery paths must agree, so the predicate is written once here and
# imported by the web layer's ``_prepare_scan_row``. A row written before the
# flag existed, or one whose config is not valid JSON, stays adoptable: the
# absence of a refusal is not a refusal. Written as CASE rather than a guarded
# AND because ``json_extract`` raises on malformed JSON and SQLite does not
# promise to short-circuit AND, which would make one unreadable row fail every
# later crawl's row discovery.
RESUMABLE_SCAN_SQL = (
    "CASE WHEN json_valid(config_json) "
    "THEN COALESCE(json_extract(config_json, '$.resumable'), 1) ELSE 1 END != 0"
)

#: True while a scan still has addresses waiting in the queue. Stopping a
#: scan empties its queue; a crawl cut off when Axcess closed leaves its
#: work there. So this is what tells "not finished" from "stopped", both
#: stored as ``interrupted`` (``_ensure_scan``, ``audit.web.continuing``).
WORK_WAITING_SQL = (
    "EXISTS (SELECT 1 FROM jobs WHERE jobs.state IN ('pending', 'leased') "
    "AND json_extract(jobs.payload_json, '$.scan_id') = scans.id)"
)


def _ensure_scan(conn: sqlite3.Connection, seed_url: str, config: CrawlConfig) -> int:
    """Create (or resume) a scan row for ``seed_url``. Returns its id."""
    # A caller that already owns a row names it, and no discovery runs at all.
    if config.scan_id is not None:
        owned = conn.execute("SELECT id FROM scans WHERE id = ?", (config.scan_id,)).fetchone()
        if owned is None:
            raise ValueError(f"scan row {config.scan_id} does not exist")
        conn.execute(
            "UPDATE scans SET status = 'running', finished_at = NULL, "
            "failure_reason = NULL, config_json = ? WHERE id = ?",
            (_config_json_taking_over(conn, config.scan_id, config), config.scan_id),
        )
        return config.scan_id
    # ``running`` is always adopted: it is either the row the web layer just
    # prepared for the progress view (which has no queued work yet) or a crawl
    # whose process died without getting to write a status.
    #
    # ``interrupted`` is adopted only while work is still queued. That status
    # covers two different events -- a crawl cancelled mid-flight, and a scan
    # the operator stopped -- and the queue is what tells them apart, because
    # stopping clears it. Without the distinction a stopped report that had
    # already collected hundreds of pages was quietly adopted and flipped to
    # completed by a run the operator thought was starting fresh.
    row = conn.execute(
        f"""
        SELECT id FROM scans
         WHERE seed_url = ?
           AND NOT EXISTS (
               SELECT 1 FROM protected_scans p WHERE p.scan_id = scans.id
           )
           AND {RESUMABLE_SCAN_SQL}
           AND (
               status = 'running'
               OR (status = 'interrupted' AND {WORK_WAITING_SQL})
           )
         ORDER BY id DESC
         LIMIT 1
        """,  # noqa: S608, module constant only
        (seed_url,),
    ).fetchone()
    if row is not None:
        scan_id = int(row["id"])
        conn.execute(
            "UPDATE scans SET status = 'running', finished_at = NULL, failure_reason = NULL, "
            "config_json = ? WHERE id = ?",
            (_config_json_taking_over(conn, scan_id, config), scan_id),
        )
        return scan_id

    cur = conn.execute(
        """
        INSERT INTO scans (seed_url, status, config_json)
        VALUES (?, 'running', ?)
        """,
        (seed_url, _config_json(config)),
    )
    return int(cur.lastrowid or 0)


def _config_json_taking_over(conn: sqlite3.Connection, scan_id: int, config: CrawlConfig) -> str:
    """What to store on a row that ``config`` takes over.

    A report made with a sign-in stays one when it is continued without it: its
    first pages and files came through the sign-in, and that decides whether
    programs may use it (``audit.web.program_access``). The same holds for a
    Google sign-in: a run signs in to Google only when the person asks
    (Continue scan, since 2026-12-19), and once any run did, the report
    stays one made with a sign-in.
    """
    new = json.loads(config_json_for_scan(_keep_stored_fixed_settings(conn, scan_id, config)))
    row = conn.execute("SELECT config_json FROM scans WHERE id = ?", (scan_id,)).fetchone()
    try:
        stored = json.loads(row["config_json"] or "{}") if row is not None else {}
    except (TypeError, ValueError):
        stored = {}
    if isinstance(stored, dict):
        for used in ("google_sign_in", "start_address_sign_in"):
            new[used] = new[used] or stored.get(used) is True
        # A report begun before migration 0058 has pages its focus and motion
        # counts leave out, so it goes on without this mark: "Not recorded",
        # never the count of its later pages alone.
        mark = "focus_visual_coverage_version"
        if (
            mark not in stored
            and conn.execute("SELECT 1 FROM pages WHERE scan_id = ? LIMIT 1", (scan_id,)).fetchone()
        ):
            del new[mark]
    return json.dumps(new, sort_keys=True)


def _keep_stored_fixed_settings(
    conn: sqlite3.Connection, scan_id: int, config: CrawlConfig
) -> CrawlConfig:
    """``config`` carrying the WCAG version, subdomain rule and host pattern
    of its row.

    All are fixed when the scan starts: its evidence so far was gathered
    under that rule set and that scope, and a resumed crawl must not
    continue it under another one. A row stored before a setting existed
    reads as what it ran: WCAG 2.2, the whole registrable domain, and no
    pattern.
    """
    row = conn.execute("SELECT config_json FROM scans WHERE id = ?", (scan_id,)).fetchone()
    try:
        stored = json.loads(row["config_json"] or "{}") if row is not None else {}
    except (TypeError, ValueError):
        stored = {}
    return replace(
        config,
        wcag_version=stored_wcag_version(stored),
        subdomain_rule=stored_subdomain_rule(stored),
        host_pattern=stored_host_pattern(stored),
    )


def config_json_for_scan(config: CrawlConfig) -> str:
    """Serialize the scan-relevant config for the ``scans.config_json`` column.

    Single source of truth, the web layer's ``_prepare_scan_row`` uses
    this too, so both writers produce the same shape. The pipeline flags
    matter beyond reproducibility: the UI's "methods used on this scan"
    row derives from them, so an operator can tell a full audit from a
    ``--static-only`` link inventory at a glance.
    """
    return json.dumps(
        {
            "max_pages": config.max_pages,
            "max_depth": config.max_depth,
            "read_sitemaps": config.read_sitemaps,
            "allow_subdomains": config.allow_subdomains,
            # Readers go through ``url_policy.stored_subdomain_rule``.
            "subdomain_rule": config.subdomain_rule,
            # Readers go through ``url_policy.stored_host_pattern``.
            "host_pattern": config.host_pattern,
            # Scope as chosen, so "Edit settings and retry" can put it back.
            # Older rows omit it and read as False, the form's default.
            "whole_host": config.whole_host,
            # Where the crawl began, when sign-in moved it off the seed. A
            # report that cannot say which page it started from cannot be
            # reproduced from its own record.
            "start_url": config.start_url,
            # What the crawl refused to visit, so a coverage gap in the
            # report is explainable rather than mysterious.
            "blocked_url_patterns": list(config.blocked_url_patterns),
            "excluded_scopes": list(config.excluded_scopes),
            "rps": config.rps,
            "workers": config.workers,
            "ignore_robots": config.ignore_robots,
            "concurrency_per_host": config.concurrency_per_host,
            "user_agent": config.user_agent,
            # Only when New scan's list chose it, so "Edit settings and retry"
            # can choose it again. Older rows, and scans that kept Axcess's
            # own name, omit it.
            **(
                {"user_agent_choice": config.user_agent_choice}
                if config.user_agent_choice is not None
                else {}
            ),
            # Pipeline switches, drives the "methods used" UI row.
            "js_eager": config.js_eager,
            "browser_headless": config.browser_headless,
            "browser_minimized": config.browser_minimized,
            "browser_only": config.browser_only,
            "image_extraction_enabled": config.image_extraction_enabled,
            "ocr_enabled": config.ocr_enabled,
            "vlm_enabled": config.vlm_enabled,
            "axe_enabled": config.axe_enabled,
            "axe_level": config.axe_level,
            # Which axe-core rule set the scan ran. Absent from older reports.
            "axe_core_version": bundled_axe_version() if config.axe_enabled else None,
            # Stored as given; readers go through ``stored_wcag_version``.
            "wcag_version": config.wcag_version,
            "alfa_enabled": config.alfa_enabled,
            "alfa_timeout_s": config.alfa_timeout_s,
            # One Alfa process per crawler worker since 2026-11-30; it was 1.
            "alfa_concurrency": config.workers,
            # Where Alfa took its snapshots. "crawler_tab": in the crawler's
            # own tab, right after axe, and in the page states Click-Through
            # opened (public scans and sign-in scans alike since 2026-11-23).
            # "separate_browser": its own browser, at page load only (every
            # scan before then). Until 2026-12-07 a page read without the
            # browser still got Alfa in its own browser; now Alfa skips it,
            # as axe does, so a scan with no browser records no capture.
            "alfa_capture": (
                ("crawler_tab" if config.js_enabled else None) if config.alfa_enabled else None
            ),
            # Focus Visible screenshots are taken with keyboard focus on the
            # element (since 2026-11-25, js_fetcher._capture_element), and
            # the report says so beside them (alfa_states.screenshot_focused).
            # Older reports' were taken without focus.
            "alfa_focus_screenshots": (
                config.alfa_enabled and config.js_enabled and config.capture_screenshots
            ),
            "semantic_enabled": config.semantic_enabled,
            "keyboard_probe_enabled": config.keyboard_probe_enabled,
            "responsive_checks_enabled": config.responsive_checks_enabled,
            "focus_checks_enabled": config.focus_checks_enabled,
            "markup_checks_enabled": config.markup_checks_enabled,
            "form_error_checks_enabled": config.form_error_checks_enabled,
            "form_send_empty_forms": config.form_send_empty_forms,
            "visual_checks_enabled": config.visual_checks_enabled,
            "interaction_checks_enabled": config.interaction_checks_enabled,
            # 1: scan-level probed/states counters are persisted.
            # 2: adds the per-page scan_interaction_runs ledger, so a
            # report may state controls operated and the bounds hit.
            # 3: the other checks run in page states too
            # (``analyzer.state_checks``), not only axe and Alfa.
            "interaction_coverage_version": 3,
            # 1: the form error check's scan counts are kept (migration 0036),
            # so a zero is a count, not a missing record.
            "form_check_coverage_version": 1,
            # 1: the same for the focus check and the Motion and reading-order
            # check (migration 0058).
            "focus_visual_coverage_version": 1,
            "interaction_safety_version": 1,
            "interaction_max_clicks": config.interaction_max_clicks,
            "interaction_max_repeated": config.interaction_max_repeated,
            "interaction_max_depth": config.interaction_max_depth,
            # Whether per-finding element screenshots were taken. Absent from
            # older reports, whose screenshot state can only be inferred by
            # looking for blobs. A report that cannot say which evidence it
            # was allowed to collect cannot explain the evidence it lacks.
            "capture_screenshots": config.capture_screenshots,
            "store_rendered_html": config.store_rendered_html,
            # Whether this scan looked for linked files (migration 0039). Older
            # reports omit it: their Documents tab says the scan predates it
            # rather than showing an empty list as "none found".
            "linked_files_enabled": _linked_files_on(config),
            # Whether the document check was signed in to Google (2026-11-26),
            # so "Edit settings and retry" can put the switch back.
            "google_sign_in": config.google_sign_in,
            # The most documents the scan downloads, null for every one
            # (2026-12-18). Older reports omit it: they downloaded at most 200.
            "max_documents": config.max_documents,
            # Read back by the row-discovery predicate, not just by the UI.
            "resumable": config.resumable,
            # Only that the start address had a ``user:password@``, never the
            # sign-in itself, so Continue scan knows to ask for it again
            # (review M5, 2026-12-04). Older reports omit it; migration 0052
            # sets it on those whose stored address had one.
            "start_address_sign_in": config.start_sign_in is not None,
            "search": config.search.model_dump(mode="json") if config.search else None,
            # Version 1 means completed-page counters for semantic, keyboard,
            # and responsive checks are persisted on the scan row. Older
            # reports omit this key and must be labeled "coverage not recorded"
            # rather than inferred from configuration or finding counts.
            "method_coverage_version": 1,
        },
        sort_keys=True,
    )


# Backwards-compatible private alias (existing call sites/tests).
_config_json = config_json_for_scan


def _linked_files_on(config: CrawlConfig) -> bool:
    """Linked files are recorded unless turned off.

    A public scan downloads with its own client. A sign-in scan
    (``documents_signed_in``) downloads only through the signed-in browser,
    and ``run_crawl`` refuses to start its check without that fetcher. Any
    other browser-only scan never records them: their links and files can
    be private to the signed-in user, and nothing would download them as
    that user.
    """
    if not config.linked_files_enabled:
        return False
    return config.documents_signed_in or not config.browser_only


def _retry_failed_pages(conn: sqlite3.Connection, scan_id: int) -> int:
    """Queue a continued scan's failed pages again. Returns how many.

    Nothing for a scan with no work waiting (new, finished, or stopped);
    see the call in ``run_crawl``.
    """
    if not _has_outstanding_work(conn, scan_id):
        return 0
    retried = queue.retry_failed(conn, JOB_KIND, scan_id=scan_id)
    if retried:
        log.info("crawl.retrying_failed_pages", scan_id=scan_id, count=retried)
    return retried


def queue_missed_pages(conn: sqlite3.Connection, scan_id: int, *, max_depth: int) -> int:
    """Queue the pages a report found but did not visit, for Continue scan.

    Pages over its page limit (never queued: ``_consider_url`` stops at the
    limit) and pages not reached before it was stopped (Stop empties the
    queue) are only in ``crawl_known_urls``. Each linked page within
    ``max_depth`` is queued at its own depth, shallowest first, as the scan
    found them. Pages only the sitemap names are left to
    ``_queue_sitemap_pages``, which queues them after the links run out, as
    in any scan. Its failed pages go back separately (``queue.retry_failed``).

    A page already in the queue keeps its place (the dedupe key). Returns
    how many were queued.
    """
    queued = 0
    for page in crawl_coverage.unvisited_pages(conn, scan_id=scan_id):
        if not page.linked or page.min_depth > max_depth:
            continue
        job_id = queue.enqueue(
            conn,
            JOB_KIND,
            {"url": page.url, "depth": page.min_depth, "scan_id": scan_id},
            dedupe_key=_dedupe_key(scan_id, page.url),
        )
        if job_id is not None:
            queued += 1
    if queued:
        log.info("crawl.missed_pages_queued", scan_id=scan_id, count=queued)
    return queued


def retry_failed_pages(conn: sqlite3.Connection, scan_id: int) -> int:
    """Put a report's pages that could not be loaded back in the queue.

    For Continue scan: pages whose checks failed (``queue.retry_failed``),
    and saved pages that got no answer, a "not now" answer or a bot check
    (``load_problems.continue_tries_again``), each with its tries back. Their
    jobs were completed when they were saved, and kept, so each goes back
    to pending under its own dedupe key. Returns how many.
    """
    retried = queue.retry_failed(conn, JOB_KIND, scan_id=scan_id)
    retried += queue.retry_completed(
        conn,
        [
            _dedupe_key(scan_id, str(row["url"]))
            for row in conn.execute(
                "SELECT p.url_normalized AS url FROM pages p WHERE p.scan_id = ? AND "  # noqa: S608
                + load_problems.CONTINUE_TRIES_AGAIN_SQL,
                (scan_id,),
            ).fetchall()
        ],
    )
    return retried


def _has_outstanding_work(conn: sqlite3.Connection, scan_id: int) -> bool:
    """True while ``scan_id`` has a page waiting or checked out by a worker."""
    row = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM jobs WHERE state IN ('pending', 'leased') "
        "AND json_extract(payload_json, '$.scan_id') = ?) AS n",
        (scan_id,),
    ).fetchone()
    return bool(row["n"])


def _has_loaded_page(conn: sqlite3.Connection, scan_id: int) -> bool:
    """True when a page of ``scan_id`` has loaded, in this run or an earlier one.

    The connection watch holds a scan only after its site has answered once,
    so a continued scan that starts with no connection waits for it, while a
    new scan of an address that never answers fails at once.
    """
    row = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM pages WHERE scan_id = ? AND status_code IS NOT NULL) AS n",
        (scan_id,),
    ).fetchone()
    return bool(row["n"])


def _purge_out_of_scope_jobs(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    scope: HostScope,
    allow_subdomains: bool,
) -> int:
    """Delete pending ``fetch`` jobs for ``scan_id`` whose URL is out of scope.

    Returns the number of rows dropped. Safe to call on scans that don't
    have any stale jobs, no-op if every pending job still matches scope.
    """
    rows = conn.execute(
        "SELECT id, payload_json FROM jobs "
        "WHERE kind = ? AND state = 'pending' "
        "AND json_extract(payload_json, '$.scan_id') = ?",
        (JOB_KIND, scan_id),
    ).fetchall()
    stale: list[int] = []
    for row in rows:
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, ValueError):
            stale.append(int(row["id"]))
            continue
        url = str(payload.get("url") or "")
        if not url_policy.is_in_scope(url, scope, allow_subdomains=allow_subdomains):
            stale.append(int(row["id"]))
    if stale:
        placeholders = ",".join("?" * len(stale))
        conn.execute(
            f"DELETE FROM jobs WHERE id IN ({placeholders})",  # noqa: S608, ids only
            stale,
        )
        log.info("crawl.purge_out_of_scope", scan_id=scan_id, dropped=len(stale))
    return len(stale)


def _seed_queue(conn: sqlite3.Connection, scan_id: int, seed_url: str) -> None:
    crawl_coverage.note_known(conn, scan_id=scan_id, url=seed_url, depth=0, via="link")
    queue.enqueue(
        conn,
        JOB_KIND,
        {"url": seed_url, "depth": 0, "scan_id": scan_id},
        dedupe_key=_dedupe_key(scan_id, seed_url),
    )


def _dedupe_key(scan_id: int, url: str) -> str:
    return f"{JOB_KIND}:{scan_id}:{url}"


@dataclass(frozen=True)
class PageChecks:
    """The checks a crawl runs on each page in its browser, built once.

    The one set for every scan: a public scan's own browser and a sign-in
    scan's signed-in browser get the same checks, built by
    ``build_page_checks``. Until 2026-12-04 the sign-in scan built its own
    copy in ``web/server.py``; it had drifted (no wait limit for a page to
    go quiet, so 10 seconds instead of the scan's 2.5; no keyboard check
    limit; a missing axe bundle failed the whole scan).
    """

    axe_analyzer: AxeAnalyzer | None
    axe_level: AxeLevel
    wcag_version: WcagVersion
    keyboard_probe: KeyboardProbe | None
    responsive_probe: ResponsiveProbe | None
    focus_probe: FocusProbe | None
    markup_probe: MarkupProbe | None
    form_error_probe: ErrorIdentificationProbe | None
    visual_probe: VisualProbe | None
    interaction_probe: InteractionProbe | None
    search_explorer: SearchExplorer | None
    alfa_worker: AlfaWorker | None
    capture_screenshots: bool
    idle_timeout_ms: int
    # Not a check: how one waits for a person at a bot check. Here so both
    # kinds of scan pass it to their fetcher the same way.
    bot_check_pause: BotCheckPause | None = None

    def fetcher_kwargs(self) -> dict[str, Any]:
        """The page fetcher's arguments for these checks: ``JsFetcher``'s,
        and ``ManualAuthenticationSession.create_shared_js_fetcher``'s."""
        return {
            "axe_analyzer": self.axe_analyzer,
            "axe_level": self.axe_level,
            "wcag_version": self.wcag_version,
            "keyboard_probe": self.keyboard_probe,
            "responsive_probe": self.responsive_probe,
            "focus_probe": self.focus_probe,
            "markup_probe": self.markup_probe,
            "form_error_probe": self.form_error_probe,
            "visual_probe": self.visual_probe,
            "interaction_probe": self.interaction_probe,
            "search_explorer": self.search_explorer,
            "alfa_worker": self.alfa_worker,
            "capture_screenshots": self.capture_screenshots,
            "idle_timeout_ms": self.idle_timeout_ms,
            "bot_check_pause": self.bot_check_pause,
        }


async def build_page_checks(
    config: CrawlConfig,
    model_client: httpx.AsyncClient,
    notes: list[str],
    *,
    private: bool,
    alfa_in_tab: bool,
) -> PageChecks:
    """Build the checks every page gets, for a public or a sign-in scan.

    ``private`` is a sign-in scan: each check keeps page details out of the
    log (``suppress_diagnostics``), the form error check and the Alfa worker
    run in their private modes. ``alfa_in_tab`` is whether Alfa checks the
    crawler's own tab (``AlfaWorker``): not when a test injects its own
    fetcher. A note for the report goes into ``notes``.
    """
    # Build the axe analyzer once for the whole crawl. Reads the bundled
    # axe.min.js off disk; reuses the same JS source across every page so
    # we pay the 553 KB I/O cost once. A missing bundle is said in the
    # report's notes, and the crawl goes on with its other checks.
    axe_analyzer: AxeAnalyzer | None = None
    axe_level: AxeLevel = "AA"
    if config.axe_enabled:
        try:
            axe_analyzer = AxeAnalyzer.from_bundled(suppress_diagnostics=private)
            if config.axe_level in ("A", "AA", "AAA"):
                axe_level = config.axe_level  # type: ignore[assignment]
            else:
                log.warning("crawl.axe_level_invalid", requested=config.axe_level, used="AA")
        except FileNotFoundError as exc:
            log.warning("crawl.axe_disabled_missing_bundle", error=str(exc))
            notes.append("Axe scan disabled: bundle missing.")
    alfa_worker: AlfaWorker | None = None
    if config.alfa_enabled:
        state = alfa_availability()
        if not state.available:
            # A selected engine must never quietly become a clean result.
            raise RuntimeError(state.reason or "Siteimprove Alfa is unavailable.")
        # Pages opened in the crawler's browser: Alfa checks the crawler's
        # own tab, at load and in each state Click-Through opens, like axe.
        if alfa_in_tab:
            # One Alfa process per crawler worker (the developer's choice,
            # 2026-11-30): each worker's page states are checked as soon as
            # they are taken instead of queueing behind every other page's.
            alfa_worker = AlfaWorker(
                evaluate_timeout_s=config.alfa_timeout_s,
                chromium_path=await chromium_executable_path(),
                processes=config.workers,
                private=private,
            )
    # Browser checks, default on unless noted. Each is built once per crawl
    # and reused across all pages; they hold no state between pages.
    keyboard_probe = (
        KeyboardProbe(
            max_focusable=config.keyboard_probe_max_focusable,
            suppress_diagnostics=private,
        )
        if config.keyboard_probe_enabled
        else None
    )
    # SC 1.4.4/1.4.10/1.4.12 zoom, reflow and text spacing.
    responsive_probe = (
        ResponsiveProbe(suppress_diagnostics=private) if config.responsive_checks_enabled else None
    )
    # SC 2.4.11 focus not obscured.
    focus_probe = FocusProbe(suppress_diagnostics=private) if config.focus_checks_enabled else None
    # Page code check: read-only.
    markup_probe = (
        MarkupProbe(suppress_diagnostics=private) if config.markup_checks_enabled else None
    )
    # SC 3.3.1 form error check, off by default. One per crawl, so a form
    # repeated on every page (a footer sign-up) is checked once.
    form_error_probe = (
        ErrorIdentificationProbe(send_empty=config.form_send_empty_forms, private=private)
        if config.form_error_checks_enabled
        else None
    )
    # Visual pipeline probe. SC 2.2.2 (motion) is deterministic and always
    # runs; SC 1.3.2 (meaningful sequence) needs a vision model, so we attach
    # the provider only when one is reachable (else that check no-ops).
    visual_probe: VisualProbe | None = None
    if config.visual_checks_enabled:
        vision_provider = None
        if config.vlm_enabled:
            vision_provider = await build_vision_provider(config, model_client)
        visual_probe = VisualProbe(provider=vision_provider, suppress_diagnostics=private)
    # Click-Through: runs with axe, with Alfa in the crawler's tab, or both;
    # each state a click opens is checked by whichever rule check tools the
    # scan runs. Shares the crawl's one AxeAnalyzer.
    interaction_probe: InteractionProbe | None = None
    if config.interaction_checks_enabled:
        if axe_analyzer is None and alfa_worker is None:
            # Enabled but nothing to re-run in each state: said in the log
            # rather than leaving every page "probed" with no state reached.
            log.info(
                "interaction.unavailable",
                reason="no_rule_check_tool",
                hint=(
                    f"{CLICK_THROUGH} runs the rule check tools on each state a "
                    f"control reveals. Choose axe, Alfa or both to test "
                    f"{CLICK_THROUGH_STATES}."
                ),
            )
        else:
            interaction_probe = InteractionProbe(
                axe=axe_analyzer,
                alfa=alfa_worker,
                level=axe_level,
                version=config.wcag_version,
                max_clicks=config.interaction_max_clicks,
                max_repeated=config.interaction_max_repeated,
                max_depth=config.interaction_max_depth,
                # A scan that opted out of storing rendered pages has opted
                # out of storing revealed states too: they are the same
                # documents, from the same site, and in a sign-in scan they
                # are captured after sign-in. Refusing at the probe means the
                # bytes are never held either, rather than being gathered and
                # dropped at write.
                capture_states=config.store_rendered_html,
                # a11y-crawler matches one list against both URLs and control
                # labels, so an operator who blocks "Sign out" is protected
                # from the link and the button alike. The probe's own label
                # list stays in front: the URL defaults are path fragments
                # ("/logout") and would never match a rendered label alone.
                blocked_labels=DEFAULT_BLOCKED_LABELS + tuple(config.blocked_url_patterns),
                # A sign-in scan's log lines carry no page addresses (_page_fields).
                log_addresses=not config.browser_only,
            )
    return PageChecks(
        axe_analyzer=axe_analyzer,
        axe_level=axe_level,
        wcag_version=config.wcag_version,
        keyboard_probe=keyboard_probe,
        responsive_probe=responsive_probe,
        focus_probe=focus_probe,
        markup_probe=markup_probe,
        form_error_probe=form_error_probe,
        visual_probe=visual_probe,
        interaction_probe=interaction_probe,
        search_explorer=build_search_explorer(config, axe_analyzer, alfa_worker, signed_in=private),
        alfa_worker=alfa_worker,
        capture_screenshots=config.capture_screenshots,
        idle_timeout_ms=config.js_idle_timeout_ms,
    )


class _LazyJs:
    """Start the Playwright JsFetcher on first use, keep it alive for the crawl.

    Chromium startup costs ~1-2 seconds, so we don't pay it unless a page
    actually needs JS rendering (SPA bootstrap or a WAF challenge). If a
    caller injects a ready-made JsFetcher (a test), we use it directly and
    don't manage its lifecycle. A sign-in scan passes ``make`` instead: it
    builds the fetcher in the signed-in browser from the crawl's own checks.
    """

    def __init__(
        self,
        *,
        user_agent: str,
        checks: PageChecks | None = None,
        injected: JsFetcher | None = None,
        make: Callable[[PageChecks], JsFetcher] | None = None,
        headless: bool = True,
        minimized: bool = False,
        tabs: int = 1,
        sign_in: StartSignIn | None = None,
        address_rule: ScanAddressRule | None = None,
    ) -> None:
        self._user_agent = user_agent
        self._sign_in = sign_in
        self._address_rule = address_rule
        self._checks = checks
        self._fetcher: JsFetcher | None = injected
        self._owned = injected is None
        self._make = make
        self._headless = headless
        self._minimized = minimized
        self._tabs = tabs
        # One browser per crawl. Without the lock, every worker that asked
        # while the browser was still starting started a browser of its own:
        # a continued scan's queue is full from its first moment, so all its
        # workers ask at once. Only the last one was kept and closed, and in
        # "Open but minimized" each opened a window per worker then, so 10
        # workers left 100 windows open (2026-12-21).
        self._starting = asyncio.Lock()

    async def get(self) -> JsFetcher:
        if self._fetcher is not None:
            return self._fetcher
        async with self._starting:
            return await self._start()

    async def _start(self) -> JsFetcher:
        if self._fetcher is None:
            if self._checks is None:
                raise RuntimeError("A crawl that builds its own page fetcher needs its checks")
            fetcher = (
                self._make(self._checks)
                if self._make is not None
                else JsFetcher(
                    user_agent=self._user_agent,
                    headless=self._headless,
                    minimized=self._minimized,
                    tabs=self._tabs,
                    http_credentials=(
                        self._sign_in.playwright_credentials() if self._sign_in else None
                    ),
                    address_rule=self._address_rule,
                    **self._checks.fetcher_kwargs(),
                )
            )
            await fetcher.__aenter__()
            self._fetcher = fetcher
        return self._fetcher

    @property
    def browser_closed(self) -> bool:
        """True when the crawl's browser has started and then gone away.

        Read with a default because a test may inject a stand-in fetcher
        that has no browser to lose.
        """
        if self._fetcher is None:
            return False
        return bool(getattr(self._fetcher, "browser_closed", False))

    async def shutdown(self) -> None:
        if self._owned and self._fetcher is not None:
            await self._fetcher.__aexit__(None, None, None)
            self._fetcher = None


def build_search_explorer(
    config: CrawlConfig,
    axe: AxeAnalyzer | None,
    alfa: AlfaWorker | None = None,
    *,
    signed_in: bool = False,
) -> SearchExplorer | None:
    if config.search is None:
        return None
    if (axe is None and alfa is None) or not config.js_enabled or not config.js_eager:
        raise ValueError(
            "Configured searches require browser rendering and a rule check tool "
            "(axe or Alfa) that checks the crawler's own tab."
        )
    if not search_url_allowed(config.search, config.seed_url, whole_host=config.whole_host):
        raise ValueError("Search page must be inside the scan scope.")
    scope = url_policy.build_scope(
        config.seed_url,
        whole_host=config.whole_host,
        subdomain_rule=config.subdomain_rule,
        host_pattern=config.host_pattern,
    )

    def can_visit(url: str) -> bool:
        try:
            parts = urlsplit(url)
            if parts.username or parts.password:
                return False
            candidate = url_policy.normalize(url)
            return (
                url_policy.is_in_scope(candidate, scope, allow_subdomains=config.allow_subdomains)
                and not url_policy.is_blocked(candidate, config.blocked_url_patterns)
                and not url_policy.is_excluded(candidate, config.excluded_scopes)
            )
        except ValueError:
            return False

    explorer = SearchExplorer(
        config.search,
        entry_url=config.start_url or url_policy.normalize_seed_url(config.seed_url),
        can_visit=can_visit,
        axe=axe,
        level=config.axe_level,  # type: ignore[arg-type]
        version=config.wcag_version,
        alfa=alfa,
    )
    # The form says so before the sign-in starts (``server._search_setup_refusal``).
    if signed_in and may_hold_secret(explorer.entry_url):
        raise ValueError("The address of the search page can hold a secret.")
    return explorer


@dataclass(slots=True)
class _PageLinks:
    """The links of one visited page, and how deep the page is."""

    # The page's own address, and the one it sent the browser to, if any.
    addresses: tuple[str, ...]
    # The depth its job was queued with, then the one its links were last
    # followed from.
    depth: int
    # Where the links were read, for the log.
    source: str
    links: tuple[str, ...]


@dataclass
class _WorkerContext:
    conn: sqlite3.Connection
    config: CrawlConfig
    scope: HostScope
    scan_id: int
    limiter: HostLimiter
    robots: RobotsChecker
    static: PageFetcher
    js: _LazyJs | None
    downloader: ImageDownloaderProtocol
    # Shared content-addressed store. Used to persist per-finding element
    # screenshots captured at scan time (the hash lands on the finding row).
    blob_store: BlobStore
    ocr: OcrConfig | None
    vlm: VlmConfig | None
    in_flight: int
    summary: CrawlSummary
    # Whether the pages are behind a sign-in (_consider_url).
    signed_in: bool = False
    # Jobs a worker has taken whose page is not counted yet: the page limit
    # counts them as taken, so workers never start more pages than it
    # allows (see _worker).
    unfetched: set[int] = field(default_factory=set)
    # Phase 9+: list of per-criterion semantic analyzers to run per
    # page. Empty when ``config.semantic_enabled`` is False, the
    # provider can't reach Ollama, or no SC is registered.
    semantic_analyzers: list[Any] = field(default_factory=list)
    # The report's Documents tab; None when the scan does not record them.
    linked_files: LinkedFileTracker | None = None
    # Set when the crawl's browser has gone away (the app quitting, or the
    # browser crashing). Workers stop and the scan ends interrupted, so it
    # can be continued (see _worker).
    browser_closed: bool = False
    # The sitemap's pages: set when the start's sitemaps have been read. The
    # pages they list are queued when the links run out
    # (_queue_sitemap_pages). Set from the start, so a context with no
    # sitemap reader never waits for one; the crawl clears it only when it
    # starts the reader. Unset by default, a worker built without the reader
    # (as in test_worker_browser_closed) waited forever once its queue ran
    # out.
    sitemap_read: asyncio.Event = field(default_factory=lambda: _set_event())
    sitemap_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # The crawl's sitemap reader, and the folders it still has to look in
    # for sitemaps (_read_folder_sitemaps). None when the crawl reads no
    # sitemap, as in a context built for a test.
    sitemap_reader: SitemapReader | None = None
    sitemap_folders: FolderQueue | None = None
    # A report made before migration 0055 kept no list of where its pages
    # pointed: the folder reader first finds it again in the page code the
    # report saved (``_recall_sitemap_places``).
    recall_saved_pages: bool = False
    # Set once the folder reader has read the places an earlier run of the
    # report left unread (_read_kept_places). The start's sitemaps wait for
    # it in a continued run. Set from the start, so a crawl that has none,
    # or a context built for a test, never waits.
    kept_places_read: asyncio.Event = field(default_factory=lambda: _set_event())
    # Set while the folder reader is not reading (waiting, or not started).
    sitemap_idle: asyncio.Event = field(default_factory=lambda: _set_event())
    sitemap_task: asyncio.Task[None] | None = None
    # Workers not finished. Once none is, the folder reader finishes what is
    # waiting, guesses included, and ends.
    workers_running: int = 0
    sitemap_queued: bool = False
    # Pages visited before the sitemaps had been read (_follow_nearer_pages),
    # and the addresses they link to, each once: a menu is on every page.
    before_sitemap: list[_PageLinks] = field(default_factory=list)
    kept_links: dict[str, str] = field(default_factory=dict)
    # Whether the site can still be reached. A page that fails to load is
    # checked against it before it is recorded; when the site cannot be
    # reached the page goes back to the queue and the workers wait
    # (``audit.crawler.connection``). The default has no site, so it never
    # holds a worker: a context built without it (as in the worker tests)
    # records failed pages at once, as before.
    connection: ConnectionWatch = field(default_factory=ConnectionWatch)
    # Holds the workers while a person passes a bot check; None in a scan
    # with no window (``audit.crawler.bot_check_pause``).
    bot_check_pause: BotCheckPause | None = None


async def _build_vlm(
    config: CrawlConfig,
    client: httpx.AsyncClient,
    provider: VlmProvider | None,
) -> VlmConfig | None:
    """Resolve a :class:`VlmConfig` or log a reason for skipping."""
    if not config.vlm_enabled:
        return None
    if provider is not None:
        return VlmConfig(provider=provider)
    ollama = OllamaProvider(
        client,
        model=config.vlm_model,
        base_url=config.vlm_base_url,
        prompt_name=config.vlm_prompt_name,
        concurrency=config.vlm_concurrency,
        backend=config.model_backend,
    )
    if not await ollama.healthy():
        log.warning(
            "vlm.unavailable",
            model=config.vlm_model,
            base_url=config.vlm_base_url,
            hint="Ollama daemon not running or model not pulled; continuing without VLM.",
        )
        return None
    return VlmConfig(provider=ollama)


async def build_vision_provider(
    config: CrawlConfig,
    client: httpx.AsyncClient,
) -> OllamaVisionProvider | None:
    """Build the SC 1.3.2 vision provider, or None if no model is reachable.

    Reuses the configured ``vlm_model`` (a vision model) + base URL. The
    health probe avoids hammering a dead daemon once per page.
    """
    provider = OllamaVisionProvider(
        client,
        model=config.vlm_model,
        base_url=config.vlm_base_url,
        concurrency=config.vlm_concurrency,
        backend=config.model_backend,
    )
    if not await provider.healthy():
        log.warning(
            "visual.unavailable",
            model=config.vlm_model,
            hint="No reachable vision model; skipping the SC 1.3.2 visual probe.",
        )
        return None
    return provider


async def _build_semantic_analyzers(
    config: CrawlConfig,
    client: httpx.AsyncClient,
) -> tuple[Any, list[Any]]:
    """Build the per-criterion semantic analyzer list for this crawl.

    Returns ``(provider, analyzers)``. ``provider`` is the shared
    :class:`OllamaTextProvider` (or ``None`` if disabled / unhealthy);
    ``analyzers`` is the registered analyzers for
    ``config.semantic_criteria`` (or ``[]``).

    The semantic pass is opt-out: if Ollama isn't reachable, or no
    requested criterion has a registered analyzer yet, we log and
    return an empty list. The crawl continues without semantic
    findings, same graceful-skip semantics as the VLM and axe
    pipelines.
    """
    if not config.semantic_enabled:
        return None, []
    if not config.semantic_criteria:
        return None, []

    # Imports inside the function so the orchestrator module doesn't
    # depend on the semantic package at import time, the analyzer
    # is a Phase 9+ addition; importing eagerly would couple existing
    # crawl flow to a brand-new module.
    # Default model: pick from the model registry's text-default. The
    # per-criterion analyzer may override via its own pick when the
    # registry assigns a specialty model (e.g. SC 2.5.3 → 14B).
    from audit.analyzer.model_registry import get_pick
    from audit.analyzer.semantic.ollama_text import OllamaTextProvider
    from audit.analyzer.semantic.registry import build_analyzers

    default_model = config.semantic_model or get_pick(None, kind="text").primary
    provider = OllamaTextProvider(
        client,
        model=default_model,
        base_url=config.vlm_base_url,
        concurrency=config.semantic_concurrency,
        backend=config.model_backend,
        # The private llama.cpp service on a laptop answers slowly: give a
        # wording check the 5 minutes a fix suggestion gets
        # (Settings.suggestion_timeout_s default), not 2. A timeout is not
        # retried (OllamaBase.retry_timeouts), so this is the longest one
        # request can hold the page (developer, 2026-11-19).
        timeout_s=PRIVATE_AI_TIMEOUT_S if config.model_backend == "llama_cpp" else 120.0,
    )
    if not await provider.healthy():
        log.warning(
            "semantic.unavailable",
            model=default_model,
            base_url=config.vlm_base_url,
            hint=(
                "Ollama daemon not running or model not pulled; "
                "continuing without semantic analyzers."
            ),
        )
        return None, []

    analyzers = build_analyzers(
        config.semantic_criteria, provider, model_override=config.semantic_model
    )
    if not analyzers:
        log.warning(
            "semantic.no_registered_analyzers",
            requested=list(config.semantic_criteria),
            hint="None of the requested criteria are registered yet.",
        )
        return None, []
    return provider, analyzers


async def _worker(ctx: _WorkerContext) -> None:
    """Lease and process jobs until both queue and peers are idle."""
    # A documents-only run visits no page; the document check runs after.
    if not ctx.config.visit_pages:
        return
    while True:
        if ctx.browser_closed:
            return
        # No new page while the site cannot be reached: one worker checks
        # it every few seconds, the rest wait here, and all go on when it
        # answers (audit.crawler.connection).
        await ctx.connection.wait_until_back()
        # Nor while a person passes a bot check: the next page would meet it
        # too (audit.crawler.bot_check_pause).
        if ctx.bot_check_pause is not None:
            await ctx.bot_check_pause.wait_until_over()
        # Pages being loaded count as taken. Counting only loaded pages let
        # each idle worker start another page while the first ones were
        # still loading or in their checks: a 2-page scan saved 7, and a
        # 10-page one 17, each with its full AI checks (2026-11-19).
        # A page being loaded may still fail and not count, so wait for it
        # rather than stop one page short.
        if _page_limit_reached(ctx, taken=len(ctx.unfetched)):
            if _page_limit_reached(ctx) or not ctx.unfetched:
                return
            await asyncio.sleep(0.05)
            continue
        job = queue.lease(ctx.conn, JOB_KIND, lease_secs=120, scan_id=ctx.scan_id)
        if job is None:
            # Pages waiting to be tried again (load_problems) are pending but
            # not ready: they do not hold back the sitemap's pages, and they
            # keep the crawl open until their last try.
            if ctx.in_flight == 0 and _ready_pages(ctx) == 0:
                # The links have run out: the sitemap's pages no link led
                # to come next (_queue_sitemap_pages). The crawl ends only
                # when they are done too, and the folder reader has no more
                # folders to look in: a folder's sitemap may list more.
                await _queue_sitemap_pages(ctx)
                pending = queue.pending_count(ctx.conn, JOB_KIND, scan_id=ctx.scan_id)
                if ctx.in_flight == 0 and pending == 0:
                    if not _finding_sitemap_pages(ctx):
                        return
                    await asyncio.sleep(0.2)
                elif _ready_pages(ctx) == 0:
                    # Only pages waiting for their next try: check twice a
                    # second, not twenty times.
                    await asyncio.sleep(0.5)
                continue
            await asyncio.sleep(0.05)
            continue
        ctx.in_flight += 1
        ctx.unfetched.add(job.id)
        try:
            with live_progress.page(ctx.scan_id, str(job.payload["url"]), _tracked_checks(ctx)):
                await _process_job(ctx, job)
            queue.complete(ctx.conn, job.id)
        except TryPageAgain as again:
            # The page did not load and has tries left (load_problems). It
            # goes back in the queue to wait, the try counted, and this
            # worker takes the next page meanwhile.
            queue.try_later(ctx.conn, job.id, wait_seconds=again.wait_seconds, error=again.why)
            live_progress.forget_page(ctx.scan_id, str(job.payload["url"]))
            log.info(
                "crawl.page_try_again",
                id=job.id,
                tries=job.attempts,
                wait_seconds=again.wait_seconds,
                why=again.why,
            )
        except ConnectionLostError:
            # The site could not be reached when this page failed, so the
            # page is not recorded as one that could not be loaded. It goes
            # back to the queue without using a try, as with a closed
            # browser below, and is checked once the connection is back.
            # Recording it failed every waiting page of report 25 in 7
            # minutes after the Wi-Fi dropped (2026-12-10).
            queue.release(ctx.conn, job.id)
            live_progress.forget_page(ctx.scan_id, str(job.payload["url"]))
        except Exception as exc:  # record and move on
            if ctx.js is not None and ctx.js.browser_closed:
                # Not the page's fault, so the page keeps its tries and the
                # crawl stops. Counting them failed every waiting page of
                # scan 71 in 40 seconds when the app restarted: 8 workers
                # took page after page and each failed at once on the dead
                # browser (2026-11-17). Relaunching the browser was the other
                # option; when the app is quitting it would only race the
                # shutdown, and a crash is rare enough that continuing the
                # scan is a fair answer.
                if not ctx.browser_closed:
                    log.warning("crawl.browser_closed", id=job.id, error=str(exc))
                ctx.browser_closed = True
                queue.release(ctx.conn, job.id)
            else:
                log.warning("crawl.job_failed", id=job.id, error=str(exc))
                queue.fail(ctx.conn, job.id, str(exc))
                ctx.summary.errors += 1
                # Attempted, so not a page the report left out; it is in the
                # error count instead.
                with contextlib.suppress(sqlite3.Error):
                    crawl_coverage.set_outcome(
                        ctx.conn,
                        scan_id=ctx.scan_id,
                        url=str(job.payload["url"]),
                        outcome="failed",
                        depth=int(job.payload.get("depth") or 0),
                    )
        finally:
            ctx.in_flight -= 1
            ctx.unfetched.discard(job.id)


def _ready_pages(ctx: _WorkerContext) -> int:
    """Pages waiting in the queue that may be taken now, not waiting for
    their next try (``queue.try_later``)."""
    pending = queue.pending_count(ctx.conn, JOB_KIND, scan_id=ctx.scan_id)
    if pending == 0:
        return 0
    return pending - queue.waiting_count(ctx.conn, JOB_KIND, scan_id=ctx.scan_id)


def _tracked_checks(ctx: _WorkerContext) -> list[str]:
    """The checks the progress page follows for each page of this crawl.

    Keyed as the report's method ledger keys them. A check listed here that
    does not apply to a page (a browser check on a page that only loaded as
    plain HTML) ends that page as not run.
    """
    config = ctx.config
    checks: list[str] = []
    if ctx.js is not None:
        if config.axe_enabled:
            checks.append("axe")
        if config.markup_checks_enabled:
            checks.append("markup")
        if config.keyboard_probe_enabled:
            checks.append("keyboard")
        # The focus, motion and reading-order, and form error checks run in
        # the page's browser like the others, and each marks its cell
        # (js_fetcher). Untracked until 2026-11-30, they ran with no cell
        # reading "Checking", so a page in one of them looked finished but
        # for the document check (report 96).
        if config.focus_checks_enabled:
            checks.append("focus")
        if config.visual_checks_enabled:
            checks.append("visual")
        if config.responsive_checks_enabled:
            checks.append("responsive")
        if config.interaction_checks_enabled and (config.axe_enabled or config.alfa_enabled):
            checks.append("interaction")
        if config.form_error_checks_enabled:
            checks.append("forms")
        if config.alfa_enabled:
            checks.append("alfa")
    # Reading text in images runs with OCR alone; it needed the vision model
    # too to get a cell, so a scan with the model off read images untracked.
    if config.image_extraction_enabled and (ctx.ocr is not None or ctx.vlm is not None):
        checks.append("image")
    if ctx.semantic_analyzers:
        checks.append("semantic")
    # The document check: each page's document links, and the PDFs among
    # them not checked yet, checked with the page.
    if ctx.linked_files is not None:
        checks.append("documents")
    return checks


def _log_check_plan(
    config: CrawlConfig,
    *,
    axe: bool,
    alfa_in_tab: bool,
    interaction: bool,
    ocr: bool,
    vlm: bool,
    reading_order: bool,
    semantic: bool,
    documents: bool,
) -> None:
    """At scan start, log each check that will not run in this scan, and why.

    One ``check.not_run`` line with ``scope=scan`` per check: ``info`` when
    the person turned it off, ``warning`` when it was chosen but cannot run
    (a missing model, a missing file). Then one ``check.plan`` line naming
    what will run. Page-level reasons are logged as each page is saved.
    """
    protected = config.browser_only
    browser = config.js_enabled

    def off(check: str, reason: str = "Turned off in this scan's settings.") -> None:
        check_log.not_run(check, scope="scan", reason=reason, protected=protected, chosen=True)

    def broken(check: str, reason: str, **extra: Any) -> None:
        check_log.not_run(check, scope="scan", reason=reason, protected=protected, **extra)

    no_browser = "Needs the browser, and this scan does not open pages in one."
    runs: list[str] = []
    if not config.axe_enabled:
        off("axe", "Not chosen as the rule check tool.")
    elif not browser:
        broken("axe", no_browser)
    elif not axe:
        broken("axe", "The bundled axe-core script is missing, so axe cannot run.")
    else:
        runs.append("axe")
    if not config.alfa_enabled:
        off("alfa", "Not chosen as the rule check tool.")
    elif not browser:
        broken("alfa", no_browser)
    elif not alfa_in_tab:
        # Only a crawl given a ready-made browser (tests) has no Alfa
        # snapshot in its tab. Alfa has no other way to check a page.
        broken("alfa", "This scan's browser was set up without Alfa, so Alfa cannot run.")
    else:
        runs.append("alfa")
        log.info(
            "check.plan_alfa",
            capture="crawler_tab",
            reason=(
                "Alfa checks the crawler's own tab, at load and in each page state "
                "Click-Through or site search opens."
            ),
        )
    for check, enabled in (
        ("markup", config.markup_checks_enabled),
        ("keyboard", config.keyboard_probe_enabled),
        ("focus", config.focus_checks_enabled),
        ("responsive", config.responsive_checks_enabled),
        ("forms", config.form_error_checks_enabled),
    ):
        if not enabled:
            off(check)
        elif not browser:
            broken(check, no_browser)
        else:
            runs.append(check)
    if not config.interaction_checks_enabled:
        off("interaction")
    elif not browser:
        broken("interaction", no_browser)
    elif not interaction:
        broken(
            "interaction",
            "Click-Through needs a rule check tool (axe or Alfa), and this scan has none.",
        )
    else:
        runs.append("interaction")
    if not config.visual_checks_enabled:
        off("visual")
    elif not browser:
        broken("visual", no_browser)
    else:
        runs.append("visual")
        if not reading_order:
            broken(
                "visual",
                "The visual reading order part needs the vision model, which is turned off "
                "or not reachable; the motion part still runs.",
                part="reading_order",
            )
    if not config.image_extraction_enabled:
        off("image")
    else:
        runs.append("image")
        if not config.ocr_enabled:
            off("ocr")
        elif not ocr:
            broken("ocr", "The text-in-images reader (OCR) could not be set up.")
        if not config.vlm_enabled:
            off("vision", "The vision model check is turned off.")
        elif not vlm:
            broken(
                "vision",
                "The vision model is not reachable, or its model is not installed, so images "
                "are not sorted by what their text is for.",
            )
    if not config.semantic_enabled:
        off("semantic")
    elif not semantic:
        broken(
            "semantic",
            "The AI wording review's model service is not reachable or its model is not installed.",
        )
    else:
        runs.append("semantic")
    if not config.linked_files_enabled:
        off("documents")
    elif not documents:
        broken("documents", "The document check is not available for this kind of scan.")
    else:
        runs.append("documents")
    log.info("check.plan", runs=runs, protected_context=protected or None)


# Checks that need the page open in the crawler's browser, by report key.
_BROWSER_CHECKS = (
    "axe",
    "alfa",
    "markup",
    "keyboard",
    "focus",
    "responsive",
    "visual",
    "forms",
    "interaction",
)


def _browser_checks_on(ctx: _WorkerContext) -> list[str]:
    """The browser checks this scan runs, by report key."""
    config = ctx.config
    on = {
        "axe": config.axe_enabled,
        "alfa": config.alfa_enabled,
        "markup": config.markup_checks_enabled,
        "keyboard": config.keyboard_probe_enabled,
        "focus": config.focus_checks_enabled,
        "responsive": config.responsive_checks_enabled,
        "visual": config.visual_checks_enabled,
        "forms": config.form_error_checks_enabled,
        "interaction": config.interaction_checks_enabled
        and (config.axe_enabled or config.alfa_enabled),
    }
    return [check for check in _BROWSER_CHECKS if on[check]]


def _log_page_checks_not_run(
    ctx: _WorkerContext,
    url: str,
    result: FetchResult,
    *,
    render_mode: str,
    browser_failure: str | None,
) -> None:
    """Log each check that will not run on this saved page, and why.

    Three page-level causes, each one line per check so the log can be
    searched by check: the page did not answer with a success; it is HTML
    but was read without the browser, so no browser check ran; or Click-
    Through started but could not finish. A non-HTML answer (a PDF, an
    image) is a linked file, not a page, and is left to the document check.
    """
    if not result.is_html:
        return
    if not result.is_ok:
        log_check_not_run(
            ctx,
            "page_checks",
            url=url,
            scope="page",
            reason=(
                f"The page answered with HTTP status {result.status_code}, not a "
                "success, so no check ran on it."
            ),
        )
        return
    if ctx.js is None:
        return
    if render_mode != "js":
        checks = _browser_checks_on(ctx)
        if not checks:
            return
        if browser_failure:
            reason = (
                "The page could not be opened in the browser, so it was read as plain HTML "
                f"and no browser check ran on it. Browser error: {browser_failure}"
            )
        else:
            reason = (
                "Fast scan read this page as plain HTML without the browser (it did not need "
                "scripts), so no browser check ran on it."
                if not ctx.config.js_eager
                else "The page was read as plain HTML without the browser, so no browser "
                "check ran on it."
            )
        # One line for the page, naming every browser check it did not get.
        log_check_not_run(
            ctx,
            "browser_checks",
            url=url,
            scope="page",
            reason=reason,
            checks=checks,
            chosen=not browser_failure and not ctx.config.js_eager,
        )
        return
    if "interaction" in _browser_checks_on(ctx):
        if not result.interaction_evaluated:
            log_check_not_run(
                ctx,
                "interaction",
                url=url,
                scope="page",
                reason=(
                    "Click-Through could not start its safety guard (the part that stops "
                    "it sending forms or leaving the site), so it pressed nothing on this page."
                ),
            )
        elif result.interaction_stopped_by:
            log_check_not_run(
                ctx,
                "interaction",
                url=url,
                scope="page",
                reason=(
                    "Click-Through stopped early on this page because of an error "
                    f"({result.interaction_stopped_by}). What it opened before then is kept."
                ),
            )


def _page_limit_reached(ctx: _WorkerContext, *, taken: int = 0) -> bool:
    """The page limit is used up: pages counted, plus ``taken`` not yet counted."""
    limit = ctx.config.max_pages
    return limit is not None and ctx.summary.pages_fetched + taken >= limit


async def _process_job(ctx: _WorkerContext, job: queue.Job) -> None:
    url: str = job.payload["url"]
    depth: int = int(job.payload["depth"])

    # Defensive re-check: jobs enqueued under a previous scope (e.g. before
    # the user added a path prefix, or before a server upgrade that tightened
    # scope rules) shouldn't be fetched. Cheaper than the robots call below.
    if not url_policy.is_in_scope(url, ctx.scope, allow_subdomains=ctx.config.allow_subdomains):
        ctx.summary.pages_skipped_scope += 1
        log.info("crawl.skipped", url=url, reason="out_of_scope")
        return

    # Re-checked here as well as at enqueue, for the same reason scope is:
    # a job may have been queued before the operator added a pattern, and a
    # redirect can land on a blocked URL that no link ever pointed at.
    if url_policy.is_blocked(url, ctx.config.blocked_url_patterns) or url_policy.is_excluded(
        url, ctx.config.excluded_scopes
    ):
        ctx.summary.pages_skipped_blocked += 1
        log.info("crawl.skipped", url=url, reason="blocklist")
        crawl_coverage.set_outcome(
            ctx.conn, scan_id=ctx.scan_id, url=url, outcome="blocked", depth=depth
        )
        return

    if not ctx.config.ignore_robots and not await ctx.robots.allowed(url):
        ctx.summary.pages_skipped_robots += 1
        log.info("crawl.skipped", url=url, reason="robots_txt")
        crawl_coverage.set_outcome(
            ctx.conn, scan_id=ctx.scan_id, url=url, outcome="blocked", depth=depth
        )
        return

    duplicate_of = _known_duplicate(ctx, url)
    if duplicate_of is not None:
        _skip_duplicate(ctx, url, duplicate_of, depth=depth, fetched=False)
        return

    # Logged before the fetch, not after, so the order pages are *visited* is
    # recoverable even when a later one fails or the process dies.
    log.info("crawl.navigating", url=url, depth=depth)
    # Why the browser could not open this page, for the log line that says
    # which browser checks did not run on it.
    browser_failure: str | None = None

    if ctx.js is not None and _renders_without_static_fetch(ctx, url):
        # One fetch, in the browser. The escalation below would otherwise
        # pull the whole document over HTTP first and discard the body.
        #
        # Outside the per-host throttle, exactly where the escalation it
        # replaces already ran. Browser renders have never been throttled;
        # putting one under the limiter here would quietly change crawl
        # politeness and cost about a second per page on a local target,
        # which is a separate decision from fetching each page once.
        try:
            result = await (await ctx.js.get()).fetch(url)
            render_mode = "js"
        except FetchError as exc:
            # A closed browser fails every page: stop the crawl (_worker)
            # rather than save this one without its browser checks.
            if ctx.js.browser_closed:
                raise
            _try_in_another_tab(job, exc)
            # Nor fall back when the site cannot be reached at all: the
            # page waits for the connection instead (_worker).
            await ctx.connection.check_after_failure()
            # Fall back to the plain fetch that was skipped. Escalation
            # always had a static result to keep when the browser failed,
            # and a degraded page beats no page at all.
            log.warning("crawl.js_fetch_failed", url=url, error=str(exc))
            browser_failure = str(exc)
            async with ctx.limiter.throttle(url):
                try:
                    result = await ctx.static.fetch(url)
                except FetchError as static_exc:
                    await ctx.connection.check_after_failure()
                    log.warning("crawl.fetch_failed", url=url, error=str(static_exc))
                    _no_answer(ctx, job, url, static_exc, render_mode="static", depth=depth)
                    return
            render_mode = "static"
    else:
        async with ctx.limiter.throttle(url):
            if ctx.config.browser_only:
                if ctx.js is None:
                    raise RuntimeError(
                        "Browser-only crawling requires an injected browser fetcher."
                    )
                try:
                    result = await (await ctx.js.get()).fetch(url, pace=ctx.limiter.pace)
                    render_mode = "js"
                except FetchError as exc:
                    # A closed browser is not this page failing (_worker),
                    # and neither is a site that cannot be reached at all.
                    if ctx.js.browser_closed:
                        raise
                    _try_in_another_tab(job, exc)
                    await ctx.connection.check_after_failure()
                    # The class only, never the message or the URL. A protected
                    # target's address and a failure string can both carry session
                    # detail, which is why this branch stays quiet where its public
                    # sibling logs ``error=str(exc)``. Dropping the type as well
                    # overcorrected: every cause -- DNS, a navigation timeout, a
                    # closed context, the rendered-size cap -- arrived as one
                    # indistinguishable line, and the UI could only tell the
                    # operator to read a log that said nothing.
                    log.warning(
                        "crawl.js_fetch_failed",
                        protected_context=True,
                        error_type=type(exc).__name__,
                    )
                    _no_answer(ctx, job, url, exc, render_mode="js", depth=depth)
                    return
            else:
                try:
                    result = await ctx.static.fetch(url)
                except FetchError as exc:
                    await ctx.connection.check_after_failure()
                    log.warning("crawl.fetch_failed", url=url, error=str(exc))
                    _no_answer(ctx, job, url, exc, render_mode="static", depth=depth)
                    return
                render_mode = "static"

    # The server's copy of a page goes into UTF-8 before anything reads it. A
    # default scan replaces that copy with the browser's, so it does this only
    # where the browser fails (below).
    if render_mode != "js" and (ctx.js is None or not ctx.config.js_eager):
        result = result.in_utf_8()

    # Already rendered above (browser-only, or the direct-render path) means
    # there is nothing to escalate.
    if render_mode != "js" and ctx.js is not None and _should_escalate_to_js(ctx, result):
        try:
            js_fetcher = await ctx.js.get()
            result = await js_fetcher.fetch(url, pace=ctx.limiter.pace)
            render_mode = "js"
        except FetchError as exc:
            # A closed browser is not this page failing (_worker). Nor is a
            # site that stopped answering between the two loads: the page
            # is checked again, with its browser checks, once it answers.
            if ctx.js.browser_closed:
                raise
            _try_in_another_tab(job, exc)
            await ctx.connection.check_after_failure()
            log.warning("crawl.js_fetch_failed", url=url, error=str(exc))
            browser_failure = str(exc)
            result = result.in_utf_8()

    problem, bot_check = _answer_problem(url, result)
    if load_problems.tries_again_in_run(result, problem) and load_problems.has_tries_left(
        job.attempts
    ):
        # "Not now" from the site: wait as long as it asks, or longer each
        # try, and let other pages go on (load_problems).
        raise TryPageAgain(
            load_problems.wait_before_next_try(job.attempts, result.retry_after),
            f"http_{result.status_code}",
        )

    duplicate_of = _fetched_duplicate(ctx, url, result)
    if duplicate_of is not None:
        _skip_duplicate(ctx, url, duplicate_of, depth=depth, fetched=True)
        return

    page_id = _record_page(
        ctx,
        url,
        status_code=result.status_code,
        result=result,
        render_mode=render_mode,
        problem=problem,
        bot_check=bot_check,
        depth=depth,
    )
    ctx.summary.pages_fetched += 1
    # The site answered, so a later failure may mean the connection is lost.
    await ctx.connection.page_loaded()
    ctx.unfetched.discard(job.id)
    _log_page_checks_not_run(
        ctx, url, result, render_mode=render_mode, browser_failure=browser_failure
    )
    if result.search_result is not None and page_id is not None:
        repo.record_search_run(
            ctx.conn, scan_id=ctx.scan_id, page_id=page_id, outcome=result.search_result.outcome
        )
        _persist_interaction(
            ctx,
            page_id=page_id,
            findings=result.search_result.findings,
            states=0,
            screenshots={},
            count_page=False,
        )
    # A linked file the crawler fetched itself: an in-scope PDF or Office
    # file, or an address with no extension that answered with a file's
    # Content-Type. HTML answers too: a ".pdf" address that answers with an
    # error page or a sign-in page is a file that could not be checked. The
    # crawl's own handling of the response does not change.
    if ctx.linked_files is not None:
        await ctx.linked_files.record_response(
            url=url,
            status_code=result.status_code,
            content_type=result.content_type,
            body=result.sent or result.body,
            # Only a plain HTTP response carries the file's own bytes; a
            # browser's is the page it rendered around them.
            complete=render_mode == "static",
        )
    redirected = bool(result.url and result.url != url)
    landing: str | None = None
    if redirected:
        ctx.summary.pages_redirected += 1
        landing = _mark_landing_visited(ctx, result.url, depth=depth)
    auth_wall = load_problems.is_sign_in_page(url, result)
    if auth_wall:
        ctx.summary.pages_auth_wall += 1
    # One line per page, always. Reconstructing a failed scan from database
    # rows afterwards meant comparing HTML hashes to discover that three
    # different application URLs had all returned the same login markup.
    # This states it outright, at the moment it happens.
    log.info(
        "crawl.page",
        requested=url,
        landed=result.url if redirected else None,
        status=result.status_code,
        title=_extract_title(result.body) if result.is_html else None,
        bytes=len(result.sent or result.body or b""),
        render=render_mode,
        auth_wall=auth_wall,
    )

    if (
        ctx.config.image_extraction_enabled
        and result.is_html
        and result.is_ok
        and page_id is not None
    ):
        try:
            # Inside the ``try``: an error must leave this block, or the
            # scan's progress page says "Done" for a check that failed.
            with live_progress.check("image"):
                extraction = await process_page(
                    ctx.conn,
                    page_id=page_id,
                    scan_id=ctx.scan_id,
                    page_url=result.url,
                    body=result.body,
                    downloader=ctx.downloader,
                    ocr=ctx.ocr,
                    vlm=ctx.vlm,
                )
        except Exception as exc:
            # Costs the page its images and nothing else, like any other
            # check that fails on a page. Until 2026-12-24 the error went on
            # from here: the page was loaded three times, and the results of
            # its other checks, its links and its documents were lost.
            log_check_not_run(
                ctx,
                "image",
                scope="page",
                url=result.url,
                reason=check_log.failure(
                    "Reading the page's images", exc, protected=ctx.config.browser_only
                ),
            )
            extraction = PageExtractionResult(errors=1)
        ctx.summary.images_persisted += extraction.images_persisted
        ctx.summary.svg_text_hits += extraction.svg_text_hits
        ctx.summary.image_errors += extraction.errors
        ctx.summary.ocr_analyzed += extraction.ocr_analyzed
        ctx.summary.ocr_text_candidates += extraction.ocr_text_candidates
        ctx.summary.vlm_classified += extraction.vlm_classified
        ctx.summary.vlm_errors += extraction.vlm_errors

    # Browser and semantic evidence is independent of image extraction.
    # Login scans intentionally disable protected-image persistence by
    # default, but axe, keyboard, responsive, focus, Alfa, and semantic work
    # must still be retained for every successfully rendered HTML page.
    if result.is_html and result.is_ok and page_id is not None:
        # Persist axe-core violations attached by JsFetcher. Static fetches
        # never carry violations (axe needs a browser); we count an axe-page
        # only when violations is a real attached tuple, even an empty one
        # , that distinguishes "we scanned and found nothing" from "we
        # never scanned this page." JsFetcher always returns a tuple after
        # a successful axe run, so the proxy here is `render_mode == "js"`
        # AND axe was on.
        # A page axe failed on (result.axe_checked is False) is not counted
        # as checked: an empty result there is not "nothing found". The
        # fetcher logged the reason.
        if render_mode == "js" and ctx.config.axe_enabled and result.axe_checked is not False:
            _persist_axe(
                ctx,
                page_id=page_id,
                violations=result.axe_violations,
                screenshots=result.screenshots,
            )

        # Alfa is a distinct ACT-rule engine, not an axe wrapper. A page
        # opened in the crawler's browser was snapshotted in that tab, at
        # load and in each state Click-Through opened, like axe
        # (``result.alfa_checks``); those checks finish here. A page read
        # without a browser gets no Alfa check, as it gets no axe check
        # (``_log_page_checks_not_run`` names both). Until 2026-12-07 Alfa
        # opened its own browser for such a page: a second copy of the page,
        # checked by one rule tool and not the other (the developer's
        # choice: Alfa uses the scan browser, like everything else).
        # States Alfa first saw an occurrence in: their tentative captures
        # are kept with the page's states below, so the inspector can show
        # an occurrence only Alfa found in the state it exists in.
        alfa_state_keys: set[str] = set()
        if result.alfa_checks is not None:
            with live_progress.check("alfa"):
                alfa_outcome = await settle_alfa(result.alfa_checks)
            alfa_state_keys = {item.state_key for item in alfa_outcome.revealed if item.state_key}
            _persist_alfa_outcome(
                ctx,
                page_id=page_id,
                url=result.url,
                outcome=alfa_outcome,
                screenshots=result.screenshots,
            )

        # SC 2.1.2 keyboard-trap probe. Only runs when the page was
        # JS-rendered (the probe needs a live page; static fetches
        # have no FetchResult.keyboard_traps populated). On by default;
        # ``--skip-keyboard`` disables. Persist via the dedicated
        # keyboard helper so the row is tagged ``pipeline='keyboard'``.
        if render_mode == "js" and ctx.config.keyboard_probe_enabled:
            _persist_keyboard(
                ctx,
                page_id=page_id,
                traps=result.keyboard_traps,
                screenshots=result.screenshots,
            )

        # Responsive/zoom/text-spacing probe (SC 1.4.4/1.4.10/1.4.12).
        # Same gating shape as the keyboard probe; rows are tagged
        # ``pipeline='responsive'``.
        if (
            render_mode == "js"
            and ctx.config.responsive_checks_enabled
            and result.responsive_check_ran
        ):
            _persist_responsive(
                ctx,
                page_id=page_id,
                findings=result.responsive_findings,
                screenshots=result.screenshots,
            )

        # SC 2.4.11 focus-obscured probe. Same gating; rows tagged
        # ``pipeline='focus'``.
        if render_mode == "js" and ctx.config.focus_checks_enabled:
            _persist_focus(
                ctx,
                page_id=page_id,
                findings=result.focus_findings,
                screenshots=result.screenshots,
                ran=result.focus_check_ran,
            )

        # Page code check. Rows tagged ``pipeline='markup'``; the page is
        # counted only when the check ran on it.
        if render_mode == "js" and ctx.config.markup_checks_enabled and result.markup_check_ran:
            _persist_markup(
                ctx,
                page_id=page_id,
                findings=result.markup_findings,
                screenshots=result.screenshots,
            )

        # SC 3.3.1 form error check. Rows tagged ``pipeline='forms'``.
        if render_mode == "js" and ctx.config.form_error_checks_enabled:
            _persist_form_errors(
                ctx,
                page_id=page_id,
                findings=result.form_findings,
                screenshots=result.form_screenshots,
                ran=result.form_check_ran,
                outcomes=result.form_outcomes,
            )

        # SC 1.3.2 visual probe. Rows tagged ``pipeline='visual'``.
        if render_mode == "js" and ctx.config.visual_checks_enabled:
            _persist_visual(
                ctx,
                page_id=page_id,
                findings=result.visual_findings,
                screenshots=result.screenshots,
                motion_ran=result.motion_check_ran,
                reading_order_ran=result.reading_order_check_ran,
            )

        # Interaction probe. Unlike the probes above these are NOT tagged
        # with their own pipeline: what the probe found is an axe
        # violation, so it goes down the ordinary axe path and inherits
        # its (page_id, rule_id, target_hash) dedupe. All that is added is
        # ``revealed_by``.
        if (
            render_mode == "js"
            and ctx.config.interaction_checks_enabled
            and result.interaction_evaluated
        ):
            _persist_interaction(
                ctx,
                page_id=page_id,
                findings=result.interaction_findings,
                states=result.interaction_states,
                screenshots=result.screenshots,
                # A tuple, never None: this pass owns the page's states, and an
                # empty one legitimately means it captured none this time.
                captures=_states_to_keep(
                    result.interaction_captures,
                    result.interaction_tentative_captures,
                    alfa_state_keys | {item.state_key for item in result.state_findings},
                ),
            )
            _persist_state_findings(
                ctx, page_id=page_id, url=result.url, findings=result.state_findings
            )
            # The per-page ledger is written even when the sweep produced no
            # findings: "37 of 52 controls operated, stopped by the click
            # budget" is the part of an exploratory pass a reader has to be
            # able to check, and a clean page would otherwise record nothing.
            try:
                repo.record_interaction_run(
                    ctx.conn,
                    scan_id=ctx.scan_id,
                    page_id=page_id,
                    controls_found=result.interaction_controls,
                    clicks_attempted=result.interaction_clicks_attempted,
                    clicks_succeeded=result.interaction_clicks_succeeded,
                    controls_operated=result.interaction_controls_operated,
                    states=result.interaction_states,
                    blocked_controls=result.interaction_blocked_controls,
                    limits=result.interaction_limits,
                    dialogs_opened=result.interaction_dialogs_opened,
                    dialogs_stuck=result.interaction_dialogs_stuck,
                    detail=result.interaction_detail,
                )
            except (sqlite3.Error, ValueError) as exc:
                log.warning(
                    "interaction.coverage_persist_failed",
                    page_id=page_id,
                    error=str(exc),
                )

        # Phase 9+: per-criterion semantic analyzers. Works on both
        # static and JS-rendered fetches because the first wave is
        # selectolax-based (the HTML body is enough). Later phases
        # adding contrast / focus-visible analyzers will check
        # ``render_mode == 'js'`` themselves before running.
        if ctx.semantic_analyzers:
            with live_progress.check("semantic"):
                await _run_semantic(ctx, page_id=page_id, result=result)

    if not result.is_html or not result.is_ok:
        return
    # Before the depth and page limits: a page at the last depth still links
    # to files, and its files are checked even though its pages are not.
    if ctx.linked_files is not None and page_id is not None:
        # "documents" on the progress page (Document check): this page's
        # document links found now, and the PDFs among them that no earlier
        # page had checked, downloaded and checked in the background. The
        # worker does not wait for them; the check is marked done when they
        # are (live_progress.later).
        documents_done = live_progress.later("documents")
        ctx.linked_files.record_page(
            page_id=page_id,
            base_url=result.url,
            body=result.body,
            revealed=result.revealed_links,
        )
        ctx.linked_files.queue_page(page_id, documents_done)
    # Links are read even past the depth or page limit. They are not queued
    # then, but they are recorded, so the report can count the pages it knew
    # of and did not visit instead of silently stopping at the limit
    # (_consider_url applies both limits).
    page = _PageLinks(
        addresses=(url,) if landing is None else (url, landing),
        depth=depth,
        source=result.url,
        links=_links_on(result),
    )
    # The sitemaps put no page nearer than _SITEMAP_DEPTH, so one that near
    # needs no second look.
    if depth > _SITEMAP_DEPTH and not ctx.sitemap_read.is_set():
        page.links = tuple(ctx.kept_links.setdefault(link, link) for link in page.links)
        ctx.before_sitemap.append(page)
    await _enqueue_children(ctx, page)
    # Where the page says its site's sitemaps are: a sitemap file it names,
    # or its site's home folder (_read_folder_sitemaps).
    if ctx.sitemap_folders is not None:
        taken = ctx.sitemap_folders.add_hints(sitemap_hints(result.url, result.body))
        # Kept, so a continued run reads what this one does not get to.
        sitemap_places.record(ctx.conn, ctx.scan_id, taken)


def _shortest_depth(ctx: _WorkerContext, page: _PageLinks) -> int:
    """The fewest steps from the start to ``page`` known by now.

    The sitemaps are read beside the workers, so a page that a link queued at
    the last depth can turn out, while it waits or loads, to be one step from
    the start. Its own links are then within the depth limit, and must not be
    refused as too deep. The same holds when the page sent the browser on, and
    the sitemap lists the address it ended at.
    """
    known = [
        crawl_coverage.get_known(ctx.conn, scan_id=ctx.scan_id, url=address)
        for address in page.addresses
    ]
    return min([page.depth, *(state.min_depth for state in known if state is not None)])


# Upper bound on the rendered HTML retained per page (uncompressed bytes, as
# the server sent them: a page can get longer when it is put into UTF-8).
# Pages above this are dropped (``rendered_html`` = NULL) and the inspector
# falls back to an on-demand render. Bounds storage without changing crawl
# behavior or the reproduction of findings.
_MAX_STORED_HTML_BYTES = 2_000_000


def _compress_html(body: bytes, sent: bytes | None = None) -> bytes | None:
    """Gzip the rendered document for storage, or None if too large to keep.

    ``compresslevel=1`` is deliberate: HTML is highly redundant, so level 1
    already captures most of the ratio (typically within ~10-15% of level 9)
    at a fraction of the CPU cost, this runs once per page on a crawl that
    may visit thousands of pages. ``mtime=0`` keeps the bytes deterministic
    so identical documents always compress identically.
    """
    if not body or len(sent or body) > _MAX_STORED_HTML_BYTES:
        return None
    return gzip.compress(body, compresslevel=1, mtime=0)


def _record_page(
    ctx: _WorkerContext,
    url: str,
    *,
    status_code: int | None,
    result: FetchResult | None,
    render_mode: str,
    depth: int,
    problem: str | None = None,
    bot_check: str | None = None,
) -> int | None:
    title = _extract_title(result.body) if result and result.is_html else None
    html_hash = result.html_hash if result and result.body else None
    # Persist the rendered document so the inspector can open instantly instead
    # of re-launching a browser. Only HTML bodies are kept; non-HTML (a PDF) or
    # over-bound pages leave the column NULL and fall back to on-demand render.
    # A scan configured with ``store_rendered_html=False`` never compresses or
    # writes the document at all.
    rendered_html = (
        _compress_html(result.body, result.sent)
        if result and result.is_html and ctx.config.store_rendered_html
        else None
    )
    # The requested URL stays the row's identity, dedupe, resume, and the
    # job queue are all keyed on it. Where the request actually ended up is
    # recorded alongside, and only when it moved: without it a redirected
    # page is indistinguishable from one that was really scanned, which is
    # how a login form came to be filed under an application URL.
    landed = result.url if result is not None else None
    final_url = landed if landed and landed != url else None
    page_id = repo.upsert_page(
        ctx.conn,
        scan_id=ctx.scan_id,
        final_url=final_url,
        url_normalized=url,
        status_code=status_code,
        title=title,
        render_mode=render_mode,
        html_hash=html_hash,
        rendered_html=rendered_html,
        load_problem=problem,
        bot_check=bot_check,
    )
    crawl_coverage.set_outcome(
        ctx.conn, scan_id=ctx.scan_id, url=url, outcome="visited", depth=depth
    )
    if ctx.config.store_rendered_html:
        # The saved copy's CSS goes with the saved copy: none when the copy
        # was not kept (too large, not HTML), and a re-fetch replaces it.
        styles = (
            _store_styles(ctx, result.styles)
            if rendered_html is not None and result is not None and result.styles is not None
            else None
        )
        try:
            repo.set_page_styles(ctx.conn, scan_id=ctx.scan_id, page_id=page_id, styles=styles)
        except (sqlite3.Error, ValueError) as exc:
            # The inspector falls back to the live site's CSS without it.
            log.warning("styles.persist_failed", page_id=page_id, error_type=type(exc).__name__)
        # The frames go with the saved copy too: none when the copy was not
        # kept, and a re-fetch replaces them.
        frames = result.frames if rendered_html is not None and result is not None else ()
        try:
            repo.replace_page_frames(ctx.conn, scan_id=ctx.scan_id, page_id=page_id, frames=frames)
        except (sqlite3.Error, ValueError) as exc:
            # The inspector shows a note in place of each frame without them.
            log.warning("frames.persist_failed", page_id=page_id, error_type=type(exc).__name__)
    return page_id


def _try_in_another_tab(job: queue.Job, exc: FetchError) -> None:
    """Put a page back in the queue when it lost its tab part way.

    Without this it was read again without a browser, so it got no browser
    checks, and at a bot check that plain answer was the check's own page: a
    person who closed one tab had its page saved as blocked, though they
    passed the check a moment later (2026-12-24). At once, not after a wait:
    nothing is wrong with the site.
    """
    lost = isinstance(exc, TabClosedError) or (isinstance(exc, PageGivenUpError) and exc.try_again)
    if lost and load_problems.has_tries_left(job.attempts):
        raise TryPageAgain(0, "tab_lost")


def _no_answer(
    ctx: _WorkerContext,
    job: queue.Job,
    url: str,
    exc: FetchError,
    *,
    render_mode: str,
    depth: int,
) -> None:
    """A page that got no answer while its site could still be reached.

    Raises :class:`TryPageAgain` while the page has tries left and another
    could help; else saves it as not loaded, with why when the error says
    (``load_problems.problem_of_error``).
    """
    given_up = isinstance(exc, PageGivenUpError) and not exc.try_again
    hopeless = given_up or load_problems.could_not_be_asked(exc)
    if load_problems.has_tries_left(job.attempts) and not hopeless:
        raise TryPageAgain(load_problems.wait_before_next_try(job.attempts), "no_answer")
    ctx.summary.errors += 1
    _record_page(
        ctx,
        url,
        status_code=None,
        result=None,
        render_mode=render_mode,
        problem=load_problems.problem_of_error(exc),
        depth=depth,
    )


def _landed_normalized(url: str, result: FetchResult) -> str:
    """Where the request for ``url`` ended, normalized as page addresses are."""
    landed = result.url or url
    try:
        return url_policy.normalize(landed)
    except ValueError:
        return landed


def _answer_problem(
    url: str, result: FetchResult
) -> tuple[load_problems.LoadProblem | None, BotCheckService | None]:
    """What the page's answer says its code cannot: a bot check or a sign-in."""
    return load_problems.problem_of_answer(
        result,
        sent_to_sign_in=load_problems.sent_to_sign_in(url, _landed_normalized(url, result), result),
    )


def _store_styles(ctx: _WorkerContext, snapshot: StyleSnapshot) -> StoredStyles | None:
    """Write a snapshot's sheets to the blob store; None if any write fails.

    Content-addressed, so a site's shared CSS is stored once however many
    pages use it. All or nothing: a copy styled by half its sheets would look
    plausible and wrong, while no row makes the inspector fall back openly.
    """
    refs: list[SheetRef] = []
    try:
        for sheet in snapshot.sheets:
            digest, _rel = ctx.blob_store.store(sheet.css.encode("utf-8"), "text/css")
            refs.append(SheetRef(sha256=digest, media=sheet.media, source_url=sheet.source_url))
    except Exception as exc:  # pragma: no cover - defensive
        log.warning("styles.blob_failed", error_type=type(exc).__name__)
        return None
    return StoredStyles(
        sheets=tuple(refs), complete=snapshot.complete, fingerprint=snapshot.fingerprint
    )


def _extract_title(body: bytes) -> str | None:
    try:
        tree = HTMLParser(body)
    except Exception:  # selectolax can raise on exotic inputs
        return None
    node = tree.css_first("title")
    if node is None:
        return None
    text = (node.text() or "").strip()
    return text or None


def _links_on(result: FetchResult) -> tuple[str, ...]:
    """Every address the page leads to, each once.

    Reads links, image-map areas and button-only navigation from the page
    (see ``audit.crawler.links``), plus the addresses Click-Through or search
    revealed in the browser.
    """
    found: dict[str, None] = {}
    for href in [*discover_links(result.url, result.body), *result.discovered_urls[:1000]]:
        if not href:
            continue
        try:
            found[url_policy.normalize(urljoin(result.url, href))] = None
        except ValueError:
            continue
    return tuple(found)


async def _enqueue_children(ctx: _WorkerContext, page: _PageLinks) -> None:
    """Record every address the page leads to, and queue the ones to visit.

    Called even at the depth or page limit: the addresses are then recorded,
    not queued (``_consider_url``). Calling it again for the same page queues
    nothing twice.
    """
    page.depth = _shortest_depth(ctx, page)
    for link in page.links:
        await _consider_url(ctx, link, depth=page.depth + 1, via="link", source=page.source)


async def _follow_nearer_pages(ctx: _WorkerContext) -> None:
    """Follow the links of pages again that turned out to be nearer to the start.

    The first pages are visited while the sitemaps are still being read. When
    these put such a page nearer, its links are nearer too, and so are the
    pages behind them, visited or not: some were refused as too deep and are
    within the limit after all. Each turn lowers a depth, so this ends. No page
    is loaded again.
    """
    while nearer := [
        page for page in ctx.before_sitemap if _shortest_depth(ctx, page) < page.depth
    ]:
        for page in nearer:
            await _enqueue_children(ctx, page)


async def _consider_url(
    ctx: _WorkerContext,
    normalized: str,
    *,
    depth: int,
    via: crawl_coverage.Via,
    source: str,
) -> bool:
    """Record one discovered address; queue it if it should be visited now.

    Returns True when the address was not known before. Every in-scope
    address is recorded, refused or not, so the report can count it: one
    blocked by robots.txt or the blocklist as blocked, one beyond the depth
    limit or found after the page limit as not visited.

    A sitemap address is recorded and checked here but never queued:
    ``_queue_sitemap_pages`` queues the ones still not visited once the links
    run out (links first, the sitemap fills in).
    """
    # a11y-crawler filters at link discovery and again at enqueue; those
    # are one step here, so the check sits at the single point where a
    # discovered link becomes a queued job.
    refused: str | None = url_policy.link_refusal(
        normalized,
        ctx.scope,
        allow_subdomains=ctx.config.allow_subdomains,
        blocked_patterns=ctx.config.blocked_url_patterns,
        excluded_scopes=ctx.config.excluded_scopes,
    )
    if refused is None and ctx.signed_in and may_hold_secret(normalized):
        refused = "may_hold_secret"
    # A link whose address names a document (a .pdf, .docx, a Google
    # file) is not a page: the crawl does not fetch it. The document
    # check (when on) downloads and checks it in the background, and it
    # never takes a slot of the page cap or a line in Pages visited
    # (2026-11-14, the developer's decision: a 50-page cap means 50 web
    # pages). With the document check off, it is not downloaded at all.
    # An address with no extension that answers with a file's
    # Content-Type is still fetched, and recognised then. The same holds
    # for a document a sitemap lists, so it is not counted as a page found.
    if refused in ("document", "out_of_scope"):
        log.debug("crawl.link_refused", url=normalized, source=source, reason=refused)
        return False
    if refused is not None:
        # Counted here, not only at lease time: a link refused before it
        # is ever queued is the common case (a sign-out control sits in
        # the header of every page), and a summary that reported zero
        # would tell the operator the blocklist had done nothing.
        ctx.summary.pages_skipped_blocked += 1
        log.info("crawl.link_refused", url=normalized, source=source, reason=refused)
        known = crawl_coverage.note_known(
            ctx.conn, scan_id=ctx.scan_id, url=normalized, depth=depth, via=via
        )
        crawl_coverage.set_outcome(
            ctx.conn, scan_id=ctx.scan_id, url=normalized, outcome="blocked", depth=depth
        )
        return known.new
    known = crawl_coverage.note_known(
        ctx.conn, scan_id=ctx.scan_id, url=normalized, depth=depth, via=via
    )
    # Its folders may have sitemaps of their own (_read_folder_sitemaps).
    if ctx.sitemap_folders is not None:
        ctx.sitemap_folders.add_address(normalized)
    if known.outcome is not None:
        return known.new
    # Checked once, when first known, rather than queued and refused at lease
    # time: the refusal costs no queue slot and is counted once per page.
    if not ctx.config.ignore_robots and not await ctx.robots.allowed(normalized):
        ctx.summary.pages_skipped_robots += 1
        log.info("crawl.link_refused", url=normalized, source=source, reason="robots_txt")
        crawl_coverage.set_outcome(
            ctx.conn, scan_id=ctx.scan_id, url=normalized, outcome="blocked", depth=depth
        )
        return known.new
    if via == "sitemap":
        return known.new
    # The shortest route the crawl knows: a page the sitemap lists is one
    # step from the start (_SITEMAP_DEPTH) even when a link reaches it
    # deeper, so its own links are followed as a sitemap-only page's are.
    depth = min(depth, known.min_depth)
    if depth > ctx.config.max_depth or _page_limit_reached(ctx):
        return known.new
    queue.enqueue(
        ctx.conn,
        JOB_KIND,
        {"url": normalized, "depth": depth, "scan_id": ctx.scan_id},
        dedupe_key=_dedupe_key(ctx.scan_id, normalized),
    )
    # Which page produced this link. A crawl that visits somewhere
    # unexpected is only explainable if the page that offered the link
    # is recorded alongside it.
    log.info("crawl.enqueued", url=normalized, source=source, depth=depth)
    return known.new


# A sitemap page is one step from the start: reached without a click, and
# its own links are followed like any page's.
_SITEMAP_DEPTH = 1


def _start_sitemap_reading(ctx: _WorkerContext, client: httpx.AsyncClient, seed_url: str) -> None:
    """Give the crawl its sitemap reader, and the places to look in later.

    One reader for the whole crawl, so its caps are the crawl's and no file
    is read twice. Names tried in a folder, and a sitemap a page links to,
    follow robots.txt unless the scan ignores it. A crawl whose link depth
    reaches no sitemap page reads only the start's sitemaps, as before, for
    the report's counts.

    A crawl that continues a report (the developer, 2026-12-19: "when doing
    continue scans, if sitemap is not scanned you need to scan it") starts
    with what the report's pages pointed to and no run read yet: a run that
    was stopped, reached its sitemap caps or time limit, or closed with the
    app, left them (``sitemap_places``, migration 0055). They are read
    first, even before the start's sitemaps (``_read_kept_places``). The
    ones read are not read again, nor guessed: their pages are already in
    the report, and Continue scan visits them. Then the folders of every
    address the report found, as guesses. A report made before 0055 kept
    no such list; the folder reader finds it again in the page code the
    report saved (``_recall_sitemap_places``).
    """
    allowed = ctx.robots.allowed if not ctx.config.ignore_robots else _always_allowed
    ctx.sitemap_reader = SitemapReader(client, throttle=ctx.limiter.throttle, allowed=allowed)
    if ctx.config.max_depth < _SITEMAP_DEPTH:
        return
    folders = FolderQueue(seed_url, ctx.scope.path_prefix)
    for url in sitemap_places.read_places(ctx.conn, ctx.scan_id):
        folders.drop(url)
    not_read = sitemap_places.not_read(ctx.conn, ctx.scan_id)
    folders.add_hints(not_read)
    for url in crawl_coverage.known_addresses(ctx.conn, scan_id=ctx.scan_id):
        folders.add_address(url)
    if not sitemap_places.kept(ctx.conn, ctx.scan_id):
        if _has_saved_pages(ctx.conn, ctx.scan_id):
            ctx.recall_saved_pages = True
        else:
            sitemap_places.mark_kept(ctx.conn, ctx.scan_id)
    ctx.sitemap_folders = folders
    if not_read.sitemaps or not_read.homes or ctx.recall_saved_pages:
        # The folder reader reads them before the start's sitemaps.
        ctx.kept_places_read.clear()


def _has_saved_pages(conn: sqlite3.Connection, scan_id: int) -> bool:
    """Whether a page of ``scan_id`` has its page code saved."""
    row = conn.execute(
        "SELECT 1 FROM pages WHERE scan_id = ? AND rendered_html IS NOT NULL LIMIT 1", (scan_id,)
    ).fetchone()
    return row is not None


#: Saved pages read at a time when a report's places are found again.
_RECALL_BATCH = 50


async def _recall_sitemap_places(ctx: _WorkerContext, places: FolderQueue) -> None:
    """Find again where a report's pages point, from the page code it saved.

    For a report made before migration 0055, which kept no list: without
    it, its continued run would never come back to the sitemaps its first
    run did not get to. Each saved page is read as it was when visited
    (``sitemap_hints``), off the event loop, a batch at a time; what is
    found is kept, so the next run does not read the pages again. A page
    with no saved copy (the scan chose not to store rendered pages) adds
    nothing. Stopped before the end, it starts again next time.
    """
    after = 0
    found = 0
    while True:
        batch = list(
            sitemap_places.saved_pages(ctx.conn, ctx.scan_id, after=after, limit=_RECALL_BATCH)
        )
        if not batch:
            break
        for hints in await asyncio.to_thread(_hints_of_saved_pages, batch):
            taken = places.add_hints(hints)
            sitemap_places.record(ctx.conn, ctx.scan_id, taken)
            found += len(taken.sitemaps) + len(taken.homes)
        after = batch[-1][0]
    sitemap_places.mark_kept(ctx.conn, ctx.scan_id)
    log.info("crawl.sitemap_places_recalled", scan_id=ctx.scan_id, places=found)


def _hints_of_saved_pages(batch: list[tuple[int, str, bytes]]) -> list[SitemapHints]:
    """Where each saved page points; a copy that cannot be read is skipped."""
    hints: list[SitemapHints] = []
    for _page_id, url, saved in batch:
        try:
            body = as_text(gzip.decompress(saved))
        except (OSError, EOFError):
            continue
        hints.append(sitemap_hints(url, body))
    return hints


async def _always_allowed(_url: str) -> bool:
    return True


async def _record_sitemap_addresses(ctx: _WorkerContext, urls: list[str]) -> int:
    """Record the in-scope addresses a sitemap listed, without queueing them.

    How many were new to the crawl.
    """
    new = 0
    for raw in urls:
        try:
            normalized = url_policy.normalize(raw)
        except ValueError:
            continue
        if await _consider_url(
            ctx, normalized, depth=_SITEMAP_DEPTH, via="sitemap", source="sitemap"
        ):
            new += 1
    ctx.summary.pages_from_sitemap += new
    return new


async def _read_sitemap_pages(ctx: _WorkerContext, seed_url: str) -> None:
    """Record the in-scope pages the start's sitemaps list, without queueing them.

    Runs beside the workers, so reading the sitemaps never delays the first
    page. Each sitemap file takes its own turn of the host's rate limit, like
    a page. A failure here only loses the sitemap; the crawl goes on from
    links. ``ctx.sitemap_read`` is set however it ends.

    What the sitemaps list can put pages visited by then nearer to the start,
    so their links are looked at once more (``_follow_nearer_pages``).
    """
    try:
        if ctx.sitemap_reader is None:
            return
        # In a continued run, the places the report's pages pointed to and
        # no run read come first: the report already has the start's
        # sitemap pages, and reading those again first could use up the
        # reader's caps every time (_read_kept_places).
        await ctx.kept_places_read.wait()
        if ctx.sitemap_task is not None and ctx.sitemap_task.cancelled():
            return  # the sitemap search's time ran out while it read them
        live_progress.reading_sitemaps(ctx.scan_id, reading=True)
        info = await ctx.robots.get_info(seed_url)
        urls = list(
            dict.fromkeys(
                await ctx.sitemap_reader.read_site(
                    seed_url, info.sitemaps, path_prefix=ctx.scope.path_prefix
                )
            )
        )
        new = await _record_sitemap_addresses(ctx, urls)
        log.info("crawl.sitemaps_read", listed=len(urls), new=new)
        await _follow_nearer_pages(ctx)
    except Exception as exc:
        log.warning("crawl.sitemap_failed", error_type=type(exc).__name__)
    finally:
        live_progress.reading_sitemaps(ctx.scan_id, reading=False)
        # At once after the last look, so no page visited in between is missed.
        ctx.sitemap_read.set()
        ctx.before_sitemap.clear()
        ctx.kept_links.clear()


async def _read_folder_sitemaps(ctx: _WorkerContext) -> None:
    """Look for sitemaps where the crawl leads: where pages point, then folders.

    A sitemap can be in any folder (the developer, 2026-12-19): each WordPress
    site in a folder of rossweb.bus.umich.edu has its own, and the root's
    lists none of them. So the reader takes, in this order
    (``sitemap.FolderQueue``): a sitemap file a visited page names, each
    other host in scope (the start's set), each folder a visited page names
    as its site's home, and, last, the shallowest folders found addresses
    are in, as guesses. In a continued run, the places an earlier run left
    unread come before all of these, and before the start's sitemaps
    (``_read_kept_places``). A guess waits until no page is waiting to be
    visited (``_may_guess``), so the pages have said all they will first.
    The pages found are recorded like the start's sitemap pages and queued
    with them, when the links run out.

    Runs beside the workers and takes the site's rate limit like a page.
    When the workers end (the page limit is reached, or nothing is left) it
    goes on with what is waiting, guesses included, and then ends, so the
    pages found do not depend on when the limit was reached and Continue
    scan gets them all (the developer, 2026-12-19). It reads sitemaps only;
    no page is visited then. Its caps (``sitemap.MAX_SITEMAP_FOLDERS``,
    ``MAX_SITEMAP_GUESSES``, ``MAX_SITEMAP_FILES``) bound that time, and
    ``_SITEMAP_SEARCH_AFTER_PAGES_SECONDS`` ends it if a slow site
    stretches it. Stop scan ends it with the crawl. A failure in one place only loses that
    place. While it reads, the progress page says so
    (``live_progress.reading_sitemaps``).
    """
    reader, places = ctx.sitemap_reader, ctx.sitemap_folders
    if reader is None or places is None:
        return
    try:
        try:
            if ctx.recall_saved_pages:
                await _recall_sitemap_places(ctx, places)
            await _read_kept_places(ctx, reader, places)
        finally:
            ctx.kept_places_read.set()
        await ctx.sitemap_read.wait()
        # A closed browser ends the crawl (the app quitting, or a crash):
        # the search does not hold it open.
        while not reader.spent() and not ctx.browser_closed:
            if not reader.folders_left(guess=True):
                places.close("guess")
            if not reader.folders_left():
                places.close("home")
            place = places.pop(guesses=_may_guess(ctx))
            if place is None:
                if ctx.workers_running <= 0:
                    break
                _sitemap_reader_idle(ctx, idle=True)
                # Woken by a new place, or by the last worker ending; checked
                # again every half second in case guesses may start.
                places.waiting.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(places.waiting.wait(), timeout=0.5)
                continue
            _sitemap_reader_idle(ctx, idle=False)
            await _read_one_place(ctx, reader, place)
        if reader.spent():
            log.info("crawl.folder_sitemaps_cap_reached")
    finally:
        _sitemap_reader_idle(ctx, idle=True)


async def _read_kept_places(
    ctx: _WorkerContext, reader: SitemapReader, places: FolderQueue
) -> None:
    """Read, before anything else, the places an earlier run left unread.

    A continued run's places from ``sitemap_places``: what the report's
    pages pointed to that no run read. Read before the start's sitemaps,
    which the report has already read: read again first, they could use up
    the reader's caps (``MAX_SITEMAP_FILES``, ``MAX_SITEMAP_URLS``) every
    run on a large site, and Continue scan would never get to these. Sitemap
    files first, then homes, while the caps allow; what is left waits in
    ``places`` for the rest of the search. Nothing in a crawl's first run.
    """
    kept = sitemap_places.not_read(ctx.conn, ctx.scan_id)
    todo = [SitemapPlace(url, "sitemap") for url in kept.sitemaps]
    todo += [SitemapPlace(url, "home") for url in kept.homes]
    for place in todo:
        if reader.spent() or ctx.browser_closed:
            return
        if place.kind == "home" and not reader.folders_left():
            return  # only homes are left, and no folder may be tried
        places.drop(place.url)
        _sitemap_reader_idle(ctx, idle=False)
        await _read_one_place(ctx, reader, place)


async def _read_one_place(ctx: _WorkerContext, reader: SitemapReader, place: SitemapPlace) -> None:
    """Read the sitemaps at one place and record the pages they list.

    Kept as read (``sitemap_places``), so a continued run does not read it
    again, unless the reader's caps ran out during it: some of it may not
    have been read, and a continued run, with caps of its own, reads it
    again. A failure only loses the place, which stays unread.
    """
    await ctx.connection.wait_until_back()
    try:
        urls = await _read_place(ctx, reader, place)
        if not reader.spent():
            sitemap_places.mark_read(ctx.conn, ctx.scan_id, place.url)
        if urls:
            new = await _record_sitemap_addresses(ctx, urls)
            log.info(
                "crawl.folder_sitemaps_read",
                place=place.url,
                kind=place.kind,
                listed=len(urls),
                new=new,
            )
    except Exception as exc:
        log.warning(
            "crawl.folder_sitemap_failed",
            place=place.url,
            kind=place.kind,
            error_type=type(exc).__name__,
        )


async def _read_place(ctx: _WorkerContext, reader: SitemapReader, place: SitemapPlace) -> list[str]:
    """The addresses the sitemaps at one place list."""
    if place.kind == "sitemap":
        return await reader.read(place.url, site=place.url, ask_robots=True)
    if place.kind == "host":
        info = await ctx.robots.get_info(place.url)
        return await reader.read_site(place.url, info.sitemaps, path_prefix=ctx.scope.path_prefix)
    return await reader.read_folder(place.url, guess=place.kind == "guess")


def _may_guess(ctx: _WorkerContext) -> bool:
    """Whether the folder reader may try a folder no page pointed to.

    Only once no page is waiting to be visited or being visited: the pages
    still to come may name the folder's site, or show that it has none.
    """
    if ctx.workers_running <= 0:
        return True
    return ctx.in_flight == 0 and queue.pending_count(ctx.conn, JOB_KIND, scan_id=ctx.scan_id) == 0


def _sitemap_reader_idle(ctx: _WorkerContext, *, idle: bool) -> None:
    """Mark the folder reader idle or reading, for the workers and the progress page."""
    if idle:
        ctx.sitemap_idle.set()
    else:
        ctx.sitemap_idle.clear()
    live_progress.reading_sitemaps(ctx.scan_id, reading=not idle)


def _finding_sitemap_pages(ctx: _WorkerContext) -> bool:
    """Whether the folder reader may still record sitemap pages."""
    task, folders = ctx.sitemap_task, ctx.sitemap_folders
    if task is None or task.done() or folders is None:
        return False
    return not ctx.sitemap_idle.is_set() or len(folders) > 0


# The longest the sitemap search goes on once no page is left to visit. Its
# caps bound its requests (about 440 at most), but a site that answers each
# one slowly could still hold a finished scan open for an hour; three
# minutes is the caps' requests at the default two a second, with room.
_SITEMAP_SEARCH_AFTER_PAGES_SECONDS = 180.0


async def _counted_worker(ctx: _WorkerContext) -> None:
    """A worker; the last one to finish wakes the folder reader.

    Once no worker will visit a page (the page limit is reached, or nothing
    is left), the folder reader finishes the places waiting and ends
    (_read_folder_sitemaps); woken here, it sees that no worker is left. It
    is stopped if it is still reading after
    ``_SITEMAP_SEARCH_AFTER_PAGES_SECONDS``.
    """
    try:
        await _worker(ctx)
    finally:
        ctx.workers_running -= 1
        if ctx.workers_running <= 0 and ctx.sitemap_folders is not None:
            ctx.sitemap_folders.waiting.set()
            task = ctx.sitemap_task
            if task is not None and not task.done():
                asyncio.get_running_loop().call_later(
                    _SITEMAP_SEARCH_AFTER_PAGES_SECONDS, _stop_sitemap_search, task
                )


def _stop_sitemap_search(task: asyncio.Task[None]) -> None:
    """End a sitemap search that outlasted its time after the last page."""
    if not task.done():
        log.info("crawl.sitemap_search_time_up", seconds=_SITEMAP_SEARCH_AFTER_PAGES_SECONDS)
        task.cancel()


def _reads_sitemaps(config: CrawlConfig) -> bool:
    """Whether this crawl reads the site's sitemaps.

    Never for a scan that signs in, in either of its modes: the sitemap is
    read with the crawl's anonymous client, outside the signed-in session,
    and such a scan makes no anonymous request to the site. A sign-in scan
    that loads pages without scripts is not ``browser_only`` (its pages come
    through the signed-in browser's request client), but it is
    ``documents_signed_in``, so both are checked. The report says "A scan
    that signs in does not read the sitemap".

    Nor for a Continue scan run that only checks documents: it visits no
    page, so it has no use for the sitemap's addresses.
    """
    return (
        config.read_sitemaps
        and config.visit_pages
        and not config.browser_only
        and not config.documents_signed_in
    )


def _set_event() -> asyncio.Event:
    """An ``asyncio.Event`` that is already set."""
    event = asyncio.Event()
    event.set()
    return event


async def _queue_sitemap_pages(ctx: _WorkerContext) -> None:
    """Queue the sitemap's pages not visited yet, when the links run out.

    Links first, the sitemap fills in (the developer's decision,
    2026-11-30): a scan visits every page its links lead to, within its
    limits, exactly as a scan without sitemaps does, and only then the pages
    no link led to. Queued first instead, a sitemap longer than the page
    limit filled it, and a page found only by its links was never visited.
    A sitemap page the page limit then leaves out is counted as not visited.

    Every worker that finds the queue empty calls this, each time it does:
    a folder's sitemap read since (_read_folder_sitemaps) may have listed
    more. A page already queued is not queued again (the job's dedupe key).
    The lock makes the first worker do the work and the others wait for it,
    then find the queue filled (or still empty).
    """
    async with ctx.sitemap_lock:
        await ctx.sitemap_read.wait()
        if ctx.config.max_depth < _SITEMAP_DEPTH:
            return
        queued = 0
        for url in crawl_coverage.sitemap_not_visited(ctx.conn, scan_id=ctx.scan_id):
            job_id = queue.enqueue(
                ctx.conn,
                JOB_KIND,
                {"url": url, "depth": _SITEMAP_DEPTH, "scan_id": ctx.scan_id},
                dedupe_key=_dedupe_key(ctx.scan_id, url),
            )
            if job_id is not None:
                queued += 1
        if queued:
            log.info("crawl.sitemap_pages_queued", queued=queued)


def _is_queued(ctx: _WorkerContext, url: str) -> bool:
    """Whether the crawl has queued ``url`` (waiting, loading, or done)."""
    row = ctx.conn.execute(
        "SELECT 1 FROM jobs WHERE dedupe_key = ?", (_dedupe_key(ctx.scan_id, url),)
    ).fetchone()
    return row is not None


def _known_duplicate(ctx: _WorkerContext, url: str) -> str | None:
    """The page this address duplicates, decided before fetching it, or None.

    Two cases cost no request:

    * an earlier fetch was redirected here, so this page is already recorded
      under the address that led to it;
    * this is the slash-less spelling of a folder the crawl has visited or
      will visit (its twin is queued within the depth limit).
    """
    known = crawl_coverage.get_known(ctx.conn, scan_id=ctx.scan_id, url=url)
    if (
        known is not None
        and known.outcome == "visited"
        and not crawl_coverage.page_exists(ctx.conn, scan_id=ctx.scan_id, url=url)
    ):
        return crawl_coverage.page_landing_on(ctx.conn, scan_id=ctx.scan_id, url=url) or url
    twin = crawl_coverage.directory_twin(url)
    if twin is None:
        return None
    twin_state = crawl_coverage.get_known(ctx.conn, scan_id=ctx.scan_id, url=twin)
    if twin_state is None:
        return None
    if twin_state.outcome == "visited":
        return twin
    # Not visited yet: a duplicate only when the twin is queued. A twin known
    # only from a sitemap, or past a limit, may never be visited, and then
    # skipping this spelling would lose the page under both.
    if twin_state.outcome is None and _is_queued(ctx, twin):
        return twin
    return None


def _loose_key(url: str) -> str:
    """An address with letter case and a final slash ignored."""
    parts = urlsplit(url)
    path = (parts.path or "/").rstrip("/") or "/"
    return urlunsplit(parts._replace(path=path)).casefold()


def _fetched_duplicate(ctx: _WorkerContext, url: str, result: FetchResult) -> str | None:
    """The recorded page this fetch duplicates, or None.

    * A redirect to a page already recorded. A redirect to a sign-in page is
      kept as its own row, as before: that row is the evidence that the
      address sent the scan to a sign-in wall.
    * The same document (same content hash) as a recorded page whose address
      differs only in letter case or a final slash, as on servers that ignore
      case. Different content under such an address stays its own page.
    """
    landed = result.url or url
    landed_normalized = _landed_normalized(url, result)
    if landed_normalized != url:
        if load_problems.sent_to_sign_in(url, landed_normalized, result):
            return None
        existing = crawl_coverage.page_for_address(
            ctx.conn, scan_id=ctx.scan_id, url=landed_normalized, raw=landed
        )
        # Its own row, saved by an earlier try of this job (a redirect is
        # stored under the address requested), is not a duplicate: skipping
        # it would end the retry before its unfinished checks ran.
        if existing is not None and existing != url:
            return existing
    else:
        # Fetched directly while a redirect to it was in flight, and the
        # redirect was recorded first.
        landed_on = crawl_coverage.page_landing_on(ctx.conn, scan_id=ctx.scan_id, url=url)
        if landed_on is not None and not crawl_coverage.page_exists(
            ctx.conn, scan_id=ctx.scan_id, url=url
        ):
            return landed_on
    if not (result.is_ok and result.is_html and result.body):
        return None
    key = _loose_key(url)
    for other in crawl_coverage.pages_with_hash(
        ctx.conn, scan_id=ctx.scan_id, html_hash=result.html_hash
    ):
        if other != url and _loose_key(other) == key:
            return other
    return None


def _skip_duplicate(
    ctx: _WorkerContext, url: str, duplicate_of: str, *, depth: int, fetched: bool
) -> None:
    ctx.summary.pages_duplicate += 1
    log.info("crawl.skipped", url=url, reason="duplicate", same_as=duplicate_of, fetched=fetched)
    crawl_coverage.set_outcome(
        ctx.conn, scan_id=ctx.scan_id, url=url, outcome="duplicate", depth=depth
    )


def _mark_landing_visited(ctx: _WorkerContext, landed: str, *, depth: int) -> str | None:
    """Record where a redirect landed as visited, so it is not fetched again.

    Returns the address it is recorded under, or None when that is not a page
    of this scan.
    """
    try:
        normalized = url_policy.normalize(landed)
    except ValueError:
        return None
    if not url_policy.is_in_scope(
        normalized, ctx.scope, allow_subdomains=ctx.config.allow_subdomains
    ):
        return None
    crawl_coverage.set_outcome(
        ctx.conn, scan_id=ctx.scan_id, url=normalized, outcome="visited", depth=depth
    )
    return normalized


def _count_unvisited(ctx: _WorkerContext) -> None:
    """Store, on the scan, the known pages it did not visit, by reason."""
    try:
        counts = crawl_coverage.finalize(
            ctx.conn,
            scan_id=ctx.scan_id,
            max_depth=ctx.config.max_depth,
            page_limit_reached=_page_limit_reached(ctx),
        )
    except sqlite3.Error as exc:
        log.warning("crawl.coverage_count_failed", error_type=type(exc).__name__)
        return
    ctx.summary.unvisited_page_limit = counts.page_limit
    ctx.summary.unvisited_depth_limit = counts.depth_limit
    ctx.summary.unvisited_blocked = counts.blocked
    ctx.summary.unvisited_stopped = counts.stopped
    log.info(
        "crawl.unvisited",
        page_limit=counts.page_limit,
        depth_limit=counts.depth_limit,
        blocked=counts.blocked,
        stopped=counts.stopped,
    )


# File extensions a browser will download or hand to a viewer rather than
# render as a document. Only consulted to decide whether to skip the static
# fetch: everything here is served perfectly well by StaticFetcher, and
# routing it through Playwright turns a cheap GET into a navigation that can
# fail, open a viewer, or trigger a download prompt.
_NON_DOCUMENT_SUFFIXES = frozenset(
    {
        ".pdf",
        ".zip",
        ".gz",
        ".tar",
        ".rar",
        ".7z",
        ".dmg",
        ".exe",
        ".msi",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
        ".csv",
        ".rtf",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".avif",
        ".svg",
        ".ico",
        ".bmp",
        ".tiff",
        ".mp3",
        ".mp4",
        ".wav",
        ".avi",
        ".mov",
        ".webm",
        ".ogg",
        ".m4a",
        ".m4v",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".eot",
        ".json",
        ".xml",
        ".rss",
        ".atom",
        ".txt",
        ".md",
        ".css",
        ".js",
        ".map",
    }
)


def _is_document_url(url: str) -> bool:
    """Whether this URL plausibly names a document a browser should render.

    A heuristic on the path's extension, and only ever used to keep obvious
    non-documents on the static path. Content type is not knowable before
    fetching, so an extensionless PDF still looks like a document here; the
    cost of being wrong is one wasted navigation, not a wrong result.
    """
    path = urlsplit(url).path
    dot = path.rfind(".")
    if dot == -1 or "/" in path[dot:]:
        return True
    return path[dot:].lower() not in _NON_DOCUMENT_SUFFIXES


def _renders_without_static_fetch(ctx: _WorkerContext, url: str) -> bool:
    """Whether this page should go straight to the browser, skipping HTTP.

    True only when the browser would render this URL anyway: ``js_eager``
    makes :func:`_should_escalate_to_js` return True for every HTML
    response, so the static fetch's body is read and then discarded. That
    costs the target one extra request and one extra full body per page.

    Restricted to document-looking URLs. The frontier holds every in-scope
    ``href``, including PDFs, images and downloads, and those never escalate
    to the browser on the two-step path; sending them through Playwright
    would be a new behavior rather than a saved request.

    Off unless ``skip_static_when_rendering`` is set; see that field for why
    it is not the default. Not used for the browser-only path, which has its
    own branch and its own quieter error handling for protected targets.
    """
    return (
        ctx.config.skip_static_when_rendering
        and ctx.config.js_eager
        and not ctx.config.browser_only
        and _is_document_url(url)
    )


def _should_escalate_to_js(ctx: _WorkerContext, result: FetchResult) -> bool:
    """Decide whether a static fetch result warrants a re-fetch via Playwright.

    Three triggers, any of which is enough:
      * ``js_eager`` is on, the caller asked for JS on every page.
      * the static HTML clearly needs client rendering (SPA bootstrap).
      * the response looks like a WAF / bot-check interstitial.

    The static body still needs to be present so we aren't re-fetching
    binary responses or images.
    """
    if ctx.config.js_eager and result.is_html:
        return True
    body = result.body or b""
    if result.is_html and result.is_ok and is_js_only(body):
        return True
    return is_challenge_response(result.status_code, body, header=result.bot_check_header)


def _store_screenshot(
    ctx: _WorkerContext, target_hash: str, screenshots: Mapping[str, bytes]
) -> str | None:
    """Persist a finding's element screenshot to the blob store.

    Returns its content hash, or ``None`` when there's no screenshot for
    this finding or the store write fails.
    """
    return _store_png(ctx, screenshots.get(target_hash), target_hash)


def _store_png(ctx: _WorkerContext, png: bytes | None, target_hash: str) -> str | None:
    """Persist one screenshot's PNG bytes; its content hash, or ``None``."""
    if not png:
        return None
    try:
        content_hash, _rel = ctx.blob_store.store(png, "image/png")
        return content_hash
    except Exception as exc:  # pragma: no cover - defensive
        log.warning("screenshot.persist_failed", target_hash=target_hash, error=str(exc))
        return None


_P = ParamSpec("_P")
_R = TypeVar("_R")


def _batched_writes(
    fn: Callable[Concatenate[_WorkerContext, _P], _R],
) -> Callable[Concatenate[_WorkerContext, _P], _R]:
    """Commit a persistence helper's writes once instead of once per row.

    The crawl connection is in autocommit mode, so each `upsert_*` call
    below used to be its own transaction and its own WAL commit. A page
    carrying a hundred axe violations paid for a hundred commits to write
    one page's evidence.

    Safe to apply only because every helper it decorates is synchronous.
    All workers share one connection, so a transaction left open across an
    `await` would swallow whatever the next worker wrote.

    ``immediate``: a person can change the status of a large rule while the
    scan runs, and that holds the database for up to a few seconds. A helper
    that has read something in its transaction does not wait for it: SQLite
    fails its first write at once ("database is locked"), and the page lost
    those results.
    """

    @wraps(fn)
    def wrapper(ctx: _WorkerContext, /, *args: _P.args, **kwargs: _P.kwargs) -> _R:
        with write_batch(ctx.conn, immediate=True):
            return fn(ctx, *args, **kwargs)

    return wrapper


@_batched_writes
def _persist_axe(
    ctx: _WorkerContext,
    *,
    page_id: int,
    violations: tuple[AxeViolation, ...],
    screenshots: Mapping[str, bytes],
) -> None:
    """Write the page's axe violations to the DB + bump the scan counters.

    One DB statement per violation row keeps the code simple. The
    ``_batched_writes`` decorator makes the page's rows one commit rather
    than one commit each; an earlier version of this docstring claimed the
    worker already held such a transaction open, which was never true.

    A per-row sqlite3 error logs and drops that row; the rest of the page
    still lands.
    """
    for v in violations:
        try:
            repo.upsert_axe_violation(
                ctx.conn,
                page_id=page_id,
                scan_id=ctx.scan_id,
                rule_id=v.rule_id,
                wcag_sc=v.wcag_sc,
                wcag_scs=v.wcag_scs,
                wcag_level=v.wcag_level,
                impact=v.impact,
                help=v.help,
                help_url=v.help_url,
                target_selector=v.target_selector,
                failure_summary=v.failure_summary,
                html_snippet=v.html_snippet,
                target_hash=v.target_hash,
                screenshot_hash=_store_screenshot(ctx, v.target_hash, screenshots),
                engine_outcome=v.outcome,
            )
        except sqlite3.Error as exc:
            # One bad row must not kill the rest of the page's findings.
            log.warning(
                "axe.persist_failed",
                rule_id=v.rule_id,
                page_id=page_id,
                error=str(exc),
            )
    # The scan's violation total counts failures only. A "needs review"
    # result is not a violation; it reaches the report as a Not sure issue.
    failed = sum(1 for v in violations if v.outcome == "failed")
    repo.increment_scan_axe_counters(
        ctx.conn,
        scan_id=ctx.scan_id,
        pages_delta=1,
        violations_delta=failed,
    )
    ctx.summary.axe_pages_scanned += 1
    ctx.summary.axe_violations_total += failed


@_batched_writes
def _persist_interaction(
    ctx: _WorkerContext,
    *,
    page_id: int,
    findings: tuple[RevealedViolation, ...],
    states: int,
    screenshots: Mapping[str, bytes],
    count_page: bool = True,
    captures: tuple[StateCapture, ...] | None = None,
) -> None:
    """Write violations that only exist after a control was operated.

    Deliberately the same ``upsert_axe_violation`` the load-state pass
    uses, against the same ``page_id``. That is the entire dedupe story:
    a violation already recorded at load has the same target_hash here,
    hits ``ON CONFLICT``, and updates instead of inserting a second row.
    The probe filters those out before they ever reach this function, so
    the constraint is a backstop rather than the primary mechanism.

    ``captures`` is the markup of the states these findings were first seen
    in. ``None`` means this caller does not capture states at all (the
    configured-search pass) and must leave whatever is stored alone; a tuple,
    including an empty one, is the complete set for the page and replaces it.
    That distinction matters on a re-fetch: ``upsert_page`` has just overwritten
    the load-state HTML, so states held against the previous document would
    otherwise survive it.
    """
    if captures is not None:
        try:
            repo.replace_page_dom_states(
                ctx.conn,
                scan_id=ctx.scan_id,
                page_id=page_id,
                states=captures,
            )
            state_styles: dict[str, StoredStyles] = {}
            for capture in captures:
                if capture.styles is None:
                    continue
                stored = _store_styles(ctx, capture.styles)
                if stored is not None:
                    state_styles[capture.state_key] = stored
            repo.replace_state_styles(
                ctx.conn, scan_id=ctx.scan_id, page_id=page_id, styles=state_styles
            )
        except (sqlite3.Error, ValueError) as exc:
            # Evidence the report can do without. The findings below are not.
            log.warning(
                "interaction.states_persist_failed",
                page_id=page_id,
                error_type=type(exc).__name__,
            )

    for revealed in findings:
        v = revealed.violation
        try:
            repo.upsert_axe_violation(
                ctx.conn,
                page_id=page_id,
                scan_id=ctx.scan_id,
                rule_id=v.rule_id,
                wcag_sc=v.wcag_sc,
                wcag_scs=v.wcag_scs,
                wcag_level=v.wcag_level,
                impact=v.impact,
                help=v.help,
                help_url=v.help_url,
                target_selector=v.target_selector,
                failure_summary=v.failure_summary,
                html_snippet=v.html_snippet,
                target_hash=v.target_hash,
                screenshot_hash=_store_screenshot(ctx, v.target_hash, screenshots),
                revealed_by=revealed.revealed_by,
                revealed_state_key=revealed.state_key or None,
                engine_outcome=v.outcome,
            )
        except sqlite3.Error as exc:
            log.warning(
                "interaction.persist_failed",
                rule_id=v.rule_id,
                page_id=page_id,
                error=str(exc),
            )
    # These ARE axe violations, so they belong in the scan's axe total —
    # otherwise page_a11y_findings would hold more axe rows than the
    # counter claims. pages_delta stays 0: the page was already counted as
    # axe-scanned by the load-state pass, and counting it twice would make
    # "pages scanned" exceed the number of pages.
    # Failures only, as at load: a "needs review" result is not a violation.
    failed = sum(1 for revealed in findings if revealed.violation.outcome == "failed")
    repo.increment_scan_axe_counters(
        ctx.conn,
        scan_id=ctx.scan_id,
        pages_delta=0,
        violations_delta=failed,
    )
    # Mirrored into the in-memory summary so the CLI table and the DB
    # cannot disagree, with the interaction-specific counters kept
    # alongside so the report can still say how much clicking bought.
    ctx.summary.axe_violations_total += failed
    ctx.summary.interaction_pages_probed += int(count_page)
    ctx.summary.interaction_findings_total += len(findings)
    # States reached, not findings produced: a clean revealed state is still
    # coverage this scan gained over a load-time-only pass.
    ctx.summary.interaction_states_total += states
    repo.increment_scan_interaction_counters(
        ctx.conn, scan_id=ctx.scan_id, pages_delta=int(count_page), states_delta=states
    )


#: The summary's total for each check that also runs in page states.
_STATE_TOTALS = {
    "keyboard": "keyboard_traps_total",
    "responsive": "responsive_findings_total",
    "focus": "focus_findings_total",
    "markup": "markup_findings_total",
    "visual": "visual_findings_total",
    "forms": "form_error_findings_total",
}


@_batched_writes
def _persist_state_findings(
    ctx: _WorkerContext, *, page_id: int, url: str, findings: tuple[StateFinding, ...]
) -> None:
    """Save what the checks other than axe and Alfa found in opened page states.

    Each with the click that opened its state, as Click-Through saves axe's. The
    page counts as checked by its load alone, so no page is counted here.
    """
    for item in findings:
        row = item.to_repo_kwargs()
        try:
            repo.upsert_keyboard_finding(
                ctx.conn,
                page_id=page_id,
                scan_id=ctx.scan_id,
                screenshot_hash=_store_png(ctx, item.screenshot, row["target_hash"]),
                before_screenshot_hash=_store_png(ctx, item.before_screenshot, row["target_hash"]),
                **row,
            )
        except sqlite3.Error as exc:
            log.warning("state_checks.persist_failed", rule_id=row["rule_id"], error=str(exc))
            continue
        total = _STATE_TOTALS[row["pipeline"]]
        setattr(ctx.summary, total, getattr(ctx.summary, total) + 1)
    if findings:
        log.info("state_checks.saved", **_page_fields(ctx, url), findings=len(findings))


@_batched_writes
def _persist_alfa(
    ctx: _WorkerContext,
    *,
    page_id: int,
    findings: tuple[AlfaFinding, ...],
    failed_total: int,
    cant_tell_total: int,
    screenshots: Mapping[str, bytes] | None = None,
) -> None:
    """Write retained Alfa evidence and record the engine's true outcome totals.

    The runner caps stored per-page evidence to keep SQLite bounded. Coverage
    counters must still retain the complete Alfa result so the report cannot
    mislabel a truncated evidence set as the engine's full finding total.
    """
    for finding in findings:
        try:
            repo.upsert_alfa_finding(
                ctx.conn,
                page_id=page_id,
                scan_id=ctx.scan_id,
                rule_id=finding.rule_id,
                wcag_sc=finding.wcag_sc,
                wcag_scs=finding.wcag_scs,
                wcag_level=finding.wcag_level,
                help=finding.help,
                help_url=finding.rule_uri,
                target_selector=finding.target_hint,
                failure_summary=finding.failure_summary,
                html_snippet=finding.target_hint,
                target_hash=finding.target_hash,
                engine_outcome=finding.outcome,
                engine_evidence_json=finding.evidence_json,
                screenshot_hash=_store_screenshot(ctx, finding.target_hash, screenshots or {}),
            )
        except sqlite3.Error as exc:
            log.warning(
                "alfa.persist_failed",
                rule_id=finding.rule_id,
                page_id=page_id,
                error=str(exc),
            )
    repo.increment_scan_alfa_counters(
        ctx.conn,
        scan_id=ctx.scan_id,
        pages_delta=1,
        failed_delta=failed_total,
        cant_tell_delta=cant_tell_total,
    )
    ctx.summary.alfa_pages_scanned += 1
    ctx.summary.alfa_failed_total += failed_total
    ctx.summary.alfa_cant_tell_total += cant_tell_total


def _states_to_keep(
    captures: tuple[StateCapture, ...],
    tentative: tuple[StateCapture, ...],
    needed: set[str],
) -> tuple[StateCapture, ...]:
    """The page states to save: axe's, plus the tentative ones that turned out to be needed.

    A tentative capture was taken because Alfa was checking that state in
    the background, or because other checks would come back to it
    (``audit.analyzer.state_checks``); it is kept only when one of them first
    saw an occurrence there.
    The rest are dropped, unsaved, so a state nothing points to is never
    stored. Axe's own capture wins when both exist for one state.
    """
    kept = {capture.state_key for capture in captures}
    extra = tuple(
        capture
        for capture in tentative
        if capture.state_key in needed and capture.state_key not in kept
    )
    return (*captures, *extra)


def _persist_alfa_outcome(
    ctx: _WorkerContext,
    *,
    page_id: int,
    url: str,
    outcome: AlfaPageOutcome,
    screenshots: Mapping[str, bytes] | None = None,
) -> None:
    """Save one page's Alfa checks from the crawler's tab, and say what did not run.

    The load result counts the page as checked, as before. Occurrences first
    seen in a page state a click opened are saved with that control, as
    Click-Through saves axe's (``revealed_by``), and added to the Alfa
    totals without counting the page again.
    """
    if outcome.load is None:
        log_check_not_run(
            ctx,
            "alfa",
            url=url,
            reason=outcome.load_error or "Alfa returned no result.",
            scope="page",
        )
        _add_note_once(
            ctx.summary,
            "Alfa could not evaluate one or more pages; its coverage counts "
            "show only completed Alfa captures.",
        )
    else:
        _persist_alfa(
            ctx,
            page_id=page_id,
            findings=outcome.load.findings,
            failed_total=outcome.load.failed_total,
            cant_tell_total=outcome.load.cant_tell_total,
            screenshots=screenshots,
        )
        if outcome.load.truncated:
            _add_note_once(
                ctx.summary,
                "Alfa capped page-level evidence at 200 actionable outcomes; "
                "see source rule links for follow-up.",
            )
    for revealed in outcome.revealed:
        finding = revealed.finding
        try:
            repo.upsert_alfa_finding(
                ctx.conn,
                page_id=page_id,
                scan_id=ctx.scan_id,
                rule_id=finding.rule_id,
                wcag_sc=finding.wcag_sc,
                wcag_scs=finding.wcag_scs,
                wcag_level=finding.wcag_level,
                help=finding.help,
                help_url=finding.rule_uri,
                target_selector=finding.target_hint,
                failure_summary=finding.failure_summary,
                html_snippet=finding.target_hint,
                target_hash=finding.target_hash,
                engine_outcome=finding.outcome,
                engine_evidence_json=finding.evidence_json,
                revealed_by=revealed.revealed_by,
                revealed_state_key=revealed.state_key or None,
                screenshot_hash=_store_screenshot(ctx, finding.target_hash, screenshots or {}),
            )
        except sqlite3.Error as exc:
            log.warning(
                "alfa.persist_failed", rule_id=finding.rule_id, page_id=page_id, error=str(exc)
            )
    if outcome.revealed:
        repo.increment_scan_alfa_counters(
            ctx.conn,
            scan_id=ctx.scan_id,
            pages_delta=0,
            failed_delta=outcome.revealed_failed,
            cant_tell_delta=outcome.revealed_cant_tell,
        )
        ctx.summary.alfa_failed_total += outcome.revealed_failed
        ctx.summary.alfa_cant_tell_total += outcome.revealed_cant_tell
    ctx.summary.alfa_states_checked += outcome.states_checked
    if outcome.states_checked or outcome.revealed:
        log.info(
            "alfa.page_states",
            **_page_fields(ctx, url),
            states_checked=outcome.states_checked,
            states_not_checked=len(outcome.state_errors),
            revealed=len(outcome.revealed),
        )
    for reason in dict.fromkeys(outcome.state_errors):
        log_check_not_run(
            ctx,
            "alfa",
            url=url,
            reason=reason,
            scope="page_state",
            count=outcome.state_errors.count(reason),
        )
    if outcome.state_errors:
        _add_note_once(
            ctx.summary,
            "Alfa could not check some page states that Click-Through opened; "
            "the log says why for each page.",
        )


def log_check_not_run(
    ctx: _WorkerContext,
    check: str,
    *,
    reason: str,
    scope: check_log.Scope,
    url: str | None = None,
    **extra: Any,
) -> None:
    """``check_log.not_run`` with this scan's privacy setting."""
    check_log.not_run(
        check,
        reason=reason,
        scope=scope,
        url=url,
        protected=ctx.config.browser_only,
        **extra,
    )


def _page_fields(ctx: _WorkerContext, url: str) -> dict[str, Any]:
    """The page's address for a log line, or the sign-in marker instead."""
    return {"protected_context": True} if ctx.config.browser_only else {"url": url}


def _add_note_once(summary: CrawlSummary, note: str) -> None:
    """Keep repeated per-page engine limitations readable in the summary."""
    if note not in summary.notes:
        summary.notes.append(note)


@_batched_writes
def _persist_keyboard(
    ctx: _WorkerContext,
    *,
    page_id: int,
    traps: tuple[KeyboardTrap, ...],
    screenshots: Mapping[str, bytes],
) -> None:
    """Write keyboard-trap findings + bump the keyboard counters.

    Mirrors :func:`_persist_axe`'s row-by-row insert pattern. Counts
    every probed page (even ones that returned zero findings), because
    the operator cares about coverage, "we probed 47 of 50 pages and
    found 2 traps" is more useful than "we found 2 traps somewhere."
    """
    for t in traps:
        try:
            repo.upsert_keyboard_finding(
                ctx.conn,
                page_id=page_id,
                scan_id=ctx.scan_id,
                screenshot_hash=_store_screenshot(ctx, t.target_hash, screenshots),
                **t.to_repo_kwargs(),
            )
        except sqlite3.Error as exc:
            log.warning(
                "keyboard.persist_failed",
                rule_id=t.rule_id,
                page_id=page_id,
                error=str(exc),
            )
    repo.increment_scan_method_coverage(
        ctx.conn,
        scan_id=ctx.scan_id,
        method="keyboard",
    )
    ctx.summary.keyboard_pages_probed += 1
    ctx.summary.keyboard_traps_total += len(traps)


@_batched_writes
def _persist_responsive(
    ctx: _WorkerContext,
    *,
    page_id: int,
    findings: tuple[ResponsiveFinding, ...],
    screenshots: Mapping[str, bytes],
) -> None:
    """Write responsive-probe findings + bump the responsive counters.

    Mirrors :func:`_persist_keyboard`, pages are counted even when the
    probe found nothing, because the coverage signal ("we probed 47 of
    50 pages") matters as much as the findings.
    """
    for f in findings:
        try:
            repo.upsert_responsive_finding(
                ctx.conn,
                page_id=page_id,
                scan_id=ctx.scan_id,
                screenshot_hash=_store_screenshot(ctx, f.target_hash, screenshots),
                **f.to_repo_kwargs(),
            )
        except sqlite3.Error as exc:
            log.warning(
                "responsive.persist_failed",
                rule_id=f.rule_id,
                page_id=page_id,
                error=str(exc),
            )
    repo.increment_scan_method_coverage(
        ctx.conn,
        scan_id=ctx.scan_id,
        method="responsive",
    )
    ctx.summary.responsive_pages_probed += 1
    ctx.summary.responsive_findings_total += len(findings)


@_batched_writes
def _persist_focus(
    ctx: _WorkerContext,
    *,
    page_id: int,
    findings: tuple[FocusFinding, ...],
    screenshots: Mapping[str, bytes],
    ran: bool,
) -> None:
    """Write focus-probe findings (SC 2.4.11) and count the page (migration 0058).

    The page counts only when the check gave an answer on it (``ran``), found
    something or not. What a half-failed check found is still saved.
    """
    for f in findings:
        try:
            repo.upsert_focus_finding(
                ctx.conn,
                page_id=page_id,
                scan_id=ctx.scan_id,
                screenshot_hash=_store_screenshot(ctx, f.target_hash, screenshots),
                **f.to_repo_kwargs(),
            )
        except sqlite3.Error as exc:
            log.warning(
                "focus.persist_failed",
                rule_id=f.rule_id,
                page_id=page_id,
                error=str(exc),
            )
    if ran:
        repo.increment_scan_method_coverage(ctx.conn, scan_id=ctx.scan_id, method="focus")
        ctx.summary.focus_pages_checked += 1
    ctx.summary.focus_findings_total += len(findings)


@_batched_writes
def _persist_markup(
    ctx: _WorkerContext,
    *,
    page_id: int,
    findings: tuple[MarkupFinding, ...],
    screenshots: Mapping[str, bytes],
) -> None:
    """Write page code check findings and count the page (migration 0038).

    Counted even when nothing was found, so the report can say how many
    pages the check ran on.
    """
    for f in findings:
        try:
            repo.upsert_markup_finding(
                ctx.conn,
                page_id=page_id,
                scan_id=ctx.scan_id,
                screenshot_hash=_store_screenshot(ctx, f.target_hash, screenshots),
                **f.to_repo_kwargs(),
            )
        except sqlite3.Error as exc:
            log.warning(
                "markup.persist_failed",
                rule_id=f.rule_id,
                page_id=page_id,
                error=str(exc),
            )
    repo.increment_scan_method_coverage(ctx.conn, scan_id=ctx.scan_id, method="markup")
    ctx.summary.markup_pages_checked += 1
    ctx.summary.markup_findings_total += len(findings)


@_batched_writes
def _persist_form_errors(
    ctx: _WorkerContext,
    *,
    page_id: int,
    findings: tuple[FormFinding, ...],
    screenshots: Mapping[str, tuple[bytes | None, bytes | None]] | None = None,
    ran: bool = False,
    outcomes: Mapping[str, int] | None = None,
) -> None:
    """Write the form error check's findings (SC 3.3.1), each with its form's
    screenshots before and after the press when the scan took them: the
    after picture as the finding's screenshot, the before one beside it."""
    for f in findings:
        before, after = (screenshots or {}).get(f.target_hash, (None, None))
        try:
            repo.upsert_keyboard_finding(
                ctx.conn,
                page_id=page_id,
                scan_id=ctx.scan_id,
                screenshot_hash=_store_png(ctx, after, f.target_hash),
                before_screenshot_hash=_store_png(ctx, before, f.target_hash),
                **f.to_repo_kwargs(),
            )
        except sqlite3.Error as exc:
            log.warning("forms.persist_failed", page_id=page_id, error=str(exc))
    ctx.summary.form_error_findings_total += len(findings)
    if ran:
        counts = dict(outcomes or {})
        skipped = counts.pop("skipped", 0)
        try:
            repo.record_form_check(
                ctx.conn,
                scan_id=ctx.scan_id,
                pressed=sum(counts.values()),
                skipped=skipped,
                not_checked=counts.get("not_checked", 0),
            )
        except sqlite3.Error as exc:
            log.warning("forms.count_failed", page_id=page_id, error=str(exc))


@_batched_writes
def _persist_visual(
    ctx: _WorkerContext,
    *,
    page_id: int,
    findings: tuple[VisualFinding, ...],
    screenshots: Mapping[str, bytes],
    motion_ran: bool,
    reading_order_ran: bool,
) -> None:
    """Write visual (VLM) probe findings (SC 1.3.2) and count the page for each
    part of the check that gave an answer on it, as :func:`_persist_focus` does."""
    for f in findings:
        try:
            repo.upsert_visual_finding(
                ctx.conn,
                page_id=page_id,
                scan_id=ctx.scan_id,
                screenshot_hash=_store_screenshot(ctx, f.target_hash, screenshots),
                **f.to_repo_kwargs(),
            )
        except sqlite3.Error as exc:
            log.warning(
                "visual.persist_failed",
                rule_id=f.rule_id,
                page_id=page_id,
                error=str(exc),
            )
    if motion_ran:
        repo.increment_scan_method_coverage(ctx.conn, scan_id=ctx.scan_id, method="motion")
        ctx.summary.motion_pages_checked += 1
    if reading_order_ran:
        repo.increment_scan_method_coverage(ctx.conn, scan_id=ctx.scan_id, method="reading_order")
        ctx.summary.reading_order_pages_checked += 1
    ctx.summary.visual_findings_total += len(findings)


async def _run_semantic(
    ctx: _WorkerContext,
    *,
    page_id: int,
    result: FetchResult,
) -> None:
    """Run the registered semantic analyzers against this page + persist.

    Mirrors :func:`_persist_axe`'s contract: every per-analyzer failure
    is logged and dropped (the runner does the gather + log internally);
    persistence errors don't take down siblings. Net effect of any
    failure mode: zero or fewer findings, never a crashed crawl.
    """
    from audit.analyzer.semantic.base import AnalysisContext
    from audit.analyzer.semantic.runner import analyze_page

    semantic_ctx = AnalysisContext(
        body=result.body,
        page=None,  # The Playwright Page isn't currently surfaced
        # out of JsFetcher; if a future analyzer needs it, JsFetcher
        # can be extended to attach it to FetchResult the same way it
        # already attaches axe_violations.
        page_url=result.url,
    )
    findings = await analyze_page(semantic_ctx, ctx.semantic_analyzers)
    _persist_semantic(ctx, page_id=page_id, findings=findings)


@_batched_writes
def _persist_semantic(
    ctx: _WorkerContext,
    *,
    page_id: int,
    findings: list[Any],
) -> None:
    """Upsert semantic findings into ``page_a11y_findings``.

    Same row-by-row insert pattern as ``_persist_axe``, committed once per
    page by ``_batched_writes``. A per-row sqlite3 error logs + drops; the
    rest of the page's findings still land.

    Note: semantic findings carry no element screenshot, the semantic
    pass runs against the static HTML body with no live Playwright page,
    so there's no rendered element to capture (out of scope for the
    scan-time screenshot feature).
    """
    written = 0
    for f in findings:
        try:
            repo.upsert_semantic_finding(
                ctx.conn,
                page_id=page_id,
                scan_id=ctx.scan_id,
                **f.to_repo_kwargs(),
            )
            written += 1
        except sqlite3.Error as exc:
            log.warning(
                "semantic.persist_failed",
                criterion=f.criterion_sc,
                page_id=page_id,
                error=str(exc),
            )
    if written > 0 or ctx.semantic_analyzers:
        repo.increment_scan_method_coverage(
            ctx.conn,
            scan_id=ctx.scan_id,
            method="semantic",
        )
        ctx.summary.semantic_pages_analyzed += 1
        ctx.summary.semantic_findings_total += written


def _previous_report_scan(
    conn: sqlite3.Connection, seed_url: str, current_scan_id: int
) -> int | None:
    """Most-recent report of the same logical site, excluding ``current``.

    A completed scan, or any scan that ended with saved pages, however it
    ended. ``page_count`` stays 0 until a scan ends, so a running scan is
    never picked.

    Matching uses :func:`audit.crawler.url_policy.compare_key`, which drops
    ports on loopback hosts so a dev-server port change doesn't hide the
    prior scan from the auto-diff.
    """
    target = url_policy.compare_key(seed_url)
    rows = conn.execute(
        """
        SELECT id, seed_url FROM scans
         WHERE (status = 'completed' OR page_count > 0) AND id <> ?
         ORDER BY id DESC
        """,
        (current_scan_id,),
    ).fetchall()
    for row in rows:
        if url_policy.compare_key(str(row["seed_url"])) == target:
            return int(row["id"])
    return None


def _crawl_end_reason(
    summary: CrawlSummary, *, max_pages: int | None, cancelled: bool, browser_closed: bool
) -> str:
    """Why the crawl stopped, in one word for the ``crawl.ended`` log line."""
    if cancelled:
        return "cancelled"
    if browser_closed:
        return "browser_closed"
    if summary.status != "completed":
        return summary.status
    if max_pages is not None and summary.pages_fetched >= max_pages:
        return "page_limit"
    return "no_more_pages"


def _log_crawl_ended(
    conn: sqlite3.Connection,
    scan_id: int,
    summary: CrawlSummary,
    *,
    max_pages: int | None,
    cancelled: bool,
    browser_closed: bool,
) -> None:
    """One log line saying how this scan ended. Never raises.

    A scan that saved 6 of 18 pages could not be explained afterwards
    (2026-12-03): a Stop, quitting the app and a closed browser all leave
    the row "interrupted" with no reason, and the log ended on a
    ``crawl.unvisited`` count. This line gives the reason with the numbers
    that show coverage. "cancelled" covers both a Stop and quitting the app;
    the line before it (``web.scan_stop_requested`` or
    ``web.shutdown_stopping_crawl``) says which.
    """
    pages_visited: int | None = None
    pages_found: int | None = None
    with contextlib.suppress(sqlite3.Error):
        row = conn.execute(
            "SELECT page_count, pages_found FROM scans WHERE id = ?", (scan_id,)
        ).fetchone()
        if row is not None:
            pages_visited, pages_found = row["page_count"], row["pages_found"]
    log.info(
        "crawl.ended",
        scan_id=scan_id,
        status=summary.status,
        reason=_crawl_end_reason(
            summary, max_pages=max_pages, cancelled=cancelled, browser_closed=browser_closed
        ),
        pages_visited=pages_visited,
        pages_found=pages_found,
        max_pages=max_pages,
        errors=summary.errors,
    )


def _finalize_scan(conn: sqlite3.Connection, scan_id: int, summary: CrawlSummary) -> None:
    end_scan(conn, scan_id, summary.status, reason="", errors=summary.errors)
