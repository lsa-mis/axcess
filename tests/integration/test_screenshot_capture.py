"""Integration test for the live-page element screenshot helpers.

Exercises ``JsFetcher._capture_element`` against a real Playwright page
built from inline HTML:

  * A known element (``#x``) → non-empty PNG bytes (signature ``\\x89PNG``).
  * A missing element (``#missing``) → ``None``.
  * Short text in a wide block → the outline hugs the text, not the row.
  * An element at the viewport's bottom edge → centering keeps context below.

And ``JsFetcher._capture_elements``, which cuts the pictures of several
elements out of one screenshot: each is the picture the element gets alone.

Skipped when Playwright + chromium aren't installed, mirroring how the
keyboard-trap integration tests gate. We don't need a fixture HTTP
server: ``page.set_content`` renders the markup in-process.
"""

from __future__ import annotations

import io

import pytest
import pytest_asyncio
from PIL import Image

from audit.analyzer.axe import AxeAnalyzer
from audit.analyzer.interaction.safety import asks_by_itself
from audit.analyzer.page_checks import by_key
from audit.analyzer.responsive.check import ResponsiveCheck
from audit.crawler import js_fetcher
from audit.crawler.js_fetcher import JsFetcher

# Skip the whole module if Playwright isn't importable / chromium not installed.
playwright = pytest.importorskip("playwright.async_api")

# One browser per module (tests/integration/conftest.py), so the tests run on
# the module's event loop. Each still gets its own context from ``page``.
pytestmark = pytest.mark.asyncio(loop_scope="module")


@pytest_asyncio.fixture(loop_scope="module")
async def page(browser):  # type: ignore[no-untyped-def]
    ctx = await browser.new_context()
    try:
        p = await ctx.new_page()
        yield p
    finally:
        await ctx.close()


def _fetcher() -> JsFetcher:
    """A JsFetcher with capture on; only its capture functions are exercised."""
    return JsFetcher(user_agent="test", capture_screenshots=True)


async def test_capture_element_returns_png_for_known_element(page) -> None:  # type: ignore[no-untyped-def]
    await page.set_content("<html><body><button id='x'>Hi</button></body></html>")
    png = await _fetcher()._capture_element(page, "#x")
    assert png is not None
    assert png[:4] == b"\x89PNG"
    assert len(_marker_xs(png)) > 20  # issue-location outline


@pytest.mark.parametrize("together", [True, False])
async def test_a_picture_can_be_why_a_page_asks_for_something(page, together: bool) -> None:  # type: ignore[no-untyped-def]
    """It scrolls. The form check takes its first picture of a page it has just opened."""
    by_itself: list[bool] = []

    async def site(route) -> None:  # type: ignore[no-untyped-def]
        by_itself.append(await asks_by_itself(route.request))
        await route.fulfill(status=204)

    await page.route("https://site.test/**", site)
    await page.set_content(
        "<div style='height:3000px'></div><button id='x'>Hi</button>"
        "<script>addEventListener('scroll', () => fetch('https://site.test/'), {once: true});"
        "fetch('https://site.test/')</script>"
    )
    await page.wait_for_load_state("networkidle")
    if together:
        assert await _fetcher()._capture_elements(page, ["#x"])
    else:
        assert await _fetcher()._capture_element(page, "#x")
    await page.wait_for_load_state("networkidle")
    assert by_itself == [True, False]


async def test_capture_element_returns_none_for_missing_element(page) -> None:  # type: ignore[no-untyped-def]
    await page.set_content("<html><body><button id='x'>Hi</button></body></html>")
    assert await _fetcher()._capture_element(page, "#missing") is None


async def test_outline_hugs_short_text_in_a_wide_block(page) -> None:  # type: ignore[no-untyped-def]
    await page.set_content(
        "<html><body><p id='x' style='width:600px;margin:80px'>Hi</p></body></html>"
    )
    png = await _fetcher()._capture_element(page, "#x")
    assert png is not None
    image = Image.open(io.BytesIO(png))
    assert image.width > 600  # the capture still spans the whole block
    # The text starts at the 56px capture padding; a block-sized outline would
    # reach past x=656 instead of stopping just after the two letters.
    assert max(_marker_xs(png)) < 150


async def test_centered_capture_keeps_context_below_an_edge_element(page) -> None:  # type: ignore[no-untyped-def]
    # Default context viewport is 720px tall; the button ends just above it.
    await page.set_content(
        "<html><body style='margin:0'><div style='height:690px'></div>"
        "<button id='x' style='height:24px'>Hi</button>"
        "<div style='height:2000px'></div></body></html>"
    )
    fetcher = _fetcher()
    edge = await fetcher._capture_element(page, "#x")
    await page.evaluate("window.scrollTo(0, 0)")
    centered = await fetcher._capture_element(page, "#x", center=True)
    assert edge is not None
    assert centered is not None
    # Uncentered, the capture is cut off at the viewport's bottom edge.
    assert Image.open(io.BytesIO(edge)).height < 24 + 2 * 56
    assert Image.open(io.BytesIO(centered)).height >= 24 + 2 * 56


def _marker_xs(png: bytes) -> list[int]:
    """X positions of the marker's red stroke pixels."""
    image = Image.open(io.BytesIO(png)).convert("RGB")
    return [
        index % image.width
        for index, (red, green, blue) in enumerate(image.get_flattened_data())
        if red >= 170 and green <= 50 and blue <= 70
    ]


# A dropdown closed by clipping, as the main menu on rossweb.bus.umich.edu
# is after Click-Through closes it: the link keeps a box, but nothing of it
# is shown. Its screenshot showed the page with no outline (2026-11-24).
_CLOSED_MENU = (
    "<html><body style='margin:0'>"
    "<nav style='background:#2d3748;height:80px'><ul style='margin:0'>"
    "<li><a href='#'>Students</a>"
    "<ul id='menu' style='max-height:0;overflow:hidden;margin:0'>"
    "<li><a id='hidden' href='#'>Michigan Ross</a></li></ul></li></ul></nav>"
    "<p><a id='shown' href='#'>Privacy Notice</a></p>"
    "</body></html>"
)


async def test_an_element_that_must_be_seen_in_a_closed_menu_gets_no_screenshot(page) -> None:  # type: ignore[no-untyped-def]
    await page.set_content(_CLOSED_MENU)
    fetcher = _fetcher()

    assert await fetcher._capture_element(page, "#hidden", must_be_seen=True) is None
    shown = await fetcher._capture_element(page, "#shown", must_be_seen=True)
    assert shown is not None and len(_marker_xs(shown)) > 20


# The same menu open, as Click-Through saved the state its "Students"
# button opened. Its link has a script that would hide it again if scripts
# ran in the saved copy.
_OPEN_MENU = _CLOSED_MENU.replace("max-height:0;overflow:hidden", "max-height:none").replace(
    "</body>", "<script>document.getElementById('menu').style.display='none'</script></body>"
)


async def test_an_occurrence_found_after_a_click_is_photographed_in_its_saved_state(page) -> None:  # type: ignore[no-untyped-def]
    """The loaded page has the menu closed again; the saved state has it open."""
    import gzip

    from audit.analyzer.interaction import StateCapture

    by_itself: list[bool] = []

    async def site(route):  # type: ignore[no-untyped-def]
        by_itself.append(await asks_by_itself(route.request))
        await route.fulfill(status=200, content_type="text/html", body=_CLOSED_MENU)

    await page.context.route("https://site.test/**", site)
    await page.goto("https://site.test/")
    capture = StateCapture(
        state_key="students",
        revealed_by="Students",
        path_labels=("Students",),
        html=gzip.compress(_OPEN_MENU.encode() + b"<img src='/seen?token=1'>"),
    )
    screenshots: dict[str, bytes] = {}

    await _fetcher()._capture_in_saved_state(
        page, capture, [("hidden-link", "//a[@id='hidden']", False)], screenshots
    )

    # Photographed open, with its outline, and the saved copy's script did
    # not run (it would have hidden the menu).
    assert len(_marker_xs(screenshots["hidden-link"])) > 20
    # The page loaded by itself. The picture in the copy came up when Axcess clicked.
    assert by_itself == [True, False]
    # The scratch tab is closed again; the crawler's own tab is untouched.
    assert page.context.pages == [page]
    assert await page.locator("#hidden").evaluate("e => e.closest('ul').style.maxHeight") == "0px"


async def test_a_focus_visible_screenshot_shows_the_focus_indicator(page) -> None:  # type: ignore[no-untyped-def]
    """Taken with keyboard focus, after a mouse click as Click-Through leaves it."""
    await page.set_content(
        "<style>a:focus-visible{outline:4px solid rgb(0,0,255);outline-offset:3px}</style>"
        "<p style='margin:80px'>Some text <a id='x' href='#'>A link</a></p>"
    )
    # A mouse click tells the browser the keyboard is not in use, so a plain
    # focus() would not show the :focus-visible ring.
    await page.mouse.click(5, 5)
    fetcher = _fetcher()

    plain = await fetcher._capture_element(page, "#x")
    focused = await fetcher._capture_element(page, "#x", focus=True)

    assert plain is not None and focused is not None
    assert _ring_pixels(focused) > 3 * _ring_pixels(plain)
    # Focus is removed again, so later pictures and checks are unaffected.
    assert await page.evaluate("document.activeElement === document.body")


async def test_an_element_that_takes_no_focus_gets_no_focused_screenshot(page) -> None:  # type: ignore[no-untyped-def]
    await page.set_content("<p id='x' style='margin:80px'>Not focusable</p>")

    assert await _fetcher()._capture_element(page, "#x", focus=True) is None


def _ring_pixels(png: bytes) -> int:
    """Pixels of the test page's pure blue focus ring."""
    image = Image.open(io.BytesIO(png)).convert("RGB")
    return sum(
        1
        for red, green, blue in image.get_flattened_data()
        if blue > 200 and red < 60 and green < 60
    )


# --- Several elements cut out of one screenshot (``_capture_elements``) ----


def _page(*parts: str, doctype: str = "<!doctype html>") -> str:
    return f"{doctype}<body style='margin:0;height:4000px'>{''.join(parts)}</body>"


def _box(
    name: str,
    left: float,
    top: float,
    color: str,
    width: float = 120,
    height: float = 40,
    style: str = "",
) -> str:
    """A box of one colour. Without text, two pictures of it are the same pixel for pixel."""
    return (
        f"<div id='{name}' style='position:absolute;left:{left}px;top:{top}px;"
        f"width:{width}px;height:{height}px;background:{color};{style}'></div>"
    )


async def _alone_and_shared(page, monkeypatch, html, selectors, view_screenshot=None):  # type: ignore[no-untyped-def]
    """The elements' pictures taken one by one, the same by ``_capture_elements``,
    and the screenshots that needed: of a whole "view" or of one "element"."""
    fetcher = _fetcher()
    await page.set_content(html)
    alone = {}
    for selector in selectors:
        png = await fetcher._capture_element(page, selector, center=True)
        if png:
            alone[selector] = png

    await page.goto("about:blank")
    await page.set_content(html)
    taken: list[str] = []
    take = page.screenshot

    async def counted(**kwargs):  # type: ignore[no-untyped-def]
        taken.append("element" if "clip" in kwargs else "view")
        if view_screenshot is not None and "clip" not in kwargs:
            return view_screenshot()
        return await take(**kwargs)

    monkeypatch.setattr(page, "screenshot", counted)
    return alone, await fetcher._capture_elements(page, selectors), taken


def _pixels(pictures: dict[str, bytes]) -> dict[str, tuple[tuple[int, int], bytes]]:
    images = {name: Image.open(io.BytesIO(png)) for name, png in pictures.items()}
    return {name: (image.size, image.convert("RGB").tobytes()) for name, image in images.items()}


def _color(png: bytes, x: int, y: int) -> object:
    return Image.open(io.BytesIO(png)).convert("RGB").getpixel((x, y))


def _inside(png: bytes) -> object:
    """The colour just inside a box: its picture has 56 px of the page around it."""
    return _color(png, 66, 66)


# Without a doctype, and with this common line of CSS, neither <html> nor <body>
# says how far the page has scrolled, so only the window can put it back.
_NO_SIDEWAYS = "<style>html, body { overflow-x: hidden }</style>"


@pytest.mark.parametrize(("doctype", "extra"), [("<!doctype html>", ""), ("", _NO_SIDEWAYS)])
async def test_elements_side_by_side_share_one_screenshot(  # type: ignore[no-untyped-def]
    page, monkeypatch, doctype, extra
) -> None:
    html = _page(
        _box("a", 80, 1000, "teal"),
        _box("b", 400, 1000, "olive"),
        _box("odd", 700.4, 1000.3, "navy", 99.7, 39.6),
        _box("far", 80, 2000, "purple"),
        extra,
        doctype=doctype,
    )

    alone, shared, taken = await _alone_and_shared(
        page, monkeypatch, html, ["#a", "#b", "#odd", "#far"]
    )

    assert taken == ["view", "view"]
    before, after = _pixels(alone), _pixels(shared)
    # Parts of a pixel are smoothed by where the picture begins; its size is not.
    assert before.pop("#odd")[0] == after.pop("#odd")[0]
    assert list(after) == ["#a", "#b", "#far"]
    assert after == before


# MooTools gives every element this scrollTo(), and Prototype.js one like it.
# Asked with the browser's own options to put an element back, it goes to the top.
_SCROLL_TO_OF_A_LIBRARY = """<script>
HTMLElement.prototype.scrollTo = function (x, y) {
  if (/^(?:body|html)$/i.test(this.tagName)) window.scrollTo(x, y);
  else { this.scrollLeft = x; this.scrollTop = y; }
};
</script>"""


@pytest.mark.parametrize("script", ["", _SCROLL_TO_OF_A_LIBRARY])
async def test_an_element_something_would_cover_is_photographed_where_it_shows(  # type: ignore[no-untyped-def]
    page, monkeypatch, script
) -> None:
    """The first view has a banner over one box, and two out of sight in a part that scrolls."""
    fixed = "position:fixed;left:0;right:0;background:black;z-index:1"
    scrolls = "position:absolute;left:600px;top:250px;width:300px;height:150px;overflow:auto"
    html = _page(
        f"<header style='{fixed};top:0;height:90px'></header>",
        f"<footer style='{fixed};bottom:0;height:200px'></footer>",
        _box("first", 80, 150, "teal"),
        _box("under", 80, 600, "olive"),
        f"<div style='{scrolls}'>",
        _box("inside", 60, 500, "purple"),
        _box("lower", 60, 900, "maroon"),
        "</div>",
        script,
    )

    alone, shared, taken = await _alone_and_shared(
        page, monkeypatch, html, ["#first", "#under", "#inside", "#lower"]
    )

    assert taken == ["view"] * 4
    assert _pixels(shared) == _pixels(alone)
    assert [_inside(png) for png in shared.values()] == [
        (0, 128, 128),  # teal
        (128, 128, 0),  # olive
        (128, 0, 128),  # purple
        (128, 0, 0),  # maroon
    ]


async def test_an_element_a_box_cuts_off_is_photographed_where_it_shows(  # type: ignore[no-untyped-def]
    page, monkeypatch
) -> None:
    """To show it, the box scrolls down and the page up by as much: it ends up where it was."""
    html = _page(
        _box("first", 80, 1000, "teal"),
        "<div style='position:absolute;left:400px;top:700px;width:300px;height:200px;"
        "overflow:auto'>",
        _box("cut", 20, 300, "olive"),
        "<div style='height:1000px'></div></div>",
    )

    alone, shared, taken = await _alone_and_shared(page, monkeypatch, html, ["#first", "#cut"])

    assert taken == ["view", "view"]
    assert _pixels(shared) == _pixels(alone)
    assert _inside(shared["#cut"]) == (128, 128, 0)  # olive


def _fails() -> bytes:
    raise RuntimeError("no screenshot")


def _is_no_picture() -> bytes:
    return b"no picture"


def _has_two_pixels_for_one() -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (2560, 1440)).save(output, format="PNG")
    return output.getvalue()


@pytest.mark.parametrize("view_screenshot", [_fails, _is_no_picture, _has_two_pixels_for_one])
async def test_no_picture_is_lost_with_the_shared_screenshot(  # type: ignore[no-untyped-def]
    page, monkeypatch, view_screenshot
) -> None:
    html = _page(
        _box("a", 80, 1000, "teal"), _box("b", 400, 1000, "olive"), _box("far", 80, 2000, "purple")
    )

    alone, shared, taken = await _alone_and_shared(
        page, monkeypatch, html, ["#a", "#b", "#far"], view_screenshot
    )

    assert taken == ["view", "element", "element", "element"]
    assert list(shared) == ["#a", "#b", "#far"]
    assert shared == alone


async def test_elements_the_shared_view_cannot_place_are_taken_alone(page, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Inside a shadow root, or part of a drawing: its box leaves out the line around it."""
    html = _page(
        _box("plain", 80, 300, "teal"),
        "<my-part><template shadowrootmode='open'>",
        _box("deep", 400, 300, "olive"),
        "</template></my-part>",
        "<svg style='position:absolute;left:700px;top:300px'>",
        "<rect id='part' x='9' y='9' width='80' height='40' stroke='red' stroke-width='9'/></svg>",
        "<span id='empty'></span>",
    )

    alone, shared, taken = await _alone_and_shared(
        page, monkeypatch, html, ["#plain", "#deep", "#part", "#empty", "#missing", "a:nth-child("]
    )

    assert taken == ["view", "element", "element"]
    assert list(shared) == ["#plain", "#deep", "#part"]
    assert _pixels(shared) == _pixels(alone)


async def test_an_element_that_is_still_changing_waits_for_a_view_of_its_own(  # type: ignore[no-untyped-def]
    page, monkeypatch
) -> None:
    """One that moves, one that may be fading in, and an image that has not come yet."""
    html = _page(
        "<style>@keyframes turn { to { background: navy } }</style>",
        _box("still", 80, 300, "teal"),
        _box("moving", 400, 300, "olive", style="animation:turn 1s infinite"),
        _box("pale", 700, 300, "purple", style="opacity:.5"),
        "<img id='late' width='120' height='40' style='position:absolute;left:1000px;top:300px'>",
        "<script>Object.defineProperty(late, 'complete', { value: false })</script>",
    )

    selectors = ["#still", "#moving", "#pale", "#late"]
    _, shared, taken = await _alone_and_shared(page, monkeypatch, html, selectors)

    assert taken == ["view"] * 4
    assert list(shared) == selectors


_PART = "<my-part><template shadowrootmode='open'>{}</template></my-part>"
_IMAGE = "<img id='late' width='20' height='40'>"
_MOVES = "<style>@keyframes turn { to { color: navy } }</style>"
_MOVES += "<b id='late' style='animation:turn 1s infinite'>x</b>"


@pytest.mark.parametrize(
    "beside",
    [
        _IMAGE,
        _PART.format(_IMAGE),
        _PART.format(_PART.format(_IMAGE)),
        _PART.format(_MOVES),
        "<iframe width='20' height='40' srcdoc='words'></iframe>",
    ],
    ids=["image", "image in a part", "image in a part of a part", "moves in a part", "frame"],
)
async def test_an_element_waits_for_what_its_picture_shows_beside_it(  # type: ignore[no-untyped-def]
    page, monkeypatch, beside
) -> None:
    """The picture of one at the window's edge goes on further than 56 px on its other side."""
    html = _page(
        _box("other", 800, 300, "teal"),
        _box("edge", 10, 300, "olive", width=40),
        f"<div style='position:absolute;left:120px;top:300px'>{beside}</div>",
        "<script>for (let root = document; root;) {",
        "  const late = root.querySelector('img');",
        "  if (late) Object.defineProperty(late, 'complete', { value: false });",
        "  root = root.querySelector('my-part')?.shadowRoot;",
        "}</script>",
    )

    alone, shared, taken = await _alone_and_shared(page, monkeypatch, html, ["#other", "#edge"])

    assert taken == ["view", "view"]
    assert [Image.open(io.BytesIO(png)).size for png in shared.values()] == [(232, 152), (152, 152)]
    assert shared.keys() == alone.keys()


@pytest.mark.parametrize("selectors", [["#stays", "#goes"], ["#goes", "#stays"]])
@pytest.mark.parametrize("how", ["style.display = 'none'", "remove()"])
async def test_an_element_that_goes_when_the_page_scrolls_gets_no_picture(  # type: ignore[no-untyped-def]
    page, monkeypatch, selectors, how
) -> None:
    """Without a size, its picture would be of the view's top left corner."""
    html = _page(
        _box("stays", 80, 1000, "teal"),
        _box("goes", 400, 1000, "olive"),
        "<script>const it = document.getElementById('goes');",
        f"setInterval(() => {{ if (scrollY) it.{how}; }}, 1)</script>",
    )

    _, shared, taken = await _alone_and_shared(page, monkeypatch, html, selectors)

    assert taken == ["view"]
    assert list(shared) == ["#stays"]


_TALL = "linear-gradient(blue 100px, teal 0, teal calc(100% - 100px), maroon 0)"


@pytest.mark.parametrize("view_screenshot", [None, _fails])
async def test_an_element_taller_than_the_view_shows_its_beginning(  # type: ignore[no-untyped-def]
    page, monkeypatch, view_screenshot
) -> None:
    """Shared and alone, below a header. Not the part the page stands at, which here is its end."""
    await page.set_viewport_size({"width": 1440, "height": 900})
    html = _page(
        _box("header", 0, 0, "black", 1440, 130, "position:fixed;z-index:1"),
        _box("tall", 80, 400, _TALL, height=3000),
        _box("low", 400, 3300, "olive"),
    )

    alone, shared, _ = await _alone_and_shared(
        page, monkeypatch, html, ["#low", "#tall"], view_screenshot
    )

    assert _pixels(shared) == _pixels(alone)
    assert _inside(shared["#tall"]) == (0, 0, 255)


async def test_an_element_taller_than_the_view_is_seen_and_stays_where_a_press_left_it(
    page,
) -> None:  # type: ignore[no-untyped-def]
    fetcher = _fetcher()
    await page.set_content(_page(_box("tall", 80, 400, _TALL, height=3000)))

    # Its own middle is below the view, which must not make it one that is hidden.
    seen = await fetcher._capture_element(page, "#tall", center=True, must_be_seen=True)
    assert seen is not None
    assert _inside(seen) == (0, 0, 255)

    await page.evaluate("scroll(0, 3000)")
    left = await fetcher._capture_element(page, "#tall", center=True, stay=True)
    assert left is not None
    assert _color(left, 66, 390) == (128, 0, 0)  # maroon, its end


async def test_a_low_window_shows_as_much_of_a_tall_element_as_it_can(page) -> None:  # type: ignore[no-untyped-def]
    """The window of the zoom check. Room for a header would leave out a third of the picture."""
    await page.set_viewport_size({"width": 640, "height": 450})
    await page.set_content(_page(_box("tall", 80, 400, _TALL, height=3000)))

    png = await _fetcher()._capture_element(page, "#tall", center=True)

    assert png is not None
    assert Image.open(io.BytesIO(png)).size == (232, 450)
    assert _inside(png) == (0, 0, 255)


async def test_a_page_that_gives_no_screenshot_is_not_asked_for_each_one(  # type: ignore[no-untyped-def]
    page, monkeypatch
) -> None:
    """A frame whose script never ends holds each one for 30 seconds."""
    html = "<!doctype html><html lang='en'><title>Images</title><main><h1>Images</h1>"
    html += "<div id='wide' style='width:900px'>Wider than the zoom check's window</div>"
    html += "<p style='height:900px'><img src='/none.png' width='60' height='40'></p>" * 3

    async def site(route):  # type: ignore[no-untyped-def]
        await route.fulfill(status=200, content_type="text/html", body=html)

    await page.context.route("https://site.test/**", site)
    fetcher = JsFetcher(
        user_agent="test",
        axe_analyzer=AxeAnalyzer.from_bundled(),
        checks=by_key(ResponsiveCheck()),
        capture_screenshots=True,
        shared_context=page.context,
        shared_pages=(page,),
    )
    take = page.screenshot
    asked, stuck = 0, True

    async def screenshot(**kwargs):  # type: ignore[no-untyped-def]
        nonlocal asked
        asked += 1
        if stuck:
            raise playwright.TimeoutError("Timeout 30000ms exceeded.")
        return await take(**kwargs)

    monkeypatch.setattr(page, "screenshot", screenshot)

    assert not (await fetcher.fetch("https://site.test/stuck")).screenshots
    assert asked == 1  # For the zoom check, and none for the three images after it.

    # The same tab's next page starts anew.
    stuck = False
    after = await fetcher.fetch("https://site.test/after")
    images = [v.target_hash for v in after.axe_violations if v.rule_id == "image-alt"]
    assert len(images) == 3
    assert after.screenshots.keys() >= set(images)
    wide = after.checks["responsive"].found
    assert [item.occurrence.target_selector for item in wide if item.picture] == ["div#wide"]


async def test_a_picture_leaves_the_code_of_a_field_as_it_was(page) -> None:  # type: ignore[no-untyped-def]
    """Playwright hides the text cursor by writing to each field's ``style``. The
    saved copy then differed from the code recorded for the field, and the
    inspector called it "No longer here"."""
    code = '<input placeholder="Name"><textarea style="color:red"></textarea>'
    await page.set_content(f"<main>{code}</main>")
    await page.locator("input").focus()

    assert await JsFetcher(user_agent="test")._screenshot(page)

    assert await page.locator("main").inner_html() == code


async def test_the_limit_keeps_the_first_elements_that_give_a_picture(page, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(js_fetcher, "MAX_SHOTS_PER_PAGE", 3)
    images = ["<img src='/none.png' width='1' height='1'>"] * 2
    images += ["<p><img src='/none.png' width='60' height='40'></p>"] * 5
    html = (
        "<!doctype html><html lang='en'><title>Images</title>"
        f"<main><h1>Images</h1>{''.join(images)}</main></html>"
    )

    async def site(route):  # type: ignore[no-untyped-def]
        await route.fulfill(status=200, content_type="text/html", body=html)

    await page.context.route("https://site.test/**", site)
    result = await JsFetcher(
        user_agent="test",
        axe_analyzer=AxeAnalyzer.from_bundled(),
        capture_screenshots=True,
        shared_context=page.context,
    ).fetch("https://site.test/")

    found = [v.target_hash for v in result.axe_violations if v.rule_id == "image-alt"]
    assert len(found) == 7
    assert list(result.screenshots) == found[2:5]
