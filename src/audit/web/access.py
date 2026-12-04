"""One access gate in front of every route of the app's server.

Security review 2026-12-03 (Don DuChateau): H1, the local server answered
any request that reached its port, with no Host or Origin check, so a web
page could reach it through DNS rebinding; M6, changing requests carried no
Origin check. This gate fixes both for every route, and takes over the
optional ``AUDIT_ACCESS_TOKEN`` gate that ``create_app`` used to define
inline. Plan: ``docs/internal/command-line-and-agents-plan.md``, step 3.

Two modes, chosen by whether a token is configured:

* **Local** (no ``AUDIT_ACCESS_TOKEN``, the default and the desktop app):
  the request must come from this computer, and its Host must name this
  computer (``localhost``, ``127.0.0.1``, ``::1``). A DNS-rebinding page
  sends its own host name in Host, so it is refused here.
* **Hosted** (``AUDIT_ACCESS_TOKEN`` set, docs/hosting.md): every request
  carries the token. Host is not checked; the person chose to serve other
  devices.

In both modes a changing request (any method except GET, HEAD and OPTIONS)
whose browser ``Origin`` names another site is refused (M6). A request with
no Origin is not a browser's cross-site request: browsers send Origin on
every changing request, and the token or the loopback check covers the rest.

Always open: ``/health`` (uptime checks and the desktop shell's start-up
poll). Passed through to their own checks: ``/api/protected-scans`` and
``/api/agents``, which have signed-proxy and mTLS gates of their own; a
shared ingress token there would blur that boundary (see
docs/internal/protected-scans.md).

Still to come in step 3b: the per-launch key (the local mode then needs a
key too, and refuses requests without one), ``server.json``, one-time
``/open?code=`` links, a page to paste the hosted token into, and the end
of ``?token=`` in addresses (review M1).

The decision is a pure function, :func:`decide`, so unit tests exercise it
without FastAPI; :class:`AccessGate` is the thin ASGI wrapper.
"""

from __future__ import annotations

import ipaddress
import secrets
from dataclasses import dataclass
from http.cookies import SimpleCookie
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

ACCESS_COOKIE = "aa_access"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_OPEN_PATHS = frozenset({"/health"})
_OWN_GATE_PREFIXES = ("/api/protected-scans", "/api/agents")
_DEFAULT_PORTS = {"http": 80, "https": 443, "ws": 80, "wss": 443}

# Plain-language refusals (docs/plain-language.md). Each says what happened
# and what to do next.
LOCAL_ONLY_MESSAGE = (
    "Axcess answers only requests from this computer, at a local address such "
    "as http://127.0.0.1. To use Axcess from another device, set an access "
    "token first: see docs/hosting.md."
)
OTHER_SITE_MESSAGE = (
    "Axcess refused this change because it came from another website. "
    "Make changes from the Axcess window itself."
)
NO_KEY_MESSAGE = (
    "Access token required. Append ?token=… to the URL or set the X-Access-Token header."
)


@dataclass(frozen=True)
class AccessPolicy:
    """What the gate enforces for one app.

    ``token`` is the configured ``AUDIT_ACCESS_TOKEN`` ("" = local mode).
    ``checks_off`` turns the whole gate off. Only the test suite sets it
    (``AUDIT_TEST_SKIP_ACCESS_CHECKS``, in ``tests/conftest.py``), so its
    thousands of ``TestClient`` requests, sent as host "testserver", need no
    changes; the gate's own tests turn it back on.
    """

    token: str = ""
    checks_off: bool = False

    @property
    def hosted(self) -> bool:
        return bool(self.token)


@dataclass(frozen=True)
class Refusal:
    status_code: int
    message: str


@dataclass(frozen=True)
class Decision:
    refusal: Refusal | None = None
    # Hosted mode, token given as ``?token=``: remember it in a cookie so
    # the person pastes it once. Removed in step 3b with ``?token=`` itself.
    set_cookie: bool = False


@dataclass(frozen=True)
class AccessRequest:
    """The parts of a request the gate reads; built by :func:`request_from_scope`."""

    method: str
    path: str
    client_host: str
    host_header: str
    origin: str | None
    query_token: str | None
    header_token: str | None
    cookie_token: str | None


def is_loopback_host(host: str) -> bool:
    """``localhost`` or a loopback IP address (127.0.0.0/8, ``::1``)."""

    candidate = host.strip().strip("[]").lower()
    if candidate == "localhost":
        return True
    try:
        return ipaddress.ip_address(candidate).is_loopback
    except ValueError:
        return False


def authority_hostname(authority: str) -> str:
    """The host name in a ``Host`` header value, without port or brackets."""

    try:
        return urlsplit(f"//{authority}").hostname or ""
    except ValueError:
        return ""


def is_same_origin(origin: str, host_header: str) -> bool:
    """Whether a browser ``Origin`` names the server the request reached.

    Compares host name and port, filling in the scheme's default port on
    both sides, so ``https://axcess.example`` matches Host
    ``axcess.example``. ``null`` and anything unparsable never match.
    """

    try:
        parsed = urlsplit(origin)
        scheme = parsed.scheme.lower()
        origin_host = parsed.hostname or ""
        origin_port = parsed.port
        own = urlsplit(f"//{host_header}")
        own_host = own.hostname or ""
        own_port = own.port
    except ValueError:
        return False
    default = _DEFAULT_PORTS.get(scheme)
    if default is None or not origin_host or not own_host:
        return False
    return origin_host == own_host and (origin_port or default) == (own_port or default)


def tokens_match(supplied: str, expected: str) -> bool:
    """Constant-time comparison as bytes.

    ``secrets.compare_digest`` raises ``TypeError`` for a ``str`` with a
    non-ASCII character, which the old gate let through as a 500 (review).
    """

    if not supplied or not expected:
        return False
    return secrets.compare_digest(
        supplied.encode("utf-8", "surrogatepass"), expected.encode("utf-8", "surrogatepass")
    )


def decide(request: AccessRequest, policy: AccessPolicy) -> Decision:
    """Admit or refuse one request. Order: open paths, own gates, Host, Origin, token."""

    if policy.checks_off or request.path in _OPEN_PATHS:
        return Decision()
    if request.path.startswith(_OWN_GATE_PREFIXES):
        return Decision()
    if not policy.hosted and not (
        is_loopback_host(request.client_host)
        and is_loopback_host(authority_hostname(request.host_header))
    ):
        return Decision(Refusal(403, LOCAL_ONLY_MESSAGE))
    if (
        request.method.upper() not in SAFE_METHODS
        and request.origin is not None
        and not is_same_origin(request.origin, request.host_header)
    ):
        return Decision(Refusal(403, OTHER_SITE_MESSAGE))
    if not policy.hosted:
        return Decision()
    if request.query_token and tokens_match(request.query_token, policy.token):
        return Decision(set_cookie=True)
    for supplied in (request.header_token, request.cookie_token):
        if supplied and tokens_match(supplied, policy.token):
            return Decision()
    return Decision(Refusal(401, NO_KEY_MESSAGE))


def request_from_scope(scope: Scope) -> AccessRequest:
    headers = Headers(scope=scope)
    query = dict(parse_qsl(scope.get("query_string", b"").decode("latin-1")))
    authorization = headers.get("authorization", "")
    bearer = authorization[7:].strip() if authorization[:7].lower() == "bearer " else None
    cookies = SimpleCookie()
    try:
        cookies.load(headers.get("cookie", ""))
    except Exception:  # a malformed cookie header carries no token
        cookies = SimpleCookie()
    cookie = cookies.get(ACCESS_COOKIE)
    client = scope.get("client")
    # A WebSocket handshake is a GET, but it opens a channel that can change
    # things, so it gets the Origin check of a changing request.
    method = "WEBSOCKET" if scope["type"] == "websocket" else scope.get("method", "GET")
    return AccessRequest(
        method=method,
        path=scope.get("path", ""),
        client_host=client[0] if client else "",
        host_header=headers.get("host", ""),
        origin=headers.get("origin"),
        query_token=query.get("token"),
        header_token=headers.get("x-access-token") or bearer,
        cookie_token=cookie.value if cookie is not None else None,
    )


class AccessGate:
    """ASGI middleware applying :func:`decide` to every HTTP and WebSocket request.

    Added last in ``create_app``, so it is the outermost layer and nothing
    else runs for a refused request.
    """

    def __init__(self, app: ASGIApp, policy: AccessPolicy) -> None:
        self.app = app
        self.policy = policy

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return
        decision = decide(request_from_scope(scope), self.policy)
        if decision.refusal is not None:
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            response = PlainTextResponse(
                decision.refusal.message, status_code=decision.refusal.status_code
            )
            await response(scope, receive, send)
            return
        if not decision.set_cookie:
            await self.app(scope, receive, send)
            return
        await self.app(scope, receive, self._with_cookie(scope, send))

    def _with_cookie(self, scope: Scope, send: Send) -> Send:
        # Session cookie (no Max-Age): it ends when the browser closes.
        # HttpOnly so page scripts cannot read it; Secure over HTTPS.
        jar = SimpleCookie()
        jar[ACCESS_COOKIE] = self.policy.token
        morsel = jar[ACCESS_COOKIE]
        morsel["path"] = "/"
        morsel["httponly"] = True
        morsel["samesite"] = "Lax"
        if scope.get("scheme") == "https":
            morsel["secure"] = True
        cookie = morsel.OutputString().encode("latin-1")

        async def send_with_cookie(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers: list[Any] = list(message.get("headers", []))
                headers.append((b"set-cookie", cookie))
                message = {**message, "headers": headers}
            await send(message)

        return send_with_cookie
