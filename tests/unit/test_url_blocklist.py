"""Blocklist predicates, ported from a11y-crawler's urlUtils.ts.

Semantics are deliberately identical: ``is_blocked`` is a case-insensitive
substring test against the whole URL, ``is_excluded`` is an exact / path-prefix
/ prefix-plus-query test against operator-supplied entries.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast
from urllib.parse import urljoin

import pytest

from audit.crawler.url_policy import (
    DEFAULT_BLOCKED_URL_PATTERNS,
    build_scope,
    is_blocked,
    is_excluded,
    link_refusal,
)
from audit.protected.companion import _ProtectedBrowserCrawler
from audit.protected.egress import ProtectedEgressPolicy


@pytest.mark.parametrize(
    "url",
    [
        "https://app.example.edu/logout",
        "https://app.example.edu/account/logout",
        "https://app.example.edu/auth/sign-out",
        "https://app.example.edu/users/7/delete",
        "https://app.example.edu/LOGOUT",  # case-insensitive
        "https://app.example.edu/x?next=/logout",  # substring, anywhere
    ],
)
def test_session_ending_urls_are_blocked_by_default(url: str) -> None:
    assert is_blocked(url, DEFAULT_BLOCKED_URL_PATTERNS)


@pytest.mark.parametrize(
    "url",
    [
        "https://app.example.edu/",
        "https://app.example.edu/course/abc/dashboard/",
        "https://app.example.edu/login/forgot_password",
    ],
)
def test_ordinary_urls_are_not_blocked(url: str) -> None:
    assert not is_blocked(url, DEFAULT_BLOCKED_URL_PATTERNS)


@pytest.mark.parametrize(
    "url",
    [
        "https://app.example.edu/deleted-items",
        "https://app.example.edu/removed-users",
        "https://app.example.edu/logout-help",
    ],
)
def test_substring_matching_over_blocks_and_that_is_the_trade(url: str) -> None:
    """Matching is substring, not path-segment — inherited from a11y-crawler.

    ``/deleted-items`` contains ``/delete`` and is therefore skipped, even
    though it is a listing page. That is the intended side of the trade:
    over-blocking costs one page of coverage, under-blocking costs the whole
    authenticated scan when the crawler signs itself out. Recorded here so a
    future tightening to path-segment matching is a deliberate decision
    rather than an accident.
    """
    assert is_blocked(url, DEFAULT_BLOCKED_URL_PATTERNS)


def test_empty_patterns_never_block() -> None:
    assert not is_blocked("https://app.example.edu/logout", ())
    # An empty string must not match everything.
    assert not is_blocked("https://app.example.edu/logout", ("",))


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://a.example/admin", True),  # exact
        ("https://a.example/admin/", True),  # prefix + "/"
        ("https://a.example/admin/users", True),  # deeper prefix
        ("https://a.example/admin?tab=1", True),  # prefix + query
        ("https://a.example/administration", False),  # not a path boundary
        ("https://a.example/other", False),
    ],
)
def test_excluded_scope_matching(url: str, expected: bool) -> None:
    assert is_excluded(url, ["https://a.example/admin"]) is expected


def test_excluded_ignores_a_trailing_slash_on_the_entry() -> None:
    """Both spellings of an entry must behave identically."""
    for entry in ("https://a.example/admin", "https://a.example/admin/"):
        assert is_excluded("https://a.example/admin/users", [entry])


# ------------------------------------------------- which links a scan opens

SITE = "https://app.example.edu"
COURSE = f"{SITE}/course/"
GOOGLE_FILE = "https://docs.google.com/document/d/a1/edit"

#: Links on a page of the course, each with the reason not to open it.
LINKS = {
    "reports": None,
    "logout": "blocklist",
    "login?next=/logout": "blocklist",
    "users/7/delete": "blocklist",
    "#/items/7/remove": "blocklist",
    "syllabus.docx": "document",
    "syllabus.PDF?v=2": "document",
    "/another-course/": "out_of_scope",
    "https://elsewhere.example.edu/course/": "out_of_scope",
}


@pytest.mark.parametrize(("link", "why"), LINKS.items())
def test_why_a_scan_does_not_open_a_link(link: str, why: str | None) -> None:
    assert link_refusal(urljoin(COURSE, link), build_scope(COURSE)) == why


def _hosted_scan(
    landed_on: str | None = None, seed: str = COURSE, **config: list[str]
) -> _ProtectedBrowserCrawler:
    """The scan that a companion makes, without its browser and its service."""
    work = SimpleNamespace(
        seed_url=seed, approved_target_origins=(SITE,), config=config, index_hmac_key="0" * 64
    )
    nothing = cast(Any, None)
    scan = _ProtectedBrowserCrawler(
        session=nothing, work=cast(Any, work), client=nothing, entry_url=landed_on
    )
    scan._target_policy = ProtectedEgressPolicy((SITE,), resolver=lambda _host: ("8.8.8.8",))
    return scan


def _links(*names: str) -> bytes:
    return "".join(f'<a href="{name}">Go</a>' for name in names).encode()


def _opened(scan: _ProtectedBrowserCrawler, page: bytes) -> list[str]:
    return [link for link, why in scan._links(page, COURSE) if why is None]


def test_a_hosted_sign_in_scan_opens_only_what_that_rule_lets_through() -> None:
    """Until 2026-12-24 its companion looked at the area of the site only. So it
    signed itself out, and opened delete links as the person who had signed in."""
    assert _opened(_hosted_scan(), _links(*LINKS)) == [f"{COURSE}reports"]
    # The report counts the others by reason.
    assert [why for _, why in _hosted_scan()._links(_links(*LINKS), COURSE)] == [*LINKS.values()]


@pytest.mark.parametrize(
    ("link", "counted"),
    [
        ("syllabus.pdf#page=2", (f"{COURSE}syllabus.pdf", "document")),
        ("syllabus.pdf?token=a1", (f"{COURSE}syllabus.pdf?token=a1", "document")),
        (f"{GOOGLE_FILE}#heading=h.1", (GOOGLE_FILE, "document")),
        ("logout?token=a1", (f"{COURSE}logout?token=a1", "blocklist")),
        # Only the companion's own check refuses this one.
        ("reports?token=a1", (f"{COURSE}reports?token=a1", "egress")),
    ],
)
def test_a_link_where_the_browser_may_not_go_still_has_its_reason(
    link: str, counted: tuple[str, str]
) -> None:
    """It may not go to other sites, or to an address with a token. A document
    there counts all the same, and once, whatever comes after its "#"."""
    assert [*_hosted_scan()._links(_links(link), COURSE)] == [counted]


def test_a_hosted_sign_in_scan_opens_a_link_whose_anchor_has_such_a_word() -> None:
    """It takes the anchor off first. That is a place on the page, not an address."""
    assert _opened(_hosted_scan(), _links("reports#how-to/delete")) == [f"{COURSE}reports"]


def test_a_hosted_sign_in_scan_starts_without_the_secret_of_the_address_that_was_typed() -> None:
    """No scan opens an address with one. The sign-in window has opened it as it is."""
    assert _hosted_scan(seed=f"{COURSE}?next=/go?token=1&page=2")._entry_url == f"{COURSE}?page=2"


@pytest.mark.parametrize(
    ("landed_on", "is_checked"),
    [
        ("reports#latest", True),
        ("reports?state=MI", True),
        ("https://elsewhere.example.edu/course/", False),
        ("https://elsewhere.example.edu/course/?state=MI", False),
    ],
)
def test_a_hosted_sign_in_scan_checks_pages_of_the_approved_site_only(
    landed_on: str, is_checked: bool
) -> None:
    """A redirect can lead to another one. The checks pressed keys there, and only then
    the scan ended."""
    assert _hosted_scan()._is_in_scan(urljoin(COURSE, landed_on)) is is_checked


@pytest.mark.parametrize(("link", "why"), LINKS.items())
def test_a_hosted_sign_in_scan_starts_only_where_that_rule_lets_it(
    link: str, why: str | None
) -> None:
    """The auditor can be on any page when they press Enter. The scan started
    there, so it opened a delete page once more."""
    landed_on = urljoin(COURSE, link)
    assert _hosted_scan(landed_on)._entry_url == (landed_on if why is None else COURSE)


@pytest.mark.parametrize("anchor", ["latest", "how-to/delete"])
@pytest.mark.parametrize("page", ["reports", "#/reports"])
def test_a_hosted_sign_in_scan_starts_on_a_page_without_its_anchor(page: str, anchor: str) -> None:
    """Its policy refuses an address with one, so the scan would end at once."""
    assert _hosted_scan(f"{COURSE}{page}#{anchor}")._entry_url == f"{COURSE}{page}"


def test_the_service_can_add_to_what_a_hosted_scan_leaves_out_but_not_take_away() -> None:
    page = _links("archive/7", "admin/users", "logout", "reports")

    more = _hosted_scan(blocked_url_patterns=["/archive"], excluded_scopes=[f"{COURSE}admin"])
    assert _opened(more, page) == [f"{COURSE}reports"]

    fewer = _hosted_scan(blocked_url_patterns=[], excluded_scopes=[])
    assert f"{COURSE}logout" not in _opened(fewer, page)


# --------------------------------------------------------------- auth walls


@pytest.mark.parametrize(
    "url",
    [
        "https://app.example.edu/login",
        "https://app.example.edu/login/forgot_password",
        "https://app.example.edu/sign-in",
        "https://app.example.edu/sso/callback",
        "https://app.example.edu/mfa",
        "https://app.example.edu/verify",
    ],
)
def test_authentication_paths_are_recognized(url: str) -> None:
    from audit.crawler.render_detect import looks_like_authentication_page

    assert looks_like_authentication_page(url, b"<html></html>")


def test_an_application_url_serving_a_login_form_is_recognized() -> None:
    """The case that mattered: the URL looks fine, the page does not.

    A lapsed session lands on a same-origin login page returning HTTP 200,
    so the path alone says nothing. Only the form gives it away.
    """
    from audit.crawler.render_detect import looks_like_authentication_page

    body = b'<html><body><form><input type="password" name="pw"></form></body></html>'
    assert looks_like_authentication_page("https://app.example.edu/course/dashboard", body)


def test_an_ordinary_application_page_is_not_an_auth_wall() -> None:
    from audit.crawler.render_detect import looks_like_authentication_page

    body = b"<html><body><h1>Dashboard</h1><a href='/reports'>Reports</a></body></html>"
    assert not looks_like_authentication_page("https://app.example.edu/course/dashboard", body)
