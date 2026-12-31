"""The scan browser keeps a public site's pages off the private network (H3).

Two servers on this computer. Chromium is told that one of them is on the
public internet (``--ip-address-space-overrides``), and it and the address
rule are given the name ``public.test`` for it. Every request that reaches the
other, private, server is counted.
"""

from __future__ import annotations

import base64
import http.server
import threading
from collections.abc import Iterator

import pytest
from playwright.async_api import async_playwright

from audit.crawler import scan_browser
from audit.crawler.fetcher import FetchError
from audit.crawler.js_fetcher import JsFetcher
from audit.crawler.load_problems import could_not_be_asked
from audit.protected.egress import ScanAddressRule, SignedInScanPolicy

_AUTH = "Basic " + base64.b64encode(b"user:pass").decode()


class _Site:
    """A server that answers from ``pages`` and remembers what was asked."""

    def __init__(self) -> None:
        self.pages: dict[str, str] = {}
        self.redirects: dict[str, str] = {}
        #: Paths answered with this status and no content.
        self.empty: dict[str, int] = {}
        self.needs_password = False
        self.hits: list[str] = []
        site = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                self.do_GET()

            def do_GET(self) -> None:
                site.hits.append(self.path)
                if site.needs_password and self.headers.get("Authorization") != _AUTH:
                    self.send_response(401)
                    self.send_header("WWW-Authenticate", 'Basic realm="x"')
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if self.path in site.empty:
                    self.send_response(site.empty[self.path])
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if self.path in site.redirects:
                    self.send_response(302)
                    self.send_header("Location", site.redirects[self.path])
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                css = self.path.endswith(".css")
                body = "h1 { color: rgb(1, 2, 3) }" if css else site.pages.get(self.path, "SECRET")
                self.send_response(200)
                self.send_header("Content-Type", "text/css" if css else "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body.encode())

            def log_message(self, format: str, *args: object) -> None:
                return

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def sites(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[_Site, _Site]]:
    public, private = _Site(), _Site()
    monkeypatch.setattr(
        scan_browser,
        "SCAN_BROWSER_ARGS",
        (
            *scan_browser.SCAN_BROWSER_ARGS,
            f"--ip-address-space-overrides=127.0.0.1:{public.port}=public",
            "--host-resolver-rules=MAP public.test 127.0.0.1",
        ),
    )
    try:
        yield public, private
    finally:
        public.close()
        private.close()


def _public_fetcher(public: _Site) -> tuple[JsFetcher, str]:
    start = f"http://public.test:{public.port}"
    rule = ScanAddressRule(start, resolver=lambda _host: ("8.8.8.8",))
    return JsFetcher(user_agent="test", address_rule=rule, idle_timeout_ms=1000), start


async def test_a_public_page_loads_nothing_private(sites: tuple[_Site, _Site]) -> None:
    public, private = sites
    public.pages["/"] = (
        f"<link rel=stylesheet href='{private.url}/style.css'><h1>Public</h1>"
        f"<img src='{private.url}/picture'><iframe src='{private.url}/frame'></iframe>"
        f"<script>fetch('{private.url}/fetch', {{mode: 'no-cors'}}).catch(() => 0);"
        f"new WebSocket('ws://127.0.0.1:{private.port}/socket')</script>"
    )
    fetcher, start = _public_fetcher(public)
    async with fetcher:
        result = await fetcher.fetch(f"{start}/")
    assert result.status_code == 200
    # The stylesheet too, which the saved copy downloads again by itself.
    assert private.hits == []


async def test_a_public_page_cannot_lead_to_a_private_one(sites: tuple[_Site, _Site]) -> None:
    public, private = sites
    public.redirects["/moved"] = f"{private.url}/redirected"
    public.pages["/jump"] = (
        f"<h1>Stays here</h1><script>addEventListener('load', () => "
        f"setTimeout(() => {{ location = '{private.url}/jumped' }}, 50))</script>"
    )
    fetcher, start = _public_fetcher(public)
    async with fetcher:
        with pytest.raises(FetchError, match="private network"):
            await fetcher.fetch(f"{start}/moved")
        stayed = await fetcher.fetch(f"{start}/jump")
    assert b"Stays here" in stayed.body
    assert stayed.url == f"{start}/jump"
    assert private.hits == []


async def test_a_private_start_loads_its_styles_from_another_private_server(
    sites: tuple[_Site, _Site],
) -> None:
    _, private = sites
    intranet = _Site()
    try:
        intranet.pages["/"] = (
            f"<link rel=stylesheet href='{private.url}/style.css'><h1>Intranet</h1>"
        )
        intranet.redirects["/cloud"] = "http://169.254.169.254/latest/meta-data/"
        async with JsFetcher(
            user_agent="test",
            address_rule=ScanAddressRule(intranet.url),
            idle_timeout_ms=1000,
        ) as fetcher:
            result = await fetcher.fetch(f"{intranet.url}/")
            with pytest.raises(FetchError, match="link-local"):
                await fetcher.fetch(f"{intranet.url}/cloud")
    finally:
        intranet.close()
    assert result.status_code == 200
    assert "/style.css" in private.hits


async def test_a_signed_in_tab_is_never_sent_on_to_sign_out(sites: tuple[_Site, _Site]) -> None:
    """Not by a link's answer, nor by the answer to what a page asks for.
    Playwright shows no route for where an answer sends the browser on."""
    _, site = sites
    site.redirects |= {"/bye": "/hop", "/hop": "/users/sign_out"}
    site.pages["/"] = (
        "<h1>Class</h1><script>fetch('/bye'); navigator.sendBeacon('/bye')</script>"
        "<iframe src='/bye'></iframe><img src='/bye'>"
    )
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        context = await browser.new_context(service_workers="block")
        tab = await context.new_page()
        for tabs in ((tab,), ()):  # a tab of the sign-in's own, and one for each page
            async with JsFetcher(
                user_agent="test",
                shared_context=context,
                shared_pages=tabs,
                private_context=True,
                address_rule=SignedInScanPolicy(),
                idle_timeout_ms=1000,
            ) as fetcher:
                page = await fetcher.fetch(f"{site.url}/")
                with pytest.raises(FetchError) as refused:
                    await fetcher.fetch(f"{site.url}/bye")
                assert could_not_be_asked(refused.value)  # so it is not tried again
            assert b"Class" in page.body
        await browser.close()
    assert site.hits.count("/hop") == 10  # the way there was really taken
    assert "/users/sign_out" not in site.hits


@pytest.mark.parametrize("asks", ["fetch('/bye', {mode: 'no-cors'})", "location = '/bye'"])
async def test_nor_is_another_companys_page_inside_it(
    sites: tuple[_Site, _Site], asks: str
) -> None:
    """Chromium runs a frame from another site apart from the page around it."""
    site, _ = sites
    tool = f"http://public.test:{site.port}"  # the same server under another name
    site.redirects |= {"/bye": f"{site.url}/hop", "/hop": "/users/sign_out"}
    site.pages["/"] = f"<h1>Class</h1><iframe src='{tool}/first'></iframe>"
    async with async_playwright() as playwright:
        browser = await scan_browser.launch_scan_browser(playwright)
        page = await (await browser.new_context(service_workers="block")).new_page()
        checked: list[str] = []

        class Rule(SignedInScanPolicy):
            async def refusal(self, url: str) -> str | None:
                checked.append(url)
                return await super().refusal(url)

        await scan_browser.guard_page(page, Rule())
        for _ in range(3):  # A tab loads one page after another.
            await page.goto(f"{site.url}/")
        # The frame's next page is in the same process, and then in a new one.
        for address in (f"{tool}/second", f"{tool}/2", "about:blank", f"{tool}/third"):
            await page.frames[1].goto(address)
            await page.wait_for_timeout(200)
        checked.clear()
        await page.frames[1].evaluate("() => fetch('/once')")
        await page.evaluate("() => fetch('/once')")
        assert sorted(checked) == [f"{site.url}/once", f"{tool}/once"]
        await page.frames[1].evaluate(f"() => {{ {asks} }}")
        await page.wait_for_timeout(700)
        await browser.close()
    assert site.hits.count("/hop") == 1
    assert "/users/sign_out" not in site.hits


@pytest.mark.parametrize(("password", "status"), [("pass", 200), ("wrong", 401)])
async def test_a_start_address_password_still_signs_in(
    sites: tuple[_Site, _Site], password: str, status: int
) -> None:
    """The guard holds the document request, so it must answer the site's
    password prompt: Playwright is not told about it (found 2026-12-07)."""
    _, private = sites
    private.needs_password = True
    private.pages["/"] = "<h1>Signed in</h1>"
    async with JsFetcher(
        user_agent="test",
        address_rule=ScanAddressRule(private.url),
        http_credentials={"username": "user", "password": password, "origin": private.url},
        idle_timeout_ms=1000,
    ) as fetcher:
        result = await fetcher.fetch(f"{private.url}/")
    assert result.status_code == status


@pytest.mark.parametrize("status", [404, 500])
async def test_an_error_answer_with_no_content_keeps_its_status(
    sites: tuple[_Site, _Site], status: int
) -> None:
    """The full Chromium shows its own error page then, and Playwright says
    the load failed (found 2026-12-16). The browser's page is not the site's."""
    _, private = sites
    private.redirects["/old"] = "/gone"
    private.empty["/gone"] = status
    async with JsFetcher(
        user_agent="test", address_rule=ScanAddressRule(private.url), idle_timeout_ms=1000
    ) as fetcher:
        direct = await fetcher.fetch(f"{private.url}/gone#/route")
        redirected = await fetcher.fetch(f"{private.url}/old")
    assert (direct.status_code, direct.body) == (status, b"")
    assert direct.url == f"{private.url}/gone#/route"
    assert (redirected.status_code, redirected.url) == (status, f"{private.url}/gone")


async def test_a_site_that_does_not_answer_is_still_a_failed_load(
    sites: tuple[_Site, _Site],
) -> None:
    _, private = sites
    private.close()
    async with JsFetcher(
        user_agent="test", address_rule=ScanAddressRule(private.url), idle_timeout_ms=1000
    ) as fetcher:
        with pytest.raises(FetchError):
            await fetcher.fetch(f"{private.url}/")
