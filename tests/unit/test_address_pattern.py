"""Addresses with wildcards: ``*.bus.umich.edu``, ``bus*.umich.edu``, ``*.bus.umich.*``.

Decided by the developer on 2026-12-10: the site name in New scan's
address may use ``*``, ``?`` and ``[...]`` as a file name does on an
operating system (``*`` also crosses dots). Two additions: a leading ``*.``
includes the name after it (``*.bus.umich.edu`` scans ``bus.umich.edu``),
and a ``.*`` ending stands for any public ending (.edu, .com, .co.uk). The
organization's name must be written out, so ``bus*`` and ``*.edu`` are
refused. A pattern that names no one site needs "Site to start at".
"""

from __future__ import annotations

import json
import sqlite3

import httpx
import pytest

from audit.crawler.orchestrator import CrawlConfig, _ensure_scan, config_json_for_scan, run_crawl
from audit.crawler.url_policy import (
    AddressPatternError,
    build_scope,
    host_matches,
    is_in_scope,
    parse_address_pattern,
    stored_host_pattern,
)
from audit.db import queue
from audit.web import start_address
from audit.web.page_inspector import InspectionUnavailableError, _assert_in_scope
from audit.web.start_address import (
    StartAddressError,
    read_start_address,
    scope_preview,
    settle_start,
    stored_address,
    with_start,
)

# --------------------------------------------------------------------------
# Reading the address
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("address", "host_pattern", "port", "path", "start_host"),
    [
        ("*.bus.umich.edu", "*.bus.umich.edu", "", "/", "bus.umich.edu"),
        ("https://*.bus.umich.edu/anthro", "*.bus.umich.edu", "", "/anthro/", "bus.umich.edu"),
        ("bus*.umich.edu", "bus*.umich.edu", "", "/", None),
        ("*bus.umich.edu", "*bus.umich.edu", "", "/", None),
        ("*.bus.umich.*", "*.bus.umich.*", "", "/", None),
        ("bus?.umich.edu", "bus?.umich.edu", "", "/", None),
        ("bus?.umich.edu:8443/x", "bus?.umich.edu", ":8443", "/x/", None),
        ("http://bus?.uni.localhost:8801/", "bus?.uni.localhost", ":8801", "/", None),
        ("bus[12].umich.edu", "bus[12].umich.edu", "", "/", None),
        ("*.umich.co.uk", "*.umich.co.uk", "", "/", "umich.co.uk"),
        # An ending the bundled list does not have counts as one part, the
        # list's own default rule: here the organization is "uni".
        ("*.bus.uni.localhost", "*.bus.uni.localhost", "", "/", "bus.uni.localhost"),
        ("*.BUS.umich.edu", "*.bus.umich.edu", "", "/", "bus.umich.edu"),
    ],
)
def test_a_pattern_is_read(
    address: str, host_pattern: str, port: str, path: str, start_host: str | None
) -> None:
    pattern = parse_address_pattern(address)
    assert pattern is not None
    assert (pattern.host_pattern, pattern.port, pattern.path, pattern.start_host) == (
        host_pattern,
        port,
        path,
        start_host,
    )


@pytest.mark.parametrize(
    "address",
    [
        "https://www.bus.umich.edu/",
        "bus.umich.edu/programs",
        "http://[::1]:8000/",
        # A ? that starts a query is not a wildcard.
        "https://www.umich.edu/?q=a.b",
        "https://www.umich.edu?page=2",
        "https://www.umich.edu:8443?x=1.2",
    ],
)
def test_a_plain_address_is_not_a_pattern(address: str) -> None:
    assert parse_address_pattern(address) is None


@pytest.mark.parametrize(
    ("address", "message"),
    [
        ("bus*", "Write out the organization's name"),
        ("*bus", "Write out the organization's name"),
        ("*.edu", "Write out the organization's name"),
        ("*.co.uk", "Write out the organization's name"),
        ("*.localhost", "Write out the organization's name"),
        ("um*ch.edu", "Write out the organization's name"),
        ("x.c*.uk", "Write out the organization's name"),
        ("*.umich.e*", "end the pattern with .*"),
        ("b[a.b]s.umich.edu", "cannot hold a dot"),
        ("bus[12.umich.edu", "needs a ] to close it"),
        ("user@*.umich.edu", "user name or password"),
        ("ftp://*.umich.edu", "must start with http:// or https://"),
        ("*.umich.edu:8*", "not in the port number"),
        ("*.umich.edu/a*", "not in the path"),
        ("*.umich.edu/?q", "cannot have a ? or # part"),
    ],
)
def test_a_pattern_that_cannot_be_scanned_is_refused(address: str, message: str) -> None:
    with pytest.raises(AddressPatternError, match=message.replace("?", r"\?")):
        parse_address_pattern(address)


# --------------------------------------------------------------------------
# Which sites a pattern names
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "pattern", "matches"),
    [
        # A leading *. includes the name after it, and any depth under it.
        ("bus.umich.edu", "*.bus.umich.edu", True),
        ("www.bus.umich.edu", "*.bus.umich.edu", True),
        ("a.b.bus.umich.edu", "*.bus.umich.edu", True),
        ("mbus.umich.edu", "*.bus.umich.edu", False),
        ("bus.umich.edu.example.com", "*.bus.umich.edu", False),
        ("BUS.umich.edu", "*.bus.umich.edu", True),
        # * matches any text, dots too, as in a file name.
        ("mbus.umich.edu", "*bus.umich.edu", True),
        ("bus.umich.edu", "*bus.umich.edu", True),
        ("rossweb.bus.umich.edu", "*bus.umich.edu", True),
        ("lsa.umich.edu", "*bus.umich.edu", False),
        ("business.umich.edu", "bus*.umich.edu", True),
        ("bus.umich.edu", "bus*.umich.edu", True),
        ("rossweb.bus.umich.edu", "bus*.umich.edu", False),
        # ? is one character; [...] one of a set; [!...] and [^...] not in it.
        ("bus1.umich.edu", "bus?.umich.edu", True),
        ("bus12.umich.edu", "bus?.umich.edu", False),
        ("bus1.umich.edu", "bus[12].umich.edu", True),
        ("bus3.umich.edu", "bus[12].umich.edu", False),
        ("bus3.umich.edu", "bus[!12].umich.edu", True),
        ("bus3.umich.edu", "bus[^12].umich.edu", True),
        ("bus1.umich.edu", "bus[^12].umich.edu", False),
        # .* is any public ending, never more of the name.
        ("bus.umich.com", "*.bus.umich.*", True),
        ("www.bus.umich.co.uk", "*.bus.umich.*", True),
        ("bus.umich.evil.com", "*.bus.umich.*", False),
        ("x.uni.localhost", "*.uni.*", True),
    ],
)
def test_host_matches(host: str, pattern: str, matches: bool) -> None:
    assert host_matches(host, pattern) is matches


def test_the_scope_adds_the_pattern_to_the_start_host() -> None:
    scope = build_scope(
        "https://business.umich.edu/", whole_host=True, host_pattern="bus*.umich.edu"
    )
    assert is_in_scope("https://business.umich.edu/a", scope)
    assert is_in_scope("https://bus1.umich.edu/", scope)
    assert not is_in_scope("https://lsa.umich.edu/", scope)


def test_the_path_applies_on_every_site_the_pattern_names() -> None:
    scope = build_scope("https://bus.umich.edu/programs/", host_pattern="*.bus.umich.edu")
    assert is_in_scope("https://rossweb.bus.umich.edu/programs/x", scope, allow_subdomains=True)
    assert not is_in_scope("https://rossweb.bus.umich.edu/", scope, allow_subdomains=True)


def test_the_inspector_uses_the_reports_pattern() -> None:
    target = "https://bus1.umich.edu/page"
    _assert_in_scope(
        target, "https://business.umich.edu/", False, "start_host", host_pattern="bus*.umich.edu"
    )
    with pytest.raises(InspectionUnavailableError, match="outside this scan's recorded scope"):
        _assert_in_scope(target, "https://business.umich.edu/", False, "start_host")


# --------------------------------------------------------------------------
# Where the scan starts
# --------------------------------------------------------------------------


def test_a_star_dot_address_starts_at_the_named_site_with_www_after() -> None:
    choice = read_start_address("*.bus.umich.edu", "")
    assert choice is not None
    assert choice.seed_url == "https://bus.umich.edu/"
    assert choice.fallback_seed_url == "https://www.bus.umich.edu/"
    assert choice.host_pattern == "*.bus.umich.edu"
    assert choice.subdomains is True


def test_a_www_address_has_no_second_www() -> None:
    choice = read_start_address("*.www.bus.umich.edu", "")
    assert choice is not None and choice.fallback_seed_url is None


def test_a_plain_address_has_no_start_choice() -> None:
    assert read_start_address("https://bus.umich.edu/", "") is None


@pytest.mark.parametrize(
    ("address", "start_at", "message"),
    [
        ("bus*.umich.edu", "", "Enter a site to start at that matches bus\\*.umich.edu"),
        ("bus*.umich.edu", "lsa.umich.edu", "does not match"),
        ("bus*.umich.edu", "bus*.umich.edu", "without \\*"),
        ("bus*.umich.edu", "business.umich.edu/programs", "Enter only the site name"),
        ("https://bus.umich.edu/", "bus.umich.edu", "only for an address with a wildcard"),
    ],
)
def test_start_at_problems_name_the_start_field(address: str, start_at: str, message: str) -> None:
    with pytest.raises(StartAddressError, match=message) as caught:
        read_start_address(address, start_at)
    assert caught.value.field == "start_at"


def test_start_at_keeps_the_patterns_scheme_and_path() -> None:
    choice = read_start_address("http://bus*.umich.edu:8080/programs", "business.umich.edu")
    assert choice is not None
    assert choice.seed_url == "http://business.umich.edu:8080/programs/"
    assert choice.fallback_seed_url is None
    assert choice.subdomains is False


def _resolver(known: set[str]):  # type: ignore[no-untyped-def]
    async def resolve(host: str) -> bool:
        return host in known

    return resolve


@pytest.mark.asyncio
async def test_settle_keeps_a_named_site_that_has_an_address() -> None:
    choice = read_start_address("*.bus.umich.edu", "")
    assert choice is not None
    settled = await settle_start(choice, resolve=_resolver({"bus.umich.edu"}))
    assert settled.seed_url == "https://bus.umich.edu/"


@pytest.mark.asyncio
async def test_settle_moves_to_www_when_only_it_has_an_address() -> None:
    choice = read_start_address("*.bus.umich.edu", "")
    assert choice is not None
    settled = await settle_start(choice, resolve=_resolver({"www.bus.umich.edu"}))
    assert settled.seed_url == "https://www.bus.umich.edu/"
    assert settled.host_pattern == "*.bus.umich.edu"


@pytest.mark.asyncio
async def test_settle_refuses_when_neither_has_an_address() -> None:
    choice = read_start_address("*.bus.umich.edu", "")
    assert choice is not None
    with pytest.raises(
        StartAddressError, match=r"Neither bus\.umich\.edu nor www\.bus\.umich\.edu"
    ):
        await settle_start(choice, resolve=_resolver(set()))


def test_with_start_turns_subdomains_on_for_star_dot_only() -> None:
    base = CrawlConfig(seed_url="https://placeholder.example.edu/")
    star = read_start_address("*.bus.umich.edu", "")
    config = with_start(base, star)
    assert config.seed_url == "https://bus.umich.edu/"
    assert config.host_pattern == "*.bus.umich.edu"
    assert config.allow_subdomains is True
    plain = with_start(base, read_start_address("bus*.umich.edu", "business.umich.edu"))
    assert plain.allow_subdomains is False
    assert with_start(base, None) is base


@pytest.mark.parametrize(
    "address",
    ["bus*.umich.edu", "*bus.umich.edu", "*.bus.umich.*", "bus[!1].umich.edu", "*.*.umich.edu"],
)
def test_the_start_example_matches_its_pattern(address: str) -> None:
    pattern = parse_address_pattern(address)
    assert pattern is not None
    assert host_matches(start_address._example(pattern), pattern.host_pattern)


# --------------------------------------------------------------------------
# The address check under the field (scope preview)
# --------------------------------------------------------------------------


def _no_error(_url: str) -> str | None:
    return None


def test_preview_of_a_star_dot_address() -> None:
    body = scope_preview("*.bus.umich.edu", whole_host=False, start_at="", validate=_no_error)
    assert body["error"] is None
    assert body["pattern"] == "*.bus.umich.edu"
    assert body["subdomains"] is True
    assert body["start_host"] == "bus.umich.edu"
    assert body["needs_start_at"] is False
    assert body["start_example"] is None


def test_preview_asks_for_a_start_and_checks_it() -> None:
    body = scope_preview("bus*.umich.edu", whole_host=False, start_at="", validate=_no_error)
    assert body["needs_start_at"] is True
    assert body["start_example"] == "busweb.umich.edu"
    assert body["start_at_error"] is None
    wrong = scope_preview(
        "bus*.umich.edu", whole_host=False, start_at="lsa.umich.edu", validate=_no_error
    )
    assert "does not match" in str(wrong["start_at_error"])


def test_preview_warns_about_any_ending_and_refuses_no_organization() -> None:
    ending = scope_preview("*.bus.umich.*", whole_host=False, start_at="", validate=_no_error)
    assert ending["any_ending"] is True
    refused = scope_preview("*.edu", whole_host=False, start_at="", validate=_no_error)
    assert "organization" in str(refused["error"])


def test_preview_of_a_plain_address_is_unchanged() -> None:
    body = scope_preview(
        "https://example.com/bicentennial", whole_host=False, start_at="", validate=_no_error
    )
    assert body["pattern"] is None
    assert body["path_prefix"] == "/bicentennial/"
    assert body["auto_slash_added"] is True


# --------------------------------------------------------------------------
# A report keeps its pattern
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("seed_url", "host_pattern", "address", "start_at"),
    [
        ("https://bus.umich.edu/", "*.bus.umich.edu", "https://*.bus.umich.edu/", ""),
        # The www. fallback still shows the address as typed.
        ("https://www.bus.umich.edu/x/", "*.bus.umich.edu", "https://*.bus.umich.edu/x/", ""),
        (
            "http://business.umich.edu:8080/",
            "bus*.umich.edu",
            "http://bus*.umich.edu:8080/",
            "http://business.umich.edu:8080/",
        ),
        ("https://bus.umich.edu/", None, "https://bus.umich.edu/", ""),
    ],
)
def test_stored_address_shows_the_address_as_typed(
    seed_url: str, host_pattern: str | None, address: str, start_at: str
) -> None:
    assert stored_address(seed_url, host_pattern) == (address, start_at)


def test_a_new_scan_records_its_pattern() -> None:
    config = CrawlConfig(seed_url="https://bus.umich.edu/", host_pattern="*.bus.umich.edu")
    assert json.loads(config_json_for_scan(config))["host_pattern"] == "*.bus.umich.edu"
    assert stored_host_pattern({}) is None
    assert stored_host_pattern({"host_pattern": ""}) is None


@pytest.mark.parametrize("bad", ["bus.umich.edu", "*.edu", "https://*.bus.umich.edu/"])
def test_crawl_config_refuses_a_bad_pattern(bad: str) -> None:
    with pytest.raises(ValueError):
        CrawlConfig(seed_url="https://bus.umich.edu/", host_pattern=bad)


def test_continuing_a_scan_keeps_its_pattern(tmp_db: sqlite3.Connection) -> None:
    seed = "https://business.umich.edu/"
    cur = tmp_db.execute(
        "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'interrupted', ?)",
        (seed, json.dumps({"host_pattern": "bus*.umich.edu"})),
    )
    scan_id = int(cur.lastrowid or 0)
    queue.enqueue(
        tmp_db,
        "fetch",
        {"scan_id": scan_id, "url": seed, "depth": 0},
        dedupe_key=f"{scan_id}:{seed}",
    )
    assert _ensure_scan(tmp_db, seed, CrawlConfig(seed_url=seed)) == scan_id
    row = tmp_db.execute("SELECT config_json FROM scans WHERE id = ?", (scan_id,)).fetchone()
    assert stored_host_pattern(json.loads(row["config_json"])) == "bus*.umich.edu"


# --------------------------------------------------------------------------
# A crawl follows the pattern (stand-in sites, no network)
# --------------------------------------------------------------------------

_HOSTS = (
    "bus.umich.edu",
    "bus1.umich.edu",
    "rossweb.bus.umich.edu",
    "mbus.umich.edu",
    "lsa.umich.edu",
)


def _sites(request: httpx.Request) -> httpx.Response:
    if request.url.path in ("/robots.txt", "/sitemap.xml"):
        return httpx.Response(404)
    links = "".join(f'<a href="https://{host}/">{host}</a>' for host in _HOSTS)
    return httpx.Response(
        200,
        headers={"content-type": "text/html; charset=utf-8"},
        text=f"<!doctype html><html lang=en><title>t</title><main>{links}</main></html>",
    )


def _crawl_config(**overrides: object) -> CrawlConfig:
    settings: dict[str, object] = {
        "max_pages": 10,
        "rps": 100.0,
        "workers": 1,
        "js_enabled": False,
        "js_eager": False,
        "axe_enabled": False,
        "alfa_enabled": False,
        "ocr_enabled": False,
        "vlm_enabled": False,
        "semantic_enabled": False,
        "keyboard_probe_enabled": False,
        "responsive_checks_enabled": False,
        "focus_checks_enabled": False,
        "visual_checks_enabled": False,
        "interaction_checks_enabled": False,
        "synthesize_enabled": False,
        "image_extraction_enabled": False,
        **overrides,
    }
    return CrawlConfig(**settings)  # type: ignore[arg-type]


async def _crawled_hosts(conn: sqlite3.Connection, config: CrawlConfig) -> set[str]:
    async with httpx.AsyncClient(transport=httpx.MockTransport(_sites)) as client:
        summary = await run_crawl(conn, config, http_client=client)
    rows = conn.execute(
        "SELECT url_normalized FROM pages WHERE scan_id = ?", (summary.scan_id,)
    ).fetchall()
    return {str(httpx.URL(row["url_normalized"]).host) for row in rows}


@pytest.mark.asyncio
async def test_a_crawl_visits_the_sites_a_star_pattern_names(tmp_db: sqlite3.Connection) -> None:
    start = read_start_address("*bus.umich.edu", "bus.umich.edu")
    config = with_start(_crawl_config(seed_url="https://placeholder.example.edu/"), start)
    assert await _crawled_hosts(tmp_db, config) == {
        "bus.umich.edu",
        "rossweb.bus.umich.edu",
        "mbus.umich.edu",
    }


@pytest.mark.asyncio
async def test_a_crawl_visits_the_sites_a_question_mark_names(tmp_db: sqlite3.Connection) -> None:
    start = read_start_address("bus?.umich.edu", "bus1.umich.edu")
    config = with_start(_crawl_config(seed_url="https://placeholder.example.edu/"), start)
    assert await _crawled_hosts(tmp_db, config) == {"bus1.umich.edu"}


# --------------------------------------------------------------------------
# A sign-in scan reads the same address
# --------------------------------------------------------------------------


def _sign_in(**fields: object):  # type: ignore[no-untyped-def]
    from audit.web.server import LocalLoginScanRequest

    return LocalLoginScanRequest(
        authorization_acknowledged=True, image_analysis_acknowledged=True, **fields
    )


def test_a_sign_in_scan_starts_where_the_pattern_says() -> None:
    request = _sign_in(seed_url="https://*.bus.umich.edu/")
    assert request.seed_url == "https://bus.umich.edu/"
    assert request.include_subdomain is True
    assert request.start_choice is not None
    assert request.start_choice.host_pattern == "*.bus.umich.edu"


def test_a_sign_in_pattern_keeps_the_sign_in_address_rules() -> None:
    # The start it names is checked like any sign-in address: https only.
    with pytest.raises(ValueError, match="must start with https://"):
        _sign_in(seed_url="http://*.bus.umich.edu/")
    with pytest.raises(ValueError, match="Enter a site to start at"):
        _sign_in(seed_url="https://bus*.umich.edu/")
    request = _sign_in(seed_url="https://bus*.umich.edu/", start_at="business.umich.edu")
    assert request.seed_url == "https://business.umich.edu/"
    assert request.include_subdomain is False
