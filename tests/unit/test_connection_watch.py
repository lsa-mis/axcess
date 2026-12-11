"""A scan waits for its site when the connection is lost, and goes on after.

Report 25 (bus.umich.edu, 2026-12-10) lost its Wi-Fi mid-scan and recorded
508 pages as "could not be loaded" in 7 minutes. ``ConnectionWatch`` is
what now holds such a scan: these tests pin when it holds one (a public
site that has answered once) and when it does not (a local site, or a site
that never answered), and that it lets the scan go on when the site answers.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from audit.crawler import connection, live_progress
from audit.crawler.connection import ConnectionLostError, ConnectionWatch, is_local_site
from audit.crawler.robots import RobotsChecker


@pytest.mark.parametrize(
    ("host", "addresses"),
    [
        ("192.168.1.20", ()),
        ("10.0.0.5", ()),
        ("127.0.0.1", ()),
        ("[::1]", ()),
        ("localhost", ()),
        ("printer.local", ()),
        ("intranet", ()),
        ("wiki.corp.internal", ()),
        ("router.home.arpa", ()),
        # A name that resolves only to private addresses is on this network.
        ("intranet.example.edu", ("10.1.2.3", "192.168.0.9")),
        (None, ()),
    ],
)
def test_a_local_site_is_never_held(host: str | None, addresses: tuple[str, ...]) -> None:
    assert is_local_site(host, addresses)


@pytest.mark.parametrize(
    ("host", "addresses"),
    [
        ("bus.umich.edu", ("141.211.243.44",)),
        ("8.8.8.8", ()),
        # Not resolved yet: a dotted name counts as public until shown local.
        ("example.org", ()),
        # One public address is enough.
        ("mixed.example.org", ("10.0.0.1", "93.184.216.34")),
    ],
)
def test_a_public_site_can_be_held(host: str, addresses: tuple[str, ...]) -> None:
    assert not is_local_site(host, addresses)


def test_the_watch_checks_the_start_address_port() -> None:
    assert ConnectionWatch("https://bus.umich.edu/").port == 443
    assert ConnectionWatch("http://bus.umich.edu/").port == 80
    assert ConnectionWatch("https://bus.umich.edu:8443/x").port == 8443


class _Site:
    """Stands in for ``can_reach``: answers while ``up`` is true, counting checks."""

    def __init__(self) -> None:
        self.up = True
        self.checks = 0

    async def __call__(self, host: str, port: int, **_kwargs: object) -> bool:
        self.checks += 1
        return self.up


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> _Site:
    fake = _Site()
    monkeypatch.setattr(connection, "can_reach", fake)
    monkeypatch.setattr(connection, "CHECK_EVERY_SECONDS", 0.01)

    async def resolve(host: str, port: int) -> list[str]:
        return ["93.184.216.34"]

    monkeypatch.setattr(connection, "_resolve", resolve)
    return fake


def test_a_failure_before_any_page_loaded_is_recorded_at_once(site: _Site) -> None:
    """A mistyped or dead address fails at once rather than waiting forever."""
    site.up = False
    watch = ConnectionWatch("https://example.org/", scan_id=901)

    asyncio.run(watch.check_after_failure())

    assert not watch.waiting
    assert site.checks == 0


def test_a_failure_while_the_site_answers_is_the_pages_own(site: _Site) -> None:
    async def run() -> ConnectionWatch:
        watch = ConnectionWatch("https://example.org/", scan_id=902)
        await watch.page_loaded()
        await watch.check_after_failure()
        return watch

    watch = asyncio.run(run())

    assert not watch.waiting
    assert site.checks == 1


def test_a_local_site_is_not_checked_when_a_page_fails(site: _Site) -> None:
    site.up = False

    async def run() -> ConnectionWatch:
        watch = ConnectionWatch("http://192.168.1.20/", scan_id=903)
        await watch.page_loaded()
        await watch.check_after_failure()
        return watch

    watch = asyncio.run(run())

    assert not watch.waiting
    assert site.checks == 0


def test_a_name_that_resolves_to_private_addresses_is_not_held(
    site: _Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def resolve(host: str, port: int) -> list[str]:
        return ["10.20.30.40"]

    monkeypatch.setattr(connection, "_resolve", resolve)
    site.up = False

    async def run() -> ConnectionWatch:
        watch = ConnectionWatch("https://intranet.example.edu/", scan_id=904)
        await watch.page_loaded()
        await watch.check_after_failure()
        return watch

    assert not asyncio.run(run()).waiting


def test_a_lost_connection_holds_the_scan_until_the_site_answers(site: _Site) -> None:
    scan_id = 905
    seen: dict[str, object] = {}
    forgotten: list[bool] = []

    async def run() -> None:
        watch = ConnectionWatch(
            "https://example.org/", scan_id=scan_id, on_back=[lambda: forgotten.append(True)]
        )
        await watch.page_loaded()
        site.up = False
        with pytest.raises(ConnectionLostError):
            await watch.check_after_failure()
        assert watch.waiting
        seen["during"] = live_progress.connection(scan_id)
        seen["badge"] = live_progress.waiting_for_connection(scan_id)
        # A second worker failing in the same moment does not check again.
        checks = site.checks
        with pytest.raises(ConnectionLostError):
            await watch.check_after_failure()
        assert site.checks == checks

        async def come_back() -> None:
            await asyncio.sleep(0.05)
            site.up = True

        waiters = [asyncio.create_task(watch.wait_until_back()) for _ in range(3)]
        await come_back()
        await asyncio.wait_for(asyncio.gather(*waiters), timeout=5)
        assert not watch.waiting
        seen["after"] = live_progress.connection(scan_id)

    try:
        asyncio.run(run())
    finally:
        live_progress.forget(scan_id)

    during = seen["during"]
    assert isinstance(during, dict)
    assert during["waiting"] is True
    assert during["host"] == "example.org"
    assert during["check_every_seconds"] == pytest.approx(0.01)
    assert seen["badge"] is True
    after = seen["after"]
    assert isinstance(after, dict)
    assert after["waiting"] is False
    assert after["waited_seconds"] > 0
    # The scan's failed robots.txt reads are dropped, once.
    assert forgotten == [True]


def test_a_continued_scan_that_loaded_pages_before_is_held_at_once(site: _Site) -> None:
    """``reached`` comes from the pages an earlier run saved (_has_loaded_page)."""
    site.up = False
    watch = ConnectionWatch("https://example.org/", scan_id=906, reached=True)

    async def run() -> None:
        with pytest.raises(ConnectionLostError):
            await watch.check_after_failure()

    try:
        asyncio.run(run())
    finally:
        live_progress.forget(906)
    assert watch.waiting


def test_a_watch_without_a_site_never_holds(site: _Site) -> None:
    site.up = False
    watch = ConnectionWatch()

    async def run() -> None:
        await watch.page_loaded()
        await watch.check_after_failure()
        await watch.wait_until_back()

    asyncio.run(run())
    assert not watch.waiting
    assert site.checks == 0


def test_a_robots_file_that_failed_while_offline_is_read_again() -> None:
    """A failed read allows everything; once the connection is back it is read again."""
    state = {"up": False}

    def handler(request: httpx.Request) -> httpx.Response:
        if not state["up"]:
            raise httpx.ConnectError("no connection", request=request)
        return httpx.Response(200, text="User-agent: *\nDisallow: /private/\n")

    async def run() -> list[bool]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            checker = RobotsChecker(client, user_agent="AxcessTest")
            page = "https://sub.example.org/private/page"
            offline = await checker.allowed(page)
            state["up"] = True
            still_cached = await checker.allowed(page)
            checker.forget_failed()
            read_again = await checker.allowed(page)
            return [offline, still_cached, read_again]

    assert asyncio.run(run()) == [True, True, False]


def test_a_waiter_that_is_stopped_does_not_strand_the_others(site: _Site) -> None:
    """Any waiter can check the site, so cancelling one leaves the rest checking.

    The first version had one waiter do every check; a page's PDF download
    cancelled while it held that role would have left the others waiting
    with no one checking.
    """

    async def run() -> None:
        watch = ConnectionWatch("https://example.org/", scan_id=907)
        await watch.page_loaded()
        site.up = False
        with pytest.raises(ConnectionLostError):
            await watch.check_after_failure()
        first = asyncio.create_task(watch.wait_until_back())
        await asyncio.sleep(0.03)
        rest = [asyncio.create_task(watch.wait_until_back()) for _ in range(2)]
        await asyncio.sleep(0.03)
        first.cancel()
        site.up = True
        await asyncio.wait_for(asyncio.gather(*rest), timeout=5)
        assert not watch.waiting

    try:
        asyncio.run(run())
    finally:
        live_progress.forget(907)


def test_a_download_that_got_no_answer_waits_and_is_made_again(site: _Site) -> None:
    async def run() -> tuple[bool, bool]:
        watch = ConnectionWatch("https://example.org/", scan_id=908)
        await watch.page_loaded()
        site.up = False

        async def come_back() -> None:
            await asyncio.sleep(0.05)
            site.up = True

        back = asyncio.create_task(come_back())
        lost = await asyncio.wait_for(watch.wait_if_lost(), timeout=5)
        await back
        # Once the site answers, a failure is the download's own.
        own = await watch.wait_if_lost()
        return lost, own

    try:
        assert asyncio.run(run()) == (True, False)
    finally:
        live_progress.forget(908)
