"""Companion-side, manual authentication for protected accessibility scans.

This module owns local Playwright browsers on the auditor's machine.
The auditor completes sign-in and any second factor directly in that
window. No method exports Playwright storage state, cookies, credentials, or
MFA material to callers. Local login scans transfer supported state in memory
to a new headless browser; closing the session destroys both browsers. With
"Open but minimized" chosen, the scan stays in the visible browser the
auditor signed in to, and that browser is kept minimized
(``audit.crawler.minimized_browser``).

Before the auditor confirms, the session also keeps a copy of the signed-in
state in memory (cookies, local storage, IndexedDB and the tab's
sessionStorage, the same capture the headless handoff uses), refreshed as the
auditor moves between pages. If the sign-in window closes, that copy lets the
scan start anyway, or a new sign-in window reopen where the auditor was. It
is never written to disk, never returned to a caller, and erased when the
session closes.

It is intentionally independent of FastAPI, the public crawler, the CLI, and
database persistence. A future paired companion can use it as the narrow
boundary between manual sign-in and a shared-context accessibility fetcher.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import tempfile
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from types import TracebackType
from typing import TYPE_CHECKING, Any, Self
from urllib.parse import urlsplit

from audit.analyzer.alfa_worker import AlfaWorker
from audit.analyzer.axe import AxeAnalyzer
from audit.analyzer.axe import Level as AxeLevel
from audit.analyzer.focus import FocusProbe
from audit.analyzer.forms import ErrorIdentificationProbe
from audit.analyzer.interaction import InteractionProbe
from audit.analyzer.interaction.safety import asks_by_itself
from audit.analyzer.keyboard import KeyboardProbe
from audit.analyzer.markup import MarkupProbe
from audit.analyzer.responsive import ResponsiveProbe
from audit.analyzer.visual import VisualProbe
from audit.blob_store import BlobStore
from audit.crawler.fetcher import AuthenticatedStaticFetcher
from audit.crawler.js_fetcher import JsFetcher
from audit.crawler.minimized_browser import (
    MinimizedWindows,
    open_cover_tab,
    prepare_minimized_context,
    prepare_scan_tab,
)
from audit.crawler.scan_browser import FULL_CHROMIUM
from audit.crawler.search import SearchExplorer
from audit.extractor.downloader import AuthenticatedImageDownloader
from audit.linked_files.fetch import SignedInFileFetcher
from audit.logging import get_logger
from audit.protected.egress import (
    EgressViolation,
    HostResolver,
    PlaywrightRoutePolicy,
    ProtectedEgressPolicy,
    PublicHttpsManualAuthPolicy,
    ValidatedUrl,
    may_hold_secret,
    without_secrets,
)
from audit.protected.handoff import (
    SessionStorage,
    capture_session_storage,
    restore_session_storage,
)
from audit.wcag_version import LEGACY_WCAG_VERSION, WcagVersion

if TYPE_CHECKING:
    from playwright.async_api import (
        Browser,
        BrowserContext,
        Page,
        Playwright,
        Request,
        Route,
        ViewportSize,
    )

_DEFAULT_USER_AGENT = "axcess/0.1 (+authorized protected accessibility audit)"
_DEFAULT_NAV_TIMEOUT_MS = 30_000
# The scan's standard viewport, the one a public scan renders at
# (``crawler.js_fetcher``): the headless handoff's tabs, and a minimized
# browser's, whose windows have no default viewport.
_SCAN_VIEWPORT: ViewportSize = {"width": 1440, "height": 900}

_BROWSER_ARGS = [
    "--disable-background-timer-throttling",
    "--disable-quic",
    "--disable-background-networking",
    "--disable-backgrounding-occluded-windows",
    "--disable-component-update",
    "--disable-renderer-backgrounding",
    "--disable-sync",
    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
    "--disk-cache-size=1",
    "--media-cache-size=1",
]
log = get_logger(__name__)

_SETUP_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "POST"})
# How often the kept sign-in is refreshed while the window is open, besides
# on every page change. A sign-in can update its tokens without navigating
# (a background token refresh), and the copy is only as good as its last
# refresh when the window closes.
_KEEP_REFRESH_S = 5.0
# A capture that takes longer than this is abandoned and the previous copy
# kept; the window may be closing underneath it.
_KEEP_CAPTURE_TIMEOUT_S = 15.0
_EPHEMERAL_PROFILE_PREFIX = "axcess-protected-browser-"
_WEBRTC_BLOCK_INIT_SCRIPT = """
// Protected scans must not open a UDP/STUN path that the request check
// never sees. This is defense in depth alongside Chromium's
// disable_non_proxied_udp policy; page content is untrusted and never gets a
// working WebRTC constructor.
for (const name of ["RTCPeerConnection", "webkitRTCPeerConnection", "mozRTCPeerConnection"]) {
  try {
    Object.defineProperty(globalThis, name, {
      value: undefined,
      configurable: false,
      writable: false,
    });
  } catch (_) {}
}
"""


class ManualAuthState(StrEnum):
    """Lifecycle of a local headed companion browser context."""

    NEW = "new"
    AWAITING_MANUAL_AUTHENTICATION = "awaiting_manual_authentication"
    AUTHENTICATED = "authenticated"
    CLOSED = "closed"


class ManualAuthenticationError(RuntimeError):
    """Manual authentication did not reach a safe, approved target page."""


@dataclass(frozen=True, slots=True)
class _KeptSignIn:
    """The newest in-memory copy of the signed-in state. Never on disk.

    ``storage`` is in Playwright's storage-state shape: every cookie, and the
    local storage of each site seen in an open tab. ``tab_storage`` is the
    current tab's sessionStorage by origin, and ``url`` the page the auditor
    was last on. IndexedDB is not kept here (see :func:`_quiet_storage`); the
    full capture at confirmation, with the window open, still includes it.
    """

    storage: dict[str, Any]
    tab_storage: SessionStorage
    url: str


# Local storage of the site in one frame, read in place. Same limits as the
# sessionStorage capture (handoff.py).
_LOCAL_STORAGE_JS = """() => {
    if (!/^https?:$/.test(location.protocol) || self.origin === 'null') return null;
    const localStorage = Object.entries(window.localStorage)
        .map(([name, value]) => ({name, value}));
    if (JSON.stringify(localStorage).length > 8 * 1024 * 1024)
        throw new Error('Local storage exceeds the handoff limit');
    return {origin: location.origin, localStorage};
}"""


async def _quiet_storage(context: BrowserContext, previous: _KeptSignIn | None) -> dict[str, Any]:
    """The signed-in state, read without opening a tab.

    Playwright's ``storage_state()`` reads each site the browser has visited;
    for one that is not open in a tab (the U-M or Duo sign-in page the person
    was sent through), it opens a tab, loads that site, reads it and closes
    the tab. In the visible sign-in window that showed as a tab flashing open
    and shut every few seconds while the kept copy refreshed. So the refresh
    reads only what needs no tab: every cookie (``context.cookies()``), where
    most sign-ins live, and the local storage of each site in an open tab,
    read inside that tab. A site's local storage read earlier is kept when
    its tab is gone. IndexedDB, which only ``storage_state()`` can read, is
    left to the full capture at confirmation, made while the window is open.
    """
    origins: dict[str, list[dict[str, str]]] = {}
    if previous is not None:
        for entry in previous.storage.get("origins", []):
            if entry.get("localStorage"):
                origins[entry["origin"]] = entry["localStorage"]
    for page in context.pages:
        for frame in page.frames:
            try:
                snapshot = await frame.evaluate(_LOCAL_STORAGE_JS)
            except Exception:  # noqa: S112 - a frame mid-navigation keeps its last copy
                continue
            if snapshot:
                origins[snapshot["origin"]] = snapshot["localStorage"]
    return {
        "cookies": await context.cookies(),
        "origins": [
            {"origin": origin, "localStorage": items} for origin, items in origins.items() if items
        ],
    }


def _is_web_url(url: str) -> bool:
    return url.startswith(("https://", "http://"))


@dataclass(frozen=True, slots=True)
class ManualAuthPolicies:
    """Immutable egress policies for setup and post-authenticated crawling."""

    target: ProtectedEgressPolicy
    setup: ProtectedEgressPolicy
    scan: ProtectedEgressPolicy
    setup_navigation_origins: frozenset[str] | None
    setup_write_origins: frozenset[str] | None


def _with_origin(origins: tuple[str, ...], url: str) -> tuple[str, ...]:
    """``origins`` plus the origin of ``url``, once."""
    parts = urlsplit(url)
    origin = f"{parts.scheme}://{parts.netloc}".lower()
    return origins if origin in origins else (*origins, origin)


def build_manual_auth_policies(
    *,
    approved_target_origins: Iterable[str],
    approved_auth_origins: Iterable[str] = (),
    approved_cdn_origins: Iterable[str] = (),
    resolver: HostResolver | None = None,
    allow_any_public_auth_origin: bool = False,
) -> ManualAuthPolicies:
    """Build explicit setup and scan policies from approved origin groups.

    The setup policy can reach exact target, identity-provider, and CDN
    origins. After successful manual verification, the scan policy removes
    identity-provider origins while retaining explicitly approved CDN assets.
    """
    targets = tuple(approved_target_origins)
    auth = tuple(approved_auth_origins)
    cdns = tuple(approved_cdn_origins)
    target_policy = ProtectedEgressPolicy(targets, resolver=resolver)
    setup_policy = (
        PublicHttpsManualAuthPolicy(resolver=resolver)
        if allow_any_public_auth_origin
        else ProtectedEgressPolicy((*targets, *auth, *cdns), resolver=resolver)
    )
    # An origin allowlist cannot describe a real web application. Its data
    # comes from a sibling host, its assets from CDNs, its fonts and payment
    # widgets from third parties, and the course tools this exists to audit
    # are whole products embedded from other companies. Approving only the
    # origin the auditor typed meant the application could not load its own
    # data once scanning began, so it rendered its signed-out view and every
    # scan captured a login form instead of the product.
    #
    # a11y-crawler scans these applications successfully and intercepts
    # nothing at all. Public HTTPS with a public-address check is what
    # remains here: a scan still cannot be pointed at a loopback or private
    # host, and nothing else is second-guessed.
    scan_policy = PublicHttpsManualAuthPolicy(resolver=resolver)
    target_origin_values = frozenset(target_policy.allowed_origins)
    auth_origin_values = frozenset(
        ProtectedEgressPolicy(auth, resolver=resolver).allowed_origins if auth else ()
    )
    return ManualAuthPolicies(
        target=target_policy,
        setup=setup_policy,
        scan=scan_policy,
        setup_navigation_origins=(
            None if allow_any_public_auth_origin else target_origin_values | auth_origin_values
        ),
        setup_write_origins=(
            None if allow_any_public_auth_origin else target_origin_values | auth_origin_values
        ),
    )


def validate_protected_seed_url(seed_url: str, policies: ManualAuthPolicies) -> ValidatedUrl:
    """Require the manual-auth entry URL to be an approved application origin."""
    try:
        return policies.target.validate_page_url(seed_url)
    except EgressViolation as exc:
        raise ManualAuthenticationError(
            "The protected scan seed is not an approved target URL."
        ) from exc


def _origin_only(url: str) -> str:
    """Scheme and host of ``url``; never its path, query, or fragment.

    A protected request path can carry identifiers or session material, so
    diagnostics record only which origin was involved.
    """
    try:
        parts = urlsplit(url)
    except ValueError:
        return "(unparseable)"
    if not parts.scheme or not parts.hostname:
        return "(opaque)"
    return f"{parts.scheme}://{parts.hostname}"


#: The kinds of request, as Playwright names them, for what a page shows or runs.
_PARTS_OF_A_PAGE = frozenset(
    {"font", "image", "manifest", "media", "script", "stylesheet", "texttrack"}
)


def _asks_for_a_part(request: Request) -> bool:
    """Whether a page asks for a part of itself, such as a picture, a style or a frame."""
    if request.resource_type in _PARTS_OF_A_PAGE:
        return True
    with contextlib.suppress(Exception):  # A new window's first request has no frame yet.
        return request.is_navigation_request() and request.frame.parent_frame is not None
    return False


class _SessionRouteGuard:
    """One context route handler whose constraints tighten after sign-in."""

    def __init__(self, policies: ManualAuthPolicies) -> None:
        self._policies = policies
        self._state = ManualAuthState.AWAITING_MANUAL_AUTHENTICATION
        self._auxiliary = PlaywrightRoutePolicy(policies.scan)
        self._last_scan_block_code: str | None = None
        self._on_auth_page: Callable[[Page], None] | None = None

    def observe_auth_pages(self, callback: Callable[[Page], None]) -> None:
        """Register the session's hook for a tab sign-in opened for itself."""

        self._on_auth_page = callback

    @property
    def context_options(self) -> dict[str, bool | str]:
        return self._auxiliary.context_options

    def activate_scan_mode(self) -> None:
        self._state = ManualAuthState.AUTHENTICATED

    def consume_scan_block_code(self) -> str | None:
        """Return one local policy denial so the crawler can fail safely.

        The value is intentionally a stable code, never a URL or browser
        diagnostic. It prevents a blocked redirect from being misreported as
        an MFA expiry while retaining no protected request detail.
        """

        code = self._last_scan_block_code
        self._last_scan_block_code = None
        return code

    async def install_on_context(self, context: BrowserContext) -> None:
        await context.route("**/*", self.handle_route)
        await context.route_web_socket("**/*", self._auxiliary.handle_web_socket)
        context.on("page", self.handle_context_page)

    async def handle_context_page(self, page: Page) -> None:
        """Close an auxiliary tab, unless sign-in is what opened it.

        While scanning, a tab with an opener is never legitimate: the crawler
        creates every page it uses, so anything else is uncontrolled
        navigation that must not become evidence. That rule stays exactly as
        it was once scan mode activates.

        During manual sign-in it is wrong. Institutional SSO routinely hands
        off through a new tab, an LTI launch from a VLE into the tool it
        embeds is the ordinary case, not an edge case, and closing it on
        arrival made those applications impossible to sign in to at all. The
        auditor watched the tab they needed vanish.

        Keeping the tab is a much smaller concession than it looks, because
        it is not what constrains the popup. Every request the tab makes
        still goes through ``handle_route`` under the setup policy, so it can
        only reach approved target and auth origins whether or not the tab
        itself survives. Closing it was defence in depth over that check, and
        during sign-in that depth costs more than it buys.
        """

        if self._state is ManualAuthState.AUTHENTICATED:
            await self._auxiliary.handle_context_page(page)
            return
        # Playwright exposes downloads per page, so the cancellation guard has
        # to be attached to each tab individually.
        page.on("download", self._auxiliary.handle_download)
        if self._on_auth_page is not None:
            self._on_auth_page(page)

    async def handle_route(self, route: Route) -> None:
        request = route.request
        method = request.method.upper()
        # Read once: sign-in can be confirmed while the check below runs.
        state = self._state
        if state is not ManualAuthState.AUTHENTICATED:
            validate = self._validate_setup_request
        elif await asks_by_itself(request):
            validate = self._validate_scan_request
        elif _asks_for_a_part(request):
            validate = self._validate_part_of_operated_page
        else:
            validate = self._validate_operated_request
        try:
            # Off the event loop: the check includes a blocking DNS lookup and
            # runs for every request the page makes. On the loop, one slow
            # lookup stalled every other request and the Axcess API with it.
            await asyncio.to_thread(
                validate,
                method=method,
                url=request.url,
                resource_type=request.resource_type,
            )
        except EgressViolation as exc:
            if state is ManualAuthState.AUTHENTICATED:
                self._last_scan_block_code = "egress_policy_blocked"
            # Log the shape of what was refused, never the URL: a protected
            # request path can carry session material. Method, resource type,
            # and the policy's own reason code are enough to tell "the app
            # could not check its session" apart from "the app tried to reach
            # an origin nobody approved", a distinction that previously left
            # no trace at all, so a scan that captured a login form gave no
            # indication why.
            log.info(
                "protected.request_blocked",
                phase=state.value,
                method=method,
                resource_type=request.resource_type,
                reason=str(exc.args[0]) if exc.args else "unknown",
                origin=_origin_only(request.url),
            )
            await route.abort("blockedbyclient")
            return
        if state is not ManualAuthState.AUTHENTICATED:
            await route.continue_()
            return

        # Do not use ``route.fetch`` / ``route.fulfill`` here. Playwright
        # retains APIResponse bodies until they are disposed, so intercepting
        # every script, image, or response would silently buffer authenticated
        # content in the companion process. Native continuation streams the
        # resource through Chromium instead. Each routed request (including
        # redirect requests when surfaced by Playwright) is still validated,
        # and the crawler validates its final document URL before extracting
        # evidence.
        await route.continue_()

    def _validate_setup_request(self, *, method: str, url: str, resource_type: str) -> None:
        if method not in _SETUP_METHODS:
            raise EgressViolation("unsafe_method")
        # OAuth/SAML query parameters are a narrow document-navigation
        # exception while a human is actively signing in. The local direct
        # flow also permits them on public-HTTPS IdP subresources because Duo
        # and similar providers can carry opaque transaction identifiers in
        # iframe/XHR URLs. None of these URLs becomes scan evidence or a log.
        policy = (
            self._policies.setup.validate_transient_auth_url
            if resource_type == "document" or self._policies.setup_navigation_origins is None
            else self._policies.setup.validate_url
        )
        validated = policy(url)
        if (
            resource_type == "document"
            and self._policies.setup_navigation_origins is not None
            and validated.origin.value not in self._policies.setup_navigation_origins
        ):
            raise EgressViolation("document_origin_not_approved")
        if method in {"POST", "OPTIONS"} and (
            self._policies.setup_write_origins is not None
            and validated.origin.value not in self._policies.setup_write_origins
        ):
            raise EgressViolation("setup_write_origin_not_approved")

    def _validate_scan_request(self, *, method: str, url: str, resource_type: str) -> None:
        # A GET/HEAD gate stopped an application checking its own session,
        # and a resource-type gate refused images, fonts, and manifests on
        # the target origin itself, which for an accessibility audit
        # discards the alternative-text, contrast, and layout evidence being
        # collected. Neither survived contact with a real application.
        # Documents were checked against the approved *target* origins rather
        # than the scan policy, which refused a sub-frame served from
        # anywhere else, an embedded course tool from another company being
        # exactly that, and exactly what these audits are for. Which pages
        # the crawl visits is already decided by crawl scope; this layer does
        # not need a second, narrower opinion.
        # Until 2026-12-24 a parameter that can hold a secret was refused here
        # too, such as ``state`` or ``key``. Applications check their session
        # with these, and filters use the same names. So a page showed its
        # signed-out view, or went to ``courses?state=MI`` by itself, and then
        # the browser's own error page was checked in its place.
        self._policies.scan.validate_transient_auth_url(url)

    def _validate_operated_request(self, *, method: str, url: str, resource_type: str) -> None:
        # Here the page can be asking because Axcess used it (``mark_operated``). A
        # token in an address often means that it changes something, as in
        # ``/confirm?token=...``, so it stays refused, like a link to one
        # (``create_shared_js_fetcher``).
        if may_hold_secret(url):
            raise EgressViolation("sensitive_query_parameter")
        self._policies.scan.validate_url(url)

    def _validate_part_of_operated_page(self, *, method: str, url: str, resource_type: str) -> None:
        # The same, but a token inside a value may pass. An image service and a
        # document viewer get the address of the file in that way, with its token, and
        # some load only when Axcess scrolls.
        self._policies.scan.validate_url(url)


async def _start_playwright() -> Playwright:
    from playwright.async_api import async_playwright

    return await async_playwright().start()


class ManualAuthenticationSession:
    """A headed, ephemeral browser session for auditor-completed sign-in.

    Call :meth:`start`, let the auditor perform sign-in in the visible browser,
    then call :meth:`enter_scan_mode` after explicit human confirmation. Only
    then may :meth:`create_shared_js_fetcher` be used.
    """

    def __init__(
        self,
        *,
        seed_url: str,
        approved_target_origins: Iterable[str],
        approved_auth_origins: Iterable[str] = (),
        approved_cdn_origins: Iterable[str] = (),
        resolver: HostResolver | None = None,
        user_agent: str = _DEFAULT_USER_AGENT,
        nav_timeout_ms: int = _DEFAULT_NAV_TIMEOUT_MS,
        playwright_start: Callable[[], Awaitable[Playwright]] | None = None,
        allow_any_public_auth_origin: bool = False,
        keep_refresh_s: float | None = _KEEP_REFRESH_S,
        minimize_window: bool = False,
    ) -> None:
        self._policies = build_manual_auth_policies(
            approved_target_origins=approved_target_origins,
            approved_auth_origins=approved_auth_origins,
            approved_cdn_origins=approved_cdn_origins,
            resolver=resolver,
            allow_any_public_auth_origin=allow_any_public_auth_origin,
        )
        self._seed_url = validate_protected_seed_url(seed_url, self._policies).url
        self._user_agent = user_agent
        self._nav_timeout_ms = nav_timeout_ms
        self._playwright_start = playwright_start or _start_playwright
        self._route_guard = _SessionRouteGuard(self._policies)
        self._state = ManualAuthState.NEW
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        # Every tab open during sign-in, oldest first. SSO can hand off into
        # a tab it opens for itself, and the auditor finishes there, so that
        # tab, not the one we opened, is where verification must read the
        # landing URL from, and all of them have to be closed afterwards.
        self._auth_pages: list[Page] = []
        self._profile_dir: str | None = None
        # The kept sign-in and what keeps it fresh. See the module docstring.
        self._kept: _KeptSignIn | None = None
        #: Whether the scan's tabs after the first hold a copy of its
        #: sessionStorage (see ``switch_to_headless``).
        self.scan_tabs_copied = False
        self._keep_refresh_s = keep_refresh_s
        self._keep_lock = asyncio.Lock()
        self._keep_tasks: set[asyncio.Task[Any]] = set()
        self._keep_loop: asyncio.Task[None] | None = None
        # Set while a reopened tab is seeded with sessionStorage: its page
        # changes are placeholders and must not replace the kept copy.
        self._restoring = False
        self._window_open = False
        self._window_listeners: list[Callable[[bool], None]] = []
        self._retiring: asyncio.Task[None] | None = None
        # A headed browser launched to reopen the sign-in window. The first
        # window is a persistent context and has no separate browser object.
        self._login_browser: Browser | None = None
        # "Open but minimized" (2026-12-14): the visible browser scans, kept
        # minimized. Its windows then have no default viewport, from the
        # first one on, or Playwright would resize (and so show) them; scan
        # tabs are sized explicitly (``prepare_background_scan_pages``).
        self._minimize_window = minimize_window
        self._scan_cover: Page | None = None
        self._minimizer: MinimizedWindows | None = None

    @property
    def state(self) -> ManualAuthState:
        return self._state

    @property
    def window_open(self) -> bool:
        """Whether a sign-in window is open on this computer."""
        return self._window_open

    @property
    def minimized(self) -> bool:
        """Whether the scanning browser's windows were minimized when last checked."""
        return self._minimizer is not None and self._minimizer.minimized

    @property
    def has_kept_sign_in(self) -> bool:
        """Whether a copy of the signed-in state is kept in memory."""
        return self._kept is not None

    def on_window_change(self, callback: Callable[[bool], None]) -> None:
        """Call ``callback(open)`` when the sign-in window opens or closes."""
        self._window_listeners.append(callback)

    @property
    def page(self) -> Page:
        if self._page is None:
            raise ManualAuthenticationError("The manual authentication browser is not running.")
        return self._page

    @property
    def context(self) -> BrowserContext:
        if self._context is None:
            raise ManualAuthenticationError("The manual authentication browser is not running.")
        return self._context

    async def __aenter__(self) -> Self:
        await self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    async def start(self) -> Page:
        """Open the approved seed in a headed, protected browser context."""
        if self._state is not ManualAuthState.NEW:
            raise ManualAuthenticationError(
                "The manual authentication session has already started."
            )
        try:
            self._playwright = await self._playwright_start()
            self._profile_dir = _create_ephemeral_profile_dir()
            self._context = await self._playwright.chromium.launch_persistent_context(
                self._profile_dir,
                headless=False,
                # A dedicated disposable profile isolates manual sign-in;
                # --incognito would open an additional unrelated window.
                args=_BROWSER_ARGS,
                user_agent=self._user_agent,
                accept_downloads=False,
                service_workers="block",
                **self._viewport_options(),
            )
            # Keep WebRTC from opening a UDP/STUN connection that the route
            # guard never sees. The init script is applied before any document
            # script runs; Chromium's launch policy above remains the
            # transport-level enforcement.
            await self._context.add_init_script(_WEBRTC_BLOCK_INIT_SCRIPT)
            self._route_guard.observe_auth_pages(self._adopt_auth_page)
            await self._route_guard.install_on_context(self._context)
            # Closing the window of a persistent context ends the browser, and
            # with it the context; that is the window closing.
            first_context = self._context
            first_context.on("close", lambda _ctx: self._login_context_closed(first_context))
            self._page = await self._context.new_page()
            # The context's page event can already have adopted this tab
            # before new_page returns. Register it idempotently: a duplicate
            # would survive removal from the sign-in list when the scanner
            # retains this tab, so sign-in cleanup would close the scan tab.
            self._adopt_auth_page(self._page)
            # Chromium always opens a blank startup tab, which left the
            # auditor two windows to choose between and no way to tell which
            # one Axcess was watching. Closed after the sign-in page exists,
            # never before: closing a context's last page can take the browser
            # with it. Only the startup leftovers go -- an SSO popup arrives
            # later, through the page event, and is adopted rather than closed.
            for startup_page in list(self._context.pages):
                if startup_page is not self._page:
                    with contextlib.suppress(Exception):
                        await startup_page.close(run_before_unload=False)
            self._state = ManualAuthState.AWAITING_MANUAL_AUTHENTICATION
            page = self._page
            await page.goto(
                self._seed_url,
                timeout=self._nav_timeout_ms,
                wait_until="domcontentloaded",
            )
            self._set_window_open(True)
            await self.refresh_kept_state()
            self._start_keep_loop()
            return page
        except Exception as exc:
            await self.close()
            raise ManualAuthenticationError(
                "Could not open the approved manual authentication browser."
            ) from exc

    def _adopt_auth_page(self, page: Page) -> None:
        """Make a tab that sign-in opened the one the session speaks for.

        Verification reads ``self.page``. If SSO finished in a tab it opened,
        that is where the approved landing URL is, and leaving ``_page`` on
        the original tab would verify a stale sign-in URL, and then start
        the crawl from it.
        """

        if page in self._auth_pages:
            return
        self._auth_pages.append(page)
        self._page = page
        page.on("close", self._forget_auth_page)
        # Keep the copy of the sign-in fresh as the auditor moves between
        # pages, including same-document moves (history.pushState), which
        # single-page sign-ins use after storing their tokens.
        page.on("load", lambda _page: self._schedule_keep(page))
        page.on(
            "framenavigated",
            lambda frame: self._schedule_keep(page) if frame.parent_frame is None else None,
        )

    def _forget_auth_page(self, page: Page) -> None:
        """Fall back to the newest surviving tab when one closes.

        An OAuth handoff window often closes itself after returning control
        to its opener, so the tab that is current a moment ago may be gone by
        the time the auditor confirms.
        """

        if page in self._auth_pages:
            self._auth_pages.remove(page)
        if self._page is page:
            self._page = self._auth_pages[-1] if self._auth_pages else None
        if not self._auth_pages:
            self._sign_in_window_closed()

    def enter_scan_mode(self) -> str:
        """Switch the session from sign-in to scanning. Returns where it landed.

        The auditor's confirmation is the only signal that sign-in finished.
        Axcess used to second-guess it by requiring the landed URL to sit on an
        approved target origin, and refused to scan otherwise. Real sign-ins
        land wherever the application sends them -- a different subdomain, a
        tenant host, a marketing shell -- so the check rejected sessions that
        were signed in perfectly well and there was no way past it.

        Without what can be a secret in the address, such as ``?ticket=``. It
        often works only once, and the report keeps this address. The scan may
        not open one that has it either, so it ended without a single page.
        """
        self._require_started()
        # With the window closed, the scan starts where the kept copy says
        # the auditor last was.
        if self._page is not None:
            landed = self._page.url
        elif self._kept is not None:
            landed = self._kept.url
        else:
            raise ManualAuthenticationError("The manual authentication browser is not running.")
        self._stop_keeping()
        self._route_guard.activate_scan_mode()
        self._state = ManualAuthState.AUTHENTICATED
        return without_secrets(landed)

    async def switch_to_headless(self, count: int) -> tuple[Page, ...]:
        """Restore transferable login state in a new, normal headless Chromium.

        State stays in memory. The local login flow opts into this handoff;
        the managed companion can continue using its original browser. Opens
        ``count`` tabs. sessionStorage belongs to a tab, so each one is seeded
        with its own copy of the sign-in tab's; ``scan_tabs_copied`` records
        that, so the fetcher checks a sign-in page in one tab against the
        others (``audit.crawler.tab_pool``).
        """
        if self._state is not ManualAuthState.AUTHENTICATED or self._playwright is None:
            raise ManualAuthenticationError("Confirm sign-in before starting the headless scan.")
        if self._browser is not None:
            raise ManualAuthenticationError("The headless scan browser is already running.")
        if not 1 <= count <= 16:
            raise ValueError("Headless scan page count must be between 1 and 16.")
        await self._await_retired_window()
        # The sign-in window may have closed before confirmation. Then the
        # scan starts from the copy kept while it was open.
        login_context = self._context if self._page is not None else None
        kept = self._kept
        if login_context is None and kept is None:
            raise ManualAuthenticationError("The manual authentication browser is not running.")
        browser: Browser | None = None
        try:
            async with asyncio.timeout(60):
                if login_context is not None:
                    # IndexedDB is opt-in in Playwright; some authentication SDKs
                    # keep their tokens there rather than in cookies/localStorage.
                    login_page = self.page
                    tab_storage = await capture_session_storage(login_page)
                    storage: Any = await login_context.storage_state(indexed_db=True)
                elif kept is not None:
                    tab_storage = kept.tab_storage
                    storage = kept.storage
                browser = await self._playwright.chromium.launch(
                    headless=True,
                    # The full Chromium without a window, not the stripped-down
                    # headless shell: the browser the site sees is the one the
                    # auditor signed in with (``FULL_CHROMIUM``).
                    channel=FULL_CHROMIUM,
                    args=_BROWSER_ARGS,
                )
                context = await browser.new_context(
                    storage_state=storage,
                    user_agent=self._user_agent,
                    viewport=_SCAN_VIEWPORT,
                    accept_downloads=False,
                    service_workers="block",
                )
                await context.add_init_script(_WEBRTC_BLOCK_INIT_SCRIPT)
                await self._route_guard.install_on_context(context)
                pages = []
                for _ in range(count):
                    page = await context.new_page()
                    await restore_session_storage(page, tab_storage)
                    pages.append(page)
                self.scan_tabs_copied = bool(tab_storage) and count > 1
                # Only retire the login browser after the new context is ready.
                if login_context is not None:
                    await login_context.close()
                await self._close_login_browser()
                self._context = context
                self._browser = browser
                self._auth_pages.clear()
                self._page = None
                # The scan has its own signed-in context now.
                self._kept = None
                return tuple(pages)
        except BaseException:
            if browser is not None:
                with contextlib.suppress(Exception):
                    await browser.close()
            raise

    def _viewport_options(self) -> dict[str, Any]:
        """A visible window's viewport options: none when it is kept minimized.

        Without the choice, Playwright's own default, as before.
        """
        return {"no_viewport": True} if self._minimize_window else {}

    async def prepare_background_scan_pages(self, count: int) -> tuple[Page, ...]:
        """Open the scan's ``count`` tabs in the signed-in browser.

        With "Open but minimized", every tab the crawl will use is made now,
        and sized to the scan's viewport, then a cover tab is put in front
        (``crawler.minimized_browser``): Chromium raises a minimized window
        whenever a tab is created in it, and stops drawing the front one.
        """

        pages = await self._open_scan_tabs(count)
        if self._minimize_window:
            # Applies to the tabs already open as well, from their next page.
            await prepare_minimized_context(self.context)
            for page in pages:
                await prepare_scan_tab(page, _SCAN_VIEWPORT)
            self._scan_cover = await open_cover_tab(self.context)
        return pages

    async def keep_minimized(self, scan_pages: Iterable[Page]) -> bool:
        """Minimize the signed-in browser for the scan, and keep it minimized.

        Chromium cannot switch a live signed-in browser from visible to
        headless, so "Open but minimized" minimizes it instead, which keeps
        the session while the auditor uses the computer. Call after
        :meth:`prepare_background_scan_pages` and
        :meth:`discard_manual_auth_page`. Returns whether every window is
        minimized now; it is kept so until the session closes. Window
        management is best effort: a platform or Chromium build may not
        expose a native window.
        """

        if self._state is not ManualAuthState.AUTHENTICATED:
            raise ManualAuthenticationError(
                "Complete and verify manual sign-in before minimizing the browser."
            )
        if self._minimizer is None:
            context = self.context
            cover = self._scan_cover
            if cover is None or cover.is_closed():
                cover = await open_cover_tab(context)
            self._minimizer = MinimizedWindows(lambda: context.pages)
            self._minimizer.watch(context, scan_pages=scan_pages, cover=cover)
        return await self._minimizer.start()

    async def _open_scan_tabs(self, count: int) -> tuple[Page, ...]:
        """Prepare up to ``count`` authenticated tabs before hiding Chromium.

        macOS restores a minimized Chromium window whenever Playwright creates
        a new top-level page. Preparing every worker tab first lets the crawl
        reuse those pages without repeatedly bringing the browser to the
        foreground. The pages and their shared authenticated context remain
        memory-only and are destroyed together at session close.
        If sign-in uses sessionStorage, the sign-in tab is kept as the first
        tab and each other tab is seeded with a copy of its sessionStorage
        (``scan_tabs_copied``); the fetcher checks a sign-in page in one tab
        against the others (``audit.crawler.tab_pool``).
        """

        if self._state is not ManualAuthState.AUTHENTICATED:
            raise ManualAuthenticationError(
                "Complete and verify manual sign-in before preparing scan tabs."
            )
        if count <= 0:
            raise ValueError("Background scan page count must be positive.")
        # sessionStorage belongs to a tab, not its BrowserContext. A fresh
        # tab starts without it, which silently signs out SPAs that keep
        # their session there. Keep the sign-in tab as the first tab, and
        # seed every other tab with an in-memory copy of its storage, the
        # same copy the headless handoff makes. Never written anywhere.
        auth_page = self.page
        # The scan uses this live window; the kept copy has no further use.
        self._kept = None
        if await auth_page.evaluate("() => sessionStorage.length > 0"):
            tab_storage = await capture_session_storage(auth_page)
            self._auth_pages.remove(auth_page)
            self._page = None
            copies: list[Page] = []
            try:
                for _ in range(count - 1):
                    copy = await self.context.new_page()
                    copies.append(copy)
                    await restore_session_storage(copy, tab_storage)
            except Exception:
                for copy in copies:
                    with contextlib.suppress(Exception):
                        await copy.close(run_before_unload=False)
                raise
            self.scan_tabs_copied = bool(copies)
            return (auth_page, *copies)
        pages: list[Page] = []
        try:
            for _ in range(count):
                pages.append(await self.context.new_page())
        except Exception:
            for page in pages:
                with contextlib.suppress(Exception):
                    await page.close(run_before_unload=False)
            raise
        return tuple(pages)

    async def discard_manual_auth_page(self) -> None:
        """Close sign-in tabs that have not been retained for scanning.

        The authenticated browser context remains in memory for the crawl,
        but the tab used for sign-in no longer has a reason to stay alive.
        Closing it stops any pre-authentication document activity that could
        otherwise continue after route policy tightens (for example a live
        identity-provider callback or event stream).
        """

        if self._state is not ManualAuthState.AUTHENTICATED:
            raise ManualAuthenticationError(
                "Complete and verify manual sign-in before discarding its browser page."
            )
        pages = list(self._auth_pages)
        self._auth_pages.clear()
        self._page = None
        # Every tab sign-in used, including any SSO opened for itself: each
        # can hold a live callback or event stream that would otherwise keep
        # running after route policy tightens.
        for page in pages:
            with contextlib.suppress(Exception):
                await page.close(run_before_unload=False)

    def create_shared_js_fetcher(
        self,
        *,
        axe_analyzer: AxeAnalyzer | None = None,
        axe_level: AxeLevel = "AA",
        wcag_version: WcagVersion = LEGACY_WCAG_VERSION,
        keyboard_probe: KeyboardProbe | None = None,
        responsive_probe: ResponsiveProbe | None = None,
        focus_probe: FocusProbe | None = None,
        markup_probe: MarkupProbe | None = None,
        visual_probe: VisualProbe | None = None,
        # Operates the page's controls and re-runs axe on each state a click
        # reveals. Omitting it was silent: a login scan ran with interaction
        # enabled in its config, recorded every page as probed, and reached
        # zero DOM states, because the fetcher had no probe to run.
        interaction_probe: InteractionProbe | None = None,
        # The form error check (SC 3.3.1), offered in sign-in scans since
        # 2026-11-16; off unless the scan asked for it.
        form_error_probe: ErrorIdentificationProbe | None = None,
        capture_screenshots: bool = False,
        max_rendered_html_chars: int | None = None,
        shared_pages: tuple[Page, ...] = (),
        search_explorer: SearchExplorer | None = None,
        alfa_worker: AlfaWorker | None = None,
        # How long a page may take to go quiet, as the scan set it
        # (``CrawlConfig.js_idle_timeout_ms``). Not passed until 2026-12-04,
        # so a sign-in scan waited the fetcher's own 10 s, not the scan's.
        idle_timeout_ms: int | None = None,
        # Whether the page that the browser ended on may be checked. Only the hosted
        # scan asks this: its approval names each site.
        may_check: Callable[[str], bool] = lambda _address: True,
    ) -> JsFetcher:
        """Return a fetcher that reuses this in-memory authenticated context.

        The returned fetcher closes only its per-page tabs. The companion owns
        and ultimately closes the browser context, which removes the session.
        It deliberately exposes no Playwright ``storage_state`` export.
        """
        if self._state is not ManualAuthState.AUTHENTICATED:
            raise ManualAuthenticationError(
                "Complete and verify manual sign-in before starting a protected crawl."
            )

        return JsFetcher(
            user_agent=self._user_agent,
            axe_analyzer=axe_analyzer,
            axe_level=axe_level,
            wcag_version=wcag_version,
            keyboard_probe=keyboard_probe,
            responsive_probe=responsive_probe,
            focus_probe=focus_probe,
            markup_probe=markup_probe,
            visual_probe=visual_probe,
            copied_session=self.scan_tabs_copied,
            interaction_probe=interaction_probe,
            form_error_probe=form_error_probe,
            capture_screenshots=capture_screenshots,
            shared_context=self.context,
            shared_pages=shared_pages,
            private_context=True,
            # A page may ask for such an address by itself (``_validate_scan_request``).
            # The whole address counts, also after a "#", which no request shows: the
            # page's own script reads it there, and can send it on.
            may_open=lambda address: not may_hold_secret(address),
            may_check=may_check,
            # Axcess fetches some of a page's stylesheets again, for its saved copy, and
            # the route guard does not see those requests.
            address_rule=self._policies.scan,
            max_rendered_html_chars=max_rendered_html_chars,
            idle_timeout_ms=idle_timeout_ms,
            search_explorer=search_explorer,
            # Alfa snapshots this signed-in tab like axe, so no cookie or
            # browser state is handed to another process for Alfa.
            alfa_worker=alfa_worker,
        )

    def create_authenticated_static_fetcher(self) -> AuthenticatedStaticFetcher:
        """Fetch page code without scripts, through the signed-in context.

        For a sign-in scan's "Load pages without running scripts": every
        address and redirect is checked by the scan policy, and the request
        carries the context's own cookies, never an anonymous request.
        """

        if self._state is not ManualAuthState.AUTHENTICATED:
            raise ManualAuthenticationError(
                "Complete and verify manual sign-in before starting a protected crawl."
            )

        def validate_page_url(url: str) -> str:
            return self._policies.scan.validate_url(url).url

        return AuthenticatedStaticFetcher(self.context.request, validate_url=validate_page_url)

    def create_authenticated_file_fetcher(self) -> SignedInFileFetcher:
        """Download the document check's PDFs through the signed-in context.

        The same egress policy as pages, which allows any public site, so a
        file on another site is downloaded too, through this signed-in
        context and never anonymously (2026-11-30: described, not changed).
        """

        if self._state is not ManualAuthState.AUTHENTICATED:
            raise ManualAuthenticationError(
                "Complete and verify manual sign-in before starting a protected crawl."
            )

        def validate_file_url(url: str) -> str:
            return self._policies.scan.validate_url(url).url

        return SignedInFileFetcher(self.context.request, validate_url=validate_file_url)

    def create_authenticated_image_downloader(
        self, blob_store: BlobStore
    ) -> AuthenticatedImageDownloader:
        """Use the live authenticated context for approved image requests."""

        if self._state is not ManualAuthState.AUTHENTICATED:
            raise ManualAuthenticationError(
                "Complete and verify manual sign-in before retrieving protected images."
            )

        def validate_image_url(url: str) -> str:
            return self._policies.scan.validate_url(url).url

        return AuthenticatedImageDownloader(
            self.context.request,
            blob_store,
            validate_url=validate_image_url,
        )

    async def close(self) -> None:
        """Close the context and destroy its in-memory browser session."""
        if self._state is ManualAuthState.CLOSED:
            return
        self._state = ManualAuthState.CLOSED
        # Erase the kept sign-in first: nothing may read it from here on.
        self._kept = None
        self._stop_keeping()
        minimizer, self._minimizer = self._minimizer, None
        if minimizer is not None:
            await minimizer.stop()
        self._window_open = False
        context = self._context
        browser = self._browser
        login_browser = self._login_browser
        playwright = self._playwright
        self._page = None
        self._auth_pages.clear()
        self._context = None
        self._browser = None
        self._login_browser = None
        self._playwright = None
        await self._await_retired_window()
        if context is not None:
            with contextlib.suppress(Exception):
                await context.close()
        for owned in (browser, login_browser):
            if owned is not None:
                with contextlib.suppress(Exception):
                    await owned.close()
        if playwright is not None:
            with contextlib.suppress(Exception):
                await playwright.stop()
        profile_dir = self._profile_dir
        self._profile_dir = None
        if profile_dir is not None:
            with contextlib.suppress(Exception):
                shutil.rmtree(profile_dir)

    # ------------------------------------------------- the kept sign-in

    async def refresh_kept_state(self) -> bool:
        """Copy the signed-in state into memory now. False if it could not.

        Uses the same capture as :meth:`switch_to_headless`: the context's
        cookies, local storage and IndexedDB, and the current tab's
        sessionStorage. A failed capture keeps the previous copy.
        """
        if not self._keeping():
            return False
        page = self._page
        context = self._context
        if page is None or context is None:
            return False
        async with self._keep_lock:
            try:
                async with asyncio.timeout(_KEEP_CAPTURE_TIMEOUT_S):
                    tab_storage = await capture_session_storage(page)
                    storage = await _quiet_storage(context, self._kept)
                url = page.url
            except Exception:
                return False
            # The window may have closed, or the scan started, meanwhile.
            if not self._keeping() or self._context is not context:
                return False
            if not _is_web_url(url):
                url = self._kept.url if self._kept is not None else self._seed_url
            self._kept = _KeptSignIn(storage=dict(storage), tab_storage=tab_storage, url=url)
            return True

    def _keeping(self) -> bool:
        """Whether page changes should refresh the kept sign-in right now."""
        return self._state is ManualAuthState.AWAITING_MANUAL_AUTHENTICATION and not self._restoring

    def forget_kept_state(self) -> None:
        """Erase the kept sign-in from memory."""
        self._kept = None

    async def reopen_window(self) -> Page:
        """Open a new sign-in window restored from the kept sign-in.

        It lands on the last page the auditor was on. The window is a normal
        headed Chromium with the same egress policy, init script and route
        guard as the first one. Some sites tie a sign-in to the exact browser
        window, so the site may ask the auditor to sign in again.
        """
        if self._state is not ManualAuthState.AWAITING_MANUAL_AUTHENTICATION:
            raise ManualAuthenticationError("The sign-in has ended.")
        if self._window_open and self._page is not None:
            return self._page
        if self._playwright is None:
            raise ManualAuthenticationError("The manual authentication browser is not running.")
        await self._await_retired_window()
        kept = self._kept
        browser: Browser | None = None
        try:
            browser = await self._playwright.chromium.launch(headless=False, args=_BROWSER_ARGS)
            context = await browser.new_context(
                storage_state=kept.storage if kept is not None else None,  # type: ignore[arg-type]
                user_agent=self._user_agent,
                accept_downloads=False,
                service_workers="block",
                **self._viewport_options(),
            )
            await context.add_init_script(_WEBRTC_BLOCK_INIT_SCRIPT)
            await self._route_guard.install_on_context(context)
        except Exception as exc:
            if browser is not None:
                with contextlib.suppress(Exception):
                    await browser.close()
            raise ManualAuthenticationError("Could not reopen the sign-in window.") from exc
        self._context = context
        self._login_browser = browser
        self._restoring = True
        try:
            page = await context.new_page()
            self._adopt_auth_page(page)
            if kept is not None and kept.tab_storage:
                # The tab's sessionStorage goes back before the site loads,
                # the way the headless handoff seeds its scan tab.
                await restore_session_storage(page, kept.tab_storage)
        except Exception as exc:
            self._auth_pages.clear()
            self._page = None
            self._context = None
            self._login_browser = None
            with contextlib.suppress(Exception):
                await browser.close()
            raise ManualAuthenticationError("Could not reopen the sign-in window.") from exc
        finally:
            self._restoring = False
        self._set_window_open(True)
        # The window is open and usable even if the site does not answer;
        # the auditor can retry or navigate in it, as in any browser.
        with contextlib.suppress(Exception):
            await page.goto(
                kept.url if kept is not None else self._seed_url,
                timeout=self._nav_timeout_ms,
                wait_until="domcontentloaded",
            )
        self._start_keep_loop()
        return page

    def _schedule_keep(self, page: Page) -> None:
        """Refresh the kept copy after a page change in the current tab."""
        if (
            self._state is not ManualAuthState.AWAITING_MANUAL_AUTHENTICATION
            or self._restoring
            or page is not self._page
        ):
            return
        try:
            task = asyncio.get_running_loop().create_task(self.refresh_kept_state())
        except RuntimeError:
            return
        self._keep_tasks.add(task)
        task.add_done_callback(self._keep_tasks.discard)

    def _start_keep_loop(self) -> None:
        if self._keep_refresh_s is None or (
            self._keep_loop is not None and not self._keep_loop.done()
        ):
            return
        self._keep_loop = asyncio.get_running_loop().create_task(self._keep_fresh())

    async def _keep_fresh(self) -> None:
        interval = self._keep_refresh_s or _KEEP_REFRESH_S
        while self._state is ManualAuthState.AWAITING_MANUAL_AUTHENTICATION and self._window_open:
            await asyncio.sleep(interval)
            if self._window_open:
                await self.refresh_kept_state()

    def _stop_keeping(self) -> None:
        loop_task, self._keep_loop = self._keep_loop, None
        if loop_task is not None and not loop_task.done():
            loop_task.cancel()
        for task in list(self._keep_tasks):
            task.cancel()
        self._keep_tasks.clear()

    def _set_window_open(self, value: bool) -> None:
        if self._window_open == value:
            return
        self._window_open = value
        for callback in list(self._window_listeners):
            with contextlib.suppress(Exception):
                callback(value)

    def _login_context_closed(self, context: BrowserContext) -> None:
        if context is self._context:
            self._sign_in_window_closed()

    def _sign_in_window_closed(self) -> None:
        """The last sign-in window closed before confirmation: keep the sign-in.

        Nothing ends. The browser that held the window is shut and its
        temporary profile removed, so the kept copy in memory is the only
        copy left, and the auditor can start the scan from it or reopen the
        window.
        """
        if (
            self._state is not ManualAuthState.AWAITING_MANUAL_AUTHENTICATION
            or self._restoring
            or not self._window_open
        ):
            return
        loop_task, self._keep_loop = self._keep_loop, None
        if loop_task is not None and not loop_task.done():
            loop_task.cancel()
        context = self._context
        browser = self._login_browser
        profile_dir = self._profile_dir
        self._context = None
        self._login_browser = None
        self._profile_dir = None
        self._page = None
        self._auth_pages.clear()
        self._set_window_open(False)
        try:
            self._retiring = asyncio.get_running_loop().create_task(
                self._retire_window(context, browser, profile_dir)
            )
        except RuntimeError:
            self._retiring = None

    async def _retire_window(
        self,
        context: BrowserContext | None,
        browser: Browser | None,
        profile_dir: str | None,
    ) -> None:
        if context is not None:
            with contextlib.suppress(Exception):
                await context.close()
        if browser is not None:
            with contextlib.suppress(Exception):
                await browser.close()
        if profile_dir is not None:
            with contextlib.suppress(Exception):
                shutil.rmtree(profile_dir)

    async def _await_retired_window(self) -> None:
        retiring = self._retiring
        if retiring is not None and not retiring.done():
            # ``wait`` rather than ``await``: it never raises the retiring
            # task's own outcome, so a failed cleanup cannot abort a start.
            await asyncio.wait({retiring})

    async def _close_login_browser(self) -> None:
        browser, self._login_browser = self._login_browser, None
        if browser is not None:
            with contextlib.suppress(Exception):
                await browser.close()

    def _require_started(self) -> None:
        if self._state not in {
            ManualAuthState.AWAITING_MANUAL_AUTHENTICATION,
            ManualAuthState.AUTHENTICATED,
        }:
            raise ManualAuthenticationError("The manual authentication browser is not running.")

    def consume_scan_egress_block(self) -> str | None:
        """Expose only a non-sensitive post-auth egress denial code."""

        return self._route_guard.consume_scan_block_code()


def _create_ephemeral_profile_dir() -> str:
    """Create a companion-owned, mode-0700 browser scratch directory.

    Chromium can still create internal cache/profile state even for a
    Playwright nonpersistent context. Axcess never persists or reuses it: the
    controlled directory is removed on close, and stale sibling directories
    are removed before a new single-companion session starts. Production must
    place the OS temp volume on encrypted, non-backed-up ephemeral storage.
    """

    root = os.path.join(tempfile.gettempdir(), "axcess-protected-browser")
    os.makedirs(root, mode=0o700, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(root, 0o700)
    # The companion intentionally supports one protected run at a time. A
    # stale prior process cannot retain a browser profile after the next
    # launch; ignore malformed/unowned names rather than broad temp cleanup.
    with contextlib.suppress(OSError):
        for entry in os.scandir(root):
            if entry.is_dir(follow_symlinks=False) and entry.name.startswith(
                _EPHEMERAL_PROFILE_PREFIX
            ):
                shutil.rmtree(entry.path)
    path = tempfile.mkdtemp(prefix=_EPHEMERAL_PROFILE_PREFIX, dir=root)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o700)
    return path
