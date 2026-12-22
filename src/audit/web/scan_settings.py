"""A stored scan's settings, in the New scan form's own shape.

When a scan fails or is stopped, the person starting it again should not
have to re-enter every choice they made. ``scans.config_json`` already holds
those choices (it is how a report says which methods ran), so this module
reads them back into the fields the form posts.

It is an allow-list, not a copy. Only the form's own settings are read, one
named key at a time, and nothing else in ``config_json`` can reach the
response: not the user agent string, not the post-sign-in landing URL
(``start_url``, which can carry single-use sign-in codes), and not anything a
later change might add. The address has any ``user:password@`` removed.
Login scans never store a password, cookie or session in the first place;
the authorization and image-storage confirmations are not settings and are
never returned, so the person gives them again for the new run.

The browser name (user agent) comes back as the *choice* only: which entry
of the form's list was picked. The form fills in that entry's current
string, so a scan run again as "Chrome on Windows" sends today's Chrome. A
name the person typed (``custom``) is never returned, because a typed name
can be a secret: some sites let scanners past their firewall by an agreed
user agent. The form asks for it again.

The limits the public create endpoint enforces live here too, next to the
form fields they bound, so the form and the server agree on one range.

So does the one builder that turns the form into a scan's settings
(``build_crawl_config``), for the app, a sign-in scan, a continued scan and
the ``axcess`` command alike. New scan's defaults are ``audit.scan_defaults``.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from audit.ai.model_client import ModelEndpoint, endpoint_from_settings
from audit.ai.state import ai_enabled
from audit.ai.state import semantic_model as ai_semantic_model
from audit.config import Settings
from audit.crawler.orchestrator import CrawlConfig
from audit.crawler.search import SearchConfig
from audit.crawler.start_sign_in import strip_userinfo
from audit.crawler.url_policy import stored_host_pattern
from audit.crawler.user_agent import (
    CHROME_CHOICE,
    DEFAULT_CHOICE,
    chosen_user_agent,
    is_choice,
    user_agent_problem,
)
from audit.scan_defaults import SCAN_DEFAULTS
from audit.wcag_version import DEFAULT_WCAG_VERSION, WcagVersion, stored_wcag_version
from audit.web.start_address import stored_address

# Inclusive bounds for a public scan's two limits. The login endpoint's
# request model carries its own (lower) page cap.
MIN_LIMIT = 1
PUBLIC_MAX_PAGES = 20_000
MAX_DEPTH = 20
#: The most "Maximum documents to download" takes, the same as the page limit;
#: "Download every document it finds" has no limit at all.
MAX_DOCUMENTS = 20_000

ScanMode = Literal["public", "login"]


class ScanFormSettings(BaseModel):
    """The New scan form's fields (``NewScanPayload`` in the SPA)."""

    model_config = ConfigDict(extra="forbid")

    url: str
    # Only for an address with wildcards that names no one site
    # (``audit.web.start_address``): the site the scan starts at, such as
    # business.umich.edu for bus*.umich.edu. Empty otherwise.
    start_at: str = ""
    search: SearchConfig | None = None
    max_pages: int
    # No page limit; ``max_pages`` then only keeps the form's value.
    all_pages: bool = False
    max_depth: int
    rps: float
    workers: int
    include_subdomain: bool
    whole_host: bool
    ignore_robots: bool
    skip_ocr: bool
    skip_vlm: bool
    static_only: bool
    show_browser: bool
    # "Open but minimized": with ``show_browser``, the browser's windows are
    # kept minimized (2026-12-14). Only counts with ``show_browser``, as
    # ``send_empty_forms`` only counts with the form check. A client that
    # sends nothing gets a window it can see, as before.
    minimize_browser: bool = False
    scan_engine: Literal["axe", "alfa", "both"]
    skip_interaction: bool
    # Let the buttons Click-Through presses send (POST) to the site. Off
    # unless chosen, and only counts when Click-Through runs.
    let_buttons_send: bool = False
    skip_keyboard: bool
    skip_responsive: bool
    skip_semantic: bool
    skip_focus: bool
    # The page code check is on unless turned off. A client that sends
    # nothing gets it, as it gets the other checks that only read the page.
    skip_markup: bool = False
    # The document check (the Documents tab) is on unless turned off; a
    # client that sends nothing gets it.
    skip_documents: bool = False
    # Sign in to Google for the Google files the pages link to (2026-11-26):
    # off unless chosen, only with the document check; public scans, and
    # sign-in scans too (a second, separate Google window after the site
    # sign-in). A choice, not a secret: the sign-in itself is never kept.
    google_sign_in: bool = False
    # The most documents the document check downloads (2026-12-18, the
    # developer's request). With ``all_documents`` there is no limit, and
    # ``max_documents`` only keeps the form's value, as ``all_pages`` does for
    # pages. A client that sends neither gets the default, 200.
    max_documents: int = SCAN_DEFAULTS["max_documents"]
    all_documents: bool = False
    skip_visual: bool
    # The form error check (WCAG 3.3.1) is off unless chosen: a missing value
    # means skip it.
    skip_forms: bool = True
    # Let the form error check send an empty form to the site, to read the
    # page the site sends back (a form checked only on its server). Off
    # unless chosen, and only counts when the check itself is on.
    send_empty_forms: bool = False
    skip_rendered_storage: bool
    axe_level: Literal["A", "AA", "AAA"]
    wcag_version: WcagVersion
    # Which browser name the scan sends (``audit.crawler.user_agent``):
    # "axcess" for Axcess's own, an entry of the form's list, or "custom".
    user_agent_choice: str = DEFAULT_CHOICE
    # The string for "custom". Always empty in a snapshot (see the module
    # docstring); the form fills in a listed entry's string itself.
    user_agent: str = ""


class ScanSettingsSnapshot(BaseModel):
    """``GET /api/scans/{scan_id}/settings``."""

    model_config = ConfigDict(extra="forbid")

    scan_id: int
    mode: ScanMode
    settings: ScanFormSettings


def _parse(config_json: str | bytes | None) -> Mapping[str, Any]:
    try:
        parsed = json.loads(config_json or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, Mapping) else {}


def _flag(config: Mapping[str, Any], key: str, default: bool) -> bool:
    value = config.get(key, default)
    return value if isinstance(value, bool) else default


def _number(config: Mapping[str, Any], key: str, default: float) -> float:
    value = config.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return default
    return float(value)


def _mode(config: Mapping[str, Any]) -> ScanMode:
    # A local login scan is the only writer that renders every page in the
    # signed-in browser *and* marks its row unresumable (the session dies
    # with the process). Nothing else sets both.
    browser_only = _flag(config, "browser_only", default=False)
    resumable = _flag(config, "resumable", default=True)
    return "login" if browser_only and not resumable else "public"


def _search(config: Mapping[str, Any]) -> SearchConfig | None:
    raw = config.get("search")
    if not raw:
        return None
    try:
        return SearchConfig.model_validate(raw)
    except ValidationError:
        # A search setup this version cannot read is dropped rather than
        # failing the whole snapshot; the form shows search as off.
        return None


def _user_agent_choice(config: Mapping[str, Any]) -> str:
    choice = config.get("user_agent_choice")
    return choice if isinstance(choice, str) and is_choice(choice) else DEFAULT_CHOICE


def snapshot_from_config(
    *, scan_id: int, seed_url: str, config_json: str | bytes | None
) -> ScanSettingsSnapshot:
    """Read one scan's form settings back from its stored config.

    A key an older row does not have falls back to the form's own default
    for that field.
    """
    config = _parse(config_json)
    axe = _flag(config, "axe_enabled", default=True)
    alfa = _flag(config, "alfa_enabled", default=False)
    engine: Literal["axe", "alfa", "both"] = "both" if axe and alfa else "alfa" if alfa else "axe"
    level = config.get("axe_level")
    axe_level: Literal["A", "AA", "AAA"] = level if level in ("A", "AA", "AAA") else "AA"
    # A scan whose address was a pattern gets the pattern back, as typed,
    # with its Start at. The report is listed and named by the pattern too
    # (``comparison.site_scope``).
    url, start_at = stored_address(strip_userinfo(seed_url), stored_host_pattern(config))
    settings = ScanFormSettings(
        url=url,
        start_at=start_at,
        search=_search(config),
        max_pages=int(_number(config, "max_pages", 2500)),
        # Stored as null by a scan with no page limit; a missing key is an
        # older scan, which always had one.
        all_pages="max_pages" in config and config["max_pages"] is None,
        max_depth=int(_number(config, "max_depth", 10)),
        rps=_number(config, "rps", 2.0),
        workers=int(_number(config, "workers", 8)),
        include_subdomain=_flag(config, "allow_subdomains", default=False),
        whole_host=_flag(config, "whole_host", default=False),
        ignore_robots=_flag(config, "ignore_robots", default=False),
        skip_ocr=not _flag(config, "ocr_enabled", default=True),
        skip_vlm=not _flag(config, "vlm_enabled", default=False),
        static_only=not _flag(config, "js_eager", default=True),
        show_browser=not _flag(config, "browser_headless", default=True),
        # Absent from scans made before the choice: they were not minimized.
        minimize_browser=_flag(config, "browser_minimized", default=False),
        scan_engine=engine,
        skip_interaction=not _flag(config, "interaction_checks_enabled", default=True),
        skip_keyboard=not _flag(config, "keyboard_probe_enabled", default=True),
        skip_responsive=not _flag(config, "responsive_checks_enabled", default=True),
        skip_semantic=not _flag(config, "semantic_enabled", default=False),
        skip_focus=not _flag(config, "focus_checks_enabled", default=True),
        # Absent from scans made before the check existed. It only reads the
        # page, so running one of them again turns it on, as a new scan would.
        skip_markup=not _flag(config, "markup_checks_enabled", default=True),
        # Absent from scans made before the document check; running one of
        # them again turns it on, as a new scan would.
        skip_documents=not _flag(config, "linked_files_enabled", default=True),
        google_sign_in=_flag(config, "google_sign_in", default=False),
        # Stored as null by a scan with no document limit; a missing key is
        # an older scan, which downloaded at most 200.
        max_documents=int(_number(config, "max_documents", SCAN_DEFAULTS["max_documents"])),
        all_documents="max_documents" in config and config["max_documents"] is None,
        skip_visual=not _flag(config, "visual_checks_enabled", default=False),
        skip_forms=not _flag(config, "form_error_checks_enabled", default=False),
        send_empty_forms=_flag(config, "form_send_empty_forms", default=False),
        let_buttons_send=_flag(config, "interaction_sends", default=False),
        skip_rendered_storage=not _flag(config, "store_rendered_html", default=True),
        axe_level=axe_level,
        wcag_version=stored_wcag_version(config),
        user_agent_choice=_user_agent_choice(config),
    )
    return ScanSettingsSnapshot(scan_id=scan_id, mode=_mode(config), settings=settings)


def limit_refusal(body: Mapping[str, Any]) -> tuple[str, str] | None:
    """``(field, message)`` for a public scan limit out of range, else None.

    A missing or null limit keeps the endpoint's default. A value that is
    present but not a whole number in range is refused by name: it used to
    be coerced, so 0 silently became 2,500 pages and 50,000 was accepted.
    """
    bounds = {
        "max_pages": ("Max pages", PUBLIC_MAX_PAGES),
        "max_depth": ("Max link depth", MAX_DEPTH),
        "max_documents": ("Maximum documents to download", MAX_DOCUMENTS),
    }
    for field, (label, maximum) in bounds.items():
        value = body.get(field)
        if value is None:
            continue
        # Python's JSON parser accepts NaN and Infinity; neither is a limit.
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value != int(value)
        ):
            return field, f"{label} must be a whole number."
        if not MIN_LIMIT <= value <= maximum:
            return field, f"{label} must be from {MIN_LIMIT} to {maximum:,}."
    return None


def user_agent_refusal(body: Mapping[str, Any]) -> tuple[str, str] | None:
    """``(field, message)`` for a browser name the scan cannot send, else None.

    No choice, or Axcess's own, needs no string: the server's name is sent
    and any ``user_agent`` alongside is ignored. Any other choice must come
    with the string to send.
    """
    choice = body.get("user_agent_choice")
    # Axcess's own name and Chrome's (worked out by the server) need no string.
    if choice is None or choice in (DEFAULT_CHOICE, CHROME_CHOICE):
        return None
    if not is_choice(choice):
        return "user_agent_choice", "Choose a browser name from the list."
    message = user_agent_problem(body.get("user_agent"))
    return None if message is None else ("user_agent", message)


def new_scan_form(
    body: Mapping[str, Any],
    *,
    url: str,
    search: SearchConfig | None,
    static_only: bool,
    scan_engine: str,
    wcag_version: str,
) -> dict[str, Any]:
    """A scan's choices, with the default (``SCAN_DEFAULTS``) for each left out.

    For a scan started in the app or with ``axcess scan start``
    (``api_create_scan``), so the same choices give the same scan. The old
    ``audit crawl`` kept its own until step 2 of the command-line plan: on
    2026-12-04 it scanned 4 pages at once where the app scans 8, and sent
    Axcess's own browser name where the app sends Chrome's. It was removed in
    step 13 (2026-12-10).

    ``body`` holds the choices made; one sent as null counts as left out. The
    rest are already checked by the caller: ``url``, ``search``,
    ``static_only``, ``scan_engine`` (axe, alfa or both) and ``wcag_version``.
    """
    all_pages = body.get("all_pages") is True
    all_documents = body.get("all_documents") is True
    # The form's hidden value, not a limit: not even read.
    if all_pages:
        body = {**body, "max_pages": None}
    if all_documents:
        body = {**body, "max_documents": None}
    form = {
        key: default if body.get(key) is None else type(default)(body[key])
        for key, default in SCAN_DEFAULTS.items()
    }
    del form["all_pages"]
    del form["all_documents"]
    for number in ("max_depth", "rps", "workers", "max_pages", "max_documents"):
        # None of these can be zero, so a zero is no choice.
        form[number] = form[number] or SCAN_DEFAULTS[number]
    return {
        **form,
        "max_pages": None if all_pages else form["max_pages"],
        "max_documents": None if all_documents else form["max_documents"],
        "url": url,
        "search": search,
        # Render-every-page is the default; `static_only` is the opt-out fast
        # path. (`js_eager` accepted for older callers, by the endpoint.)
        "static_only": static_only,
        "scan_engine": scan_engine,
        "wcag_version": wcag_version,
        # It opens a Google window, so only a plain yes turns it on.
        "google_sign_in": body.get("google_sign_in") is True,
        "user_agent": body.get("user_agent"),
    }


def build_crawl_config(
    form: Mapping[str, Any],
    settings: Settings,
    *,
    model_endpoint: ModelEndpoint | None = None,
) -> CrawlConfig:
    """A scan's settings from New scan's choices: the one builder for a
    public scan and a sign-in scan (``_sign_in_crawl_config`` adds what only
    a sign-in scan has). ``model_endpoint`` is the AI service the scan may
    use; a sign-in scan passes the one on this computer
    (``_local_login_model_endpoint``)."""
    scan_engine = str(form.get("scan_engine") or "").lower()
    if scan_engine not in {"axe", "alfa", "both"}:
        # Legacy non-browser callers retain the original axe-default behavior.
        scan_engine = "axe"
    if model_endpoint is None:
        model_endpoint = endpoint_from_settings(settings)
    # A browser name chosen on New scan (already checked by
    # ``user_agent_refusal``); otherwise the server's own name. robots.txt
    # is matched against the server's own name either way.
    chosen = chosen_user_agent(form)
    return CrawlConfig(
        seed_url=str(form["url"]).strip(),
        # Set by the caller from the address it read
        # (``start_address.read_start_address``), never from a posted field.
        host_pattern=form.get("host_pattern") or None,
        search=form.get("search"),
        max_pages=None if form.get("max_pages") is None else int(form["max_pages"]),
        max_depth=int(form["max_depth"]),
        rps=float(form["rps"]),
        # "Pages at once" means pages fetched at once too. Left at its
        # default of 2, the per-host limit let every worker past 2 wait for
        # the plain HTML fetch that comes before each render: 32 workers
        # scanned a delayed fixture site in 12.3 s against 14.5 s for 8.
        # `rps` still paces the requests themselves.
        concurrency_per_host=int(form["workers"]),
        workers=int(form["workers"]),
        allow_subdomains=bool(form["include_subdomain"]),
        whole_host=bool(form.get("whole_host")),
        ignore_robots=bool(form["ignore_robots"]),
        user_agent=chosen or settings.user_agent,
        robots_user_agent=settings.user_agent if chosen else None,
        user_agent_choice=str(form["user_agent_choice"]) if chosen else None,
        request_timeout_s=settings.request_timeout_s,
        ocr_enabled=not bool(form["skip_ocr"]),
        ocr_language=settings.ocr_language,
        ocr_min_confidence=settings.ocr_min_confidence,
        ocr_min_word_count=settings.ocr_min_word_count,
        vlm_enabled=not bool(form["skip_vlm"]) and ai_enabled(settings),
        vlm_model=settings.vlm_model,
        vlm_base_url=model_endpoint.base_url,
        model_backend=model_endpoint.backend,
        model_socket=model_endpoint.socket_path,
        model_routes=dict(model_endpoint.routes) or None,
        vlm_prompt_name=settings.vlm_prompt_name,
        vlm_concurrency=settings.vlm_concurrency,
        semantic_model=ai_semantic_model(settings),
        # Render-every-page is the default (audit mode). `static_only`
        # is the opt-out fast path, HTML checkboxes can't post
        # "unchecked", so the form field is the inversion.
        js_eager=not bool(form.get("static_only")),
        browser_headless=not bool(form.get("show_browser")),
        browser_minimized=bool(form.get("show_browser")) and bool(form.get("minimize_browser")),
        axe_enabled=scan_engine in {"axe", "both"},
        axe_level=str(form.get("axe_level", "AA")).upper(),
        wcag_version=form.get("wcag_version", DEFAULT_WCAG_VERSION),
        alfa_enabled=scan_engine in {"alfa", "both"},
        # DOM-state discovery operates controls in Axcess' browser and
        # re-runs the rule check tools (axe, Alfa, or both, each in the
        # crawler's own tab) after a control reveals new content. Keep the
        # stored config honest when the browser is unavailable.
        interaction_checks_enabled=(
            not bool(form.get("skip_interaction")) and not bool(form.get("static_only"))
        ),
        # Per-criterion semantic analyzers (Phase 9+). Opt-out like axe;
        # the wiring to the runner lands in Phase 9.1, for now this
        # just plumbs the flag through so the web form has the same
        # surface as the CLI's `--skip-semantic`.
        semantic_enabled=not bool(form.get("skip_semantic")) and ai_enabled(settings),
        keyboard_probe_enabled=not bool(form.get("skip_keyboard")),
        responsive_checks_enabled=not bool(form.get("skip_responsive")),
        focus_checks_enabled=not bool(form.get("skip_focus")),
        markup_checks_enabled=not bool(form.get("skip_markup")),
        linked_files_enabled=not bool(form.get("skip_documents")),
        # Only with the document check, which alone uses it.
        google_sign_in=bool(form.get("google_sign_in")) and not bool(form.get("skip_documents")),
        # None is "Download every document it finds"; a form that says
        # nothing (an older caller) gets the default, never no limit.
        max_documents=(
            SCAN_DEFAULTS["max_documents"]
            if "max_documents" not in form
            else None
            if form["max_documents"] is None
            else int(form["max_documents"])
        ),
        visual_checks_enabled=not bool(form.get("skip_visual")),
        form_error_checks_enabled=not bool(form.get("skip_forms", True)),
        form_send_empty_forms=not bool(form.get("skip_forms", True))
        and bool(form.get("send_empty_forms", False)),
        interaction_sends=bool(form.get("let_buttons_send", False))
        and not bool(form.get("skip_interaction"))
        and not bool(form.get("static_only")),
        store_rendered_html=not bool(form.get("skip_rendered_storage")),
    )
