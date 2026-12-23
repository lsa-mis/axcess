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
  sends its own host name in Host, so it is refused here. It must also carry
  the key this launch of the server made (``audit.web.launch``), in a header
  or in the cookie a one-time link sets (``audit.web.open_links``). A server
  without a key refuses everything: it fails closed.
* **Hosted** (``AUDIT_ACCESS_TOKEN`` set, docs/hosting.md): every request
  carries the token. Host is not checked; the person chose to serve other
  devices.

In both modes a changing request (any method except GET, HEAD and OPTIONS)
whose browser ``Origin`` names another site is refused (M6). A request with
no Origin is not a browser's cross-site request: browsers send Origin on
every changing request, and the key or the token covers the rest.

Always open: ``/health`` (uptime checks and the desktop shell's start-up
poll). ``/open`` needs no key, because its one-time code is the proof.
Passed through to their own checks: ``/api/protected-scans`` and
``/api/agents``, which have signed-proxy and mTLS gates of their own; a
shared ingress token there would blur that boundary (see
docs/internal/protected-scans.md).

``?token=`` in an address is for hosted servers only, and stays (review M1 is
left open).

The decision is a pure function, :func:`decide`, so unit tests exercise it
without FastAPI; :class:`AccessGate` is the thin ASGI wrapper.
"""

from __future__ import annotations

import ipaddress
import secrets
from dataclasses import dataclass, field
from html import escape
from http.cookies import SimpleCookie
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from starlette.datastructures import Headers
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from audit.web.security_log import SecurityLog, noting

ACCESS_COOKIE = "aa_access"
#: How long a browser keeps a local server's cookie. The key in it ends with
#: the server, so this only has to outlast closing and reopening the browser.
_LOCAL_COOKIE_S = 30 * 24 * 60 * 60
OPEN_PATH = "/open"
#: The mark a program of ours puts on its requests (``audit.actions.client``).
CLIENT_HEADER = "x-axcess-client"
_KNOWN_CLIENTS = frozenset({"command-line", "mcp"})
#: Said with the list of reports: how many a program is not shown.
HIDDEN_REPORTS_HEADER = "X-Axcess-Hidden-Reports"
#: In the request's scope: it comes from a program, not from the app window or
#: a browser (``audit.web.program_access``).
PROGRAM_SCOPE_KEY = "axcess.program"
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
NO_LAUNCH_KEY_MESSAGE = (
    "Axcess has not let this browser in, or Axcess has restarted since. Open the "
    "link shown where Axcess was started. To open Axcess again, run “uv run axcess open” "
    "in the Axcess folder."
)


@dataclass(frozen=True)
class AccessPolicy:
    """What the gate enforces for one app.

    ``token`` is the configured ``AUDIT_ACCESS_TOKEN`` ("" = local mode), and
    ``launch_key`` the key this launch made, used in local mode.
    ``checks_off`` turns the whole gate off. Only the test suite sets it
    (``AUDIT_TEST_SKIP_ACCESS_CHECKS``, in ``tests/conftest.py``), so its
    thousands of ``TestClient`` requests, sent as host "testserver", need no
    changes; the gate's own tests turn it back on.
    """

    token: str = field(default="", repr=False)
    launch_key: str = field(default="", repr=False)
    checks_off: bool = False

    @property
    def hosted(self) -> bool:
        return bool(self.token)

    @property
    def key(self) -> str:
        """What a request must carry. Empty matches nothing."""
        return self.token or self.launch_key

    def cookie_name(self, host_header: str) -> str:
        """Browsers share one computer's cookies between its ports, so a local
        server's has its port in the name: two do not sign each other out."""
        if self.hosted:
            return ACCESS_COOKIE
        return f"{ACCESS_COOKIE}_{_authority_port(host_header) or 80}"


@dataclass(frozen=True)
class Refusal:
    status_code: int
    message: str


@dataclass(frozen=True)
class Decision:
    refusal: Refusal | None = None
    # Hosted mode, token given as ``?token=``: remember it in a cookie so
    # the person pastes it once.
    set_cookie: bool = False
    # Let in by a key in a header, which a browser's own requests never have.
    by_header: bool = False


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


def _authority_port(authority: str) -> int | None:
    try:
        return urlsplit(f"//{authority}").port
    except ValueError:
        return None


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
    """Admit or refuse one request. Order: open paths, own gates, Host, Origin, key."""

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
    if request.path == OPEN_PATH:
        return Decision()
    if policy.hosted and request.query_token and tokens_match(request.query_token, policy.token):
        return Decision(set_cookie=True)
    if request.header_token and tokens_match(request.header_token, policy.key):
        return Decision(by_header=True)
    if request.cookie_token and tokens_match(request.cookie_token, policy.key):
        return Decision()
    return Decision(Refusal(401, NO_KEY_MESSAGE if policy.hosted else NO_LAUNCH_KEY_MESSAGE))


def request_from_scope(scope: Scope, policy: AccessPolicy) -> AccessRequest:
    headers = Headers(scope=scope)
    query = dict(parse_qsl(scope.get("query_string", b"").decode("latin-1")))
    authorization = headers.get("authorization", "")
    bearer = authorization[7:].strip() if authorization[:7].lower() == "bearer " else None
    cookies = SimpleCookie()
    try:
        cookies.load(headers.get("cookie", ""))
    except Exception:  # a malformed cookie header carries no token
        cookies = SimpleCookie()
    cookie = cookies.get(policy.cookie_name(headers.get("host", "")))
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


def access_cookie(policy: AccessPolicy, scope: Scope) -> str:
    """The ``Set-Cookie`` value that lets this browser in from now on.

    HttpOnly so page scripts cannot read it; Secure over HTTPS. A hosted
    token's cookie ends when the browser closes.
    """
    name = policy.cookie_name(Headers(scope=scope).get("host", ""))
    jar = SimpleCookie()
    jar[name] = policy.key
    morsel = jar[name]
    morsel["path"] = "/"
    morsel["httponly"] = True
    morsel["samesite"] = "Lax"
    if not policy.hosted:
        morsel["max-age"] = _LOCAL_COOKIE_S
    if scope.get("scheme") == "https":
        morsel["secure"] = True
    return morsel.OutputString()


def refusal_response(refusal: Refusal, scope: Scope) -> Response:
    """A refusal in the form its reader can use.

    The app's own requests get ``{"error": …}``, which its screens show as it
    is. A person who opened an address gets a page, not bare text: a page has
    a title and a language, which a screen reader needs (WCAG 2.2 SC 2.4.2
    Page Titled and SC 3.1.1 Language of Page, both Level A), and follows the
    browser's text size and dark setting. Anything else gets plain text.
    """
    if scope.get("path", "").startswith("/api/"):
        return JSONResponse({"error": refusal.message}, status_code=refusal.status_code)
    if "text/html" in Headers(scope=scope).get("accept", ""):
        return HTMLResponse(
            '<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<meta name="color-scheme" content="light dark">'
            "<title>Axcess did not open</title></head>"
            '<body style="font: 1.125rem/1.6 system-ui, sans-serif; max-width: 40rem; '
            'margin: 2rem auto; padding: 0 1rem"><main><h1>Axcess did not open</h1>'
            f"<p>{escape(refusal.message)}</p></main></body></html>",
            status_code=refusal.status_code,
        )
    return PlainTextResponse(refusal.message, status_code=refusal.status_code)


def _cause(refusal: Refusal, request: AccessRequest) -> str:
    if refusal.status_code == 401:
        given = request.header_token or request.cookie_token or request.query_token
        # Also an old one: the key of a server that has been restarted since.
        return "wrong_key" if given else "no_key"
    return "other_website" if refusal.message == OTHER_SITE_MESSAGE else "other_computer"


class AccessGate:
    """ASGI middleware applying :func:`decide` to every HTTP and WebSocket request.

    Added last in ``create_app``, so it is the outermost layer and nothing
    else runs for a refused request.
    """

    def __init__(
        self, app: ASGIApp, policy: AccessPolicy, events: SecurityLog | None = None
    ) -> None:
        self.app = app
        self.policy = policy
        self.events = events

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return
        request = request_from_scope(scope, self.policy)
        decision = decide(request, self.policy)
        if decision.refusal is not None:
            if self.events is not None:
                self.events.refusal(
                    _cause(decision.refusal, request),
                    sender=request.client_host,
                    method=request.method,
                    path=request.path,
                )
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            await refusal_response(decision.refusal, scope)(scope, receive, send)
            return
        mark = Headers(scope=scope).get(CLIENT_HEADER)
        scope[PROGRAM_SCOPE_KEY] = decision.by_header or mark is not None
        if decision.set_cookie:
            send = self._with_cookie(scope, send)
        if (
            self.events is None
            or scope["type"] != "http"
            or request.path.startswith(_OWN_GATE_PREFIXES)
        ):
            await self.app(scope, receive, send)
            return
        client = mark if mark in _KNOWN_CLIENTS else "program" if mark or decision.by_header else ""
        await self._recorded(
            scope, receive, send, request, client=client or "window", events=self.events
        )

    async def _recorded(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
        request: AccessRequest,
        *,
        client: str,
        events: SecurityLog,
    ) -> None:
        """Run the app, and record what came of the request (``SecurityLog``)."""
        with noting() as facts:

            def record(status: int) -> None:
                route = getattr(scope.get("route"), "path", None)
                events.request(
                    request.method,
                    request.path,
                    client=client,
                    status=status,
                    route=route,
                    facts=facts,
                )

            answered = False

            async def send_recorded(message: Message) -> None:
                nonlocal answered
                if message["type"] == "http.response.start":
                    answered = True
                    record(int(message["status"]))
                await send(message)

            try:
                await self.app(scope, receive, send_recorded)
            finally:
                # It failed, or the program went away before the answer. The
                # change may have been made all the same.
                if not answered:
                    record(500)

    def _with_cookie(self, scope: Scope, send: Send) -> Send:
        cookie = access_cookie(self.policy, scope).encode("latin-1")

        async def send_with_cookie(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers: list[Any] = list(message.get("headers", []))
                headers.append((b"set-cookie", cookie))
                message = {**message, "headers": headers}
            await send(message)

        return send_with_cookie
