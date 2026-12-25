"""Cheap heuristics for deciding whether a page needs Playwright rendering.

Two detectors, both run off the static HTTP response:

:func:`is_js_only` escalates when the page looks like a single-page app that
needs to execute JavaScript to render real content (sparse DOM, noscript
meta-refresh, known SPA bootstrap hints with empty mount points).

:func:`is_challenge_response` escalates when the upstream server returned a
bot-check interstitial (Cloudflare "Just a moment...", generic "Checking
your browser" pages, AWS WAF, etc) instead of the real resource. These come
back with a 403/503/429 status code and specific body markers, so we can
spot them without false-positiving on real error pages.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Literal
from urllib.parse import urlsplit

from audit.html_tree import HTMLParser

MIN_BODY_NODE_COUNT = 15

#: Whose bot check stopped a page (``pages.bot_check``, migration 0054).
BotCheckService = Literal["cloudflare", "aws_waf", "datadome", "other"]

_SPA_SIGNALS = (
    b"__NEXT_DATA__",
    b"__NUXT__",
    b"window.__INITIAL_STATE__",
    b"ng-version=",
)
_SPA_MOUNT_IDS = ("root", "app", "__next", "__nuxt")


def is_js_only(body: bytes) -> bool:
    """Return True if the static body is unlikely to carry final content."""
    if not body:
        return False
    tree = HTMLParser(body)
    body_node = tree.body
    if body_node is None:
        return False

    node_count = sum(1 for _ in body_node.traverse(include_text=False))
    if node_count < MIN_BODY_NODE_COUNT:
        return True

    if _has_noscript_meta_refresh(tree):
        return True

    has_signal = any(sig in body for sig in _SPA_SIGNALS)
    return bool(has_signal and _mount_is_empty(tree))


def _has_noscript_meta_refresh(tree: HTMLParser) -> bool:
    for ns in tree.css("noscript"):
        for meta in ns.css("meta"):
            if (meta.attributes.get("http-equiv") or "").lower() == "refresh":
                return True
    return False


def _mount_is_empty(tree: HTMLParser) -> bool:
    for mount_id in _SPA_MOUNT_IDS:
        # As the app's own code looks for it: without a doctype, "#app" finds "App" too.
        node = tree.css_first(f"#{mount_id}")
        if node is None:
            continue
        children = [c for c in node.iter() if c.tag != "-text"]
        if not children:
            return True
    return False


# Status codes where a bot-challenge interstitial is plausible. Genuine 404s
# or 401s are excluded deliberately, we don't want to retry those in a
# real browser.
_CHALLENGE_STATUSES = frozenset({403, 429, 503})

#: The words in a bot check's page, and the service each one names. A
#: service is named only from words that are its own; "Checking your
#: browser" is used by more than one, so it names none ("other").
_CHALLENGE_MARKERS: tuple[tuple[bytes, BotCheckService], ...] = (
    (b"Just a moment...", "cloudflare"),  # Cloudflare interstitial title
    (b"cf-browser-verification", "cloudflare"),
    (b"cf_chl_", "cloudflare"),
    (b"__cf_chl_", "cloudflare"),
    (b"Attention Required! | Cloudflare", "cloudflare"),
    (b"/cdn-cgi/challenge-platform", "cloudflare"),
    (b"awswaf.com/token", "aws_waf"),  # AWS WAF captcha / JS challenge
    (b"captcha-delivery.com", "datadome"),  # DataDome
    (b"Checking your browser", "other"),  # Cloudflare + others
)


def bot_check_from_headers(headers: Mapping[str, str]) -> BotCheckService | None:
    """The service whose bot check an answer is, from a header it sets only there.

    Cloudflare marks a challenge with ``cf-mitigated: challenge``; AWS WAF
    marks a challenge or a picture puzzle with ``x-amzn-waf-action``. Seen on
    real sites on 2026-12-19 (``tests/real_pages/bot_check_pages.py``): every
    Cloudflare check there carried its header, and AWS WAF's check on
    dribbble.com answered HTTP 202 with an empty page, so no word in the page
    and no error code could tell it from a page that loaded. DataDome's
    ``x-datadome`` header is left out: it marks every answer from a site
    DataDome protects, not only its checks; its page's own words name it.
    """
    if (headers.get("cf-mitigated") or "").strip().lower() == "challenge":
        return "cloudflare"
    if (headers.get("x-amzn-waf-action") or "").strip().lower() in ("challenge", "captcha"):
        return "aws_waf"
    return None


def bot_check_service(
    status_code: int, body: bytes, *, header: BotCheckService | None = None
) -> BotCheckService | None:
    """The service whose bot check the response is, or None when it is none.

    ``header`` is what the answer's headers said (``bot_check_from_headers``),
    which decides by itself. Otherwise a bot check needs BOTH a plausible
    status code and at least one known marker in the body, so a static
    ``403 Forbidden`` page with no JS challenge stays treated as a real 403.
    A service's own marker wins over "other", wherever it is in the body.
    """
    if header is not None:
        return header
    if status_code not in _CHALLENGE_STATUSES or not body:
        return None
    # The markers are short and the bodies are small (< 50KB for most
    # challenge pages). Linear byte search is fine.
    found = [service for marker, service in _CHALLENGE_MARKERS if marker in body]
    if not found:
        return None
    named = [service for service in found if service != "other"]
    return named[0] if named else "other"


def is_challenge_response(
    status_code: int, body: bytes, *, header: BotCheckService | None = None
) -> bool:
    """Return True if the response looks like a bot-check interstitial."""
    return bot_check_service(status_code, body, header=header) is not None


# Password / OTP / WebAuthn form controls. A session that has lapsed usually
# lands on a same-origin login page returning HTTP 200, so status and host
# checks alone cannot tell an application page from a sign-in wall.
_AUTH_INPUT_MARKER = re.compile(
    rb"<input\b[^>]*(?:"
    rb"type\s*=\s*['\"]?password|"
    rb"autocomplete\s*=\s*['\"]?(?:current-password|one-time-code|webauthn)|"
    rb"name\s*=\s*['\"]?(?:otp|mfa|verification(?:_|-)?code)"
    rb")",
    re.IGNORECASE,
)

_AUTH_PATH_SEGMENTS = ("/login", "/sign-in", "/signin", "/sso", "/mfa", "/verify")


def looks_like_authentication_page(url: str, body: bytes) -> bool:
    """Recognize a login / re-verification page without retaining any of it.

    Deliberately conservative: a path segment that names authentication, or
    the presence of a password, one-time-code, or WebAuthn control. It reads
    no names, values, labels, or text as evidence.

    Shared by the companion, which uses it to detect a lapsed session
    mid-crawl, and by the local login handoff, which uses it to refuse to
    call a scan of a sign-in form a completed audit.
    """
    try:
        path = urlsplit(url).path.lower()
    except ValueError:
        path = ""
    if any(segment in path for segment in _AUTH_PATH_SEGMENTS):
        return True
    return _AUTH_INPUT_MARKER.search(body[:512_000]) is not None
