"""One element locator for every check (``audit.analyzer.element_path``).

The markup and form error checks used an element's id even when the page
repeats it, so ``#dup`` named the first element with that id, not the one the
check meant. Click-Through used an id only when unique. The shared helper
does that for all, and stops early only for the report checks.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from playwright.async_api import Page, async_playwright

from audit.analyzer.element_path import ELEMENT_PATH_JS
from audit.analyzer.markup import probe as markup_probe

_PAGE = (
    "<!doctype html><html><body>"
    '<div id="dup"><a href="#a">first</a></div>'
    '<div id="dup"><a href="#b">second</a></div>'
    '<main><section><p>one</p><p id="only">two</p></section></main>'
    "</body></html>"
)


@pytest.fixture
async def page() -> AsyncIterator[Page]:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            page = await browser.new_page()
            await page.set_content(_PAGE)
            yield page
        finally:
            await browser.close()


def _locate(body: str) -> str:
    """A script that names the second link, then checks the name finds it."""
    return (
        "() => {"
        + body
        + """
  const el = document.querySelectorAll('a')[1];
  const selector = locate(el);
  const found = document.querySelectorAll(selector);
  return {selector, alone: found.length === 1 && found[0] === el};
}"""
    )


async def test_a_repeated_id_is_not_used(page: Page) -> None:
    for until_unique in ("true", "false"):
        result = await page.evaluate(
            _locate(ELEMENT_PATH_JS + f"const locate = el => elementPath(el, {until_unique});")
        )
        assert "#dup" not in result["selector"], result
        assert result["alone"], result


async def test_the_markup_check_names_the_element_it_means(page: Page) -> None:
    result = await page.evaluate(_locate(markup_probe._HELPERS + "const locate = path;"))
    assert result["alone"], result


async def test_a_unique_id_still_ends_the_path(page: Page) -> None:
    selector = await page.evaluate(
        "() => {"
        + ELEMENT_PATH_JS
        + "return elementPath(document.querySelector('#only'), false); }"
    )
    assert selector == "#only"


async def test_click_through_names_from_the_top_and_reports_stop_early(page: Page) -> None:
    script = (
        "(untilUnique) => {"
        + ELEMENT_PATH_JS
        + "return elementPath(document.querySelectorAll('p')[0], untilUnique); }"
    )
    full = await page.evaluate(script, False)
    short = await page.evaluate(script, True)
    assert full.startswith("html:nth-of-type(1) > body:nth-of-type(1)"), full
    assert len(short) < len(full)
