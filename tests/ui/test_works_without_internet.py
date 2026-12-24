"""Axcess works while the computer has no internet.

Its server is usually on the same computer, so the browser's "offline" says
nothing about reaching it. The app held every request back until the browser
was online again, and said nothing: Reports claimed "No reports yet", and a
saved status waited and was lost with the window.

Only the browser's own event is sent here. Playwright's ``set_offline`` also
cuts the page off from this computer's server, so it stands for a server that
cannot be reached.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from .conftest import ALL_HOW_SURE

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]
playwright_async = pytest.importorskip("playwright.async_api")

NO_INTERNET = "window.dispatchEvent(new Event('offline'))"
# The same server, as a browser on another computer would see it.
HOSTED = "http://axcess.test"


async def test_reports_load_without_internet(live_server: tuple[str, int], new_page: Any) -> None:
    """The list, not "No reports yet"."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/about", wait_until="networkidle")
    await page.evaluate(NO_INTERNET)

    await page.get_by_role("link", name="Reports", exact=True).first.click()
    await playwright_async.expect(
        page.get_by_role("main").get_by_role("table").first
    ).to_be_visible()


async def test_a_status_is_saved_without_internet(
    live_server: tuple[str, int], new_page: Any, choose_option: Any
) -> None:
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/findings/1", wait_until="networkidle")
    await choose_option(page, "Change status to:", "reviewing")
    await page.evaluate(NO_INTERNET)

    await page.get_by_role("button", name="Save status", exact=True).press("Enter")
    await playwright_async.expect(page.get_by_text("Status changed to Reviewing")).to_be_visible()
    stored = await (await page.request.get(f"{base}/api/findings/1")).json()
    assert stored["status"] == "reviewing"


async def test_a_save_that_cannot_reach_the_server_says_so(
    live_server: tuple[str, int], new_page: Any, choose_option: Any
) -> None:
    """At once, instead of waiting for a network that may not come back."""
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/findings/1", wait_until="networkidle")
    await choose_option(page, "Change status to:", "reviewing")
    await page.context.set_offline(True)

    await page.get_by_role("button", name="Save status", exact=True).press("Enter")
    await playwright_async.expect(
        page.get_by_text("Status not saved. Try again.", exact=True)
    ).to_be_visible()


async def test_a_hosted_report_stays_open_while_the_network_is_lost(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """A server on another computer is out of reach, so the app waits for the network.

    Asked anyway, the report's next check failed within 15 seconds. The error
    took the report's place, and the reader lost theirs.
    """
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    lost = False

    async def pass_on(route: Any) -> None:
        if lost:
            # A moment, as on a real network: the page draws itself in between.
            await asyncio.sleep(0.1)
            await route.abort("internetdisconnected")
        else:
            here = base + route.request.url.removeprefix(HOSTED)
            await route.fulfill(response=await route.fetch(url=here))

    await page.route(f"{HOSTED}/**", pass_on)
    await page.clock.install()
    await page.goto(f"{HOSTED}/app/scans/{scan_id}/issues?{ALL_HOW_SURE}", wait_until="networkidle")
    table = page.get_by_role("table", name="Accessibility issue types")
    await playwright_async.expect(table).to_be_visible()

    lost = True
    await page.context.set_offline(True)
    # Past the next check, and past its second try a second later.
    for seconds in (16, 2, 2):
        await page.clock.fast_forward(seconds * 1000)
        await page.wait_for_timeout(300)
    await playwright_async.expect(table).to_be_visible()
    await playwright_async.expect(page.get_by_role("alert")).to_have_count(0)
