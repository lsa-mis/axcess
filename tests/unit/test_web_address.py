"""The command completes an address as New scan's form does."""

from __future__ import annotations

from pathlib import Path

import pytest

from audit.actions import web_address
from audit.actions.web_address import with_scheme

FORM = (
    Path(__file__).resolve().parents[2] / "src/audit/web/frontend/src/lib/webAddress.ts"
).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("typed", "whole"),
    [
        ("example.edu/section/", "https://example.edu/section/"),
        (" example.edu ", "https://example.edu"),
        ("//example.edu/a", "https://example.edu/a"),
        ("example.edu:8443/a", "https://example.edu:8443/a"),
        ("me@example.edu", "https://me@example.edu"),
        ("localhost:8000", "http://localhost:8000"),
        ("LocalHost/a", "http://LocalHost/a"),
        ("app.localhost", "http://app.localhost"),
        ("192.168.1.10:81/a", "http://192.168.1.10:81/a"),
        ("[::1]:8000/a", "http://[::1]:8000/a"),
        # A site name pattern (url_policy.AddressPattern) is a website.
        ("*.bus.umich.edu", "https://*.bus.umich.edu"),
        ("[ab]x.umich.edu/a", "https://[ab]x.umich.edu/a"),
        ("http://example.edu", "http://example.edu"),
        ("ftp://example.edu", "ftp://example.edu"),
        ("mailto:me@example.edu", "mailto:me@example.edu"),
        ("", ""),
    ],
)
def test_an_address_without_its_scheme_is_completed(typed: str, whole: str) -> None:
    assert with_scheme(typed) == whole


def test_the_form_has_the_same_rules() -> None:
    """Change both, and the cases above, together."""
    assert f"/{web_address._HAS_SCHEME.pattern}/i" in FORM
    assert f"/{web_address._IPV4.pattern}/" in FORM
    assert 'host === "localhost" || host.endsWith(".localhost")' in FORM
    assert 'bracket.includes(":")' in FORM
