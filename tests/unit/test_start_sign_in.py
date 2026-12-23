"""A start address's ``user:password@`` is kept in memory only (review M5).

Step 3a of docs/internal/command-line-and-agents-plan.md (2026-12-04): the
sign-in is taken out of the address when a scan's settings are made, is
never stored or logged, and is sent only to the start address's origin.
"""

from __future__ import annotations

import json
from dataclasses import replace

import httpx
import pytest

from audit.crawler import url_policy
from audit.crawler.orchestrator import CrawlConfig, _default_client, config_json_for_scan
from audit.crawler.search import SearchConfig
from audit.crawler.start_sign_in import (
    OriginBasicAuth,
    origin_of,
    split_start_address,
    strip_userinfo,
)
from audit.protected.egress import ScanAddressRule


@pytest.mark.parametrize(
    ("raw", "address", "username", "password", "origin"),
    [
        (
            "https://auditor:s3cret@example.test/docs/",
            "https://example.test/docs/",
            "auditor",
            "s3cret",
            "https://example.test",
        ),
        # Percent-encoded, as a browser would decode it before sending.
        (
            "http://me%40uni.edu:p%40ss@Example.TEST:8080/",
            "http://Example.TEST:8080/",
            "me@uni.edu",
            "p@ss",
            "http://example.test:8080",
        ),
        # A user name alone is still a sign-in.
        ("https://only@example.test/", "https://example.test/", "only", "", "https://example.test"),
    ],
)
def test_the_sign_in_is_split_off_the_address(
    raw: str, address: str, username: str, password: str, origin: str
) -> None:
    stripped, sign_in = split_start_address(raw)
    assert stripped == address
    assert sign_in is not None
    assert (sign_in.username, sign_in.password, sign_in.origin) == (username, password, origin)


def test_an_address_without_a_sign_in_is_unchanged() -> None:
    assert split_start_address("https://example.test/a@b") == ("https://example.test/a@b", None)


def test_the_password_never_shows_in_repr() -> None:
    config = CrawlConfig(seed_url="https://auditor:s3cret@example.test/")
    assert "s3cret" not in repr(config)
    assert "s3cret" not in repr(config.start_sign_in)


def test_the_default_port_is_left_out_of_the_origin() -> None:
    assert origin_of("https://example.test:443/x") == "https://example.test"
    assert origin_of("http://[::1]:8080/") == "http://[::1]:8080"


def test_normalize_drops_userinfo() -> None:
    assert url_policy.normalize("https://u:p@example.test/a") == "https://example.test/a"
    assert strip_userinfo("https://u:p@example.test/a") == "https://example.test/a"


def test_the_config_keeps_the_sign_in_beside_the_address() -> None:
    config = CrawlConfig(
        seed_url="https://auditor:s3cret@example.test/",
        start_url="https://auditor:s3cret@example.test/home",
        search=SearchConfig.model_validate(
            {
                "confirmed": True,
                "page_url": "https://auditor:s3cret@example.test/search",
                "fields": [{"target": "Search", "value": "help"}],
            }
        ),
    )
    assert config.seed_url == "https://example.test/"
    assert config.start_url == "https://example.test/home"
    assert config.search is not None
    assert config.search.page_url == "https://example.test/search"
    assert config.start_sign_in is not None
    # ``replace`` runs ``__post_init__`` again; the sign-in stays.
    assert replace(config, scan_id=7).start_sign_in == config.start_sign_in

    stored = config_json_for_scan(config)
    assert "s3cret" not in stored
    assert "auditor" not in stored
    assert json.loads(stored)["start_address_sign_in"] is True


def test_a_config_without_a_sign_in_says_so() -> None:
    stored = json.loads(config_json_for_scan(CrawlConfig(seed_url="https://example.test/")))
    assert stored["start_address_sign_in"] is False


async def test_the_crawl_client_sends_the_sign_in_to_its_origin_only() -> None:
    seen: dict[str, str | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen[str(request.url)] = request.headers.get("Authorization")
        return httpx.Response(200)

    config = CrawlConfig(seed_url="https://auditor:s3cret@example.test/")
    assert config.start_sign_in is not None
    auth = config.start_sign_in.httpx_auth()
    assert isinstance(auth, OriginBasicAuth)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), auth=auth) as client:
        await client.get("https://example.test/page")
        await client.get("https://cdn.example.test/logo.png")
        await client.get("http://example.test/page")
        await client.get("http://127.0.0.1:11434/api/tags")
    assert seen["https://example.test/page"] == "Basic YXVkaXRvcjpzM2NyZXQ="
    assert seen["https://cdn.example.test/logo.png"] is None
    assert seen["http://example.test/page"] is None
    assert seen["http://127.0.0.1:11434/api/tags"] is None


async def test_the_default_client_carries_the_auth() -> None:
    config = CrawlConfig(seed_url="https://auditor:s3cret@example.test/")
    client = _default_client(config, ScanAddressRule(config.seed_url))
    try:
        assert isinstance(client.auth, OriginBasicAuth)
    finally:
        await client.aclose()
