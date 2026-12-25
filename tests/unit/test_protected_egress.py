"""Focused safety tests for authenticated/protected scan egress controls."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

import pytest

from audit.protected.egress import (
    EgressViolation,
    ProtectedEgressPolicy,
    may_hold_secret,
    redact_url,
    without_secrets,
)


def _public_resolver(host: str) -> tuple[str, ...]:
    assert host in {"app.example.edu", "cdn.example.edu", "xn--bcher-kva.example"}
    return ("8.8.8.8", "2001:4860:4860::8888")


def test_exact_https_origins_accept_default_port_and_only_configured_cdns() -> None:
    policy = ProtectedEgressPolicy(
        ["https://app.example.edu", "https://cdn.example.edu:8443"],
        resolver=_public_resolver,
    )

    assert policy.allowed_origins == (
        "https://app.example.edu",
        "https://cdn.example.edu:8443",
    )
    assert policy.validate_url("https://APP.example.edu:443/dashboard").url == (
        "https://app.example.edu/dashboard"
    )
    assert policy.validate_url("https://cdn.example.edu:8443/app.css").url == (
        "https://cdn.example.edu:8443/app.css"
    )

    for url in (
        "https://cdn.example.edu/app.css",
        "https://files.example.edu/export.csv",
        "http://app.example.edu/dashboard",
    ):
        with pytest.raises(EgressViolation):
            policy.validate_url(url)


@pytest.mark.parametrize(
    "allowed_origin",
    [
        "http://app.example.edu",
        "https://person@app.example.edu",
        "https://app.example.edu/a",
        "https://app.example.edu/?team=accessibility",
        "https://app.example.edu/#scope",
        "https://127.0.0.1",
        "https://[::1]",
    ],
)
def test_allowed_origin_configuration_reuses_the_persisted_exact_origin_boundary(
    allowed_origin: str,
) -> None:
    with pytest.raises(EgressViolation, match="invalid_approved_origin"):
        ProtectedEgressPolicy([allowed_origin], resolver=_public_resolver)


@pytest.mark.parametrize(
    ("url", "code"),
    [
        ("https://person:password@app.example.edu/", "userinfo_not_allowed"),
        ("https://@app.example.edu/", "userinfo_not_allowed"),
        ("https://app.example.edu:0/", "invalid_port"),
        ("https://app.example.edu/?access_token=secret", "sensitive_query_parameter"),
        ("https://app.example.edu/?access%5Ftoken=secret", "sensitive_query_parameter"),
        ("https://app.example.edu/?access%255Ftoken=secret", "sensitive_query_parameter"),
        ("https://app.example.edu/?oauth-token=secret", "sensitive_query_parameter"),
        ("https://app.example.edu/?continue=/;SAMLResponse=secret", "sensitive_query_parameter"),
        ("https://app.example.edu/?sessionToken=secret", "sensitive_query_parameter"),
        ("https://app.example.edu/?filter=recent#section", "fragment_not_allowed"),
        ("https://app.example.edu/%00", "invalid_url"),
    ],
)
def test_requests_reject_secret_bearing_or_ambiguous_urls(url: str, code: str) -> None:
    policy = ProtectedEgressPolicy(["https://app.example.edu"], resolver=_public_resolver)

    with pytest.raises(EgressViolation, match=code):
        policy.validate_url(url)


def test_transient_manual_auth_urls_allow_oauth_query_parameters_but_not_fragments() -> None:
    policy = ProtectedEgressPolicy(["https://app.example.edu"], resolver=_public_resolver)

    assert policy.validate_transient_auth_url(
        "https://app.example.edu/auth/callback?code=short-lived&state=opaque"
    ).url.endswith("callback?code=short-lived&state=opaque")
    with pytest.raises(EgressViolation, match="fragment_not_allowed"):
        policy.validate_transient_auth_url("https://app.example.edu/#access_token=secret")


@pytest.mark.parametrize("fragment", ["/projects", "!/projects", "/projects?sort=name"])
def test_browser_routes_preserve_hash_identity(fragment: str) -> None:
    policy = ProtectedEgressPolicy(["https://app.example.edu"], resolver=_public_resolver)
    url = f"https://app.example.edu/#{fragment}"
    assert policy.validate_page_url(url).url == url
    with pytest.raises(EgressViolation, match="fragment_not_allowed"):
        policy.validate_url(url)


@pytest.mark.parametrize(
    "suffix",
    [
        "#access_token=secret",
        "#/callback?access_token=secret",
        "#!/callback?code=secret",
        "#/callback?access%255Ftoken=secret",
        "#/path%00",
        "#/path?page%2500=1",
        "#/path#access_token=secret",
        "#//other.example/path",
        "?token=secret#/projects",
    ],
)
def test_browser_routes_do_not_relax_secret_checks(suffix: str) -> None:
    policy = ProtectedEgressPolicy(["https://app.example.edu"], resolver=_public_resolver)
    with pytest.raises(EgressViolation):
        policy.validate_page_url(f"https://app.example.edu/{suffix}")


@pytest.mark.parametrize(
    ("address", "kept"),
    [
        ("courses?state=MI", "courses"),
        ("courses?dept=cs&state=MI&page=2", "courses?dept=cs&page=2"),
        ("home?ticket=ST-1&", "home"),
        ("?continue=/;SAMLResponse=secret", "?continue=/"),
        ("?access%255Ftoken=secret&tab=1", "?tab=1"),
        ("?state=MI;OH&show=staff;faculty", "?show=staff;faculty"),
        # What follows a secret can be the end of it, also when it reads like a parameter.
        ("?view=all;ticket=abc;part=secret&tab=1", "?view=all&tab=1"),
        ("#/courses?state=MI", "#/courses"),
        ("?key=1#!/courses?session=fall&page=2", "#!/courses?page=2"),
        ("#/callback;token=secret", ""),
        ("#!/access_token=secret&expires_in=3600", ""),
    ],
)
def test_the_rest_of_an_address_with_a_secret_can_be_kept(address: str, kept: str) -> None:
    policy = ProtectedEgressPolicy(["https://app.example.edu"], resolver=_public_resolver)
    site = "https://app.example.edu/"

    with pytest.raises(EgressViolation, match="sensitive_query_parameter"):
        policy.validate_page_url(site + address)
    assert without_secrets(site + address) == site + kept
    assert policy.validate_page_url(site + kept).url == site + kept
    # Nothing else is changed, or let through.
    assert without_secrets(site + kept) == site + kept
    assert without_secrets("http://a@b/?q=%00;x=a+b&&y") == "http://a@b/?q=%00;x=a+b&&y"


@pytest.mark.parametrize(
    ("address", "kept"),
    [
        ("?view=all%3Bticket%3Dsecret&page=2", "?page=2"),
        ("?next=/confirm?token=secret", ""),
        ("?next=https%3A%2F%2Fapp.example.edu%2Fgo%3Fticket%3Dsecret&page=2", "?page=2"),
        ("?next=https://me:secret@app.example.edu/", ""),
        ("#/courses?next=%2Fgo%3Ftoken%3Dsecret&page=2", "#/courses?page=2"),
        ("#/confirm%3Btoken%3Dsecret", ""),
        ("?return_to=https%3A%2F%2Fapp.example.edu%2Fcourses%3Fpage%3D2", None),
        ("search?q=token&for=state", None),
        ("page;jsessionid=A1?view=all", None),
        ("#/session", None),
        # A code for one private file. Only a redactor has to know it: it changes nothing.
        ("files/7?verifier=A1", None),
    ],
)
def test_the_scan_opens_no_address_with_a_secret_inside_a_value(
    address: str, kept: str | None
) -> None:
    """The site can go on to an address in a value. And ``url_policy.normalize`` makes one
    value of "?view=all;ticket=...". ``None``: an address with nothing to hide."""
    site = "https://app.example.edu/"
    assert may_hold_secret(site + address) is (kept is not None)
    assert without_secrets(site + address) == site + (address if kept is None else kept)


def test_a_person_can_still_type_a_start_address_with_one_inside_a_value() -> None:
    """The sign-in goes on from there, and the scan starts where it ends."""
    policy = ProtectedEgressPolicy(["https://app.example.edu"], resolver=_public_resolver)
    for path in ("login", "#/login"):
        start = f"https://app.example.edu/{path}?next=%2Fcourses%3Fstate%3DMI"
        assert policy.validate_page_url(start).url == start


def test_browser_routes_still_require_approved_origin_and_public_dns() -> None:
    policy = ProtectedEgressPolicy(["https://app.example.edu"], resolver=_public_resolver)
    with pytest.raises(EgressViolation, match="origin_not_approved"):
        policy.validate_page_url("https://other.example.edu/#/projects")
    private = ProtectedEgressPolicy(
        ["https://app.example.edu"], resolver=lambda _host: ("127.0.0.1",)
    )
    with pytest.raises(EgressViolation, match="non_public_address"):
        private.validate_page_url("https://app.example.edu/#/projects")


@pytest.mark.parametrize(
    "addresses",
    [
        ("127.0.0.1",),
        ("10.0.0.8",),
        ("169.254.169.254",),
        ("192.168.1.1",),
        ("::1",),
        ("fe80::1",),
        ("8.8.8.8", "10.0.0.8"),
        ("2001:4860:4860::8888", "fc00::1"),
    ],
)
def test_dns_answer_must_contain_only_public_addresses(addresses: tuple[str, ...]) -> None:
    policy = ProtectedEgressPolicy(["https://app.example.edu"], resolver=lambda _host: addresses)

    with pytest.raises(EgressViolation, match="non_public_address"):
        policy.validate_url("https://app.example.edu/dashboard")


def test_dns_is_rechecked_for_every_request() -> None:
    # This catches an answer that changes between requests. It cannot catch
    # one that changes between the check and the browser's own lookup.
    answers = iter((("8.8.8.8",), ("127.0.0.1",)))
    calls: list[str] = []

    def resolver(host: str) -> tuple[str, ...]:
        calls.append(host)
        return next(answers)

    policy = ProtectedEgressPolicy(["https://app.example.edu"], resolver=resolver)

    assert policy.validate_url("https://app.example.edu/first").url.endswith("/first")
    with pytest.raises(EgressViolation, match="non_public_address"):
        policy.validate_url("https://app.example.edu/second")
    assert calls == ["app.example.edu", "app.example.edu"]


def test_redirect_and_final_urls_both_must_stay_in_approved_scope() -> None:
    policy = ProtectedEgressPolicy(["https://app.example.edu"], resolver=_public_resolver)

    assert policy.validate_redirect(
        "https://app.example.edu/start", "https://app.example.edu/after-login"
    ).url.endswith("/after-login")
    with pytest.raises(EgressViolation, match="origin_not_approved"):
        policy.validate_redirect("https://app.example.edu/start", "https://cdn.example.edu/after")
    with pytest.raises(EgressViolation, match="origin_not_approved"):
        policy.validate_final_url("https://cdn.example.edu/start", "https://app.example.edu/final")


def test_unicode_host_is_canonicalized_before_exact_origin_and_dns_lookup() -> None:
    seen: list[str] = []

    def resolver(host: str) -> tuple[str, ...]:
        seen.append(host)
        return ("8.8.8.8",)

    policy = ProtectedEgressPolicy(["https://bücher.example"], resolver=resolver)

    validated = policy.validate_url("https://BÜCHER.example/account")
    assert validated.url == "https://xn--bcher-kva.example/account"
    assert seen == ["xn--bcher-kva.example"]


def test_invalid_or_empty_dns_answers_are_rejected() -> None:
    policy = ProtectedEgressPolicy(["https://app.example.edu"], resolver=lambda _host: ())
    with pytest.raises(EgressViolation, match="dns_resolution_failed"):
        policy.validate_url("https://app.example.edu/")

    malformed = ProtectedEgressPolicy(
        ["https://app.example.edu"], resolver=lambda _host: ("not-an-ip",)
    )
    with pytest.raises(EgressViolation, match="dns_resolution_failed"):
        malformed.validate_url("https://app.example.edu/")


@dataclass
class _FakeRequest:
    method: str
    url: str


@dataclass
class _FakeRoute:
    request: _FakeRequest
    actions: list[tuple[str, str | None]] = field(default_factory=list)

    async def abort(self, reason: str) -> None:
        self.actions.append(("abort", reason))

    async def continue_(self) -> None:
        self.actions.append(("continue", None))


@pytest.mark.asyncio
async def test_playwright_route_policy_allows_only_safe_read_requests() -> None:
    policy = ProtectedEgressPolicy(["https://app.example.edu"], resolver=_public_resolver)
    routes = [
        _FakeRoute(_FakeRequest("GET", "https://app.example.edu/dashboard")),
        _FakeRoute(_FakeRequest("HEAD", "https://app.example.edu/health")),
        _FakeRoute(_FakeRequest("POST", "https://app.example.edu/form")),
        _FakeRoute(_FakeRequest("DELETE", "https://app.example.edu/account")),
        _FakeRoute(_FakeRequest("GET", "https://evil.example/track.js")),
        _FakeRoute(_FakeRequest("GET", "https://app.example.edu/?token=secret")),
    ]

    route_policy = policy.playwright_policy()
    for route in routes:
        await route_policy.handle_route(route)  # type: ignore[arg-type]

    assert routes[0].actions == [("continue", None)]
    assert routes[1].actions == [("continue", None)]
    for route in routes[2:]:
        assert route.actions == [("abort", "blockedbyclient")]
    assert route_policy.context_options == {
        "accept_downloads": False,
        "service_workers": "block",
    }


@dataclass
class _FakePage:
    closed: bool = False
    opener_page: object | None = None
    event_handlers: dict[str, object] = field(default_factory=dict)

    async def close(self, *, run_before_unload: bool) -> None:
        assert not run_before_unload
        self.closed = True

    async def opener(self) -> object | None:
        return self.opener_page

    def on(self, event: str, handler: object) -> None:
        self.event_handlers[event] = handler


@dataclass
class _FakeDownload:
    cancelled: bool = False

    async def cancel(self) -> None:
        self.cancelled = True


@dataclass
class _FakeWebSocketRoute:
    closed: bool = False

    async def close(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_playwright_route_policy_closes_popups_and_cancels_downloads() -> None:
    policy = ProtectedEgressPolicy(["https://app.example.edu"], resolver=_public_resolver)
    route_policy = policy.playwright_policy()
    popup = _FakePage()
    download = _FakeDownload()
    web_socket = _FakeWebSocketRoute()

    await route_policy.handle_popup(popup)  # type: ignore[arg-type]
    await route_policy.handle_download(download)  # type: ignore[arg-type]
    await route_policy.handle_web_socket(web_socket)  # type: ignore[arg-type]

    assert popup.closed
    assert download.cancelled
    assert web_socket.closed


@dataclass
class _FakeContext:
    route_calls: list[tuple[str, object]] = field(default_factory=list)
    web_socket_route_calls: list[tuple[str, object]] = field(default_factory=list)
    event_handlers: dict[str, object] = field(default_factory=dict)

    async def route(self, pattern: str, handler: object) -> None:
        self.route_calls.append((pattern, handler))

    async def route_web_socket(self, pattern: str, handler: object) -> None:
        self.web_socket_route_calls.append((pattern, handler))

    def on(self, event: str, handler: object) -> None:
        self.event_handlers[event] = handler


@pytest.mark.asyncio
async def test_context_installation_covers_new_crawl_pages_but_closes_popups() -> None:
    policy = ProtectedEgressPolicy(["https://app.example.edu"], resolver=_public_resolver)
    route_policy = policy.playwright_policy()
    context = _FakeContext()

    await route_policy.install_on_context(context)  # type: ignore[arg-type]

    assert context.route_calls == [("**/*", route_policy.handle_route)]
    assert context.web_socket_route_calls == [("**/*", route_policy.handle_web_socket)]
    assert set(context.event_handlers) == {"page"}

    primary_page = _FakePage()
    popup_page = _FakePage(opener_page=primary_page)
    await route_policy.handle_context_page(primary_page)  # type: ignore[arg-type]
    await route_policy.handle_context_page(popup_page)  # type: ignore[arg-type]

    assert not primary_page.closed
    assert primary_page.event_handlers == {"download": route_policy.handle_download}
    assert popup_page.closed


def test_redact_url_never_returns_userinfo_query_values_or_fragments() -> None:
    value = redact_url(
        "https://user:password@app.example.edu/account?access_token=secret&tab=profile#private"
    )

    assert value == "https://app.example.edu/account?…"
    for secret in ("user", "password", "secret", "private", "profile"):
        assert secret not in value


def test_redact_url_returns_non_sensitive_marker_for_invalid_input() -> None:
    assert redact_url("not a URL") == "<invalid-url>"


@pytest.mark.asyncio
async def test_playwright_route_policy_looks_up_hosts_off_the_event_loop() -> None:
    """A slow DNS lookup must not stall every other request and the Axcess API."""

    loop_thread = threading.get_ident()
    lookup_threads: list[int] = []

    def recording_resolver(host: str) -> tuple[str, ...]:
        lookup_threads.append(threading.get_ident())
        return _public_resolver(host)

    policy = ProtectedEgressPolicy(["https://app.example.edu"], resolver=recording_resolver)
    route = _FakeRoute(_FakeRequest("GET", "https://app.example.edu/dashboard"))

    await policy.playwright_policy().handle_route(route)  # type: ignore[arg-type]

    assert route.actions == [("continue", None)]
    assert len(lookup_threads) == 1
    assert lookup_threads[0] != loop_thread
