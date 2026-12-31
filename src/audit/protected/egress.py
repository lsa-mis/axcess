"""Network safety controls for authorized protected-site scans.

Protected scans must not turn an authenticated browser into a general-purpose
request proxy.  This module admits only explicitly approved HTTPS origins,
re-resolves a host for every request, and blocks non-public addresses.  It
intentionally does *not* store, inspect, or serialize any browser session
material.

The browser then connects on its own, with its own DNS lookup. A DNS answer
that changes between this check and the browser's lookup (DNS rebinding) is
not caught here. Axcess used to close that gap with a loopback CONNECT proxy
that dialed the checked address itself. It was removed: it connected one
address at a time with a 15-second wait each and no IPv6-to-IPv4 fallback,
and blocked the event loop on every lookup, so sign-in pages behind a
full-tunnel VPN loaded very slowly or not at all, while ordinary Chrome on
the same network worked.

The policy is synchronous so it can be used by HTTP redirect handlers. The
per-request route checks (here and in ``session.py``) run it with
``asyncio.to_thread``: the lookup blocks, and on the event loop it would
stall every other request and the Axcess API with it. Inject ``resolver`` in
tests or in a deployment that supplies an approved DNS resolver.

Public scans have their own, smaller rule here: :class:`ScanAddressRule`.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import re
import socket
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from itertools import takewhile
from typing import TYPE_CHECKING, ClassVar
from urllib.parse import unquote_plus, urlsplit, urlunsplit

import httpx

from audit.crawler.fetcher import AddressRefusedError
from audit.crawler.url_policy import signs_out
from audit.protected.models import normalize_exact_https_origin
from audit.protected.redaction import is_sensitive_key
from audit.secrets_in_links import SecretsInLinks

if TYPE_CHECKING:
    from playwright.async_api import BrowserContext, Download, Page, Route, WebSocketRoute

HostResolver = Callable[[str], Sequence[str]]

_DEFAULT_HTTPS_PORT = 443
_ALLOWED_METHODS = frozenset({"GET", "HEAD"})

# Normalize separator/case variants before comparison, e.g.
# ``access_token``, ``access-token``, and ``access%5ftoken`` all become
# ``accesstoken``.  A protected scan should fail closed here: false positives
# are preferable to storing or following a credential-bearing URL.
_SENSITIVE_QUERY_KEYS = frozenset(
    {
        "access_token",
        "api_key",
        "apikey",
        "assertion",
        "auth",
        "authorization",
        "client_secret",
        "code",
        "credential",
        "id_token",
        "jwt",
        "key",
        "oauth_token",
        "password",
        "passwd",
        "pwd",
        "refresh_token",
        "relaystate",
        "samlrequest",
        "samlresponse",
        "secret",
        "session",
        "sessionid",
        "sid",
        "sig",
        "signature",
        "state",
        "ticket",
        "token",
        "x_amz_credential",
        "x_amz_security_token",
        "x_amz_signature",
        "x_goog_signature",
        "x_goog_credential",
        "x_ms_signature",
    }
)
_NORMALIZED_SENSITIVE_QUERY_KEYS = frozenset(
    re.sub(r"[-_.\s]", "", key).casefold() for key in _SENSITIVE_QUERY_KEYS
)


class ProtectedEgressError(ValueError):
    """A request is unsafe for a protected crawl.

    ``code`` is intentionally stable and safe to put in an audit event.  The
    exception message never includes the rejected URL, which may include a
    credential-bearing query string.
    """

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(f"Protected crawl request rejected: {code}.")


# Kept as a concise import name for callers that need to distinguish a policy
# refusal from an ordinary network failure.
EgressViolation = ProtectedEgressError


@dataclass(frozen=True, slots=True, order=True)
class ApprovedOrigin:
    """One exact, normalized HTTPS origin allowed for a protected scan."""

    host: str
    port: int = _DEFAULT_HTTPS_PORT

    @property
    def value(self) -> str:
        host = f"[{self.host}]" if _is_ip_literal(self.host, version=6) else self.host
        port = "" if self.port == _DEFAULT_HTTPS_PORT else f":{self.port}"
        return f"https://{host}{port}"


@dataclass(frozen=True, slots=True)
class ValidatedUrl:
    """A canonical protected-scan URL that passed scope and DNS checks."""

    url: str
    origin: ApprovedOrigin


@dataclass(frozen=True, slots=True)
class _ParsedUrl:
    """Internal normalized URL components after syntax and secret checks."""

    host: str
    port: int
    path: str
    query: str

    @property
    def origin(self) -> ApprovedOrigin:
        return ApprovedOrigin(host=self.host, port=self.port)

    @property
    def canonical_url(self) -> str:
        host = f"[{self.host}]" if _is_ip_literal(self.host, version=6) else self.host
        netloc = host if self.port == _DEFAULT_HTTPS_PORT else f"{host}:{self.port}"
        return urlunsplit(("https", netloc, self.path, self.query, ""))


class ProtectedEgressPolicy:
    """Validate network requests for one authorized protected scan.

    The allowed origins are exact origins, not host suffixes or wildcard
    patterns.  A URL is re-resolved every time it is validated; callers must
    call :meth:`validate_url` for the seed, redirects, final navigation URL,
    and every browser resource request.
    """

    def __init__(
        self,
        allowed_origins: Iterable[str],
        *,
        resolver: HostResolver | None = None,
    ) -> None:
        origins = frozenset(_parse_approved_origin(value) for value in allowed_origins)
        if not origins:
            raise ValueError("Protected scans require at least one approved HTTPS origin.")
        self._origins = origins
        self._resolver = resolver or _resolve_hostname

    @property
    def allowed_origins(self) -> tuple[str, ...]:
        """Approved origin strings, sorted for stable API/UI output."""
        return tuple(origin.value for origin in sorted(self._origins))

    def validate_url(self, url: str) -> ValidatedUrl:
        """Return a canonical URL only when it is safe to request.

        This includes a fresh DNS/IP check.  The method is deliberately not
        memoized: caching hostname results would allow a changed DNS answer to
        bypass the protected scan's address policy.
        """
        parsed = _parse_request_url(url)
        if parsed.origin not in self._origins:
            raise EgressViolation("origin_not_approved")
        _require_public_resolution(parsed.host, self._resolver)
        return ValidatedUrl(
            url=parsed.canonical_url,
            origin=parsed.origin,
        )

    def validate_transient_auth_url(self, url: str) -> ValidatedUrl:
        """Validate an address that can hold a secret, such as a ``code``.

        OAuth/SAML redirects commonly carry short-lived ``code`` or ``state``
        parameters, and an application checks its session with the like. Only
        for what the browser asks for by itself: while a person signs in, and
        when a page of the scan loads something or moves on. An address that
        the scan opens has to pass :meth:`validate_url`. Userinfo, URL
        fragments, unapproved origins, and non-public DNS answers remain
        prohibited.
        """
        parsed = _parse_request_url(url, allow_sensitive_query=True)
        if parsed.origin not in self._origins:
            raise EgressViolation("origin_not_approved")
        _require_public_resolution(parsed.host, self._resolver)
        return ValidatedUrl(
            url=parsed.canonical_url,
            origin=parsed.origin,
        )

    def validate_page_url(self, url: str) -> ValidatedUrl:
        """Validate a browser route without admitting OAuth fragment payloads.

        HTTP requests have no fragment, but React/Vue hash routes do. Keep
        their identity for evidence and discovery while applying the normal
        origin, address and secret checks to the underlying document URL.
        """
        document_url, fragment = split_safe_page_url(url)
        verified = self.validate_url(document_url)
        return replace(verified, url=verified.url + (f"#{fragment}" if fragment else ""))

    def validate_redirect(self, source_url: str, redirect_url: str) -> ValidatedUrl:
        """Validate both ends of a redirect before following it."""
        self.validate_url(source_url)
        return self.validate_url(redirect_url)

    def validate_final_url(self, requested_url: str, final_url: str) -> ValidatedUrl:
        """Validate the initial request and browser/HTTP final URL.

        Browser and HTTP stacks can expose only the final URL after automatic
        redirects.  Calling this before evidence extraction prevents a
        successful cross-origin redirect from being stored as scan evidence.
        """
        return self.validate_redirect(requested_url, final_url)

    def allows_url(self, url: str) -> bool:
        """Return whether ``url`` can be requested without exposing a reason."""
        try:
            self.validate_url(url)
        except EgressViolation:
            return False
        return True

    def allows_origin(self, origin: str) -> bool:
        """Return whether an exact origin is admitted by this policy."""

        try:
            parsed = _parse_request_url(f"{origin.rstrip('/')}/")
        except EgressViolation:
            return False
        return parsed.origin in self._origins

    def playwright_policy(self) -> PlaywrightRoutePolicy:
        """Create a routing adapter for an authenticated Playwright page."""
        return PlaywrightRoutePolicy(self)


class PublicHttpsManualAuthPolicy(ProtectedEgressPolicy):
    """Public-HTTPS policy used only by a human-controlled local login tab.

    This intentionally mirrors a normal browser during the manual SSO/MFA
    handoff, where an IdP can redirect to a dynamically assigned provider
    origin (for example a Duo universal-prompt host). It still rejects HTTP,
    URL userinfo, fragments, private/loopback/metadata addresses, and unsafe
    DNS answers. The browser switches irreversibly to an exact-origin
    :class:`ProtectedEgressPolicy` before the crawler opens its first page.
    """

    def __init__(self, *, resolver: HostResolver | None = None) -> None:
        self._resolver = resolver or _resolve_hostname

    @property
    def allowed_origins(self) -> tuple[str, ...]:
        # The setup policy is intentionally dynamic and is never serialized.
        return ()

    def validate_url(self, url: str) -> ValidatedUrl:
        return self._validate_public(url, allow_sensitive_query=False)

    def validate_transient_auth_url(self, url: str) -> ValidatedUrl:
        return self._validate_public(url, allow_sensitive_query=True)

    def allows_origin(self, origin: str) -> bool:
        try:
            parsed = _parse_request_url(f"{origin.rstrip('/')}/")
            _require_public_resolution(parsed.host, self._resolver)
        except EgressViolation:
            return False
        return True

    def _validate_public(self, url: str, *, allow_sensitive_query: bool) -> ValidatedUrl:
        parsed = _parse_request_url(url, allow_sensitive_query=allow_sensitive_query)
        _require_public_resolution(parsed.host, self._resolver)
        return ValidatedUrl(
            url=parsed.canonical_url,
            origin=parsed.origin,
        )


class SignedInScanPolicy(PublicHttpsManualAuthPolicy):
    """What a sign-in scan may ask for, once the person has signed in.

    Any public HTTPS address but one that signs them out: every page after
    that would be the sign-in page. It holds whichever page, button or answer
    asks, also with "Let the buttons it presses send anything" on (the
    developer's decision, 2026-12-31).
    """

    #: What ``scan_browser.guard_page`` holds: every request, because a redirect
    #: can sign the person out whatever asked, and Playwright shows no route for
    #: one. It took 25 ms more on a page with 300 images (2026-12-31).
    held: ClassVar[dict[str, str]] = {}
    #: Also in a frame of another company, which can send the browser on too.
    holds_frames_apart = True

    def _validate_public(self, url: str, *, allow_sensitive_query: bool) -> ValidatedUrl:
        if signs_out(url):
            raise EgressViolation("signs_out")
        return super()._validate_public(url, allow_sensitive_query=allow_sensitive_query)

    async def refusal(self, url: str) -> str | None:
        """As :meth:`ScanAddressRule.refusal`, for signing out only: the rest is
        decided for each request by the session's own route."""
        return REFUSED_SIGN_OUT if signs_out(url) else None


_IpAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

#: How long a host's addresses are remembered. Long enough that one page's
#: requests share a lookup, short enough to follow a site that moves.
_LOOKUP_KEPT_S = 30.0
_MAX_LOOKUPS_KEPT = 1000

REFUSED_PRIVATE = (
    "Axcess did not load this address: it is on a private network, and the scan "
    "started at a public website."
)
REFUSED_LINK_LOCAL = (
    "Axcess did not load this address: it is in the range that cloud servers use "
    "for their own settings and passwords (link-local)."
)
REFUSED_SIGN_OUT = "Axcess did not load this address: it would sign you out."


class ScanAddressRule:
    """Which addresses a scan without a sign-in may load (review H3).

    Decided by the developer, 2026-12-04 to 12-07, from the start address:

    * A public start address loads only public addresses. A public page, or a
      redirect, must not make Axcess fetch from the computer it runs on or
      the network around it, and then save the answer in a report.
    * A private start address (an intranet site) loads any address, so its
      styling loads from wherever the intranet keeps it, except link-local
      ones: 169.254.0.0/16, where cloud servers answer with credentials, and
      fe80::/10.

    This decides what may be loaded, not which pages are crawled; that is
    ``url_policy``'s scope.

    The start address counts as private when any of its addresses is. An
    intranet server often has a private IPv4 and a public IPv6 address, and
    reading that as public would refuse the scan its own start page.

    A host that cannot be looked up is not refused. Behind a proxy only the
    proxy can look hosts up, and refusing would fail every page there. Without
    one, the request fails by itself.

    The known gap: the HTTP client and the browser look the host up again
    when they connect, so an answer that changes in between (DNS rebinding)
    is not caught here, as for sign-in scans (module docstring). Chromium's
    own block on what a page loads does not have this gap
    (``crawler.scan_browser``).
    """

    #: What ``scan_browser.guard_page`` holds: pages, also in frames.
    held: ClassVar[dict[str, str]] = {"resourceType": "Document"}
    holds_frames_apart = False

    def __init__(self, start_url: str, *, resolver: HostResolver | None = None) -> None:
        self._start_host = _host_of(start_url)
        self._resolver = resolver
        self._private_start: bool | None = None
        self._kept: dict[str, tuple[float, tuple[_IpAddress, ...]]] = {}

    async def refusal(self, url: str) -> str | None:
        """Why ``url`` may not be loaded, in plain words, or None if it may."""
        host = _host_of(url)
        if host is None:  # about:, data:, blob:, which go nowhere
            return None
        addresses = await self._addresses(host)
        link_local = [address for address in addresses if address.is_link_local]
        # A computer on the local network (``name.local``) may answer with its
        # ordinary address and an fe80:: one; that is not a reason to refuse it.
        if link_local and (
            len(link_local) == len(addresses) or any(a.version == 4 for a in link_local)
        ):
            return REFUSED_LINK_LOCAL
        if all(address.is_global for address in addresses) or await self._starts_private():
            return None
        return REFUSED_PRIVATE

    async def check_request(self, request: httpx.Request) -> None:
        """The HTTP client's request hook; httpx calls it for every redirect too."""
        port = request.url.port
        if port is not None and not 0 <= port <= 65_535:
            # Asked for one at an IP address, httpx raises an ExceptionGroup,
            # which no caller can tell from an error in Axcess itself.
            raise httpx.InvalidURL(f"No computer has port {port}")
        reason = await self.refusal(str(request.url))
        if reason is not None:
            raise AddressRefusedError(reason, request=request)

    async def _starts_private(self) -> bool:
        # Decided once, so a start host whose DNS answer later changes to a
        # private address does not open the private network to its pages.
        if self._private_start is None and self._start_host is not None:
            addresses = await self._addresses(self._start_host)
            if addresses:
                self._private_start = any(not address.is_global for address in addresses)
        return bool(self._private_start)

    async def _addresses(self, host: str) -> tuple[_IpAddress, ...]:
        try:
            return (_embedded_ipv4(ipaddress.ip_address(host)),)
        except ValueError:
            pass
        if host == "localhost" or host.endswith(".localhost"):
            # Chromium connects these to this computer without asking DNS,
            # which may not know them.
            return (ipaddress.IPv4Address("127.0.0.1"),)
        now = time.monotonic()
        kept = self._kept.get(host)
        if kept is not None and now - kept[0] < _LOOKUP_KEPT_S:
            return kept[1]
        try:
            # Off the event loop: the lookup blocks.
            answers = await asyncio.to_thread(self._resolver or _resolve_hostname, host)
            addresses = tuple(_embedded_ipv4(ipaddress.ip_address(answer)) for answer in answers)
        except (EgressViolation, ValueError):
            return ()
        if len(self._kept) >= _MAX_LOOKUPS_KEPT:
            self._kept.clear()
        self._kept[host] = (now, addresses)
        return addresses


#: What decides which addresses a scan's own tabs may load.
AddressRule = ScanAddressRule | SignedInScanPolicy


def _host_of(url: str) -> str | None:
    """The host an http, https, ws or wss address connects to, else None."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme.lower() not in {"http", "https", "ws", "wss"} or not host:
        return None
    return host.rstrip(".").lower()


def _embedded_ipv4(address: _IpAddress) -> _IpAddress:
    """The IPv4 address inside ``::ffff:10.0.0.1``, which is what it reaches."""
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


class PlaywrightRoutePolicy:
    """Apply a :class:`ProtectedEgressPolicy` to a Playwright page/context.

    Use :attr:`context_options` when creating the browser context, then attach
    the route policy *before* navigating the primary page.  Route callbacks
    check every browser request, including subresources and redirect targets.
    Downloads and popup pages are cancelled/closed rather than treated as
    evidence.
    """

    def __init__(self, egress: ProtectedEgressPolicy) -> None:
        self._egress = egress

    @property
    def context_options(self) -> dict[str, bool | str]:
        """Safe browser-context options required alongside route interception."""
        return {"accept_downloads": False, "service_workers": "block"}

    async def handle_route(self, route: Route) -> None:
        """Continue only GET/HEAD requests that pass the egress policy."""
        request = route.request
        if request.method.upper() not in _ALLOWED_METHODS:
            await route.abort("blockedbyclient")
            return
        try:
            # Off the event loop: the check includes a blocking DNS lookup.
            await asyncio.to_thread(self._egress.validate_url, request.url)
        except EgressViolation:
            await route.abort("blockedbyclient")
            return
        await route.continue_()

    async def handle_popup(self, page: Page) -> None:
        """Close a popup immediately; it is never an authenticated scan page."""
        with contextlib.suppress(Exception):
            await page.close(run_before_unload=False)

    async def handle_download(self, download: Download) -> None:
        """Cancel downloads so protected files cannot enter local artifacts."""
        with contextlib.suppress(Exception):
            await download.cancel()

    async def handle_web_socket(self, route: WebSocketRoute) -> None:
        """Deny WebSockets through Playwright's dedicated interception API.

        Normal ``context.route`` handlers do not reliably see a WebSocket
        handshake. A WebSocket can be an authenticated, long-lived egress
        channel even when document/resource requests are GET-only, so block
        it before it connects rather than trying to inspect messages.
        """

        with contextlib.suppress(Exception):
            await route.close()

    async def install_on_page(self, page: Page) -> None:
        """Install request, popup, and download controls on a primary page.

        The caller should invoke this after ``context.new_page()`` and before
        ``page.goto()``.  It supplements ``context_options`` rather than
        replacing it: service workers must be blocked at context creation.
        """
        await page.route("**/*", self.handle_route)
        await page.route_web_socket("**/*", self.handle_web_socket)
        page.on("popup", self.handle_popup)
        page.on("download", self.handle_download)

    async def install_on_context(self, context: BrowserContext) -> None:
        """Install controls once on a context shared by many crawl pages.

        Use this variant when a companion creates a new page for every
        crawled URL. Context-level routing covers each page and its
        subresources. A context ``page`` listener closes only pages with an
        opener, leaving deliberately created crawl pages (which have no
        opener) usable. Each non-popup page also gets a download-cancellation
        listener; Playwright exposes downloads on pages rather than contexts.
        """
        await context.route("**/*", self.handle_route)
        await context.route_web_socket("**/*", self.handle_web_socket)
        context.on("page", self.handle_context_page)

    async def handle_context_page(self, page: Page) -> None:
        """Close a context page when it was opened by another page.

        Treat an inability to inspect the opener as unsafe. This cannot stop
        a target browser from attempting a popup, but it prevents the new
        page from becoming scan evidence or an uncontrolled navigation.
        """
        try:
            opener = await page.opener()
        except Exception:
            await self.handle_popup(page)
            return
        if opener is not None:
            await self.handle_popup(page)
            return
        page.on("download", self.handle_download)


def redact_url(url: str) -> str:
    """Return a URL safe for logs and non-sensitive audit events.

    Credentials, query values, and fragments are deliberately omitted.  This
    helper is for display only; callers must use :class:`ProtectedEgressPolicy`
    for admission decisions.
    """
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port
    except (TypeError, ValueError):
        return "<invalid-url>"
    if not host or not parts.scheme:
        return "<invalid-url>"
    try:
        safe_host = _canonical_host(host)
    except EgressViolation:
        return "<invalid-url>"
    host_for_url = f"[{safe_host}]" if _is_ip_literal(safe_host, version=6) else safe_host
    safe_port = "" if port in (None, _DEFAULT_HTTPS_PORT) else f":{port}"
    query_marker = "?…" if parts.query else ""
    safe_base = urlunsplit(
        (parts.scheme.lower(), f"{host_for_url}{safe_port}", parts.path or "/", "", "")
    )
    return safe_base + query_marker


def _parse_approved_origin(value: str) -> ApprovedOrigin:
    # Persisted protected-scan config and runtime egress policy use one static
    # exact-origin parser. Runtime validation below adds per-request DNS/IP
    # checks, but must not accidentally accept an origin the configuration
    # boundary would reject.
    try:
        normalized = normalize_exact_https_origin(value)
    except ValueError as exc:
        raise EgressViolation("invalid_approved_origin") from exc
    parsed = _parse_url(normalized, allow_fragment=False)
    return parsed.origin


def split_safe_page_url(value: str) -> tuple[str, str]:
    """Separate a hash-router path only after checking it for secrets."""
    if value != value.strip() or _contains_control_characters(value):
        raise EgressViolation("invalid_url")
    document, separator, fragment = value.partition("#")
    if not separator:
        return value, ""
    route = fragment[1:] if fragment.startswith("!/") else fragment
    if not route.startswith("/") or route.startswith("//") or "#" in route:
        raise EgressViolation("fragment_not_allowed")
    _reject_decoded_control_characters(route, "")
    _reject_unsafe_query(route.partition("?")[2])
    if _has_secret_in_route(fragment):
        raise EgressViolation("sensitive_query_parameter")
    return document, fragment


def may_hold_secret(url: str) -> bool:
    """Whether ``url`` has a parameter that this policy takes for a secret.

    A sign-in scan opens no such address, because a token in a link can change
    something, as in ``/confirm?token=...``. So can one inside a value, as in
    ``?next=/confirm?token=...``, once the site goes there. After a "#" the path counts
    as well, as in ``#/confirm;token=...``: the page's own script reads it, and can send
    the token on.
    """
    return without_secrets(url) != url


def without_secrets(url: str) -> str:
    """The address without the parameters that this policy takes for secrets.

    ``state`` can belong to a sign-in, and just as well to a filter, as in
    ``/courses?state=MI``. A scan that starts on such a page keeps the rest of the
    address. The policy still has to check that rest.

    A sign-in can also leave its whole answer after a "#", as in
    ``#access_token=...&expires_in=3600`` or ``#/dashboard#access_token=...``. Then
    nothing from that "#" on is kept.

    Not for a link: what is left of it can be another page, one that the site
    itself does not link to.
    """
    document, *after = url.split("#")
    kept = [_without_secret_parameters(document)]
    for part in after:
        if _has_secret_in_route(part):
            break
        kept.append(_without_secret_parameters(part))
    return "#".join(kept)


def _without_secret_parameters(address: str) -> str:
    path, _, query = address.partition("?")
    kept = []
    for part in query.split("&"):
        # A ";" can stand between two parameters, or inside a value, as in
        # "filter=faculty;staff". So all that follows a secret can belong to the secret.
        pieces = list(takewhile(_has_no_secret, part.split(";")))
        if pieces:
            kept.append(";".join(pieces))
    rest = "&".join(kept)
    if rest == query:
        return address
    return f"{path}?{rest}" if rest else path


def _has_no_secret(parameter: str) -> bool:
    return not (_names_a_secret(parameter) or _has_secret_inside(f"?{parameter}"))


def _has_secret_in_route(fragment: str) -> bool:
    """Whether what follows a "#" names a secret in its path, as in "#/confirm;token=..."."""
    return _has_secret_inside(f"#{fragment.partition('?')[0]}")


def _has_secret_inside(link: str) -> bool:
    """Whether a part of an address names a secret, however deep inside a value.

    A value can be an address itself. And Axcess's own form of an address makes one long
    value of two parameters: "?view=all;ticket=..." becomes "?view=all%3Bticket%3D...".
    """
    return _LINKS.in_url(link, str) != link


def hide_secrets(text: str) -> str:
    """A text, such as a line of the log, with a marker for each secret in its links.

    Also for one in the path of a link, such as ";jsessionid=...". :func:`may_hold_secret`
    does not look there, because some sites add a session to each of their links.
    """
    return _TEXTS.in_text(text, str)


def _parse_request_url(value: str, *, allow_sensitive_query: bool = False) -> _ParsedUrl:
    return _parse_url(
        value,
        allow_fragment=False,
        allow_sensitive_query=allow_sensitive_query,
    )


def _parse_url(
    value: str,
    *,
    allow_fragment: bool,
    allow_sensitive_query: bool = False,
) -> _ParsedUrl:
    if not value or value != value.strip():
        raise EgressViolation("invalid_url")
    if _contains_control_characters(value):
        raise EgressViolation("invalid_url")
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
    except (TypeError, ValueError) as exc:
        raise EgressViolation("invalid_url") from exc
    if parts.scheme.lower() != "https":
        raise EgressViolation("https_required")
    # Check the raw netloc too: an empty user name (``https://@host``) is
    # still userinfo and must not silently pass through urllib's parser.
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        raise EgressViolation("userinfo_not_allowed")
    if not host:
        raise EgressViolation("missing_host")
    if port == 0:
        raise EgressViolation("invalid_port")
    if parts.fragment and not allow_fragment:
        raise EgressViolation("fragment_not_allowed")
    if not allow_sensitive_query:
        _reject_unsafe_query(parts.query)
    _reject_decoded_control_characters(parts.path, parts.query)
    return _ParsedUrl(
        host=_canonical_host(host),
        port=port if port is not None else _DEFAULT_HTTPS_PORT,
        path=parts.path or "/",
        query=parts.query,
    )


def _canonical_host(host: str) -> str:
    candidate = host.rstrip(".")
    if not candidate:
        raise EgressViolation("invalid_host")
    try:
        return ipaddress.ip_address(candidate).compressed
    except ValueError:
        pass
    try:
        canonical = candidate.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise EgressViolation("invalid_host") from exc
    if len(canonical) > 253 or not _valid_dns_name(canonical):
        raise EgressViolation("invalid_host")
    return canonical


def _valid_dns_name(host: str) -> bool:
    if host.startswith(".") or host.endswith(".") or ".." in host:
        return False
    return all(
        1 <= len(label) <= 63
        and re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) is not None
        for label in host.split(".")
    )


def _reject_unsafe_query(query: str) -> None:
    # Treat both '&' and legacy ';' separators as parameters.  ``parse_qsl``
    # no longer recognizes ';' by default, which could otherwise hide a token
    # key in a URL accepted by older target infrastructure.
    for parameter in re.split(r"[&;]", query):
        if _contains_control_characters(_parameter_name(parameter)):
            raise EgressViolation("invalid_url")
        if _names_a_secret(parameter):
            raise EgressViolation("sensitive_query_parameter")


def _parameter_name(parameter: str) -> str:
    return _bounded_unquote_plus(parameter.split("=", 1)[0])


def _names_a_secret(parameter: str) -> bool:
    normalized = re.sub(r"[-_.\s]", "", _parameter_name(parameter)).casefold()
    return normalized in _NORMALIZED_SENSITIVE_QUERY_KEYS or normalized.endswith(
        ("token", "secret", "password", "credential", "assertion")
    )


#: Finds a name of this policy inside a link, by the rule that every redactor has. A code for
#: one private file that only the redactors know, such as "rlkey", does not count here:
#: opening such a link changes nothing.
_LINKS = SecretsInLinks(
    marker="[redacted]", is_secret=_names_a_secret, hide_patterns=str, file_codes=False
)
#: The same for a text that a person may send to someone else, so with more names. There such
#: a code counts too: whoever has it can open the file.
_TEXTS = replace(
    _LINKS, is_secret=lambda name: _names_a_secret(name) or is_sensitive_key(name), file_codes=True
)


def _reject_decoded_control_characters(*components: str) -> None:
    for component in components:
        if _contains_control_characters(_bounded_unquote_plus(component)):
            raise EgressViolation("invalid_url")


def _bounded_unquote_plus(value: str) -> str:
    """Decode enough nested URL encoding to catch common parser mismatches.

    Targets should decode a query only once, but stacks sometimes decode a
    redirect parameter again. Three bounded passes catch normal single and
    double encoding without allowing attacker-controlled input to drive an
    unbounded transformation.
    """
    decoded = value
    for _ in range(3):
        next_value = unquote_plus(decoded)
        if next_value == decoded:
            break
        decoded = next_value
    return decoded


def _contains_control_characters(value: str) -> bool:
    return any(ord(character) < 32 or ord(character) == 127 for character in value)


def _resolve_hostname(host: str) -> Sequence[str]:
    try:
        answers = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise EgressViolation("dns_resolution_failed") from exc
    addresses: set[str] = set()
    for answer in answers:
        address = answer[4][0]
        if isinstance(address, str):
            addresses.add(address)
    return tuple(sorted(addresses))


def _require_public_resolution(host: str, resolver: HostResolver) -> None:
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        _require_global_ip(literal)
        return
    try:
        addresses = resolver(host)
    except EgressViolation:
        raise
    except Exception as exc:
        raise EgressViolation("dns_resolution_failed") from exc
    if not addresses:
        raise EgressViolation("dns_resolution_failed")
    for raw_address in addresses:
        try:
            address = ipaddress.ip_address(raw_address)
        except ValueError as exc:
            raise EgressViolation("dns_resolution_failed") from exc
        _require_global_ip(address)


def _require_global_ip(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    # ``is_global`` rejects loopback, private, link-local, multicast,
    # unspecified, reserved, documentation, and carrier-grade NAT ranges.
    if not address.is_global:
        raise EgressViolation("non_public_address")


def _is_ip_literal(host: str, *, version: int) -> bool:
    try:
        return ipaddress.ip_address(host).version == version
    except ValueError:
        return False
