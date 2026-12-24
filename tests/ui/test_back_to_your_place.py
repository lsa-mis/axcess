"""Back brings the reader to where they were (hooks/useScrollRestoration.ts).

A browser does this for ordinary pages. Axcess draws its pages after the
address changes, so it has to do it itself.
"""

from __future__ import annotations

from typing import Any

import pytest

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]
playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect


async def _scroll(page: Any, to: int) -> None:
    await page.evaluate("to => window.scrollTo(0, to)", to)
    await page.wait_for_function("to => window.scrollY === to", arg=to)


async def test_each_page_opened_by_its_address_has_its_own_place(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """All of them shared one place, so a page started where another was left."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 400})
    issues, images = (f"{base}/app/scans/{scan_id}/{view}" for view in ("issues", "images"))
    await page.goto(issues, wait_until="networkidle")
    await _scroll(page, 200)

    await page.goto(images, wait_until="networkidle")
    # It is long enough to be scrolled that far, and starts at its top.
    assert await page.evaluate("document.documentElement.scrollHeight - innerHeight") > 200
    assert await page.evaluate("window.scrollY") == 0
    await _scroll(page, 100)

    await page.go_back(wait_until="networkidle")
    await page.wait_for_function("window.scrollY === 200")
    await page.reload(wait_until="networkidle")
    await page.wait_for_function("window.scrollY === 200")

    # Opened anew, the same address starts at its top too.
    await page.goto(issues, wait_until="networkidle")
    await page.wait_for_timeout(300)
    assert await page.evaluate("window.scrollY") == 0
