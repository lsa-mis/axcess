"""Unit tests for companion-side manual protected authentication."""

from __future__ import annotations

import io
import os
import threading
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from audit.analyzer.interaction import safety
from audit.analyzer.interaction.safety import mark_operated
from audit.crawler.fetcher import FetchError
from audit.protected import companion
from audit.protected import session as session_module
from audit.protected.egress import EgressViolation
from audit.protected.session import (
    ManualAuthenticationError,
    ManualAuthenticationSession,
    ManualAuthPolicies,
    ManualAuthState,
    build_manual_auth_policies,
    validate_protected_seed_url,
)


def test_protected_ocr_refuses_excessive_decoded_image_dimensions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An 8 MiB transport cap is not treated as a decoded-pixel cap."""

    class OversizedImage:
        size = (companion._MAX_OCR_IMAGE_DIMENSION + 1, 2)

        def __enter__(self) -> object:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def verify(self) -> None:
            raise AssertionError("oversized images must be rejected before decode")

    monkeypatch.setattr(companion.Image, "open", lambda _stream: OversizedImage())
    assert companion._is_ocr_safe_image(bytearray(b"small-image-header")) is False


def test_protected_ocr_accepts_a_small_verified_image() -> None:
    """Normal raster images remain eligible for bounded in-memory OCR."""

    output = io.BytesIO()
    Image.new("RGB", (8, 8), color="white").save(output, format="PNG")
    assert companion._is_ocr_safe_image(bytearray(output.getvalue())) is True


def _resolver(host: str) -> tuple[str, ...]:
    assert host in {"app.example.edu", "login.example.edu", "cdn.example.edu"}
    return ("8.8.8.8",)


def _policies() -> ManualAuthPolicies:
    return build_manual_auth_policies(
        approved_target_origins=["https://app.example.edu"],
        approved_auth_origins=["https://login.example.edu"],
        approved_cdn_origins=["https://cdn.example.edu"],
        resolver=_resolver,
    )


def test_a_scan_reaches_any_public_https_origin() -> None:
    """The scan policy is no longer an origin allowlist.

    It was, and it could not describe a real web application: data from a
    sibling host, assets from CDNs, fonts and payment widgets from third
    parties, and — for the course tools this exists to audit — entire
    products embedded from other companies. Approving only the origin the
    auditor typed meant the application could not load its own data once
    scanning began, so it rendered its signed-out view and the scan captured
    a login form instead of the product.

    This test previously asserted the opposite, that scan mode tightened to
    the approved target and refused everything else. That property was
    removed deliberately, and this records what replaced it.
    """
    policies = _policies()

    assert (
        policies.setup.validate_transient_auth_url(
            "https://login.example.edu/authorize?code=temporary&state=opaque"
        ).origin.value
        == "https://login.example.edu"
    )
    assert policies.setup.validate_url("https://cdn.example.edu/app.css").origin.value == (
        "https://cdn.example.edu"
    )
    assert policies.scan.validate_url("https://cdn.example.edu/app.css").origin.value == (
        "https://cdn.example.edu"
    )
    # An identity-provider origin is reachable during a scan now. It is a
    # public HTTPS origin like any other, and the application decides what it
    # loads, not an allowlist written before the page was ever seen.
    assert policies.scan.validate_url("https://login.example.edu/authorize").origin.value == (
        "https://login.example.edu"
    )


def test_a_scan_still_refuses_a_private_or_plaintext_destination() -> None:
    """What the scan policy does still enforce, now that origins are open.

    Dropping the allowlist is not the same as dropping every boundary: a
    scan cannot be pointed at a loopback or private address, and cannot be
    downgraded to plaintext.
    """
    policies = _policies()

    for unsafe in (
        "http://app.example.edu/insecure",
        "https://127.0.0.1:8000/admin",
        "https://localhost/admin",
        "https://192.168.1.10/admin",
    ):
        with pytest.raises(EgressViolation):
            policies.scan.validate_url(unsafe)


def test_local_manual_login_allows_a_dynamic_public_mfa_origin() -> None:
    """A Duo-style redirect to an unpredictable host must work.

    Previously this also asserted that the same origin became unreachable
    once scanning began. That tightening is gone: the scan policy is no
    longer an allowlist, because one cannot describe a real application.
    What still gates the scan is verification — sign-in must return to an
    approved target page, which is asserted below and unchanged.
    """

    def resolver(host: str) -> tuple[str, ...]:
        assert host in {
            "app.example.edu",
            "login.example.edu",
            "api-12345.duosecurity.com",
        }
        return ("8.8.8.8",)

    policies = build_manual_auth_policies(
        approved_target_origins=["https://app.example.edu"],
        approved_auth_origins=["https://login.example.edu"],
        resolver=resolver,
        allow_any_public_auth_origin=True,
    )

    assert (
        policies.setup.validate_transient_auth_url(
            "https://api-12345.duosecurity.com/frame/v4/auth?state=temporary"
        ).origin.value
        == "https://api-12345.duosecurity.com"
    )


def test_the_seed_must_be_the_application_not_its_identity_provider() -> None:
    """The one URL the auditor types is still checked. Where sign-in *lands* is not."""
    policies = _policies()

    assert validate_protected_seed_url("https://app.example.edu/start", policies).url.endswith(
        "/start"
    )
    with pytest.raises(ManualAuthenticationError):
        validate_protected_seed_url("https://login.example.edu/authorize", policies)


@dataclass
class _FakeRequest:
    method: str
    url: str
    resource_type: str = "document"
    frame: object = None
    post_data_buffer: bytes | None = None


@dataclass
class _FakeRoute:
    request: _FakeRequest
    actions: list[tuple[str, str | None]] = field(default_factory=list)
    response_status: int = 200

    async def abort(self, reason: str) -> None:
        self.actions.append(("abort", reason))

    async def continue_(self) -> None:
        self.actions.append(("continue", None))

    async def fetch(self, *, max_redirects: int) -> _FakeResponse:
        assert max_redirects == 0
        self.actions.append(("fetch", None))
        return _FakeResponse(status=self.response_status)

    async def fulfill(self, *, status: int, body: str) -> None:
        self.actions.append(("fulfill", str(status)))


@dataclass
class _FakeResponse:
    status: int
    disposed: bool = False

    async def dispose(self) -> None:
        self.disposed = True


@dataclass(eq=False)  # As in Playwright, a page is equal to itself only.
class _FakePage:
    url: str = "about:blank"
    goto_calls: list[tuple[str, int, str]] = field(default_factory=list)
    event_handlers: dict[str, object] = field(default_factory=dict)
    closed: bool = False
    has_session_storage: bool = False

    async def evaluate(self, script: str) -> bool:
        assert script == "() => sessionStorage.length > 0"
        return self.has_session_storage

    async def goto(self, url: str, *, timeout: int, wait_until: str) -> object:
        self.url = url
        self.goto_calls.append((url, timeout, wait_until))
        return object()

    async def opener(self) -> None:
        return None

    async def close(self, *, run_before_unload: bool) -> None:
        assert not run_before_unload
        if self.closed:
            return
        self.closed = True
        handler = self.event_handlers.get("close")
        if handler is not None:
            handler(self)  # type: ignore[operator]

    def on(self, event: str, handler: object) -> None:
        self.event_handlers[event] = handler


@dataclass
class _FakeCdpSession:
    calls: list[tuple[str, object | None]] = field(default_factory=list)
    detached: bool = False
    window_state: str = "normal"
    left: int = 0

    async def send(self, method: str, params: object | None = None) -> dict[str, object]:
        self.calls.append((method, params))
        if method == "Browser.getWindowForTarget":
            return {"windowId": 7}
        if method == "Browser.setWindowBounds" and isinstance(params, dict):
            bounds = params.get("bounds")
            if isinstance(bounds, dict) and bounds.get("left") == -10_000:
                # Match Chromium on macOS: it keeps a narrow edge reachable.
                self.window_state = "normal"
                self.left = -1240
            # Deliberately ignore the first minimized request so the unit test
            # exercises the macOS off-screen fallback.
            return {}
        if method == "Browser.getWindowBounds":
            return {
                "bounds": {
                    "windowState": self.window_state,
                    "left": self.left,
                }
            }
        return {}

    async def detach(self) -> None:
        self.detached = True


@dataclass(eq=False)
class _FakeContext:
    page: _FakePage
    cdp_session: _FakeCdpSession = field(default_factory=_FakeCdpSession)
    route_calls: list[tuple[str, object]] = field(default_factory=list)
    web_socket_route_calls: list[tuple[str, object]] = field(default_factory=list)
    event_handlers: dict[str, object] = field(default_factory=dict)
    init_scripts: list[str] = field(default_factory=list)
    additional_pages: list[_FakePage] = field(default_factory=list)
    new_page_calls: int = 0
    closed: bool = False
    #: Chromium opens one blank tab before Playwright asks for anything.
    #: Omitting it from the double hid a second window from every test.
    startup_pages: list[_FakePage] = field(default_factory=lambda: [_FakePage()])

    @property
    def pages(self) -> list[_FakePage]:
        live = [*self.startup_pages, *self.additional_pages]
        if self.new_page_calls:
            live.insert(len(self.startup_pages), self.page)
        return [p for p in live if not p.closed]

    async def route(self, pattern: str, handler: object) -> None:
        self.route_calls.append((pattern, handler))

    async def route_web_socket(self, pattern: str, handler: object) -> None:
        self.web_socket_route_calls.append((pattern, handler))

    async def add_init_script(self, script: str) -> None:
        self.init_scripts.append(script)

    def on(self, event: str, handler: object) -> None:
        self.event_handlers[event] = handler

    async def new_page(self) -> _FakePage:
        self.new_page_calls += 1
        if self.new_page_calls == 1:
            page = self.page
        else:
            page = _FakePage()
            self.additional_pages.append(page)
        # Playwright emits the context's page event before new_page returns.
        # Omitting it hid duplicate registration of the initial sign-in tab.
        handler = self.event_handlers.get("page")
        if handler is not None:
            await handler(page)  # type: ignore[operator]
        return page

    async def new_cdp_session(self, page: _FakePage) -> _FakeCdpSession:
        assert page is self.page or page in self.additional_pages or page in self.startup_pages
        return self.cdp_session

    async def close(self) -> None:
        self.closed = True


@dataclass
class _FakeChromium:
    context: _FakeContext
    launch_headless: bool | None = None
    user_data_dir: str | None = None
    context_options: dict[str, object] | None = None

    async def launch_persistent_context(
        self, user_data_dir: str, *, headless: bool, **kwargs: object
    ) -> _FakeContext:
        self.launch_headless = headless
        self.user_data_dir = user_data_dir
        self.context_options = kwargs
        return self.context


@dataclass
class _FakePlaywright:
    chromium: _FakeChromium
    stopped: bool = False

    async def stop(self) -> None:
        self.stopped = True


def _session_with_fake_browser() -> tuple[
    ManualAuthenticationSession,
    _FakePlaywright,
    _FakeChromium,
    _FakeContext,
    _FakePage,
]:
    page = _FakePage()
    context = _FakeContext(page=page)
    chromium = _FakeChromium(context=context)
    playwright = _FakePlaywright(chromium=chromium)

    async def start_playwright() -> _FakePlaywright:
        return playwright

    session = ManualAuthenticationSession(
        seed_url="https://app.example.edu/start",
        approved_target_origins=["https://app.example.edu"],
        approved_auth_origins=["https://login.example.edu"],
        approved_cdn_origins=["https://cdn.example.edu"],
        resolver=_resolver,
        playwright_start=start_playwright,  # type: ignore[arg-type]
    )
    return session, playwright, chromium, context, page


@pytest.mark.asyncio
async def test_nothing_signs_the_person_out_once_the_scan_starts() -> None:
    """The person's sign-in is what the whole scan depends on, whichever
    page or button asks (the developer's decision, 2026-12-31)."""
    session, *_ = _session_with_fake_browser()
    guard = session._route_guard

    async def ask(*request: Any) -> list[tuple[str, str | None]]:
        route = _FakeRoute(_FakeRequest(*request))
        await guard.handle_route(route)  # type: ignore[arg-type]
        return route.actions

    app = "https://app.example.edu"
    signs_out: tuple[tuple[Any, ...], ...] = (
        ("GET", f"{app}/users/sign_out"),
        ("POST", f"{app}/logout", "fetch"),
        ("GET", "https://login.example.edu/connect/endsession", "document"),
        ("DELETE", f"{app}/api/session", "fetch"),
        ("POST", f"{app}/ajax", "xhr", None, b"action=logout"),
    )
    # The person may sign out and in again as someone else while signing in.
    assert await ask(*signs_out[0]) == [("continue", None)]
    guard.activate_scan_mode()
    for request in signs_out:
        # The page that asked stays as it is, without the browser's error page.
        page_load = request[0] == "GET"
        refused = ("fulfill", "204") if page_load else ("abort", "blockedbyclient")
        assert await ask(*request) == [refused], request
    for request in (
        ("GET", f"{app}/assets/logout.svg", "image"),
        ("POST", f"{app}/ajax", "xhr", None, b"\xffaction=save"),
    ):
        assert await ask(*request) == [("continue", None)], request
    # The pages and files Axcess asks for itself, and each redirect of theirs.
    with pytest.raises(EgressViolation):
        session._policies.scan.validate_url(f"{app}/logout")


@pytest.mark.asyncio
async def test_tab_scoped_session_survives_login_handoff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The sign-in tab leads; every other tab gets a copy of its sessionStorage."""
    captured = {"https://app.example.edu": {"token": "t"}}
    seeded: list[tuple[object, object]] = []

    async def capture(tab: object) -> object:
        assert tab is page
        return captured

    async def restore(tab: object, state: object) -> None:
        seeded.append((tab, state))

    monkeypatch.setattr(session_module, "capture_session_storage", capture)
    monkeypatch.setattr(session_module, "restore_session_storage", restore)
    session, _, _, context, page = _session_with_fake_browser()
    await session.start()
    page.url = "https://app.example.edu/#/dashboard"
    page.has_session_storage = True
    assert session.enter_scan_mode() == page.url
    scan_pages = await session.prepare_background_scan_pages(4)
    await session.discard_manual_auth_page()
    assert scan_pages[0] is page
    assert len(scan_pages) == 4
    assert [tab for tab, _ in seeded] == list(scan_pages[1:])
    assert all(state is captured for _, state in seeded)
    assert session.scan_tabs_copied
    assert not page.closed
    assert not any(tab.closed for tab in scan_pages)
    await session.close()
    assert context.closed


@pytest.mark.asyncio
async def test_manual_session_is_headed_ephemeral_and_scans_after_verification() -> None:
    session, playwright, chromium, context, page = _session_with_fake_browser()

    started_page = await session.start()

    assert started_page is page
    assert chromium.context_options is not None
    assert chromium.context_options["user_agent"] == (
        "axcess/0.1 (+authorized protected accessibility audit)"
    )
    assert chromium.context_options["accept_downloads"] is False
    assert chromium.context_options["service_workers"] == "block"
    # Chromium connects on its own, like ordinary Chrome; see egress.py.
    assert "proxy" not in chromium.context_options
    assert (
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"
        in chromium.context_options["args"]
    )
    assert "--disable-background-timer-throttling" in chromium.context_options["args"]
    assert "--disable-backgrounding-occluded-windows" in chromium.context_options["args"]
    assert "--disable-renderer-backgrounding" in chromium.context_options["args"]
    # No UDP path past the request check, and no print dialog to hold the scan.
    web_rtc, no_print = context.init_scripts
    assert "RTCPeerConnection" in web_rtc
    assert '"print"' in no_print
    assert chromium.user_data_dir is not None
    assert os.path.isdir(chromium.user_data_dir)
    assert os.stat(chromium.user_data_dir).st_mode & 0o777 == 0o700
    assert playwright.chromium.launch_headless is False
    assert page.goto_calls == [("https://app.example.edu/start", 30_000, "domcontentloaded")]
    assert context.route_calls == [("**/*", session._route_guard.handle_route)]
    assert context.web_socket_route_calls == [
        ("**/*", session._route_guard._auxiliary.handle_web_socket)
    ]
    # "close": closing the sign-in window ends a persistent context, and the
    # session keeps the sign-in when that happens before confirmation.
    assert set(context.event_handlers) == {"page", "close"}
    assert session.state is ManualAuthState.AWAITING_MANUAL_AUTHENTICATION

    with pytest.raises(ManualAuthenticationError):
        session.create_shared_js_fetcher()

    setup_callback = _FakeRoute(
        _FakeRequest("GET", "https://login.example.edu/authorize?code=temporary&state=opaque")
    )
    setup_post = _FakeRoute(_FakeRequest("POST", "https://login.example.edu/session"))
    cdn_post = _FakeRoute(_FakeRequest("POST", "https://cdn.example.edu/event", "fetch"))
    secret_cdn = _FakeRoute(_FakeRequest("GET", "https://cdn.example.edu/a.js?token=no", "script"))
    for route in (setup_callback, setup_post, cdn_post, secret_cdn):
        await session._route_guard.handle_route(route)  # type: ignore[arg-type]
    assert setup_callback.actions == [("continue", None)]
    assert setup_post.actions == [("continue", None)]
    assert cdn_post.actions == [("abort", "blockedbyclient")]
    assert secret_cdn.actions == [("abort", "blockedbyclient")]

    page.url = "https://app.example.edu/dashboard"
    assert session.enter_scan_mode() == "https://app.example.edu/dashboard"
    assert session.state is ManualAuthState.AUTHENTICATED

    scan_pages = await session.prepare_background_scan_pages(2)
    assert scan_pages == tuple(context.additional_pages)
    assert len(set(map(id, scan_pages))) == 2

    await session.discard_manual_auth_page()
    assert page.closed
    with pytest.raises(ManualAuthenticationError):
        _ = session.page

    # Without "Open but minimized" the window is left as it is
    # (``crawler.minimized_browser`` has its own tests).
    assert not session.minimized
    assert context.cdp_session.calls == []

    # A scan no longer refuses these. An identity-provider origin is a public
    # HTTPS origin like any other; a POST is how a single-page application
    # asks whether it is still signed in; a worker is part of how the page
    # under audit runs. Refusing them did not make a scan safer — it made the
    # application render its signed-out view, so the audit described a login
    # form instead of the product.
    after_auth_idp = _FakeRoute(_FakeRequest("GET", "https://login.example.edu/authorize"))
    app_session_post = _FakeRoute(_FakeRequest("POST", "https://app.example.edu/form", "fetch"))
    app_worker = _FakeRoute(_FakeRequest("GET", "https://app.example.edu/worker.js", "worker"))
    for route in (after_auth_idp, app_session_post, app_worker):
        await session._route_guard.handle_route(route)  # type: ignore[arg-type]
        assert route.actions == [("continue", None)]

    # A private or plaintext destination is still refused.
    private = _FakeRoute(_FakeRequest("GET", "https://127.0.0.1:9000/admin"))
    await session._route_guard.handle_route(private)  # type: ignore[arg-type]
    assert private.actions == [("abort", "blockedbyclient")]

    safe_scan = _FakeRoute(_FakeRequest("GET", "https://app.example.edu/dashboard"))
    # The protected route guard must never use Playwright's API-response
    # interception for authenticated traffic: that API retains whole bodies.
    # Native continuation streams safe app XHR/scripts, while automatic
    # raster/media/font loading is denied before bytes enter the browser.
    safe_fetch = _FakeRoute(_FakeRequest("GET", "https://app.example.edu/api/dashboard", "fetch"))
    chunked_image = _FakeRoute(
        _FakeRequest("GET", "https://app.example.edu/unbounded-image", "image")
    )
    for route in (safe_scan, safe_fetch, chunked_image):
        await session._route_guard.handle_route(route)  # type: ignore[arg-type]
    assert safe_scan.actions == [("continue", None)]
    assert safe_fetch.actions == [("continue", None)]
    # Images are fetched now. Refusing them removed the alternative-text
    # and contrast evidence an accessibility audit exists to collect.
    assert chunked_image.actions == [("continue", None)]
    assert session.consume_scan_egress_block() == "egress_policy_blocked"

    fetcher = session.create_shared_js_fetcher(shared_pages=scan_pages)
    assert fetcher._shared_context is context  # Shared context, never exported state.
    # Nor may a redirect, which no route sees, sign the person out.
    assert fetcher._address_rule is session._policies.scan
    assert fetcher._shared_pages == scan_pages

    await session.close()
    assert session.state is ManualAuthState.CLOSED
    assert context.closed
    assert chromium.user_data_dir is not None
    assert not os.path.exists(chromium.user_data_dir)
    assert playwright.stopped


@pytest.mark.parametrize("window_open", [True, False])
@pytest.mark.parametrize(
    ("landed", "start"),
    [
        ("home?ticket=ST-1&tab=2", "home?tab=2"),
        ("home?tab=2#access_token=A1&expires_in=3600", "home?tab=2"),
        ("home#/courses?state=MI", "home#/courses"),
        ("home#/access_token=A1&expires_in=3600", "home"),
        ("home#/courses#access_token=A1", "home#/courses"),
        ("home?show=staff;faculty&ticket=ST-1", "home?show=staff;faculty"),
        ("home?tab=2#my-courses", "home?tab=2#my-courses"),
    ],
)
@pytest.mark.asyncio
async def test_a_scan_starts_without_the_ticket_that_the_sign_in_left(
    landed: str, start: str, window_open: bool
) -> None:
    """The scan may not open an address with one. So the report had no page, and
    its settings kept the ticket."""
    session, _, _, _, page = _session_with_fake_browser()
    try:
        await session.start()
        page.url = f"https://app.example.edu/{landed}"
        if not window_open:
            session._kept = session_module._KeptSignIn({}, {}, page.url)
            session._page = None
        assert session.enter_scan_mode() == f"https://app.example.edu/{start}"
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_a_page_may_ask_for_an_address_with_a_secret_and_axcess_may_not() -> None:
    """Applications check their session with these names, and filters use them too.

    Refused, a page looked signed out, or gave way to the browser's error page. A
    link with a token, or a button that sends one, can change something.
    """
    session, _, _, _, page = _session_with_fake_browser()
    site, used = "https://app.example.edu", _FakePage()
    mark_operated(used)  # type: ignore[arg-type]
    window = _FakePopup(opener_page=used)

    async def answer(address: str, kind: str = "document", tab: _FakePage | None = None) -> str:
        request = _FakeRequest("GET", address, kind, SimpleNamespace(page=tab or _FakePage()))
        route = _FakeRoute(request)
        await session._route_guard.handle_route(route)  # type: ignore[arg-type]
        return route.actions[0][0]

    try:
        await session.start()
        page.url = f"{site}/home"
        session.enter_scan_mode()

        assert await answer(f"{site}/courses?state=MI") == "continue"
        assert await answer(f"{site}/me?key=1", "fetch") == "continue"
        assert await answer("https://login.example.edu/authorize?state=a1") == "continue"
        assert await answer("https://cdn.example.edu/chart.png?token=1", "image") == "continue"
        for refused in (
            "http://app.example.edu/",
            "https://a@app.example.edu/",
            "https://10.0.0.1/",
        ):
            assert await answer(f"{refused}?state=MI") == "abort"

        # Once Axcess has used a page, that can be why it asks, or opens a window.
        for tab in (used, window):
            assert await answer(f"{site}/confirm?token=1", "fetch", tab) == "abort"
            assert await answer(f"{site}/menu?page=1", "fetch", tab) == "continue"

        # A link: the browser is not asked at all.
        fetcher = session.create_shared_js_fetcher(may_check=lambda address: address == site)
        assert fetcher._may_check(site)
        assert not fetcher._may_check("https://elsewhere.example.org/")
        for closed in ("confirm?token=1", "#/confirm?token=1", "#/confirm;token=1"):
            with pytest.raises(FetchError, match="may not open"):
                await fetcher.fetch(f"{site}/{closed}")
        for opened in ("reports?page=2", "#/courses?page=2", "#my-courses", "#//courses"):
            assert fetcher._may_open(f"{site}/{opened}")
    finally:
        await session.close()


@dataclass(eq=False)
class _FakePopup(_FakePage):
    """A tab another page opened — what an SSO/LTI handoff produces."""

    opener_page: object | None = None

    async def opener(self) -> object | None:
        return self.opener_page


@pytest.mark.asyncio
async def test_sign_in_tab_opened_by_sso_is_kept_and_becomes_the_session_page() -> None:
    """An SSO handoff tab must survive, and be where verification looks.

    Institutional SSO routinely hands off through a tab it opens — an LTI
    launch from a VLE into the tool it embeds is the ordinary case. Closing
    it on arrival, which is correct while scanning, made those applications
    impossible to sign in to: the auditor watched the tab they needed vanish.
    """
    session, _playwright, _chromium, context, page = _session_with_fake_browser()
    await session.start()

    on_page = context.event_handlers["page"]
    popup = _FakePopup(opener_page=page)
    popup.url = "https://app.example.edu/dashboard"

    await on_page(popup)  # type: ignore[operator]

    assert not popup.closed, "the tab SSO opened was closed and sign-in could not continue"
    # The entry point reads session.page; leaving it on the original tab would
    # report a stale sign-in URL and then start the crawl from it.
    assert session.page is popup
    assert session.enter_scan_mode() == "https://app.example.edu/dashboard"


@pytest.mark.asyncio
async def test_auxiliary_tab_is_still_closed_once_scanning_starts() -> None:
    """The control that motivated closing popups stays in force while scanning.

    During the crawl every page is one Axcess deliberately created, so a tab
    with an opener is uncontrolled navigation and must never become evidence.
    """
    session, _playwright, _chromium, context, page = _session_with_fake_browser()
    await session.start()
    page.url = "https://app.example.edu/dashboard"
    session.enter_scan_mode()

    on_page = context.event_handlers["page"]
    popup = _FakePopup(opener_page=page)

    await on_page(popup)  # type: ignore[operator]

    assert popup.closed, "an opener-created tab survived into scan mode"


@pytest.mark.asyncio
async def test_a_tab_click_through_is_reading_is_left_to_its_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Closed at once, the form a site sends in the tab was never seen."""
    session, _playwright, _chromium, context, page = _session_with_fake_browser()
    await session.start()
    page.url = "https://app.example.edu/dashboard"
    session.enter_scan_mode()
    monkeypatch.setattr(safety, "_CLOSES_ITS_TABS", {page})
    popup, other = _FakePopup(opener_page=page), _FakePopup(opener_page=_FakePage())

    for tab in (popup, other):
        await context.event_handlers["page"](tab)  # type: ignore[operator]

    assert not popup.closed and other.closed


@pytest.mark.asyncio
async def test_a_handoff_tab_that_closes_itself_falls_back_to_the_previous_tab() -> None:
    """OAuth windows commonly close themselves after returning control."""
    session, _playwright, _chromium, context, page = _session_with_fake_browser()
    await session.start()

    on_page = context.event_handlers["page"]
    popup = _FakePopup(opener_page=page)
    await on_page(popup)  # type: ignore[operator]
    assert session.page is popup

    # Playwright fires "close" on the page; the session registered for it.
    close_handler = popup.event_handlers["close"]
    close_handler(popup)  # type: ignore[operator]

    assert session.page is page, "the session kept pointing at a closed tab"


@pytest.mark.asyncio
async def test_closing_extra_login_tabs_preserves_the_original_for_scanning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def capture(_tab: object) -> object:
        return {"https://app.example.edu": {"token": "t"}}

    async def restore(_tab: object, _state: object) -> None:
        return None

    monkeypatch.setattr(session_module, "capture_session_storage", capture)
    monkeypatch.setattr(session_module, "restore_session_storage", restore)
    session, _, _, context, page = _session_with_fake_browser()
    try:
        await session.start()
        page.url = "https://app.example.edu/dashboard"
        page.has_session_storage = True
        on_page = context.event_handlers["page"]
        popups = [_FakePopup(opener_page=page), _FakePopup(opener_page=page)]
        for popup in popups:
            await on_page(popup)  # type: ignore[operator]
        for popup in reversed(popups):
            await popup.close(run_before_unload=False)

        assert session.page is page
        session.enter_scan_mode()
        scan_pages = await session.prepare_background_scan_pages(2)
        await session.discard_manual_auth_page()

        assert scan_pages[0] is page and len(scan_pages) == 2
        assert not page.closed, "sign-in cleanup closed the retained scan tab"
        assert not scan_pages[1].closed, "sign-in cleanup closed a copied scan tab"
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_closing_the_only_login_tab_clears_the_session_page() -> None:
    session, _, _, _, page = _session_with_fake_browser()
    try:
        await session.start()
        await page.close(run_before_unload=False)
        with pytest.raises(ManualAuthenticationError, match="not running"):
            session.enter_scan_mode()
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_discarding_sign_in_closes_every_tab_it_used() -> None:
    """A handoff tab can hold a live callback or event stream of its own."""
    session, _playwright, _chromium, context, page = _session_with_fake_browser()
    await session.start()

    on_page = context.event_handlers["page"]
    popup = _FakePopup(opener_page=page)
    popup.url = "https://app.example.edu/dashboard"
    await on_page(popup)  # type: ignore[operator]
    session.enter_scan_mode()

    await session.discard_manual_auth_page()

    assert page.closed, "the original sign-in tab was left open"
    assert popup.closed, "the tab SSO opened was left open after sign-in"


# ------------------------------------------- interaction on the login path


@pytest.mark.asyncio
async def test_the_shared_fetcher_carries_an_interaction_probe() -> None:
    """The authenticated fetcher must be able to operate page controls.

    The login handoff does not use the orchestrator's fetcher; it builds its
    own from the signed-in session. That builder accepted an axe analyzer and
    the keyboard, responsive, focus, and visual probes — and no interaction
    probe — so a 358-page authenticated scan ran with interaction enabled in
    its config, recorded 358 pages probed, and reached zero DOM states. The
    probe was never there to run.
    """
    from audit.analyzer.axe import AxeAnalyzer
    from audit.analyzer.interaction import InteractionProbe

    session, _playwright, _chromium, _context, page = _session_with_fake_browser()
    await session.start()
    page.url = "https://app.example.edu/dashboard"
    session.enter_scan_mode()

    axe = AxeAnalyzer(axe_source="/* stub */")
    fetcher = session.create_shared_js_fetcher(
        axe_analyzer=axe,
        interaction_probe=InteractionProbe(axe=axe),
    )

    assert fetcher._interaction_probe is not None, (
        "the authenticated fetcher cannot operate controls, so interaction "
        "silently does nothing on every login scan"
    )


@pytest.mark.asyncio
async def test_opening_the_sign_in_browser_leaves_exactly_one_tab() -> None:
    """Chromium opens a blank startup tab before Playwright asks for anything.

    With ``--incognito`` that tab was a whole second window, and the sign-in
    page created afterwards lived in the ordinary profile -- so the auditor got
    two windows and no way to tell which one Axcess was watching, while the
    flag protected nothing. Isolation is the ephemeral profile directory, which
    is removed on close.
    """
    session, _, _, context, page = _session_with_fake_browser()
    startup = context.startup_pages[0]

    await session.start()

    assert context.pages == [page], "the startup tab outlived sign-in"
    assert startup.closed, "the blank startup tab was left open"
    assert not page.closed, "the sign-in tab must survive"
    assert session.page is page


@pytest.mark.asyncio
async def test_a_popup_opened_during_sign_in_is_kept() -> None:
    """Only the startup leftovers are closed.

    An SSO handoff window arrives later, through the context's page event, and
    is adopted as the tab the session speaks for. Closing those would break
    every identity provider that completes sign-in in a second window.
    """
    session, _, _, context, page = _session_with_fake_browser()
    await session.start()

    popup = _FakePopup(opener_page=page)
    await context.event_handlers["page"](popup)  # type: ignore[operator]

    assert not popup.closed
    assert session.page is popup, "the handoff window should become the live tab"


@pytest.mark.asyncio
async def test_route_guard_looks_up_hosts_off_the_event_loop() -> None:
    """Both sign-in and scan checks keep their DNS lookup off the event loop.

    On the loop, one slow lookup stalled every other request and the Axcess
    API with it, which is how a full-tunnel VPN made sign-in pages hang.
    """

    loop_thread = threading.get_ident()
    lookup_threads: list[int] = []

    def recording_resolver(host: str) -> tuple[str, ...]:
        lookup_threads.append(threading.get_ident())
        return _resolver(host)

    session = ManualAuthenticationSession(
        seed_url="https://app.example.edu/start",
        approved_target_origins=["https://app.example.edu"],
        resolver=recording_resolver,
    )
    # The seed is checked once, synchronously, when the session is created.
    lookup_threads.clear()
    guard = session._route_guard

    sign_in = _FakeRoute(_FakeRequest("GET", "https://app.example.edu/login"))
    await guard.handle_route(sign_in)  # type: ignore[arg-type]
    guard.activate_scan_mode()
    scan = _FakeRoute(_FakeRequest("GET", "https://app.example.edu/api/data", "fetch"))
    await guard.handle_route(scan)  # type: ignore[arg-type]

    assert sign_in.actions == [("continue", None)]
    assert scan.actions == [("continue", None)]
    assert len(lookup_threads) == 2
    assert loop_thread not in lookup_threads
