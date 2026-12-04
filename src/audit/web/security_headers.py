"""Security headers on every response the server sends (review M2, step 3c).

Until 2026-12-04 only the desktop shell added a Content-Security-Policy
(``desktop/src/runtime.cjs``, through Electron's ``onHeadersReceived``), so
the browser build at ``/app/`` and a hosted server ran with none, and no
response carried ``nosniff``, a referrer policy or a framing limit. The
policy now lives here, once, and the desktop window gets it from the server
like any browser.

A route that sets one of these headers itself keeps its own value: ``/blobs``
sends ``Content-Security-Policy: sandbox`` (``blob_response``), which must
not be replaced by the app's policy.

``/docs``, ``/redoc`` and ``/openapi.json`` exist only when
``AUDIT_API_DOCS`` is on (``make run``), so a hosted or desktop server does
not publish its whole API surface. Their pages load Swagger UI and ReDoc from
a CDN with inline scripts, which the app's policy refuses, so when they are
on they get every header here except the policy.
"""

from __future__ import annotations

from collections.abc import Iterable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

#: The API documentation pages, on only with ``AUDIT_API_DOCS``.
API_DOCS_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc"})

# The Page inspector shows a scanned page's captured markup in a ``srcdoc``
# iframe, and a ``srcdoc`` document *inherits* the embedding document's
# policy: it cannot be given a looser one of its own. So whatever the capture
# needs to render has to be permitted here, on the app's own policy.
#
# The capture is given the scanned page's URL as ``<base href>`` so its
# relative stylesheets, fonts and images resolve against the site they came
# from. That requires ``base-uri`` to accept an arbitrary scanned origin, and
# the three fetch directives to accept that site's subresources; with
# ``base-uri 'none'`` the ``<base>`` is dropped silently and the page renders
# completely unstyled. Loading those subresources from the live site is the
# inspector's documented behaviour.
#
# ``script-src 'self'`` is the boundary that matters and is deliberately NOT
# relaxed: the capture's own scripts never run, enforced both here and by the
# iframe's ``sandbox`` (which withholds ``allow-scripts``). ``object-src``,
# ``connect-src`` and ``form-action`` stay locked down too, so the untrusted
# markup can style itself but cannot execute, embed, phone home or submit
# anything.
#
# Framing is ``'self'`` both ways (``frame-src`` and ``frame-ancestors``), not
# ``'none'``, since 2026-10-29: Compare reports shows two reports side by
# side, each one of Axcess's own pages in an ``<iframe>``
# (routes/CompareReports.tsx). Only Axcess's own origin may frame Axcess, so a
# page from any other origin still cannot frame it, and clickjacking from
# other sites stays blocked. Axcess may frame only its own pages, so a
# scanned site still cannot be framed by the app.
#
# The Page inspector stays safe with ``frame-src 'self'``. Its ``srcdoc``
# frame carries ``sandbox="allow-same-origin"``, without ``allow-scripts``
# (routes/Inspector.tsx). A frame nested in a sandboxed frame inherits its
# sandbox, so if captured markup holds an ``<iframe>`` that loads an Axcess
# page (the one origin ``'self'`` admits), that page cannot run any script:
# it shows only the app's static HTML, an empty page, and does nothing.
# Relative frame addresses in a capture resolve against the scanned site
# through its ``<base href>``, another origin, which ``frame-src`` refuses.
CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        # 'unsafe-inline' covers the inspector's inline highlight styles;
        # http:/https: cover the scanned page's own stylesheets.
        "style-src 'self' 'unsafe-inline' http: https:",
        "img-src 'self' data: blob: http: https:",
        "font-src 'self' data: http: https:",
        "connect-src 'self'",
        "object-src 'none'",
        # Compare reports frames Axcess's own pages (see above). A ``srcdoc``
        # frame is not subject to frame-src, so the inspector works either way.
        "frame-src 'self'",
        # Must admit the scanned page's origin for the inspector's <base href>.
        "base-uri 'self' http: https:",
        "form-action 'self'",
        # Only Axcess's own Compare reports page may frame Axcess.
        "frame-ancestors 'self'",
    ]
)

#: Sent with every response, the policy included.
HEADERS: dict[str, str] = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    # Never guess a type: a file served as text or JSON stays that.
    "X-Content-Type-Options": "nosniff",
    # ``same-origin``, not ``no-referrer``: the inspector's capture loads the
    # scanned site's styles, fonts and images, and they must not learn the
    # report's address in Axcess. ``no-referrer`` would also do that, but a
    # plain HTML form posted under it sends ``Origin: null`` (Fetch standard,
    # "append a request Origin header"; seen in Chromium on 2026-12-04, while
    # ``fetch()`` kept the real origin), which the access gate refuses as
    # another site (``access.is_same_origin``). The app posts with
    # ``fetch()`` today; ``same-origin`` keeps a future form working too.
    "Referrer-Policy": "same-origin",
    # ``frame-ancestors 'self'`` for browsers that do not read it.
    "X-Frame-Options": "SAMEORIGIN",
    # A page Axcess links to (a scanned site opened in a new tab) gets no
    # handle on the Axcess window. Compare reports' frames are not windows
    # and are not affected.
    "Cross-Origin-Opener-Policy": "same-origin",
    # Axcess uses none of these; a page it frames cannot ask for them.
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


def _missing(
    existing: Iterable[tuple[bytes, bytes]], wanted: dict[str, str]
) -> list[tuple[bytes, bytes]]:
    have = {name.lower() for name, _ in existing}
    return [
        (name.lower().encode("latin-1"), value.encode("latin-1"))
        for name, value in wanted.items()
        if name.lower().encode("latin-1") not in have
    ]


class SecurityHeaders:
    """ASGI middleware adding :data:`HEADERS` to every HTTP response.

    A header the route already set is left as it is. ``no_policy_paths``
    get every header except the Content-Security-Policy.
    """

    def __init__(self, app: ASGIApp, no_policy_paths: frozenset[str] = frozenset()) -> None:
        self.app = app
        self.no_policy_paths = no_policy_paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        wanted = HEADERS
        if scope.get("path") in self.no_policy_paths:
            wanted = {k: v for k, v in HEADERS.items() if k != "Content-Security-Policy"}

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.extend(_missing(headers, wanted))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)
