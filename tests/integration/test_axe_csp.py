"""axe-core remains usable on applications with a strict script CSP, and on
pages that have an axe of their own."""

from __future__ import annotations

from pathlib import Path

import pytest
import pytest_asyncio

from audit.analyzer.axe import AxeAnalyzer

pytest.importorskip("playwright.async_api")
# One browser per module (tests/integration/conftest.py), so the test runs on
# the module's event loop. It still gets its own context from ``page``.
pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="module")]


@pytest_asyncio.fixture(loop_scope="module")
async def page(browser):  # type: ignore[no-untyped-def]
    context = await browser.new_context()
    try:
        yield await context.new_page()
    finally:
        await context.close()


async def test_axe_runs_without_weakening_strict_content_security_policy(page) -> None:  # type: ignore[no-untyped-def]
    await page.set_content(
        "<!doctype html>"
        '<meta http-equiv="Content-Security-Policy" content="script-src \'self\'">'
        '<html lang="en"><head><title>CSP fixture</title></head>'
        '<body><main><h1>Fixture</h1><img src="missing.png"></main></body></html>'
    )

    bundle = Path(__file__).resolve().parents[2] / "src/audit/web/static/axe.min.js"
    findings = await AxeAnalyzer.from_bundled(bundle).run(page)

    assert any(finding.rule_id == "image-alt" for finding in findings)
    assert await page.evaluate("document.querySelectorAll('script').length") == 0


async def test_a_page_with_its_own_axe_is_checked_with_axcess_copy(page) -> None:  # type: ignore[no-untyped-def]
    """A site that tests itself loads axe-core too, in its own version. Taken
    for the scan's copy, this stand-in would report a page with nothing wrong.
    A page cannot know the mark on Axcess's copy, so carrying one like it does
    not help (PR #99 review)."""
    await page.set_content(
        "<!doctype html>"
        '<html lang="en"><head><title>Own axe</title><script>'
        'window.axe = { version: "9.9.9", axcessCopy: true, '
        "run: async () => ({ violations: [], incomplete: [] }) };"
        "</script></head>"
        '<body><main><h1>Fixture</h1><img src="missing.png"></main></body></html>'
    )
    analyzer = AxeAnalyzer.from_bundled()

    findings = await analyzer.run(page)

    assert any(finding.rule_id == "image-alt" for finding in findings)
    assert await page.evaluate("window.axe.version") != "9.9.9"

    # The next run on the page knows the copy and does not send it again.
    await page.evaluate("window.axe.markedByTest = true")
    assert await analyzer.run(page) == findings
    assert await page.evaluate("window.axe.markedByTest") is True
