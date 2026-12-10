"""Which hosts "Follow links to subdomains" reaches.

Since 2026-12-10 the switch follows the start host and the hosts under it,
the way a ``*.bus.umich.edu`` wildcard matches whole name parts. A report
stored before then followed every host in the registrable domain
(``*.umich.edu``) and keeps that rule when it is continued or inspected.
"""

from __future__ import annotations

import json
import sqlite3

import httpx
import pytest

from audit.crawler.orchestrator import (
    CrawlConfig,
    _ensure_scan,
    config_json_for_scan,
    run_crawl,
)
from audit.crawler.url_policy import build_scope, is_in_scope, stored_subdomain_rule
from audit.db import queue
from audit.web.page_inspector import InspectionUnavailableError, _assert_in_scope

SEED = "https://www.bus.umich.edu/"


@pytest.mark.parametrize(
    "url",
    [
        "https://bus.umich.edu/",
        "https://www.bus.umich.edu/programs/",
        "https://rossweb.bus.umich.edu/",
        "https://a.b.bus.umich.edu/x",
    ],
)
def test_start_host_rule_follows_hosts_under_the_start_host(url: str) -> None:
    scope = build_scope(SEED)
    assert is_in_scope(url, scope, allow_subdomains=True)


@pytest.mark.parametrize(
    "url",
    [
        # Ends in the text "bus.umich.edu", but is not under it.
        "https://mbus.umich.edu/",
        "https://lsa.umich.edu/",
        "https://umich.edu/",
        "https://www.umich.edu/",
        "https://bus.umich.edu.example.com/",
    ],
)
def test_start_host_rule_stays_out_of_the_rest_of_the_domain(url: str) -> None:
    scope = build_scope(SEED)
    assert not is_in_scope(url, scope, allow_subdomains=True)


def test_start_host_rule_from_an_apex_seed_follows_the_whole_domain() -> None:
    scope = build_scope("https://umich.edu/")
    assert is_in_scope("https://lsa.umich.edu/", scope, allow_subdomains=True)


def test_subdomains_off_keeps_the_start_host_only() -> None:
    scope = build_scope(SEED)
    assert is_in_scope("https://bus.umich.edu/", scope)
    assert not is_in_scope("https://rossweb.bus.umich.edu/", scope)


def test_legacy_rule_follows_the_whole_registrable_domain() -> None:
    scope = build_scope(SEED, subdomain_rule="registrable_domain")
    assert is_in_scope("https://lsa.umich.edu/", scope, allow_subdomains=True)
    assert is_in_scope("https://mbus.umich.edu/", scope, allow_subdomains=True)
    assert not is_in_scope("https://example.edu/", scope, allow_subdomains=True)


def test_path_prefix_still_applies_on_every_host() -> None:
    scope = build_scope("https://www.bus.umich.edu/programs/")
    assert is_in_scope("https://rossweb.bus.umich.edu/programs/mba", scope, allow_subdomains=True)
    assert not is_in_scope("https://rossweb.bus.umich.edu/news/", scope, allow_subdomains=True)


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ({}, "registrable_domain"),
        ({"allow_subdomains": True}, "registrable_domain"),
        ({"subdomain_rule": "start_host"}, "start_host"),
        ({"subdomain_rule": "registrable_domain"}, "registrable_domain"),
        ({"subdomain_rule": "anything"}, "registrable_domain"),
        (None, "registrable_domain"),
        ([], "registrable_domain"),
    ],
)
def test_stored_subdomain_rule(stored: object, expected: str) -> None:
    assert stored_subdomain_rule(stored) == expected


def test_a_new_scan_records_the_start_host_rule() -> None:
    stored = json.loads(config_json_for_scan(CrawlConfig(seed_url=SEED, allow_subdomains=True)))
    assert stored["subdomain_rule"] == "start_host"


def test_crawl_config_rejects_an_unknown_rule() -> None:
    with pytest.raises(ValueError, match="subdomain_rule"):
        CrawlConfig(seed_url=SEED, subdomain_rule="wildcard")  # type: ignore[arg-type]


def _interrupted_scan(conn: sqlite3.Connection, config_json: str) -> int:
    cur = conn.execute(
        "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'interrupted', ?)",
        (SEED, config_json),
    )
    scan_id = int(cur.lastrowid or 0)
    queue.enqueue(
        conn,
        "fetch",
        {"scan_id": scan_id, "url": SEED, "depth": 0},
        dedupe_key=f"{scan_id}:{SEED}",
    )
    return scan_id


def _stored_rule(conn: sqlite3.Connection, scan_id: int) -> str:
    row = conn.execute("SELECT config_json FROM scans WHERE id = ?", (scan_id,)).fetchone()
    return stored_subdomain_rule(json.loads(row["config_json"]))


def test_continuing_an_old_scan_keeps_the_whole_domain(tmp_db: sqlite3.Connection) -> None:
    old = _interrupted_scan(tmp_db, '{"allow_subdomains": true}')
    config = CrawlConfig(seed_url=SEED, allow_subdomains=True)
    assert _ensure_scan(tmp_db, SEED, config) == old
    assert _stored_rule(tmp_db, old) == "registrable_domain"


def test_an_owned_old_row_keeps_the_whole_domain(tmp_db: sqlite3.Connection) -> None:
    cur = tmp_db.execute(
        "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'interrupted', '{}')",
        (SEED,),
    )
    scan_id = int(cur.lastrowid or 0)
    _ensure_scan(tmp_db, SEED, CrawlConfig(seed_url=SEED, scan_id=scan_id))
    assert _stored_rule(tmp_db, scan_id) == "registrable_domain"


def test_a_new_scan_row_keeps_the_start_host_rule(tmp_db: sqlite3.Connection) -> None:
    scan_id = _ensure_scan(tmp_db, SEED, CrawlConfig(seed_url=SEED, allow_subdomains=True))
    assert _stored_rule(tmp_db, scan_id) == "start_host"


def test_inspector_uses_the_reports_rule() -> None:
    target = "https://lsa.umich.edu/page"
    _assert_in_scope(target, SEED, True, "registrable_domain")
    with pytest.raises(InspectionUnavailableError, match="outside this scan's recorded scope"):
        _assert_in_scope(target, SEED, True, "start_host")


# --------------------------------------------------------------------------
# A crawl follows the rule (stand-in sites, no network)
# --------------------------------------------------------------------------

_HOSTS = (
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


def _crawl_config() -> CrawlConfig:
    return CrawlConfig(
        seed_url=SEED,
        allow_subdomains=True,
        max_pages=10,
        rps=100.0,
        workers=1,
        js_enabled=False,
        js_eager=False,
        axe_enabled=False,
        alfa_enabled=False,
        ocr_enabled=False,
        vlm_enabled=False,
        semantic_enabled=False,
        keyboard_probe_enabled=False,
        responsive_checks_enabled=False,
        focus_checks_enabled=False,
        visual_checks_enabled=False,
        interaction_checks_enabled=False,
        synthesize_enabled=False,
        image_extraction_enabled=False,
    )


async def _crawled_hosts(conn: sqlite3.Connection) -> set[str]:
    async with httpx.AsyncClient(transport=httpx.MockTransport(_sites)) as client:
        summary = await run_crawl(conn, _crawl_config(), http_client=client)
    rows = conn.execute(
        "SELECT url_normalized FROM pages WHERE scan_id = ?", (summary.scan_id,)
    ).fetchall()
    return {str(httpx.URL(row["url_normalized"]).host) for row in rows}


@pytest.mark.asyncio
async def test_a_new_crawl_stays_under_the_start_host(tmp_db: sqlite3.Connection) -> None:
    assert await _crawled_hosts(tmp_db) == {"www.bus.umich.edu", "rossweb.bus.umich.edu"}


@pytest.mark.asyncio
async def test_a_continued_old_crawl_follows_the_whole_domain(
    tmp_db: sqlite3.Connection,
) -> None:
    _interrupted_scan(tmp_db, '{"allow_subdomains": true}')
    assert await _crawled_hosts(tmp_db) == {
        "www.bus.umich.edu",
        "rossweb.bus.umich.edu",
        "mbus.umich.edu",
        "lsa.umich.edu",
    }
