"""One address no request can be made to costs its scan nothing else.

Until 2026-12-24 a link with a control character in it, or one that redirects
to ``mailto:``, was asked for three times, counted as three pages that could
not be loaded, and was itself in no list. A link to a host whose name cannot
be written also lost the links after it on its page, and a sitemap address
that cannot be read lost every other sitemap.
"""

from __future__ import annotations

import sqlite3
from urllib.parse import urljoin

import httpx
import pytest

from audit.crawler.fetcher import FetchError, StaticFetcher
from audit.crawler.orchestrator import CrawlConfig, CrawlSummary, run_crawl
from audit.linked_files.fetch import fetch_file
from audit.protected.egress import ScanAddressRule

# A name of this computer (RFC 6761), so the crawl looks nothing up.
SITE = "http://site.localhost/"
HTML = "text/html"
XML = "application/xml"
SITEMAPS = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'


def _page(links: str = "") -> tuple[str, str]:
    return HTML, f"<!doctype html><html lang=en><title>t</title><main>{links}</main></html>"


async def _crawl(
    conn: sqlite3.Connection, answers: dict[str, tuple[str, str]], *, read_sitemaps: bool
) -> tuple[CrawlSummary, list[str]]:
    """Scan a site that answers ``answers``: the summary, and each path asked for.

    A path not in it is not found, and ``/mail`` leads to an email address.
    """
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        asked.append(path)
        if path.startswith("/mail"):
            return httpx.Response(302, headers={"location": "mailto:help@site.localhost"})
        if path not in answers:
            return httpx.Response(404)
        kind, text = answers[path]
        return httpx.Response(200, headers={"content-type": kind}, text=text)

    config = CrawlConfig(
        seed_url=SITE,
        allow_subdomains=True,
        read_sitemaps=read_sitemaps,
        max_pages=10,
        rps=1000.0,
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
    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
        summary = await run_crawl(conn, config, http_client=client)
    return summary, asked


def _pages(conn: sqlite3.Connection) -> dict[str, int | None]:
    rows = conn.execute("SELECT url_normalized, status_code FROM pages")
    return {row["url_normalized"]: row["status_code"] for row in rows}


@pytest.mark.parametrize(
    "link",
    [
        pytest.param("/a\x01b", id="control-character"),
        pytest.param("/mail", id="redirect-to-mailto"),
        pytest.param("http://xn--a.site.localhost/x", id="host-that-cannot-be-written"),
    ],
)
async def test_the_scan_lists_that_link_and_keeps_the_rest(
    tmp_db: sqlite3.Connection, link: str
) -> None:
    first = _page(
        f'<a href="{link}">Odd</a><a href="{link}.pdf">Odd file</a><a href="/after">After</a>'
    )
    summary, asked = await _crawl(tmp_db, {"/": first, "/after": _page()}, read_sitemaps=False)

    odd = urljoin(SITE, link)
    assert _pages(tmp_db) == {SITE: 200, odd: None, SITE + "after": 200}
    assert summary.errors == 1
    # Not tried again after a wait, which held the whole scan (2026-12-25).
    tries = tmp_db.execute("SELECT max(attempts) FROM jobs").fetchone()[0]
    assert tries == 1
    assert asked.count("/") == 1  # the page that has the link is loaded once
    files = tmp_db.execute("SELECT url, status, reason FROM linked_files").fetchall()
    assert [tuple(row) for row in files] == [(odd + ".pdf", "could_not_check", "broken_link")]


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param("https://[your-domain]/sitemap.xml", id="template-left-in"),
        pytest.param("http://site.localhost:port/sitemap.xml", id="port-is-a-word"),
    ],
)
async def test_the_scan_reads_the_other_sitemaps(tmp_db: sqlite3.Connection, bad: str) -> None:
    index = f"<sitemap><loc>{bad}</loc></sitemap><sitemap><loc>{SITE}pages.xml</loc></sitemap>"
    answers = {
        "/": _page(),
        "/robots.txt": ("text/plain", f"Sitemap: {bad}\nSitemap: {SITE}index.xml\n"),
        "/index.xml": (XML, f"<sitemapindex {SITEMAPS}>{index}</sitemapindex>"),
        "/pages.xml": (XML, f"<urlset {SITEMAPS}><url><loc>{SITE}listed</loc></url></urlset>"),
        "/listed": _page(),
    }
    summary, _asked = await _crawl(tmp_db, answers, read_sitemaps=True)

    assert _pages(tmp_db) == {SITE: 200, SITE + "listed": 200}
    assert summary.errors == 0


@pytest.mark.parametrize(
    "location",
    [
        "mailto:help@site.localhost",  # httpx.InvalidURL
        "http://xn--a.site.localhost/",  # idna's error, a ValueError
        "http://127.0.0.1:99999/",  # refused by the rule: httpx raises a group
    ],
)
async def test_a_redirect_nothing_can_follow_is_a_failed_load(location: str) -> None:
    class Redirect(httpx.AsyncHTTPTransport):
        """Answers for ``SITE``; the real transport is given every other address."""

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if str(request.url).startswith(SITE):
                return httpx.Response(302, headers={"location": location}, request=request)
            return await super().handle_async_request(request)

    # As the scan's own client: it asks the rule about every redirect.
    check = ScanAddressRule(SITE).check_request
    async with httpx.AsyncClient(transport=Redirect(), event_hooks={"request": [check]}) as client:
        with pytest.raises(FetchError):
            await StaticFetcher(client).fetch(SITE)
        assert (await fetch_file(client, SITE + "a.pdf")).outcome == "broken_link"
