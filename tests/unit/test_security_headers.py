"""The server's security headers and Content-Security-Policy (review M2, step 3c).

The policy tests moved here from ``desktop/test/runtime.test.cjs`` on
2026-12-04, when the policy moved from the desktop shell into the server.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient

from audit.web.security_headers import CONTENT_SECURITY_POLICY, SecurityHeaders


def _directive(name: str) -> list[str]:
    """One directive's source list, out of the policy string."""
    for part in CONTENT_SECURITY_POLICY.split(";"):
        words = part.split()
        if words and words[0] == name:
            return words[1:]
    raise AssertionError(f"policy is missing the {name} directive")


def test_the_page_inspectors_capture_can_resolve_and_style_itself() -> None:
    # A ``srcdoc`` frame inherits this policy, so the capture's <base href>
    # and the scanned site's stylesheets, fonts and images must all be
    # permitted here. ``base-uri 'none'`` silently dropped the <base>, which
    # left every inspected page unstyled and its highlighted element
    # collapsed out of view.
    for source in ("http:", "https:"):
        assert source in _directive("base-uri")
        for name in ("style-src", "img-src", "font-src"):
            assert source in _directive(name), f"{name} must admit {source}"
    assert "'none'" not in _directive("base-uri")
    # The inspector outlines the flagged element with inline styles.
    assert "'unsafe-inline'" in _directive("style-src")


def test_relaxing_the_inspectors_styling_does_not_loosen_script_execution() -> None:
    # The capture is untrusted scanned markup. It may style itself; it may
    # never execute, embed, call out or submit.
    assert _directive("script-src") == ["'self'"]
    assert _directive("object-src") == ["'none'"]
    # Axcess frames only its own pages (Compare reports), never a scanned site.
    assert _directive("frame-src") == ["'self'"]
    assert _directive("connect-src") == ["'self'"]
    assert _directive("form-action") == ["'self'"]
    # Only Axcess may frame Axcess: other sites still cannot (clickjacking).
    assert _directive("frame-ancestors") == ["'self'"]
    assert _directive("default-src") == ["'self'"]
    assert "unsafe-eval" not in CONTENT_SECURITY_POLICY


def _client(**options: object) -> TestClient:
    app = FastAPI()

    @app.get("/plain")
    def plain() -> PlainTextResponse:
        return PlainTextResponse("ok")

    @app.get("/own")
    def own() -> PlainTextResponse:
        return PlainTextResponse("ok", headers={"Content-Security-Policy": "sandbox"})

    app.add_middleware(SecurityHeaders, **options)
    return TestClient(app)


def test_a_route_without_headers_gets_them_all() -> None:
    resp = _client().get("/plain")
    assert resp.headers["content-security-policy"] == CONTENT_SECURITY_POLICY
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["referrer-policy"] == "same-origin"
    assert resp.headers["cross-origin-opener-policy"] == "same-origin"


def test_a_routes_own_policy_is_kept_and_not_doubled() -> None:
    resp = _client().get("/own")
    assert resp.headers.get_list("content-security-policy") == ["sandbox"]
    assert resp.headers["x-content-type-options"] == "nosniff"


def test_a_no_policy_path_gets_the_other_headers_only() -> None:
    resp = _client(no_policy_paths=frozenset({"/plain"})).get("/plain")
    assert "content-security-policy" not in resp.headers
    assert resp.headers["x-frame-options"] == "SAMEORIGIN"
