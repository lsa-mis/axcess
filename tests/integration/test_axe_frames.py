"""What a frame shows is part of the page it appears on, so its issues are too."""

from __future__ import annotations

import pytest
import pytest_asyncio

from audit.analyzer.axe import AxeAnalyzer
from audit.analyzer.interaction.probe import InteractionProbe
from audit.crawler.js_fetcher import _find_element

pytest.importorskip("playwright.async_api")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="module")]

_PAGE = """<!doctype html><html lang="en"><head><title>Homework</title></head><body>
<main><h1>Homework</h1><a href="/class">Class</a>
<iframe id="tool" title="Graph tool" src="https://tool.test/graph"></iframe>
<button onclick="const video = document.createElement('iframe');
  video.id = 'video'; video.title = 'Video';
  video.srcdoc = '<p>Video</p><img id=poster src=poster.png width=50 height=50>';
  this.after(video)">Show video</button></main></body></html>"""
# No <h1>, no title: rules about a whole page, which a frame is not.
_TOOL = """<!doctype html><html lang="en"><body><p>Graph</p>
<iframe id="inner" title="Axis" srcdoc="<p>Axis</p><img src='x' width=30 height=30>"></iframe>
<img id="graph" src="graph.png" width="50" height="50"></body></html>"""


async def _open(context):  # type: ignore[no-untyped-def]
    async def site(route):  # type: ignore[no-untyped-def]
        url = route.request.url
        body = _TOOL if "tool.test" in url else _PAGE
        await route.fulfill(status=200, content_type="text/html", body=body)

    await context.route("**/*", site)
    page = await context.new_page()
    await page.goto("https://class.test/", wait_until="load")
    return page


@pytest_asyncio.fixture(loop_scope="module")
async def page(browser):  # type: ignore[no-untyped-def]
    context = await browser.new_context()
    try:
        yield await _open(context)
    finally:
        await context.close()


async def test_a_frames_issues_are_reported_on_the_page_that_shows_it(page) -> None:  # type: ignore[no-untyped-def]
    axe = AxeAnalyzer.from_bundled()

    loaded = await axe.run(page, include_incomplete=True, frames=True)

    images = {v.target_selector for v in loaded if v.rule_id == "image-alt"}
    assert images == {"#tool > #graph", "#tool > #inner > img"}
    whole_page = {"page-has-heading-one", "document-title", "frame-tested", "bypass"}
    assert not whole_page & {v.rule_id for v in loaded}
    for selector in images:
        assert await _find_element(page, selector) is not None
    assert await _find_element(page, "#tool > #nothing") is None

    # Asked for the page alone, axe stays out of the frames it is now in.
    alone = await axe.run(page, include_incomplete=True)
    assert not [v for v in alone if v.target_selector.startswith("#tool > ")]

    # A press that brings in a frame is told what that frame holds, once, and
    # not what the first frame held all along.
    result = await InteractionProbe(axe=axe, settle_ms=300).run(page, baseline=loaded)
    revealed = [f for f in result.findings if f.violation.rule_id == "image-alt"]
    assert [(f.target_selector, f.revealed_by) for f in revealed] == [
        ("#video > #poster", "Show video")
    ]


async def test_a_frame_that_cannot_be_checked_is_said_and_costs_only_itself(page) -> None:  # type: ignore[no-untyped-def]
    class Unreached(AxeAnalyzer):
        async def _prepare_frames(self, page) -> None:  # type: ignore[no-untyped-def]
            """No frame takes axe."""

    found = await Unreached.from_bundled().run(page, include_incomplete=True, frames=True)

    assert "frame-tested" in {v.rule_id for v in found}
