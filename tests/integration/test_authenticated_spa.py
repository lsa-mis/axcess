"""Real-browser route traversal after a synthetic local sign-in handoff."""

from __future__ import annotations

import asyncio
import gzip
import json
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from playwright.async_api import Browser, BrowserContext, Playwright, Route, async_playwright

from audit.crawler import connection
from audit.crawler.js_fetcher import JsFetcher
from audit.crawler.orchestrator import CrawlConfig, PageChecks, run_crawl
from audit.crawler.search import SearchConfig, SearchField, SearchTarget
from audit.db import repo
from audit.protected.companion import _ProtectedBrowserCrawler
from audit.protected.egress import ProtectedEgressPolicy
from audit.protected.session import ManualAuthenticationSession, ManualAuthState, _KeptSignIn

pytestmark = pytest.mark.integration


async def test_headless_handoff_restores_storage_without_replaying_old_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Transfer real cookies, localStorage, IndexedDB and frame sessionStorage."""
    origin = "https://app.example.test"
    frame_origin = "https://frame.example.test"

    async def serve(route: Route) -> None:
        body = "<h1>Protected application</h1>"
        if route.request.url.startswith(origin):
            body += f'<iframe src="{frame_origin}/"></iframe>'
        await route.fulfill(status=200, content_type="text/html", body=body)

    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        context = await browser.new_context()
        await context.route("**/*", serve)
        await context.add_cookies(
            [
                {
                    "name": "session",
                    "value": "cookie-token",
                    "domain": "app.example.test",
                    "path": "/",
                    "httpOnly": True,
                    "secure": True,
                    "sameSite": "Lax",
                }
            ]
        )
        page = await context.new_page()
        await page.goto(origin + "/dashboard")
        await page.evaluate("""async () => {
            localStorage.setItem('token', 'local-token');
            sessionStorage.setItem('token', 'tab-token');
            await new Promise((resolve, reject) => {
                const request = indexedDB.open('auth', 1);
                request.onupgradeneeded = () => request.result.createObjectStore('tokens');
                request.onerror = () => reject(request.error);
                request.onsuccess = () => {
                    const db = request.result;
                    const tx = db.transaction('tokens', 'readwrite');
                    tx.objectStore('tokens').put('idb-token', 'token');
                    tx.oncomplete = () => { db.close(); resolve(); };
                    tx.onerror = () => reject(tx.error);
                };
            });
        }""")
        await page.frames[1].evaluate("sessionStorage.setItem('token', 'frame-token')")
        session = ManualAuthenticationSession(
            seed_url=origin,
            approved_target_origins=(origin,),
            resolver=lambda _: ("8.8.8.8",),
        )
        session._context = context
        session._playwright = pw
        session._page = page
        session._auth_pages = [page]
        session._state = ManualAuthState.AWAITING_MANUAL_AUTHENTICATION
        monkeypatch.setattr(session._route_guard, "handle_route", serve)
        try:
            landed = session.enter_scan_mode()
            pages = await session.switch_to_headless(4)
            # One signed-in tab per worker since d147cee: each tab after the
            # first holds a copy of the sign-in.
            assert len(pages) == 4
            assert page.is_closed()
            scan_page = pages[0]
            await scan_page.goto(landed)
            assert await scan_page.evaluate("localStorage.getItem('token')") == "local-token"
            assert await scan_page.evaluate("sessionStorage.getItem('token')") == "tab-token"
            assert (
                await scan_page.frames[1].evaluate("sessionStorage.getItem('token')")
                == "frame-token"
            )
            cookies = await session.context.cookies(origin)
            assert any(
                c["name"] == "session" and c["value"] == "cookie-token" and c["httpOnly"]
                for c in cookies
            )
            stored_value = await scan_page.evaluate("""() => new Promise((resolve, reject) => {
                const request = indexedDB.open('auth');
                request.onsuccess = () => {
                    const db = request.result;
                    const read = db.transaction('tokens').objectStore('tokens').get('token');
                    read.onsuccess = () => { db.close(); resolve(read.result); };
                    read.onerror = () => reject(read.error);
                };
                request.onerror = () => reject(request.error);
            })""")
            assert stored_value == "idb-token"
            await scan_page.evaluate("sessionStorage.setItem('token', 'rotated')")
            await scan_page.reload()
            assert await scan_page.evaluate("sessionStorage.getItem('token')") == "rotated"
            await scan_page.evaluate("sessionStorage.clear()")
            await scan_page.reload()
            assert await scan_page.evaluate("sessionStorage.getItem('token')") is None
            await scan_page.goto("https://other.example.test/")
            assert await scan_page.evaluate("sessionStorage.length") == 0
        finally:
            await session.close()
            await browser.close()


_APP = """<!doctype html><html lang="en"><title>Fixture sign in</title>
<style>main { color: rgb(1, 2, 3); }</style><body>
<main></main><script>
const added = document.createElement('style');
document.head.appendChild(added);
added.sheet.insertRule('main { outline-color: rgb(4, 5, 6); }');
const prefix = 'ROUTER_PREFIX';
const tabSession = TAB_SESSION;
const signedIn = () => tabSession ? sessionStorage.getItem('fixture') === 'yes'
    : document.cookie.includes('fixture=yes');
function render() {
  if (!signedIn()) {
    document.querySelector('main').innerHTML = '<button>Sign in</button>';
    document.querySelector('button').onclick = () => {
      if (tabSession) sessionStorage.setItem('fixture', 'yes');
      else document.cookie = 'fixture=yes; path=/';
      history.replaceState(null, '', prefix + '/dashboard');
      render();
    };
    return;
  }
  const route = prefix ? location.hash.slice(prefix.length) : location.pathname;
  document.title = route;
  const next = route === '/dashboard' ? '/projects' :
      route === '/projects' ? '/projects/detail' : null;
  document.querySelector('main').innerHTML = '<h1>' + route + '</h1>' +
      (next ? '<a href="' + prefix + next + '">Next page</a>' : '') +
      '<button id="expand" aria-expanded="false">Show options</button><div id="options"></div>' +
      '<iframe title="Embedded note" srcdoc="<p>Embedded note</p>"></iframe>';
  document.querySelector('#expand').onclick = () => {
    document.querySelector('#expand').setAttribute('aria-expanded', 'true');
    document.querySelector('#options').innerHTML = '<input id="unlabelled">';
  };
}
window.addEventListener('hashchange', () => setTimeout(render, 75));
setTimeout(render, 75);
</script></body></html>"""


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["#", "#!", ""])
@pytest.mark.parametrize("tab_session", [False, True])
async def test_login_traverses_nested_spa_routes_with_session_intact(
    tmp_db: sqlite3.Connection,
    prefix: str,
    tab_session: bool,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    origin = "https://app.example.test"
    blob_dir = tmp_path / "blobs"
    monkeypatch.setenv("AUDIT_BLOB_DIR", str(blob_dir))
    html = _APP.replace("ROUTER_PREFIX", prefix).replace("TAB_SESSION", str(tab_session).lower())

    async def serve(route: Route) -> None:
        await route.fulfill(status=200, content_type="text/html", body=html)

    # Route all target responses locally, including the newly launched browser.
    # No network listener or real identity provider is needed for this test.
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        context = await browser.new_context()
        await context.route(f"{origin}/**", serve)
        page = await context.new_page()
        await page.goto(origin)
        await page.get_by_role("button", name="Sign in").click()
        # Inject only this test's browser into the production handoff. All
        # target requests are fulfilled above, with no real identity provider.
        session = ManualAuthenticationSession(
            seed_url=origin,
            approved_target_origins=(origin,),
            resolver=lambda _host: ("8.8.8.8",),
        )
        session._playwright = pw
        monkeypatch.setattr(session._route_guard, "handle_route", serve)
        session._context = context
        session._page = page
        session._auth_pages = [page]
        session._state = ManualAuthState.AWAITING_MANUAL_AUTHENTICATION
        try:
            landed_url = session.enter_scan_mode()
            pages = await session.switch_to_headless(2)
            assert session.context is not context
            assert page.is_closed(), "the original sign-in context was left open"
            assert all(p.viewport_size == {"width": 1440, "height": 900} for p in pages)

            # As the sign-in scan does (web/server.py): the crawl builds the
            # checks, the same ones a public scan gets, and the session
            # opens pages with them in its signed-in tabs.
            def signed_in_fetcher(checks: PageChecks) -> JsFetcher:
                return session.create_shared_js_fetcher(
                    shared_pages=pages, **checks.fetcher_kwargs()
                )

            summary = await run_crawl(
                tmp_db,
                CrawlConfig(
                    seed_url=origin,
                    start_url=landed_url,
                    browser_only=True,
                    whole_host=True,
                    max_pages=10,
                    workers=2,
                    rps=100,
                    ignore_robots=True,
                    image_extraction_enabled=False,
                    vlm_enabled=False,
                    semantic_enabled=False,
                    synthesize_enabled=False,
                    keyboard_probe_enabled=False,
                    responsive_checks_enabled=False,
                    focus_checks_enabled=False,
                    visual_checks_enabled=False,
                    interaction_checks_enabled=True,
                    capture_screenshots=False,
                ),
                signed_in_fetcher=signed_in_fetcher,
            )
            rows = tmp_db.execute(
                "SELECT url_normalized, title, status_code FROM pages WHERE scan_id = ?",
                (summary.scan_id,),
            ).fetchall()
            route_base = origin + ("/" + prefix if prefix else "")
            assert {row["url_normalized"] for row in rows} == {
                route_base + path for path in ("/dashboard", "/projects", "/projects/detail")
            }
            assert {row["title"] for row in rows} == {"/dashboard", "/projects", "/projects/detail"}
            assert all(row["status_code"] == 200 for row in rows)
            assert summary.axe_pages_scanned == 3
            assert summary.pages_auth_wall == 0
            assert summary.interaction_pages_probed == 3
            assert summary.interaction_states_total == 3
            revealed = tmp_db.execute(
                "SELECT COUNT(DISTINCT page_id) FROM page_a11y_findings "
                "WHERE scan_id = ? AND rule_id = 'label' AND revealed_by = 'Show options'",
                (summary.scan_id,),
            ).fetchone()[0]
            assert revealed == 3
            # A sign-in scan saves each saved copy's CSS exactly as any other
            # scan does: every page and every revealed state, with the
            # stylesheet rule and the rule a script added through the CSSOM.
            styles = tmp_db.execute(
                "SELECT state_key, sheets_json FROM saved_copy_styles WHERE scan_id = ?",
                (summary.scan_id,),
            ).fetchall()
            assert sum(1 for row in styles if row["state_key"] == "") == 3
            assert sum(1 for row in styles if row["state_key"]) == summary.interaction_states_total
            for row in styles:
                css = "".join(
                    (blob_dir / s["sha256"][:2] / f"{s['sha256']}.css").read_text(encoding="utf-8")
                    for s in json.loads(row["sheets_json"])
                )
                assert "rgb(1, 2, 3)" in css and "rgb(4, 5, 6)" in css, row["state_key"]
            # And each page's frames, as any other scan does (since
            # 2026-12-01), so the inspector can show what the frame held.
            frames = tmp_db.execute(
                "SELECT html FROM page_frames WHERE scan_id = ?", (summary.scan_id,)
            ).fetchall()
            assert len(frames) == 3
            assert all(b"Embedded note" in gzip.decompress(row["html"]) for row in frames)
            # One tab per worker either way; a sessionStorage sign-in gets a
            # copy in the second tab, and the crawl above was signed in.
            assert len(pages) == 2
        finally:
            await session.close()
            await browser.close()


async def test_a_page_may_ask_for_an_address_with_a_secret_and_the_scan_may_not(
    tmp_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An application checks its session with ``?key=``, and moves to ``?state=MI``.

    Until 2026-12-24 a sign-in scan refused both. So the page looked signed out,
    or the browser's own error page was checked in its place. A link with a token can
    change something, and so can a button or a field that sends one: Axcess still opens
    no such address, and still refuses what its own clicks and keys set off.
    """
    origin = "https://app.example.test"
    monkeypatch.setenv("AUDIT_BLOB_DIR", str(tmp_path / "blobs"))
    # What Axcess uses on a page asks for two addresses, one of them with a token.
    ask = """<script>ask = name => ['/' + name, '/accept?token=' + name].forEach(
        address => fetch(address).catch(() => {}))</script>"""
    form = "<form action='/send'><label>Name <input required></label><button>Send</button></form>"
    site = {
        "/": "<a href='/moves'>1</a> <a href='/buttons'>2</a> <a href='/session'>3</a>"
        "<a href='/route'>4</a> <a href='/accept?token=1'>5</a> <a href='/#/accept?token=1'>6</a>"
        "<a href='/accept?by=me;token=1'>7</a> <a href='/go?next=/accept?token=1'>8</a>"
        "<a href='/far'>9</a>",
        "/moves": "<script>location.replace('/courses?state=MI')</script>",
        "/courses": form,
        "/route": "<script>location.hash = '/form?token=1'</script>" + form,
        "/buttons": ask
        + """<input aria-label="A" onfocus="ask('focus')" onkeydown="ask('key')">
        <button onclick="history.back()">Go back</button>
        <button onclick="setInterval(ask, 50, 'later'); document.body.append('More')">
        Show more</button>""",
        # The form check opens this page again, and its first picture scrolls to the form.
        "/far": ask
        + "<script>addEventListener('scroll', () => ask('scrolled'))</script>"
        + f"<div style='height: 3000px'>Far</div>{form}",
        "/session": "<script>fetch('/me?key=1').then("
        "() => { document.title = 'Signed in' }, () => { document.title = 'Signed out' })</script>",
        # The first field leads to another page, which has the second one. So Axcess can be
        # why that page asks for anything at all.
        "/search": """<label>Place <select onchange="location.href = '/words'">
        <option>There</option><option>Here</option></select></label>""",
        "/words": ask
        + """<script>ask('moved')</script><label>Words <input oninput="ask('typed')"></label>
        <button onclick="ask('find')">Find</button>
        <p role="option" onclick="ask('result'); this.append('Shown')">Result</p>""",
    }
    asked: list[str] = []

    class Checked:
        """A request for the real check. What the check lets through is answered here."""

        def __init__(self, route: Route) -> None:
            self.request, self.abort, self._fulfill = route.request, route.abort, route.fulfill

        async def continue_(self) -> None:
            address = self.request.url.removeprefix(origin)
            asked.append(address)
            if address == "/words":
                await asyncio.sleep(0.3)  # So the page before it is still there for a while.
            body = f"<title>{address}</title>" + site.get(address.partition("?")[0], "")
            await self._fulfill(status=200, content_type="text/html", body=body)

    async def site_answers(*_: object, **__: object) -> bool:
        return True

    monkeypatch.setattr(connection, "can_reach", site_answers)
    async with async_playwright() as pw:
        session = ManualAuthenticationSession(
            seed_url=origin,
            approved_target_origins=(origin,),
            resolver=lambda _host: ("8.8.8.8",),
        )
        check: Any = session._route_guard.handle_route
        monkeypatch.setattr(
            session._route_guard, "handle_route", lambda route: check(Checked(route))
        )
        session._playwright = pw
        session._kept = _KeptSignIn({"cookies": [], "origins": []}, {}, f"{origin}/?ticket=ST-1")
        session._state = ManualAuthState.AWAITING_MANUAL_AUTHENTICATION
        try:
            landed = session.enter_scan_mode()
            tabs = await session.switch_to_headless(1)
            summary = await run_crawl(
                tmp_db,
                CrawlConfig(
                    seed_url=origin,
                    start_url=landed,
                    browser_only=True,
                    whole_host=True,
                    workers=1,
                    rps=100,
                    ignore_robots=True,
                    image_extraction_enabled=False,
                    vlm_enabled=False,
                    semantic_enabled=False,
                    synthesize_enabled=False,
                    keyboard_probe_enabled=True,
                    responsive_checks_enabled=False,
                    focus_checks_enabled=True,
                    visual_checks_enabled=False,
                    interaction_checks_enabled=True,
                    form_error_checks_enabled=True,
                    search=SearchConfig(
                        confirmed=True,
                        page_url=f"{origin}/search",
                        fields=(
                            SearchField(target="Place", value="Here", kind="select"),
                            SearchField(target="Words", value="a"),
                        ),
                        submit=SearchTarget(target="Find"),
                        results_selector="[role=option]",
                    ),
                    capture_screenshots=True,
                ),
                signed_in_fetcher=lambda checks: session.create_shared_js_fetcher(
                    shared_pages=tabs, **checks.fetcher_kwargs()
                ),
            )
        finally:
            await session.close()

    rows = tmp_db.execute("SELECT url_normalized, title FROM pages").fetchall()
    assert {row["url_normalized"].removeprefix(origin): row["title"] for row in rows} == {
        "/": "/",  # Where the sign-in ended, without its ticket.
        "/search": "/search",
        "/moves": "/courses?state=MI",
        "/buttons": "/buttons",
        "/session": "Signed in",  # In the same tab, right after "Show more".
        "/route": "/route",
        "/far": "/far",
    }
    assert (summary.unvisited_blocked, summary.errors) == (4, 0)  # The links with a token.
    used = {"/later", "/focus", "/key", "/scrolled", "/moved", "/typed", "/find", "/result"}
    assert used <= set(asked)
    assert not [address for address in asked if "token" in address or "ticket" in address]
    # The form check opens a page again first. These two had given themselves an address
    # that Axcess does not open, so it left them out, and the report says so.
    assert asked.count("/courses?state=MI") == asked.count("/route") == 1
    [scan_id] = tmp_db.execute("SELECT id FROM scans").fetchone()
    # Nor does it count "/search" when it comes to that page while the list, which an
    # earlier check changed, is leading it to "/words". Whether it does is a matter of
    # milliseconds (the night of 2027-01-01 it did).
    left_out = len(rows) - repo.check_counts(tmp_db, scan_id)["forms"]["pages"]
    assert left_out in (2, 3)


async def test_a_picture_for_a_hosted_scan_is_read_without_opening_its_page_again() -> None:
    """The page's address is without its secret then. That can be another page, one that
    leads to the sign-in, and from there no picture could be read."""
    origin = "https://app.example.test"
    asked: list[str] = []

    async def site(route: Route) -> None:
        asked.append(route.request.url.removeprefix(origin))
        await route.fulfill(status=200, content_type="image/png", body=b"a picture")

    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        context = await browser.new_context()
        await context.route("**/*", site)
        crawler: Any = SimpleNamespace(
            _session=SimpleNamespace(context=context),
            _target_policy=ProtectedEgressPolicy((origin,), resolver=lambda _host: ("8.8.8.8",)),
        )
        read = _ProtectedBrowserCrawler._fetch_image_in_memory
        picture = await read(crawler, f"{origin}/logo.png", page_url=f"{origin}/courses?state=MI")
        await browser.close()
    assert bytes(picture) == b"a picture"
    assert asked == ["/logo.png"]


@pytest.mark.asyncio
@pytest.mark.parametrize("survivor", ["original", "popup", "all"])
@pytest.mark.parametrize("headless_handoff", [False, True])
async def test_login_tab_closure_does_not_close_the_authenticated_scan_tab(
    tmp_db: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
    survivor: str,
    headless_handoff: bool,
) -> None:
    """Exercise the real context page/close events through the production start.

    The initial page event can run before new_page returns. Registering that
    tab twice meant closing the extra sign-in tabs, then retaining the initial
    tab for its sessionStorage, left a duplicate for sign-in cleanup to close.
    """
    origin = "https://app.example.test"
    html = _APP.replace("ROUTER_PREFIX", "").replace("TAB_SESSION", "true")

    async def serve(route: Route) -> None:
        await route.fulfill(status=200, content_type="text/html", body=html)

    async with async_playwright() as pw:
        launch = pw.chromium.launch_persistent_context

        async def launch_fixture_context(user_data_dir: str, **kwargs: Any) -> BrowserContext:
            # Only browser transport is synthetic: no listener or external
            # requests. Page creation and close events remain real Chromium.
            kwargs["headless"] = True
            return await launch(user_data_dir, **kwargs)

        async def started_playwright() -> Playwright:
            return pw

        monkeypatch.setattr(pw.chromium, "launch_persistent_context", launch_fixture_context)
        session = ManualAuthenticationSession(
            seed_url=origin,
            approved_target_origins=(origin,),
            resolver=lambda _host: ("8.8.8.8",),
            playwright_start=started_playwright,
        )
        # Replace HTTP responses, preserving the real installed page listener.
        monkeypatch.setattr(session._route_guard, "handle_route", serve)
        try:
            original = await session.start()
            await original.get_by_role("button", name="Sign in").click()
            popups = []
            for _ in range(2):
                async with session.context.expect_page() as opened:
                    await original.evaluate("window.open('/dashboard', '_blank')")
                popup = await opened.value
                await popup.get_by_role("heading", name="/dashboard", exact=True).wait_for()
                popups.append(popup)
            if survivor == "original":
                for popup in reversed(popups):
                    await popup.close()
                expected = original
            elif survivor == "popup":
                await original.close()
                await popups[-1].close()
                expected = popups[0]
            else:
                expected = popups[-1]

            assert session.page is expected
            landed_url = session.enter_scan_mode()
            if headless_handoff:
                pages = await session.switch_to_headless(2)
                assert len(pages) == 2
                assert expected.is_closed(), "the sign-in window was left open"
            else:
                pages = await session.prepare_background_scan_pages(2)
                await session.discard_manual_auth_page()
                assert pages[0] is expected and len(pages) == 2
                assert not expected.is_closed(), "sign-in cleanup closed the scanner's tab"
                assert not pages[1].is_closed(), "sign-in cleanup closed a copied tab"

            fetcher = session.create_shared_js_fetcher(shared_pages=pages)
            summary = await run_crawl(
                tmp_db,
                CrawlConfig(
                    seed_url=origin,
                    start_url=landed_url,
                    browser_only=True,
                    whole_host=True,
                    max_pages=1,
                    workers=2,
                    rps=100,
                    ignore_robots=True,
                    image_extraction_enabled=False,
                    vlm_enabled=False,
                    semantic_enabled=False,
                    synthesize_enabled=False,
                    keyboard_probe_enabled=False,
                    responsive_checks_enabled=False,
                    focus_checks_enabled=False,
                    visual_checks_enabled=False,
                    interaction_checks_enabled=False,
                    capture_screenshots=False,
                ),
                js_fetcher=fetcher,
            )
            assert summary.pages_fetched == 1
            assert summary.pages_auth_wall == 0
            row = tmp_db.execute(
                "SELECT status_code, title FROM pages WHERE scan_id = ?", (summary.scan_id,)
            ).fetchone()
            assert row["status_code"] == 200
            assert row["title"] == "/dashboard"
        finally:
            await session.close()


@pytest.mark.parametrize("tab_session", [False, True])
@pytest.mark.parametrize("window", ["hidden", "shown", "minimized"])
def test_login_scan_starts_from_the_kept_sign_in_after_the_window_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    migrate_db: Callable[[sqlite3.Connection], None],
    window: str,
    tab_session: bool,
) -> None:
    """Sign in, close the sign-in window, press start: the crawl is signed in.

    Through the real server routes and a real Chromium. The sign-in window
    closes before "I'm signed in, start scan", so the only signed-in state
    left is the copy the session kept in memory. With "Scanning browser
    window" Hidden the headless handoff starts from that copy; Shown or Open
    but minimized, a visible window is reopened from it, and when minimized
    it scans with no default viewport, behind a cover tab, with new tabs
    refused in the page (``crawler.minimized_browser``). Either way the crawl must
    reach the signed-in pages, which a signed-out browser cannot see: the
    fixture shows only a "Sign in" button until its cookie, or its tab's
    sessionStorage, says otherwise.

    Only transport is synthetic, as in the tests above: every target
    response is fulfilled locally, browsers launch headless, and no
    identity provider runs.
    """
    from fastapi.testclient import TestClient

    from audit.db.schema import connect
    from audit.web import server

    origin = "https://app.example.test"
    html = _APP.replace("ROUTER_PREFIX", "").replace("TAB_SESSION", str(tab_session).lower())
    db_path = tmp_path / "audit.db"
    blob_dir = tmp_path / "blobs"
    conn = connect(db_path)
    migrate_db(conn)
    conn.close()

    async def serve(route: Route) -> None:
        await route.fulfill(status=200, content_type="text/html", body=html)

    async def started_playwright() -> Playwright:
        pw = await async_playwright().start()
        launch_persistent = pw.chromium.launch_persistent_context
        launch = pw.chromium.launch

        async def persistent(user_data_dir: str, **kwargs: Any) -> BrowserContext:
            kwargs["headless"] = True
            return await launch_persistent(user_data_dir, **kwargs)

        async def headless(**kwargs: Any) -> Browser:
            kwargs["headless"] = True
            return await launch(**kwargs)

        pw.chromium.launch_persistent_context = persistent  # type: ignore[method-assign]
        pw.chromium.launch = headless  # type: ignore[method-assign]
        return pw

    sessions: list[ManualAuthenticationSession] = []
    real_session = ManualAuthenticationSession

    def make_session(**kwargs: Any) -> ManualAuthenticationSession:
        session = real_session(
            **kwargs,
            resolver=lambda _host: ("8.8.8.8",),
            playwright_start=started_playwright,
        )
        session._route_guard.handle_route = serve  # type: ignore[method-assign]
        sessions.append(session)
        return session

    monkeypatch.setattr(server, "ManualAuthenticationSession", make_session)

    def kept_is_signed_in(session: ManualAuthenticationSession) -> bool:
        kept = session._kept
        if kept is None:
            return False
        if tab_session:
            return any("fixture" in entries for entries in kept.tab_storage.values())
        return any(cookie["name"] == "fixture" for cookie in kept.storage.get("cookies", []))

    async def sign_in_then_close_the_window() -> None:
        session = sessions[0]
        page = session.page
        await page.get_by_role("button", name="Sign in").click()
        await page.get_by_role("heading", name="/dashboard", exact=True).wait_for()
        # A person takes a moment before closing the window; the session
        # refreshes its kept copy on the page change in that time.
        for _ in range(200):
            if kept_is_signed_in(session):
                break
            await asyncio.sleep(0.05)
        await page.close()

    origin_header = {"origin": "http://127.0.0.1:8765"}
    app = server.create_app(db_path=db_path, blob_dir=blob_dir)
    with TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 45678)) as client:
        created = client.post(
            "/api/local-login-scans",
            headers=origin_header,
            json={
                "seed_url": f"{origin}/",
                "authorization_acknowledged": True,
                "show_browser": window != "hidden",
                "minimize_browser": window == "minimized",
                "whole_host": True,
                "max_pages": 10,
                "max_depth": 5,
                "rps": 5,
                "workers": 2,
                "skip_interaction": True,
                "skip_keyboard": True,
                "skip_responsive": True,
            },
        )
        assert created.status_code == 201, created.text
        sign_in_id = created.json()["sign_in_id"]
        state = _poll(
            lambda: client.get(f"/api/local-sign-ins/{sign_in_id}").json(),
            lambda body: body["status"] != "opening_browser",
        )
        assert state["status"] == "awaiting_authentication", state

        assert client.portal is not None
        client.portal.call(sign_in_then_close_the_window)
        assert kept_is_signed_in(sessions[0]), "the session never kept the signed-in state"
        state = _poll(
            lambda: client.get(f"/api/local-sign-ins/{sign_in_id}").json(),
            lambda body: body["window_open"] is False,
        )
        assert state["status"] == "awaiting_authentication"
        assert state["window_open"] is False

        started = client.post(f"/api/local-sign-ins/{sign_in_id}/start", headers=origin_header)
        assert started.status_code == 201, started.text
        scan_id = started.json()["scan_id"]
        finished = _poll(
            lambda: client.get(f"/api/local-login-scans/{scan_id}").json(),
            lambda body: body["status"] in {"completed", "failed", "interrupted"},
            timeout=180,
        )

    assert finished["status"] == "completed", finished
    assert finished["browser_backgrounded"] is (window == "hidden")
    assert finished["browser_minimized"] is (window == "minimized")
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT url_normalized, title, status_code FROM pages WHERE scan_id = ?", (scan_id,)
        ).fetchall()
    finally:
        conn.close()
    assert {row["url_normalized"] for row in rows} == {
        origin + path for path in ("/dashboard", "/projects", "/projects/detail")
    }
    assert {row["title"] for row in rows} == {"/dashboard", "/projects", "/projects/detail"}
    assert all(row["status_code"] == 200 for row in rows)
    # The session is gone with the scan, kept copy and all.
    assert sessions[0]._kept is None


def _poll(
    read: Callable[[], dict[str, Any]],
    done: Callable[[dict[str, Any]], bool],
    *,
    timeout: float = 30,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        body = read()
        if done(body) or time.monotonic() > deadline:
            return body
        time.sleep(0.1)
