"""Browser tests for the report Images tab: axe, and keyboard-only use.

The keyboard test runs the whole flow a person without a mouse would: move
to the group row, choose a group, reach a row's "Check alt text" button,
press it, hear the progress and the answer, and land on the answer. The
local model is a stub: these tests never contact Ollama.

The tests of "Suggest alt text for all images" are at the end. The stub
answers there only when a test lets it, so each state of the card stays on
screen long enough to check its words, where focus is, what the live region
said, and axe.
"""

from __future__ import annotations

import asyncio
import io
import os
import re
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from audit.analyzer.ollama_base import OllamaError
from audit.analyzer.vlm import alt_check
from audit.analyzer.vlm.alt_check import AltCheckInput, AltCheckResult
from audit.db import repo
from audit.db.schema import connect
from audit.web import alt_check_all

from ._dialogs import escape_then_press_at_once
from .test_accessibility_axe import _render_violations, _run_axe
from .test_control_text_purpose import _vague_controls
from .test_report_images import _Gate, _other_report, _photo, _set_scan_status
from .test_table_scrollbar import _SCROLLBAR_HEIGHT

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")


class _StubChecker:
    prompt_version = "v1-test"
    # For the tests of "Suggest alt text for all images". ``gate`` holds the
    # answers back until a test lets images through. ``cannot_answer`` names
    # alt texts: the model gives no usable answer for an image that has one.
    gate: _Gate | None = None
    cannot_answer: frozenset[str | None] = frozenset()

    def __init__(self, client: Any, *, model: str, **_: Any) -> None:
        self.model = model

    async def check(self, image_bytes: bytes, given: AltCheckInput) -> AltCheckResult:
        while self.gate is not None and not self.gate.take():
            await asyncio.sleep(0.02)
        if given.alt_text in self.cannot_answer:
            raise OllamaError("the model did not return valid JSON")
        return AltCheckResult(
            verdict="needs_better",
            reason="Says too little about the photo.",
            suggestion="Students talking outside Haven Hall",
            model=self.model,
            prompt_version=self.prompt_version,
        )


@pytest.fixture
def images_server(
    request: pytest.FixtureRequest,
    seeded_db: tuple[Path, Path, int],
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[str, int]:
    """A live server whose alt text check is a stub, with one photo to check."""
    db_path, blob_dir, scan_id = seeded_db
    _photo(db_path, blob_dir, scan_id, alt="Campus")
    monkeypatch.setenv("AUDIT_ALT_CHECK_MODEL", "stub:1")
    monkeypatch.setattr(alt_check, "OllamaAltChecker", _StubChecker)
    assert os.environ["AUDIT_ALT_CHECK_MODEL"] == "stub:1"
    return request.getfixturevalue("live_server")


@pytest.mark.parametrize("group", ["with_text", "missing_alt", "with_alt"])
async def test_images_tab_has_no_axe_violations(
    images_server: tuple[str, int], new_page: Any, group: str
) -> None:
    base, scan_id = images_server
    page = await new_page()
    try:
        await page.goto(
            f"{base}/app/scans/{scan_id}/images?group={group}", wait_until="networkidle"
        )
        await page.wait_for_selector("main#main table", timeout=5000)
        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)
    finally:
        await page.context.close()


async def _tab_to(page: Any, name: str, limit: int = 80) -> None:
    for _ in range(limit):
        await page.keyboard.press("Tab")
        text = await page.evaluate("() => (document.activeElement?.textContent || '').trim()")
        if text.startswith(name):
            return
    raise AssertionError(f"Tab never reached {name!r}")


async def test_images_tab_works_by_keyboard_alone(
    images_server: tuple[str, int], new_page: Any
) -> None:
    base, scan_id = images_server
    page = await new_page()
    try:
        await page.goto(f"{base}/app/scans/{scan_id}/images", wait_until="networkidle")
        tabs = page.get_by_role("navigation", name="Report views")
        await playwright_async.expect(tabs.get_by_role("link", name="Images")).to_have_attribute(
            "aria-current", "page"
        )

        await _tab_to(page, "Images with alt text")
        await page.keyboard.press("Enter")
        group = page.get_by_role("button", name="Images with alt text", exact=False)
        await playwright_async.expect(group).to_have_attribute("aria-pressed", "true")
        await page.wait_for_url("**group=with_alt**")

        await _tab_to(page, "Check alt text")
        await page.keyboard.press("Enter")

        status = page.locator("#report-images-announcer")
        await playwright_async.expect(status).to_contain_text("Done: students.png")
        focused = page.locator(":focus")
        await playwright_async.expect(focused).to_contain_text(
            "Students talking outside Haven Hall"
        )
        await playwright_async.expect(focused).to_contain_text("Check it before you use it")
        row = page.get_by_role("row", name="students.png", exact=False)
        await playwright_async.expect(row).to_contain_text("Needs better alt text")
        await playwright_async.expect(row).to_contain_text("Local AI model")
        # The suggestion, its copy button and the AI note pass axe (AAA).
        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)
        await page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=base)
        # The name changes from "Copy alt text" to "Copied", so match both.
        copy = row.get_by_role(
            "button", name=re.compile(r"^(Copy alt text|Copied) for students\.png")
        )
        await copy.focus()
        await page.keyboard.press("Enter")
        await playwright_async.expect(copy).to_contain_text("Copied")
        pasted = await page.evaluate("() => navigator.clipboard.readText()")
        assert pasted == "Students talking outside Haven Hall"

        # Plain http on a network address has no clipboard API: the older
        # copy method still copies the text, and focus stays on the button.
        await page.reload()
        await page.evaluate(
            """() => {
              Object.defineProperty(
                navigator, "clipboard", { configurable: true, value: undefined }
              );
              document.addEventListener("copy", () => {
                window.__copied = document.activeElement && document.activeElement.value;
              });
            }"""
        )
        copy = page.get_by_role(
            "button", name=re.compile(r"^(Copy alt text|Copied) for students\.png")
        )
        await copy.focus()
        await page.keyboard.press("Enter")
        await playwright_async.expect(copy).to_contain_text("Copied")
        assert await page.evaluate("window.__copied") == "Students talking outside Haven Hall"
        assert await copy.evaluate("el => el === document.activeElement")
    finally:
        await page.context.close()


async def _photo_page(page: Any, base: str, scan_id: int) -> None:
    """Open the photo's own page from its row in the Images table."""
    await page.goto(f"{base}/app/scans/{scan_id}/images?group=with_alt", wait_until="networkidle")
    row = page.get_by_role("row").filter(has_text="students.png")
    await row.get_by_role("link", name=re.compile(r"^students\.png\s*, full details$")).click()
    await page.wait_for_url(re.compile(r"/images/\d+\?"))
    await playwright_async.expect(
        page.get_by_role("heading", level=1, name="students.png")
    ).to_be_visible()


async def test_the_images_table_counts_pages_and_links_each_image(
    images_server: tuple[str, int], new_page: Any
) -> None:
    """Each image's thumbnail and name are one link to its page, and the
    table counts its pages; it no longer names one of them (2026-11-16)."""
    base, scan_id = images_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        await page.goto(
            f"{base}/app/scans/{scan_id}/images?group=with_alt", wait_until="networkidle"
        )
        table = page.get_by_role("table")
        await playwright_async.expect(
            table.get_by_role("columnheader", name="Pages it appears on")
        ).to_be_visible()
        await playwright_async.expect(
            table.get_by_role("columnheader", name="Where it appears")
        ).to_have_count(0)
        row = table.get_by_role("row").filter(has_text="students.png")
        # One link per image: the thumbnail and the name together.
        await playwright_async.expect(row.get_by_role("link")).to_have_count(1)
        # The last column (2026-11-16), as on the Documents tab.
        await playwright_async.expect(row.get_by_role("cell").last).to_have_text("1")
        headers = await table.get_by_role("columnheader").all_inner_texts()
        assert headers[-1].strip() == "Pages it appears on", headers
        # Most of the room goes to the text in the image (2026-12-08), and the
        # alt text it is compared with is as wide (2026-12-18).
        widths = {}
        for name in ("Text in the image", "Current alt text", "Suggested alt text"):
            box = await table.get_by_role("columnheader", name=name).bounding_box()
            assert box
            widths[name] = box["width"]
        assert widths["Text in the image"] > widths["Suggested alt text"], widths
        assert abs(widths["Text in the image"] - widths["Current alt text"]) <= 1, widths
        await _photo_page(page, base, scan_id)
        await playwright_async.expect(
            page.get_by_text("Text in the image", exact=True)
        ).to_be_visible()
        await playwright_async.expect(
            page.get_by_text("Current alt text", exact=True)
        ).to_be_visible()
        await playwright_async.expect(
            page.get_by_text("Alt text verdict", exact=True)
        ).to_be_visible()
        await playwright_async.expect(
            page.get_by_text("Suggested alt text", exact=True)
        ).to_be_visible()
        await playwright_async.expect(
            page.get_by_role("heading", level=2, name=re.compile(r"^Pages it appears on\s*1 page$"))
        ).to_be_visible()
        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)
    finally:
        await page.context.close()


async def test_image_viewer_opens_and_closes(images_server: tuple[str, int], new_page: Any) -> None:
    """ "View larger image" on the image's page opens it large; Escape or the
    close button shuts it, and focus returns to the button."""
    base, scan_id = images_server
    page = await new_page()
    try:
        await _photo_page(page, base, scan_id)
        await page.get_by_role("button", name=re.compile(r"^View larger image")).focus()
        opener = await page.evaluate("() => document.activeElement.textContent.trim()")
        await page.keyboard.press("Enter")
        viewer = page.get_by_role("dialog")
        await playwright_async.expect(viewer).to_be_visible()
        await playwright_async.expect(viewer.get_by_role("heading", level=2)).to_be_visible()
        await playwright_async.expect(viewer).to_contain_text("Current alt text")
        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)

        await page.keyboard.press("Escape")
        await playwright_async.expect(viewer).to_be_hidden()
        assert await page.evaluate("() => document.activeElement.textContent.trim()") == opener

        await page.keyboard.press("Enter")
        await playwright_async.expect(viewer).to_be_visible()
        await viewer.get_by_role("button", name="Close image viewer").click()
        await playwright_async.expect(viewer).to_be_hidden()
    finally:
        await page.context.close()


async def test_the_image_page_keeps_what_it_shows_in_its_address(
    images_server: tuple[str, int], new_page: Any
) -> None:
    """Plan step 11: the larger image and the pages table's sort and search
    are in the address, so a link (``axcess open``, a shared one) opens the
    page as it was shown, and closing or changing them updates the address."""
    base, scan_id = images_server
    page = await new_page()
    try:
        await _photo_page(page, base, scan_id)
        address = re.sub(r"\?.*$", "", page.url)

        await page.get_by_role("button", name=re.compile(r"^View larger image")).click()
        await page.wait_for_url(re.compile(r"[?&]view=larger(&|$)"))
        await page.get_by_role("dialog").get_by_role("button", name="Close image viewer").click()
        await playwright_async.expect(page.get_by_role("dialog")).to_be_hidden()
        assert "view=larger" not in page.url

        await page.goto(f"{address}?view=larger&sort=title_desc&q=nothing-matches")
        viewer = page.get_by_role("dialog")
        await playwright_async.expect(viewer).to_be_visible()
        await viewer.get_by_role("button", name="Close image viewer").click()
        expect = playwright_async.expect
        search = page.get_by_role("searchbox", name="Search pages")
        await expect(search).to_have_value("nothing-matches")
        await expect(page.get_by_text("No pages match that search.")).to_be_visible()
        await expect(page.get_by_text("Sorted by Page title, Z to A.")).to_be_visible()
    finally:
        await page.context.close()


async def test_image_viewer_reopens_when_pressed_right_after_escape(
    images_server: tuple[str, int], new_page: Any
) -> None:
    """Escape, then "View larger image" before React hears the dialog
    closed, still opens it. ``requestClose()`` is what Escape does (a cancel
    event, then close); the press comes in the same task, before the close
    event's turn. Before 2026-11-30 the viewer stayed shut: the press set
    "open" while it still was, and the late close set it false (the CI
    failure of test_image_viewer_opens_and_closes on a slow runner)."""
    base, scan_id = images_server
    page = await new_page()
    try:
        await _photo_page(page, base, scan_id)
        await page.get_by_role("button", name=re.compile(r"^View larger image")).click()
        viewer = page.get_by_role("dialog")
        await playwright_async.expect(viewer).to_be_visible()
        await page.evaluate(
            """() => {
                document.querySelector('dialog[open]').requestClose();
                [...document.querySelectorAll('button')]
                  .find(b => b.textContent.startsWith('View larger image')).click();
            }"""
        )
        await page.wait_for_timeout(500)
        await playwright_async.expect(viewer).to_be_visible()
    finally:
        await page.context.close()


async def test_image_viewer_stays_open_when_the_browser_reports_the_last_close_late(
    images_server: tuple[str, int], new_page: Any
) -> None:
    """The browser says "closed" up to 70 ms after the viewer shut. A press on
    "View larger image" in between opened it, and that report then shut it
    (2026-12-17). Here the press always comes in between."""
    base, scan_id = images_server
    page = await new_page()
    try:
        await _photo_page(page, base, scan_id)
        await page.get_by_role("button", name=re.compile(r"^View larger image")).click()
        viewer = page.get_by_role("dialog")
        await playwright_async.expect(viewer).to_be_visible()
        await escape_then_press_at_once(page, button="View larger image")
        await playwright_async.expect(viewer).to_be_visible()
        # It still shuts, and stays shut, when nothing is pressed.
        await viewer.get_by_role("button", name="Close image viewer").click()
        await page.wait_for_timeout(500)
        await playwright_async.expect(viewer).to_be_hidden()
        assert "view=larger" not in page.url
    finally:
        await page.context.close()


async def test_image_viewer_zooms_and_scrolls_by_keyboard(
    images_server: tuple[str, int], new_page: Any
) -> None:
    """Zoom out and Zoom in step the picture from 100% to 400%; zoomed, it
    scrolls in a named region in the Tab order, with the app's scroll bars;
    a button at its limit stays focusable (2026-11-17)."""
    base, scan_id = images_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        # The saved photo is 4 by 4 pixels, too small to need scrolling even
        # at 400%, so the viewer is given a 1200 by 900 picture instead.
        large = io.BytesIO()
        Image.new("RGB", (1200, 900), (90, 120, 160)).save(large, format="PNG")
        await page.route(
            "**/blobs/**",
            lambda route: route.fulfill(body=large.getvalue(), content_type="image/png"),
        )
        await _photo_page(page, base, scan_id)
        await page.get_by_role("button", name=re.compile(r"^View larger image")).click()
        viewer = page.get_by_role("dialog")
        await playwright_async.expect(viewer).to_be_visible()
        status = viewer.get_by_role("status")
        zoom_in = viewer.get_by_role("button", name="Zoom in on the image")
        zoom_out = viewer.get_by_role("button", name="Zoom out of the image")
        await playwright_async.expect(status).to_have_text("Shown at 100%")
        await playwright_async.expect(zoom_out).to_have_attribute("aria-disabled", "true")
        # Fitted: no region named "zoomed in", and no Tab stop.
        region = viewer.get_by_role("region", name=re.compile(r", zoomed in$"))
        await playwright_async.expect(region).to_have_count(0)

        picture = viewer.locator("img")
        fitted = await picture.evaluate("el => el.getBoundingClientRect().width")
        await zoom_in.focus()
        for shown in ("150%", "200%", "300%", "400%"):
            await page.keyboard.press("Enter")
            await playwright_async.expect(status).to_have_text(f"Shown at {shown}")
        # At its limit: still focused, says it is unavailable, does nothing.
        await playwright_async.expect(zoom_in).to_have_attribute("aria-disabled", "true")
        await page.keyboard.press("Enter")
        await playwright_async.expect(status).to_have_text("Shown at 400%")
        assert await zoom_in.evaluate("el => el === document.activeElement")
        # Four times the fitted width.
        width = await picture.evaluate("el => el.getBoundingClientRect().width")
        assert abs(width - 4 * fitted) <= 2, (fitted, width)

        # Zoomed: the region scrolls both ways and takes a Tab stop.
        await playwright_async.expect(region).to_have_attribute("tabindex", "0")
        # With the app's scroll bars: every scroll area has them (styles.css).
        assert await page.evaluate(_SCROLLBAR_HEIGHT) == "24px"
        sizes = await region.evaluate(
            "el => [el.scrollWidth > el.clientWidth, el.scrollHeight > el.clientHeight]"
        )
        assert sizes == [True, True], sizes
        await region.focus()
        before = await region.evaluate("el => el.scrollLeft")
        await page.keyboard.press("ArrowRight")
        await page.wait_for_function(
            "([el, x]) => el.scrollLeft > x", arg=[await region.element_handle(), before]
        )
        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)

        await zoom_out.click()
        await playwright_async.expect(status).to_have_text("Shown at 300%")
    finally:
        await page.context.close()


_IMAGES_HELP = "What does the Images tab show?"
# The numbers' labels for more than one image; one image takes the verdict's
# own label ("Needs alt text").
_VERDICT_NUMBER_LABELS = {
    "needs_alt": ("Needs alt text", "Need alt text"),
    "needs_better": ("Needs better alt text", "Need better alt text"),
    "not_checked": ("Needs a person to check", "Need a person to check"),
    "good": ("Good alt text", "Good alt text"),
}


async def test_images_tab_numbers_and_help(images_server: tuple[str, int], new_page: Any) -> None:
    """The Images tab's numbers in the Issues tab's style, and its explanation
    behind a "?" after the heading (2026-11-16)."""
    base, scan_id = images_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        await page.goto(f"{base}/app/scans/{scan_id}/images", wait_until="networkidle")
        body = await (
            await page.request.get(f"{base}/api/scans/{scan_id}/images?group=with_text")
        ).json()
        groups = (body["counts"]["missing_alt"], body["counts"]["with_alt"])
        total = sum(g["total"] for g in groups)
        assert total > 0, body["counts"]

        # One number per verdict that has any, after the images found, in the
        # verdict filter's order; every number is the whole report's.
        expected = [("Image found" if total == 1 else "Images found", total)]
        for key in ("needs_alt", "needs_better", "not_checked", "good"):
            n = sum(g[key] for g in groups)
            if n:
                expected.append((_VERDICT_NUMBER_LABELS[key][0 if n == 1 else 1], n))
        numbers = page.locator("main dl").first
        await playwright_async.expect(numbers.get_by_role("term")).to_have_text(
            [label for label, _ in expected]
        )
        await playwright_async.expect(numbers.get_by_role("definition")).to_have_text(
            [f"{n:,}" for _, n in expected]
        )
        # The explanation is no longer on screen until asked for.
        await playwright_async.expect(page.get_by_text("Each verdict is a lead")).to_be_hidden()

        tip = page.get_by_role("button", name=_IMAGES_HELP, exact=True)
        box = await tip.bounding_box()
        assert box and box["height"] >= 44 and box["width"] >= 44, box
        # After the heading, not inside it.
        await playwright_async.expect(
            page.get_by_role("heading", level=1, name="Images", exact=True)
        ).to_be_visible()
        await tip.focus()
        await page.keyboard.press("Enter")
        await playwright_async.expect(tip).to_have_attribute("aria-expanded", "true")
        panel = page.locator("[popover]:popover-open")
        await playwright_async.expect(panel).to_contain_text("One image can be in two groups")
        await playwright_async.expect(panel).to_contain_text(
            "No verdict proves that the site meets accessibility standards."
        )
        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)
        await page.keyboard.press("Escape")
        await playwright_async.expect(panel).to_have_count(0)
        await playwright_async.expect(tip).to_be_focused()
    finally:
        await page.context.close()


async def test_an_image_opens_in_the_inspector_outlined(
    images_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    new_page: Any,
) -> None:
    """A page in the image's "Pages it appears on" opens the inspector with
    that image outlined (``?image=`` its content hash; 2026-11-16), and the
    Images tab's trail ends at the report, like Issues (ReportCrumb.tsx)."""
    import gzip
    import sqlite3

    base, scan_id = images_server
    db_path = seeded_db[0]
    conn = sqlite3.connect(db_path)
    try:
        page_id = conn.execute(
            "SELECT id FROM pages WHERE scan_id = ? ORDER BY id LIMIT 1", (scan_id,)
        ).fetchone()[0]
        content_hash = conn.execute(
            "SELECT content_hash FROM images WHERE src_url_canonical LIKE '%students.png'"
        ).fetchone()[0]
        capture = (
            "<!doctype html><html><head><title>Campus</title></head><body>"
            "<p>Our students</p>"
            '<img src="http://example.com/students.png" alt="Campus" width="40" height="40">'
            "</body></html>"
        )
        conn.execute(
            "UPDATE pages SET rendered_html = ? WHERE id = ?",
            (gzip.compress(capture.encode()), page_id),
        )
        # The saved copy holds this one image, so it is the first: the
        # inspector finds an image by its place among the page's images.
        conn.execute(
            "UPDATE page_images SET position = 0 WHERE page_id = ? AND image_id = "
            "(SELECT id FROM images WHERE content_hash = ?)",
            (page_id, content_hash),
        )
        conn.commit()
    finally:
        conn.close()

    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        await page.goto(
            f"{base}/app/scans/{scan_id}/images?group=with_alt", wait_until="networkidle"
        )
        trail = page.get_by_role("navigation", name="Breadcrumb")
        await playwright_async.expect(trail.locator("[aria-current=page]")).not_to_have_text(
            "Images"
        )
        await _photo_page(page, base, scan_id)
        # The image's page sits under Images in the trail.
        await playwright_async.expect(trail.get_by_role("link", name="Images")).to_be_visible()
        link = page.get_by_role(
            "link", name=re.compile("opens the saved copy with students.png marked")
        )
        href = await link.get_attribute("href")
        assert href and f"image={content_hash}" in href, href
        await link.click()
        await page.wait_for_url(f"**/pages/{page_id}/inspect?**")
        frame = page.frame_locator("iframe[title^='Saved copy']")
        await playwright_async.expect(frame.locator(".axcess-inspect-highlight")).to_have_count(1)
        # From the inspector, the trail leads back to the Images tab.
        await playwright_async.expect(trail.get_by_role("link", name="Images")).to_be_visible()
    finally:
        await page.context.close()


async def test_a_pages_details_link_to_open_only_an_image_that_has_an_address(
    images_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """A drawing in the page code (SVG) is not a file, so its card has no
    "Open the image" link, the same as on the image's own page (PageEvidence.tsx)."""
    base, scan_id = images_server
    conn = connect(seeded_db[0])
    try:
        [page_id] = conn.execute(
            "SELECT MIN(id) FROM pages WHERE scan_id = ?", (scan_id,)
        ).fetchone()
        marker = "inline-svg://http://example.com/#0"
        drawing = repo.upsert_image(
            conn,
            content_hash="d" * 64,
            src_url=marker,
            mime="image/svg+xml",
            bytes_len=None,
            width=None,
            height=None,
            blob_path=None,
            has_svg_text=True,
            scan_id=scan_id,
        )
        repo.upsert_page_image(
            conn,
            page_id=page_id,
            image_id=drawing,
            alt_text="Open today",
            role=None,
            context_snippet="Open today",
            position=20,
            src_url=marker,
        )
    finally:
        conn.close()

    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        await page.goto(f"{base}/app/scans/{scan_id}/pages/{page_id}", wait_until="networkidle")
        await playwright_async.expect(page.get_by_text("“Open today”")).to_be_visible()
        links = page.get_by_role("link", name=re.compile("^Open the image"))
        await playwright_async.expect(links).to_have_count(3)
        # The drawing is the fourth of the page's images.
        assert [words.split(", ")[1:3] for words in await links.all_text_contents()] == [
            ["image 1 of 4", "banner.png"],
            ["image 2 of 4", "logo.png"],
            ["image 3 of 4", "students.png"],
        ]
    finally:
        await page.context.close()


async def test_with_the_check_off_a_shared_server_says_who_can_turn_it_on(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """No model set: the tab says the check is off. On a shared server there
    is no Settings > AI features page, so it offers no link to one."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        await page.goto(f"{base}/app/scans/{scan_id}/images", wait_until="networkidle")
        await playwright_async.expect(
            page.get_by_text("The local AI check is off, so no alt text can be suggested here.")
        ).to_be_visible()
        await playwright_async.expect(
            page.get_by_text("The person who runs Axcess can turn it on.")
        ).to_be_visible()
        await playwright_async.expect(
            page.get_by_role("link", name=re.compile(r"local AI|AI features"))
        ).to_have_count(0)
        # And no "Suggest alt text for all images" card: this message is the
        # one place that says the check is off.
        await playwright_async.expect(
            page.get_by_role("region", name="Suggested alt text")
        ).to_have_count(0)
        await playwright_async.expect(
            page.get_by_role("button", name=re.compile(r"^Suggest alt text for (all|the) "))
        ).to_have_count(0)

        # "Don't show again" hides the message, here and after a reload; the
        # rows still say the check is off, and focus lands on the table.
        hide = page.get_by_role("button", name=re.compile("^Don\u2019t show again"))
        await hide.click()
        message = page.get_by_text(
            "The local AI check is off, so no alt text can be suggested here."
        )
        await playwright_async.expect(message).to_have_count(0)
        await playwright_async.expect(page.locator("#report-images-table")).to_be_focused()
        await playwright_async.expect(
            page.get_by_text("Local AI check is off").first
        ).to_be_visible()
        await page.reload(wait_until="networkidle")
        await playwright_async.expect(message).to_have_count(0)

        # Settings shows it again.
        await page.goto(f"{base}/app/settings", wait_until="networkidle")
        group = page.get_by_role(
            "radiogroup", name=re.compile("^Message that the local AI check is off")
        )
        await group.get_by_role("radio", name="Show").check()
        await page.goto(f"{base}/app/scans/{scan_id}/images", wait_until="networkidle")
        await playwright_async.expect(message).to_be_visible()
    finally:
        await page.context.close()


# "Suggest alt text for all images" (components/SuggestAllAltText.tsx).
#
# The seeded report has three images the model can look at. A run asks about
# them in the Images table's order: banner.png (no alt attribute), then
# students.png (alt text "Campus"), then logo.png (alt text "Acme Corp").

# The card asks the server where a run stands every five seconds, so what a
# run did shows within that time, not at once.
_CARD_WAIT_MS = 15_000
_SUGGESTION = "Students talking outside Haven Hall"
_START_ALL = "Suggest alt text for all 3 images"
_STOP = "Stop suggesting alt text"


@pytest.fixture
def gate(monkeypatch: pytest.MonkeyPatch) -> _Gate:
    """Holds the stub model's answers until the test lets images through."""
    held = _Gate()
    monkeypatch.setattr(_StubChecker, "gate", held)
    return held


def _card(page: Any) -> Any:
    return page.get_by_role("region", name="Suggested alt text", exact=True)


async def _expect_progress(card: Any, words: str, **kwargs: Any) -> None:
    """The card's progress bar shows, named by its <label> with ``words``.

    Found by its label, not with get_by_role(name=...): Playwright 1.58
    names a <progress> without its <label>, so that finds nothing, while
    Chromium's own accessibility tree takes the name from the label
    (checked on 145.0.7632.6, 2026-12-14).
    """
    bar = card.get_by_label(words, exact=True)
    await playwright_async.expect(bar).to_be_visible(**kwargs)
    await playwright_async.expect(bar).to_have_role("progressbar")


async def _state_is_accessible(page: Any) -> None:
    """axe finds nothing, and every button and link says what it does."""
    violations = await _run_axe(page)
    assert not violations, _render_violations(violations)
    assert not await _vague_controls(page)


async def test_suggest_all_alt_text_works_by_keyboard_alone(
    images_server: tuple[str, int], gate: _Gate, new_page: Any
) -> None:
    """Start, watch the table fill in, stop, carry on and finish, without a mouse."""
    expect = playwright_async.expect
    base, scan_id = images_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        await page.goto(f"{base}/app/scans/{scan_id}/images", wait_until="networkidle")
        card = _card(page)
        heading = card.get_by_role("heading", level=2, name="Suggested alt text")
        announcer = page.locator("#report-images-announcer")
        banner = page.get_by_role("row").filter(has_text="banner.png")
        logo = page.get_by_role("row").filter(has_text="logo.png")

        # Before a run: the card says what will happen, before the button.
        await expect(heading).to_be_visible()
        await expect(card).to_contain_text(
            "The local AI model can write alt text for the 3 images in this report "
            "that have none suggested yet."
        )
        await expect(card).to_contain_text(
            "It looks at one image at a time, and one image can take a minute or more. "
            "You can stop it and carry on later."
        )
        # It acts on the whole report, so it comes before the group buttons.
        group = page.get_by_role("button", name=re.compile(r"^Images with alt text"))
        card_box, group_box = await card.bounding_box(), await group.bounding_box()
        assert card_box and group_box and card_box["y"] < group_box["y"]
        await _state_is_accessible(page)

        # Start it. The button is replaced, so focus goes to the heading.
        await _tab_to(page, _START_ALL)
        start_box = await page.locator(":focus").bounding_box()
        assert start_box and start_box["height"] >= 44, start_box
        await page.keyboard.press("Enter")
        await expect(heading).to_be_focused()
        await expect(announcer).to_contain_text(
            "Started. The local AI model is writing alt text for 3 images, one at a time."
        )
        await _expect_progress(card, "0 of 3 suggestions written")
        await expect(card).to_contain_text("Time left: the estimate appears after three images")
        await expect(card).to_contain_text(
            "You can leave this page. It keeps going while Axcess is open."
        )
        # The row the run is on says so, in its own button's words.
        await expect(
            banner.get_by_role("button", name="Checking… for banner.png")
        ).to_have_attribute("aria-disabled", "true", timeout=_CARD_WAIT_MS)

        # Stop is the next Tab stop, and it is there the whole time.
        await page.keyboard.press("Tab")
        stop = card.get_by_role("button", name=_STOP)
        await expect(stop).to_be_focused()
        stop_box = await stop.bounding_box()
        assert stop_box and stop_box["height"] >= 44, stop_box
        await _state_is_accessible(page)

        # One image is answered: the table fills in by itself, the live
        # region says how far the run is, and focus stays where it was.
        gate.allow(1)
        await _expect_progress(card, "1 of 3 suggestions written", timeout=_CARD_WAIT_MS)
        await expect(banner).to_contain_text(_SUGGESTION, timeout=_CARD_WAIT_MS)
        await expect(announcer).to_contain_text("1 of 3 suggestions written.")
        await expect(stop).to_be_focused()

        # Stop it. What was written stays, and the rest is on offer.
        await page.keyboard.press("Enter")
        await expect(heading).to_be_focused()
        stopped = "Stopped at 1 of 3 images. 1 suggestion is saved."
        await expect(card).to_contain_text(stopped)
        await expect(announcer).to_contain_text(stopped)
        await expect(card.get_by_role("progressbar")).to_have_count(0)
        carry_on = card.get_by_role("button", name="Suggest alt text for the 2 images left")
        await expect(carry_on).to_be_visible()
        await _state_is_accessible(page)

        # Carry on with the rest.
        gate.allow(None)
        await page.keyboard.press("Tab")
        await expect(carry_on).to_be_focused()
        await page.keyboard.press("Enter")
        await expect(heading).to_be_focused()
        done = (
            "Done. The local AI model wrote alt text for 2 images. "
            "Check each one before you use it."
        )
        await expect(card).to_contain_text(done, timeout=_CARD_WAIT_MS)
        await expect(announcer).to_contain_text(done)
        await expect(logo).to_contain_text(_SUGGESTION, timeout=_CARD_WAIT_MS)
        # Nothing is left to ask about, so the card offers no button.
        await expect(card.get_by_role("button")).to_have_count(0)
        # The run ended by itself with focus on the heading: it is still there.
        await expect(heading).to_be_focused()
        await _state_is_accessible(page)
    finally:
        await page.context.close()


async def test_suggest_all_leaves_focus_where_the_person_moved_while_it_started(
    images_server: tuple[str, int], gate: _Gate, new_page: Any
) -> None:
    """Start moves focus to the heading only if focus is still on the button.

    A person who presses Start and goes on with Tab before the answer comes
    keeps their place (review of 2026-12-15; SC 2.4.3 Focus Order).
    """
    expect = playwright_async.expect
    base, scan_id = images_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    answer = asyncio.Event()

    async def held_start(route: Any) -> None:
        if route.request.method == "POST":
            await answer.wait()
        await route.continue_()

    focused_text = "() => (document.activeElement?.textContent || '').trim()"
    try:
        await page.goto(f"{base}/app/scans/{scan_id}/images", wait_until="networkidle")
        await page.route(f"**/api/scans/{scan_id}/images/alt-check-all", held_start)
        card = _card(page)
        heading = card.get_by_role("heading", level=2, name="Suggested alt text")

        await _tab_to(page, _START_ALL)
        await page.keyboard.press("Enter")
        # The start is on its way; the person moves on.
        await page.keyboard.press("Tab")
        moved_to = await page.evaluate(focused_text)
        assert moved_to and not moved_to.startswith(_START_ALL), moved_to

        answer.set()
        await expect(card.get_by_role("button", name=_STOP)).to_be_visible(timeout=_CARD_WAIT_MS)
        await expect(heading).not_to_be_focused()
        assert await page.evaluate(focused_text) == moved_to
    finally:
        answer.set()
        await page.context.close()


async def test_suggest_all_marks_the_rows_the_model_could_not_answer(
    images_server: tuple[str, int], monkeypatch: pytest.MonkeyPatch, new_page: Any
) -> None:
    """An image the model cannot answer is counted in the card and marked in its row."""
    expect = playwright_async.expect
    # The photo: its alt text is "Campus".
    monkeypatch.setattr(_StubChecker, "cannot_answer", frozenset({"Campus"}))
    base, scan_id = images_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        await page.goto(
            f"{base}/app/scans/{scan_id}/images?group=with_alt", wait_until="networkidle"
        )
        card = _card(page)
        await card.get_by_role("button", name=_START_ALL).click()
        await expect(card).to_contain_text(
            "Done. The local AI model wrote alt text for 2 images. "
            "Check each one before you use it.",
            timeout=_CARD_WAIT_MS,
        )
        await expect(card).to_contain_text(
            "1 image could not be answered, and its row in the table says so. "
            "You can ask again, or write its alt text by hand."
        )
        await expect(
            card.get_by_role("button", name="Suggest alt text for the 1 image left")
        ).to_be_visible()

        # The note is tied to the row's button, so a screen reader says it
        # with the button.
        note = (
            "The local AI model could not answer for this image. "
            "Ask again, or write its alt text by hand."
        )
        row = page.get_by_role("row").filter(has_text="students.png")
        ask = row.get_by_role("button", name="Check alt text for students.png")
        await expect(ask).to_have_accessible_description(note, timeout=_CARD_WAIT_MS)
        await expect(row).to_contain_text(note)
        # The other image of this group was answered.
        await expect(page.get_by_role("row").filter(has_text="logo.png")).to_contain_text(
            _SUGGESTION
        )
        await _state_is_accessible(page)
    finally:
        await page.context.close()


async def test_a_rows_own_check_takes_one_off_the_cards_count(
    images_server: tuple[str, int], new_page: Any
) -> None:
    """The card counts the images with no suggestion yet. A suggestion asked
    for from a row's own button makes that one fewer, in the card's sentence
    and on its button."""
    expect = playwright_async.expect
    base, scan_id = images_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        await page.goto(
            f"{base}/app/scans/{scan_id}/images?group=with_alt", wait_until="networkidle"
        )
        card = _card(page)
        await expect(card.get_by_role("button", name=_START_ALL)).to_be_visible()

        row = page.get_by_role("row").filter(has_text="students.png")
        await row.get_by_role("button", name="Check alt text for students.png").click()
        await expect(row).to_contain_text(_SUGGESTION)

        await expect(card).to_contain_text(
            "The local AI model can write alt text for the 2 images in this report "
            "that have none suggested yet."
        )
        await expect(
            card.get_by_role("button", name="Suggest alt text for all 2 images")
        ).to_be_visible()
        # One button with the new count, not the old one beside it.
        await expect(card.get_by_role("button")).to_have_count(1)
    finally:
        await page.context.close()


async def test_suggest_all_says_when_the_row_with_focus_leaves_the_page(
    images_server: tuple[str, int], gate: _Gate, new_page: Any
) -> None:
    """A run's answer can take a row off the page of the table a person is on:
    its place in the order changes, or, as here, it no longer matches the
    filter. Focus goes to the table, not to the start of the page, and the
    live region says what happened (SC 2.4.3 Focus Order, Level A; SC 4.1.3
    Status Messages, Level AA)."""
    expect = playwright_async.expect
    base, scan_id = images_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        # Only images that need a person to check: of the three, the photo.
        await page.goto(
            f"{base}/app/scans/{scan_id}/images?group=with_alt&verdict=not_checked",
            wait_until="networkidle",
        )
        card = _card(page)
        table = page.locator("#report-images-table")
        ask = table.get_by_role("button", name="Check alt text for students.png")
        await expect(ask).to_be_visible()

        await card.get_by_role("button", name=_START_ALL).click()
        # Start moves focus to the card's heading. Wait for that, so it does
        # not take focus back from the row.
        await expect(card.get_by_role("heading", level=2)).to_be_focused()
        # The person moves into the table while the run works.
        await ask.focus()
        await expect(ask).to_be_focused()

        # The model says the photo needs better alt text, so the photo is no
        # longer one that needs a person to check: its row leaves this list.
        gate.allow(None)
        await expect(ask).to_have_count(0, timeout=_CARD_WAIT_MS)
        await expect(table).to_be_focused()
        await expect(page.locator("#report-images-announcer")).to_have_text(
            "The row you were on is no longer on this page of the table. "
            "The table changes as suggestions arrive. "
            "You are now at the start of the table."
        )
        await expect(table).to_contain_text("No images match.")
    finally:
        await page.context.close()


async def test_suggest_all_says_when_another_report_has_the_model(
    images_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    gate: _Gate,
    new_page: Any,
) -> None:
    """One run at a time on this computer: the card says which report has
    the model, links to it, and says when this report can start."""
    expect = playwright_async.expect
    base, scan_id = images_server
    db_path, blob_dir, _ = seeded_db
    other, _ = _other_report(db_path, blob_dir)
    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        other_run = f"{base}/api/scans/{other}/images/alt-check-all"
        started = await page.request.post(other_run)
        assert started.status == 202, await started.text()

        await page.goto(f"{base}/app/scans/{scan_id}/images", wait_until="networkidle")
        card = _card(page)
        await expect(card).to_contain_text(
            f"The local AI model is suggesting alt text for report #{other}. "
            "You can start here when that ends."
        )
        link = card.get_by_role("link", name=f"Images in report #{other}")
        await expect(link).to_have_attribute("href", f"/app/scans/{other}/images")
        # No button that cannot work.
        await expect(card.get_by_role("button")).to_have_count(0)
        await _state_is_accessible(page)

        stopped = await page.request.post(f"{other_run}/cancel")
        assert stopped.ok, await stopped.text()
        # The card asks again every 15 seconds while it waits, and at once
        # when the person comes back to the tab.
        await page.evaluate("() => window.dispatchEvent(new Event('visibilitychange'))")
        await expect(card.get_by_role("button", name=_START_ALL)).to_be_visible(timeout=20_000)
        await expect(page.locator("#report-images-announcer")).to_contain_text(
            "The other report has ended. You can suggest alt text for this report now."
        )
    finally:
        await page.context.close()


async def test_suggest_all_waits_while_a_scan_runs_and_says_so(
    images_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    gate: _Gate,
    monkeypatch: pytest.MonkeyPatch,
    new_page: Any,
) -> None:
    """A scan's own AI checks use the same model, so a scan comes first."""
    expect = playwright_async.expect
    # The run looks at the scan again every five seconds; here, at once.
    monkeypatch.setattr(alt_check_all, "WAIT_POLL_S", 0.05)
    base, scan_id = images_server
    db_path, blob_dir, _ = seeded_db
    # Made after the app started: at start it marks a scan left "running" as
    # not finished.
    crawling, _ = _other_report(db_path, blob_dir, status="running")
    page = await new_page(viewport={"width": 1280, "height": 900})
    try:
        await page.goto(f"{base}/app/scans/{scan_id}/images", wait_until="networkidle")
        card = _card(page)
        announcer = page.locator("#report-images-announcer")
        await card.get_by_role("button", name=_START_ALL).click()

        waiting = "Waiting: a scan is running. This carries on when the scan ends."
        await expect(card).to_contain_text(waiting, timeout=_CARD_WAIT_MS)
        await expect(announcer).to_contain_text(waiting)
        await _expect_progress(card, "0 of 3 suggestions written")
        stop = card.get_by_role("button", name=_STOP)
        await expect(stop).to_be_visible()
        await _state_is_accessible(page)

        # The scan ends. The model is still held, so the run is seen working.
        _set_scan_status(db_path, crawling, "completed")
        await expect(announcer).to_contain_text(
            "The scan has ended. Suggesting alt text again.", timeout=_CARD_WAIT_MS
        )
        await expect(card).to_contain_text("Time left:")

        await stop.click()
        await expect(card).to_contain_text("Stopped at 0 of 3 images. No suggestion was written.")
    finally:
        await page.context.close()


async def test_suggest_all_card_reflows_at_320px(
    images_server: tuple[str, int], gate: _Gate, new_page: Any
) -> None:
    """The card is one column of text that wraps: nothing needs sideways
    scrolling at 320px (SC 1.4.10 Reflow, Level AA)."""
    expect = playwright_async.expect
    base, scan_id = images_server
    page = await new_page(viewport={"width": 320, "height": 800})
    try:
        await page.goto(f"{base}/app/scans/{scan_id}/images", wait_until="networkidle")
        card = _card(page)

        async def fits() -> None:
            box = await card.bounding_box()
            assert box and box["x"] >= 0 and box["x"] + box["width"] <= 320, box
            assert await page.evaluate(
                "() => document.documentElement.scrollWidth <= window.innerWidth"
            )

        start = card.get_by_role("button", name=_START_ALL)
        await expect(start).to_be_visible()
        await fits()
        await start.click()
        stop = card.get_by_role("button", name=_STOP)
        await expect(stop).to_be_visible()
        await fits()
        await stop.click()
        await expect(
            card.get_by_role("button", name="Suggest alt text for the 3 images left")
        ).to_be_visible()
        await fits()
    finally:
        await page.context.close()


# What the desktop app answers when its own AI service is set up and turned
# on: the server's answer in the desktop app's mode on 2026-12-08, cut down
# to what the shared AI state reads. The test server is a shared one and
# answers 404 here, so the test puts this in its place.
_DESKTOP_AI_PLAN = {
    "preferences": {"enabled": True, "choice_recorded": True, "gpu_only": True},
    "tiers": [
        {
            "id": "standard",
            "label": "Standard",
            "min_memory_gb": 16,
            "text": {"tag": "bonsai2:9b-ternary-q2_0", "size_bytes": 1, "licence": "Apache-2.0"},
            "vision": {"tag": "bonsai2:9b-ternary-q2_0", "size_bytes": 1, "licence": "Apache-2.0"},
            "models_bytes": 1,
            "download_bytes": 1,
            "fits": True,
            "refused": False,
            "installed": True,
        }
    ],
    "recommended": "standard",
    "current": {
        "source": "private",
        "base_url": "http://localhost",
        "backend": "llama_cpp",
        "socket_path": None,
        "routes": None,
        "tier": "standard",
        "text_model": "bonsai2-9b-ternary-q2_0",
        "vision_model": "bonsai2-9b-ternary-q2_0",
        "custom_model": None,
        "ollama_version": None,
        "llama_cpp_version": "b12284",
    },
    "install": {
        "state": "idle",
        "tier": None,
        "step": None,
        "step_done_bytes": 0,
        "step_total_bytes": 0,
        "done_bytes": 0,
        "total_bytes": 0,
        "error": None,
    },
    "my_models": [],
}


@pytest.mark.parametrize("slow", [False, True], ids=["quick_start", "slow_start"])
async def test_suggest_all_keeps_focus_when_start_ai_again_brings_the_service_back(
    images_server: tuple[str, int], new_page: Any, slow: bool
) -> None:
    """Desktop app only. With its own AI service stopped, the card shows the
    shared AI state and "Start AI again". When the start works, the card
    puts its own button there: focus goes to the card's heading, not to the
    page, and the status region says the card can start.

    Seen with the real service on 2026-12-08: focus fell to the page, and
    the card said "Start it in Settings" above the button that starts it.
    A start went two ways that day. Quick: the service is up before anything
    asks again, so "Start AI again" is still there when the card changes.
    Slow: the service says it is starting, the shared AI state takes its
    button away at once, and focus sits on the page for seconds before the
    card has its own button to show.

    The AI routes and the card's "service stopped" are stand-ins here: the
    test server is not the desktop app.
    """
    expect = playwright_async.expect
    base, scan_id = images_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    service = {"starting": False, "running": False}
    answered = asyncio.Event()

    async def run_status(route: Any) -> None:
        if route.request.method != "GET" or service["running"]:
            await route.continue_()
            return
        response = await route.fetch()
        body = await response.json()
        body.update(can_start=False, blocked="service_stopped")
        await route.fulfill(response=response, json=body)

    async def plan(route: Any) -> None:
        await route.fulfill(json=_DESKTOP_AI_PLAN)

    async def runtime(route: Any) -> None:
        on = service["running"]
        await route.fulfill(
            json={
                "running": on,
                "isolated": on,
                "reason": None,
                "starting": service["starting"],
                "memory_warning": None,
            }
        )

    async def start(route: Any) -> None:
        if slow:
            # Longer than the five seconds between two looks at the service,
            # then longer than the five between two looks at the run: the
            # card has changed before this request is answered.
            service["starting"] = True
            await asyncio.sleep(6)
            service.update(starting=False, running=True)
            await asyncio.sleep(6)
        else:
            service["running"] = True
        await route.fulfill(
            json={
                "state": "started",
                "isolated": True,
                "reason": None,
                "download_bytes": None,
                "tier": "standard",
            }
        )
        answered.set()

    await page.route(f"**/api/scans/{scan_id}/images/alt-check-all", run_status)
    await page.route("**/api/ai/plan", plan)
    await page.route("**/api/ai/runtime", runtime)
    await page.route("**/api/ai/runtime/start", start)
    try:
        await page.goto(f"{base}/app/scans/{scan_id}/images", wait_until="networkidle")
        card = _card(page)
        again = card.get_by_role("button", name="Start AI again")
        await expect(again).to_be_visible(timeout=_CARD_WAIT_MS)
        await expect(card).to_contain_text(
            "The private AI service on this computer is not ready yet, so no alt text can be "
            "suggested now. Starting it never downloads anything."
        )
        # Nobody is sent to Settings for a button that is already here, and
        # there is no button that cannot work.
        await expect(card).not_to_contain_text("Start it in Settings")
        await expect(card.get_by_role("button")).to_have_count(1)
        await _state_is_accessible(page)

        await again.focus()
        await page.keyboard.press("Enter")
        if slow:
            # The button the person pressed is gone while the service loads.
            await expect(card).to_contain_text("AI is starting", timeout=_CARD_WAIT_MS)
            await expect(again).to_have_count(0)
        await expect(card.get_by_role("button", name=_START_ALL)).to_be_visible(timeout=20_000)
        await expect(again).to_have_count(0)
        heading = card.get_by_role("heading", level=2, name="Suggested alt text")
        await expect(heading).to_be_focused()
        await expect(page.locator("#report-images-announcer")).to_have_text(
            "The AI service is ready. You can suggest alt text for this report now."
        )
        await _state_is_accessible(page)
        # The stand-in has answered before the page goes.
        await asyncio.wait_for(answered.wait(), 15)
    finally:
        await page.context.close()
