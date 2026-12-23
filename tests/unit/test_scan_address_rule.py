"""Which addresses a scan without a sign-in may load (review H3, step 3g)."""

from __future__ import annotations

import httpx
import pytest

from audit.crawler.fetcher import AddressRefusedError, FetchError, StaticFetcher
from audit.crawler.orchestrator import CrawlConfig, _default_client, model_http_client
from audit.linked_files.fetch import fetch_file
from audit.protected.egress import (
    REFUSED_LINK_LOCAL,
    REFUSED_PRIVATE,
    EgressViolation,
    ScanAddressRule,
)

_DNS: dict[str, tuple[str, ...]] = {
    "www.example.edu": ("8.8.8.8", "2001:4860:4860::8888"),
    "cdn.example.com": ("1.1.1.1",),
    "wiki.corp": ("10.1.2.3",),
    "styles.corp": ("192.168.7.7",),
    # A private IPv4 and a public IPv6 address, as intranet servers often have.
    "dual.corp": ("10.1.2.4", "2001:4860:4860::8844"),
    "printer.local": ("192.168.1.9", "fe80::1"),
    "metadata.corp": ("169.254.169.254",),
}


def _resolve(host: str) -> tuple[str, ...]:
    if host not in _DNS:
        raise EgressViolation("dns_resolution_failed")
    return _DNS[host]


def _rule(start: str) -> ScanAddressRule:
    return ScanAddressRule(start, resolver=_resolve)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.example.edu/about", None),
        ("https://cdn.example.com/a.css", None),
        ("https://8.8.4.4/", None),
        ("http://wiki.corp/", REFUSED_PRIVATE),
        ("http://WIKI.corp./", REFUSED_PRIVATE),
        ("http://dual.corp/", REFUSED_PRIVATE),
        ("http://127.0.0.1:8765/api/scans", REFUSED_PRIVATE),
        ("http://[::1]/", REFUSED_PRIVATE),
        ("http://[::ffff:10.0.0.1]/", REFUSED_PRIVATE),
        ("http://localhost:11434/", REFUSED_PRIVATE),
        # Chromium sends any .localhost name to this computer without DNS.
        ("http://app.localhost/", REFUSED_PRIVATE),
        ("ws://192.168.0.1/", REFUSED_PRIVATE),
        ("http://169.254.169.254/latest/meta-data/", REFUSED_LINK_LOCAL),
        ("http://[::ffff:169.254.169.254]/", REFUSED_LINK_LOCAL),
        ("http://metadata.corp/", REFUSED_LINK_LOCAL),
        # Nothing to connect to, or a host only a proxy can look up.
        ("about:blank", None),
        ("data:text/html,hi", None),
        ("http://only-the-proxy-knows.example/", None),
    ],
)
async def test_a_public_start_loads_only_public_addresses(url: str, expected: str | None) -> None:
    assert await _rule("https://www.example.edu/").refusal(url) == expected


@pytest.mark.parametrize("start", ["http://wiki.corp/", "http://dual.corp/", "http://10.0.0.5/"])
async def test_a_private_start_loads_private_addresses_but_not_link_local(start: str) -> None:
    rule = _rule(start)
    for url in (
        start,
        "http://styles.corp/site.css",
        "http://printer.local/",
        "http://127.0.0.1/",
        "https://cdn.example.com/a.css",
    ):
        assert await rule.refusal(url) is None, url
    for url in ("http://169.254.169.254/", "http://metadata.corp/", "http://[fe80::1]/"):
        assert await rule.refusal(url) == REFUSED_LINK_LOCAL, url


async def test_a_public_start_stays_public_when_its_dns_answer_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from audit.protected import egress

    monkeypatch.setattr(egress, "_LOOKUP_KEPT_S", 0.0)
    answers = {"start.example": ("8.8.8.8",)}
    rule = ScanAddressRule("http://start.example/", resolver=lambda host: answers[host])
    assert await rule.refusal("http://10.0.0.1/") == REFUSED_PRIVATE
    answers["start.example"] = ("10.0.0.1",)
    assert await rule.refusal("http://start.example/") == REFUSED_PRIVATE


async def test_a_host_is_looked_up_once_for_a_burst_of_requests() -> None:
    asked: list[str] = []

    def resolve(host: str) -> tuple[str, ...]:
        asked.append(host)
        return _resolve(host)

    rule = ScanAddressRule("https://www.example.edu/", resolver=resolve)
    for path in "abc":
        await rule.refusal(f"https://cdn.example.com/{path}")
    assert asked == ["cdn.example.com"]


def _redirecting_client(rule: ScanAddressRule, asked: list[str]) -> httpx.AsyncClient:
    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        if request.url.path == "/moved":
            return httpx.Response(302, headers={"location": "http://wiki.corp/secret"})
        return httpx.Response(200, text="SECRET" if request.url.host == "wiki.corp" else "ok")

    return httpx.AsyncClient(
        transport=httpx.MockTransport(answer), event_hooks={"request": [rule.check_request]}
    )


async def test_the_crawl_client_checks_every_redirect() -> None:
    asked: list[str] = []
    async with _redirecting_client(_rule("https://www.example.edu/"), asked) as client:
        with pytest.raises(AddressRefusedError):
            await client.get("https://www.example.edu/moved", follow_redirects=True)
        with pytest.raises(FetchError, match="private network"):
            await StaticFetcher(client).fetch("https://www.example.edu/moved")
        fetched = await fetch_file(client, "https://www.example.edu/moved")
    assert fetched.outcome == "blocked"
    assert set(asked) == {"https://www.example.edu/moved"}


async def test_the_scan_client_has_the_rule_and_the_ai_client_does_not() -> None:
    """The AI service is on this computer, which a public scan may not load."""
    config = CrawlConfig(seed_url="https://www.example.edu/")
    rule = _rule(config.seed_url)
    crawl, model = _default_client(config, rule), model_http_client(config)
    try:
        assert crawl.event_hooks["request"] == [rule.check_request]
        assert model.event_hooks["request"] == []
        with pytest.raises(AddressRefusedError):
            await crawl.get("http://127.0.0.1:1/")
    finally:
        await crawl.aclose()
        await model.aclose()
