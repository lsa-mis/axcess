"""WCAG 2.2 AAA checks on the review app, and the A and AA problems the AAA audit found.

docs/internal/wcag-aaa-audit-2026-10.md audited the app with axe, Siteimprove
Alfa and scripted checks. axe already runs on the main screens
(test_accessibility_axe.py), but it does not check most of what the audit
found: 44 px targets (SC 2.5.5), one link name with two destinations (SC
2.4.9), line length and paragraph line height (SC 1.4.8), focus under the
sticky top bar (SC 2.4.11 and 2.4.12), focus inside the saved copy (SC
2.4.7), dropdowns named only by a <label> (SC 4.1.2), and the Rule check
views' impact chips (SC 1.4.3), which no axe test reached. These tests pin
each fix on a report seeded with rule check results, so none comes back.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from audit.blob_store import BlobStore
from audit.db import repo
from audit.db.schema import connect

from ._inspector_case import seed
from .test_accessibility_axe import _run_axe

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")

# The first page's saved copy: two "copy link" buttons under two headings,
# so two occurrences share their locator's last step, and two buttons whose
# locators share their last two steps (".actions > button"), which is all a
# short locator keeps.
CAPTURE = (
    "<!doctype html><html><head><title>AAA fixture</title></head><body>"
    "<main><h2 id='intro'>Intro <a class='copy-link-btn' href='#intro'>#</a></h2>"
    "<h2 id='usage'>Usage <a class='copy-link-btn' href='#usage'>#</a></h2>"
    "<div id='first'><div class='actions'><button>Copy</button></div></div>"
    "<div id='second'><div class='actions'><button>Copy</button></div></div>"
    "<p>Some text.</p></main></body></html>"
)
RULE = "aria-valid-attr"


@pytest.fixture
def report(seeded_db: tuple[Path, Path, int]) -> tuple[int, int]:
    """The seeded report with rule check results; returns (scan id, first page id)."""
    db_path, blob_dir, scan_id = seeded_db
    page_id = seed(
        db_path,
        scan_id,
        CAPTURE,
        RULE,
        [
            ("#intro > .copy-link-btn", '<a class="copy-link-btn" href="#intro">#</a>'),
            ("#usage > .copy-link-btn", '<a class="copy-link-btn" href="#usage">#</a>'),
            ("#first > .actions > button", "<button>Copy</button>"),
            ("#second > .actions > button", "<button>Copy</button>"),
        ],
    )
    conn = connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        # Every rule check row gets an "About this rule" address, and one
        # critical rule joins the serious one, on both pages.
        conn.execute(
            "UPDATE page_a11y_findings "
            "SET help_url = 'https://dequeuniversity.com/rules/axe/' || rule_id "
            "WHERE scan_id = ?",
            (scan_id,),
        )
        pages = [
            r["id"] for r in conn.execute("SELECT id FROM pages WHERE scan_id = ?", (scan_id,))
        ]
        for page in pages:
            conn.execute(
                "INSERT INTO page_a11y_findings (page_id, scan_id, pipeline, rule_id, wcag_sc, "
                "wcag_level, impact, help, help_url, target_selector, html_snippet, target_hash) "
                "VALUES (?, ?, 'axe', 'button-name', '4.1.2', 'A', 'critical', "
                "'Buttons must have discernible text', "
                "'https://dequeuniversity.com/rules/axe/button-name', '#menu', "
                "'<button></button>', ?)",
                (page, scan_id, f"aaa-button-{page}"),
            )
        # The Rule check views show their rows only for a scan that ran axe.
        conn.execute("UPDATE scans SET axe_pages_scanned = ? WHERE id = ?", (len(pages), scan_id))
        # Two images with one file name in two folders, on the first page.
        store = BlobStore(blob_dir)
        for n, folder in enumerate(("news", "events")):
            address = f"http://example.com/{folder}/banner.png"
            data = b"\x89PNG\r\n\x1a\n" + bytes([n]) * 16
            content_hash, blob_path = store.store(data, "image/png")
            image_id = repo.upsert_image(
                conn,
                content_hash=content_hash,
                src_url=address,
                mime="image/png",
                bytes_len=len(data),
                width=40,
                height=40,
                blob_path=blob_path,
                has_svg_text=False,
                scan_id=scan_id,
            )
            repo.upsert_page_image(
                conn,
                page_id=page_id,
                image_id=image_id,
                alt_text="Banner",
                role=None,
                context_snippet="Banner",
                position=10 + n,
                above_fold=False,
                # As a scan saves it. The code kept of this page has no images, so
                # the server could not work the address out from it.
                src_url=address,
            )
        conn.commit()
    finally:
        conn.close()
    return scan_id, page_id


def _screens(scan_id: int, page_id: int) -> list[str]:
    return [
        "/scans",
        "/scans/new",
        f"/scans/{scan_id}",
        f"/scans/{scan_id}/issues",
        f"/scans/{scan_id}/issues/axe:{RULE}",
        f"/scans/{scan_id}/issues/axe:{RULE}/pages",
        f"/scans/{scan_id}/pages",
        f"/scans/{scan_id}/documents",
        f"/scans/{scan_id}/pages/{page_id}",
        f"/scans/{scan_id}/pages/{page_id}/inspect?issue=axe:{RULE}",
        f"/scans/{scan_id}/findings",
        f"/scans/{scan_id}/images",
        f"/scans/{scan_id}/a11y",
        f"/scans/{scan_id}/a11y/by-rule",
        "/tracking",
        "/coverage",
        "/coverage/found",
        "/settings",
        "/about",
    ]


async def _open(new_page: Any, base: str, path: str, **options: Any) -> Any:
    page = await new_page(viewport={"width": 1280, "height": 720}, **options)
    await page.goto(f"{base}/app{path}", wait_until="networkidle")
    return page


# Interactive targets smaller than 44 by 44 px, as the audit measured them.
# Exempt, as SC 2.5.5 allows: a link inside a sentence. Measured as the real
# target: a radio hidden inside its label (the label is the target), and a
# link stretched over its card by an absolute ::after (the card is the
# target). The skip link is 1 px until it has focus.
_SMALL_TARGETS = """() => {
  const out = [];
  const shown = (e) => {
    const r = e.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden'
      && !e.closest('[hidden],[aria-hidden=true]');
  };
  const controls = 'a[href], button, [role=tab], input:not([type=hidden]), select, summary';
  for (const el of document.querySelectorAll(controls)) {
    if (!shown(el) || el.classList.contains('sr-only-focusable')) continue;
    let box = el;
    const hiddenInput = el.tagName === 'INPUT' && getComputedStyle(el).opacity === '0';
    if (hiddenInput && el.closest('label')) box = el.closest('label');
    if (getComputedStyle(el, '::after').position === 'absolute') {
      let p = el.parentElement;
      while (p && getComputedStyle(p).position === 'static') p = p.parentElement;
      if (p) box = p;
    }
    const r = box.getBoundingClientRect();
    if (r.width >= 43.5 && r.height >= 43.5) continue;
    // SC 2.5.5's "Equivalent" exception: a smaller target whose job a 44px
    // control on the same page also does names that control
    // (HelpTip's ``equivalent``). It passes only when that control is there,
    // shown, and big enough.
    const twinId = el.dataset.targetEquivalent;
    const twin = twinId && document.getElementById(twinId);
    if (twin && shown(twin)) {
      const t = twin.getBoundingClientRect();
      if (t.width >= 43.5 && t.height >= 43.5) continue;
    }
    const block = el.closest('p');
    const inSentence = el.tagName === 'A' && block
      && block.innerText.trim().length > el.innerText.trim().length + 15;
    if (inSentence) continue;
    const name = (el.innerText || el.getAttribute('aria-label') || '').trim().slice(0, 40);
    const size = `${Math.round(r.width)}x${Math.round(r.height)}`;
    out.push(`${el.tagName.toLowerCase()} "${name}" ${size}`);
  }
  return out;
}"""

# Link names, as screen readers hear them, that lead to more than one place.
# The whole address counts, # part included: links to two occurrences on one
# page differ only there.
_SHARED_NAMES = """() => {
  const names = {};
  for (const a of document.querySelectorAll('a[href]')) {
    const r = a.getBoundingClientRect();
    if (!r.width || a.closest('[hidden]')) continue;
    const name = (a.getAttribute('aria-label') || a.textContent).replace(/\\s+/g, ' ').trim();
    (names[name] ||= new Set()).add(a.href);
  }
  return Object.entries(names)
    .filter(([, to]) => to.size > 1)
    .map(([n, to]) => `${n} (${to.size})`);
}"""

# Running text: lines over 80 characters, and line height under 1.5. Each
# rendered line is measured, character by character, so one long line
# counts even when the others are short. SC 1.4.8 is about blocks of text:
# text of two or more lines, or of two or more sentences. A one-line,
# one-sentence label is not one. Screen-reader-only text takes no room.
_TEXT_LAYOUT = """() => {
  const long = [], tight = [];
  const range = document.createRange();
  const lineLengths = (el) => {
    const lines = [];
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (node.parentElement.closest('.sr-only')) continue;
      for (let i = 0; i < node.length; i++) {
        range.setStart(node, i);
        range.setEnd(node, i + 1);
        const r = range.getBoundingClientRect();
        if (!r.width) continue;
        const line = lines.find((l) => r.top < l.bottom - 1 && r.bottom > l.top + 1);
        if (line) line.count += 1;
        else lines.push({top: r.top, bottom: r.bottom, count: 1});
      }
    }
    return lines.map((l) => l.count);
  };
  for (const p of document.querySelectorAll('main p, main li, main dd')) {
    const r = p.getBoundingClientRect();
    if (!r.width || p.closest('table, nav, [role=img]')) continue;
    const cs = getComputedStyle(p); const size = parseFloat(cs.fontSize);
    const lh = cs.lineHeight === 'normal' ? size * 1.2 : parseFloat(cs.lineHeight);
    const text = p.innerText.replace(/\\s+/g, ' ').trim();
    const start = text.slice(0, 40);
    const lengths = lineLengths(p);
    const sentences = (text.match(/[.!?](\\s|$)/g) || []).length;
    const longest = Math.max(0, ...lengths);
    if ((lengths.length >= 2 || sentences >= 2) && longest > 80) long.push(`${longest}: ${start}`);
    if (text.length > 40 && lh / size < 1.5) tight.push(`${(lh / size).toFixed(2)}: ${start}`);
  }
  return {long, tight};
}"""


async def test_every_control_is_at_least_44_px(
    live_server: tuple[str, int], new_page: Any, report: tuple[int, int]
) -> None:
    """SC 2.5.5 Target Size (Enhanced), Level AAA, on every main screen."""
    base, _ = live_server
    small = []
    for path in _screens(*report):
        page = await _open(new_page, base, path)
        small += [f"{path}: {t}" for t in await page.evaluate(_SMALL_TARGETS)]
        await page.context.close()
    assert not small, "\n".join(small)


async def test_each_link_name_leads_to_one_place(
    live_server: tuple[str, int], new_page: Any, report: tuple[int, int]
) -> None:
    """SC 2.4.9 Link Purpose (Link Only), Level AAA: "Open the image", "About
    this rule", "Open live page" and page titles name where they go by
    themselves, including two occurrences whose locators share a last step."""
    base, _ = live_server
    shared = []
    for path in _screens(*report):
        page = await _open(new_page, base, path)
        shared += [f"{path}: {n}" for n in await page.evaluate(_SHARED_NAMES)]
        await page.context.close()
    assert not shared, "\n".join(shared)


async def test_running_text_is_short_and_spaced(
    live_server: tuple[str, int], new_page: Any, report: tuple[int, int]
) -> None:
    """SC 1.4.8 Visual Presentation, Level AAA: lines of 80 characters or
    fewer, and line height of at least 1.5 within paragraphs."""
    base, _ = live_server
    problems = []
    for path in _screens(*report):
        page = await _open(new_page, base, path)
        found = await page.evaluate(_TEXT_LAYOUT)
        problems += [f"{path}: long {t}" for t in found["long"]]
        problems += [f"{path}: tight {t}" for t in found["tight"]]
        await page.context.close()
    assert not problems, "\n".join(problems)


async def test_an_empty_table_says_why_in_short_lines(
    live_server: tuple[str, int], new_page: Any, seeded_db: tuple[Path, Path, int]
) -> None:
    """SC 1.4.8 on the message an empty table shows in place of rows: it
    says why and where to look next in a few sentences, and across the
    card's full width those ran to about 150 characters a line."""
    base, _ = live_server
    with sqlite3.connect(seeded_db[0]) as conn:
        empty = conn.execute(
            "INSERT INTO scans (seed_url, status, config_json) "
            "VALUES ('http://empty.example/', 'completed', '{}')"
        ).lastrowid
    page = await _open(new_page, base, f"/scans/{empty}/issues")
    await playwright_async.expect(
        page.get_by_text(re.compile(r"^Axcess found no issues\. That does not mean"))
    ).to_be_visible()
    assert await page.evaluate(_TEXT_LAYOUT) == {"long": [], "tight": []}
    await page.context.close()


async def test_the_checks_catch_what_they_claim(new_page: Any) -> None:
    """The link and line-length checks, on cases built to slip past them: two
    links that differ only after #, one long line followed by a short one,
    and two sentences on one long line. A one-sentence label is left alone."""
    page = await new_page(viewport={"width": 1280, "height": 720})
    long_line = "A" + "a" * 98 + "."
    await page.set_content(
        "<main style='font:16px/1.5 monospace'>"
        "<a href='http://example.com/page#finding-1'>Open</a> "
        "<a href='http://example.com/page#finding-2'>Open</a>"
        f"<p id='uneven'>{long_line}<br>Then a short line.</p>"
        "<p id='two' style='white-space:nowrap'>" + "Short one. " * 9 + "</p>"
        f"<p id='label' style='white-space:nowrap'>{long_line}</p>"
        "<p id='fine'>" + "Word " * 12 + "<br>" + "Word " * 12 + "</p>"
        "</main>"
    )
    assert await page.evaluate(_SHARED_NAMES) == ["Open (2)"]
    found = await page.evaluate(_TEXT_LAYOUT)
    assert [entry.split(": ")[1][:10] for entry in found["long"]] == ["Aaaaaaaaaa", "Short one."]
    await page.context.close()


# Elements held to a reading width that also draw a band or a box: the cap
# cuts the band short, as a blanket cap on every p, li and dd once did.
_CAPPED_BANDS = """() => [...document.querySelectorAll('main *')].filter((el) => {
  const cs = getComputedStyle(el);
  if (cs.maxWidth === 'none' || !el.getBoundingClientRect().width) return false;
  const filled = cs.backgroundColor !== 'rgba(0, 0, 0, 0)';
  const edged = ['Top', 'Bottom'].some((s) => parseFloat(cs[`border${s}Width`]) > 0);
  const parent = el.parentElement.getBoundingClientRect().width;
  return (filled || edged) && el.getBoundingClientRect().width < parent - 40
    && /^(P|LI|DD)$/.test(el.tagName);
}).map((el) => el.textContent.trim().slice(0, 40))"""


async def test_reading_width_never_cuts_a_band_short(
    live_server: tuple[str, int], new_page: Any, report: tuple[int, int]
) -> None:
    """The reading width (SC 1.4.8) sits on the text, not on a band or box
    around it. (It also checked the widths in the Inspector's facts about
    the flagged element; that table was removed on 2026-11-10.)"""
    base, _ = live_server
    scan_id, page_id = report
    cut = []
    for path in _screens(scan_id, page_id):
        page = await _open(new_page, base, path)
        cut += [f"{path}: {t}" for t in await page.evaluate(_CAPPED_BANDS)]
        await page.context.close()
    assert not cut, "\n".join(cut)


async def test_page_link_icon_sits_beside_its_first_line(
    live_server: tuple[str, int], new_page: Any, report: tuple[int, int]
) -> None:
    """The eye icon on a page title link lines up with the title's first
    line, on one line or wrapped, while the link stays 44 px tall."""
    base, _ = live_server
    scan_id, _page = report
    page = await _open(new_page, base, f"/scans/{scan_id}/issues/axe:{RULE}/pages")
    offsets = await page.evaluate(
        """() => [...document.querySelectorAll('main a:has(> svg.lucide-scan-eye)')].map((a) => {
          const icon = a.querySelector('svg').getBoundingClientRect();
          const range = document.createRange();
          range.selectNodeContents(a.querySelector('svg + span'));
          const line = range.getClientRects()[0];
          const middle = (r) => r.top + r.height / 2;
          return [Math.abs(middle(icon) - middle(line)), a.getBoundingClientRect().height];
        })"""
    )
    assert offsets
    for offset, height in offsets:
        assert offset <= 4, offsets
        assert height >= 43.5, offsets
    await page.context.close()


async def test_focus_is_never_under_the_top_bar(
    live_server: tuple[str, int], new_page: Any, report: tuple[int, int]
) -> None:
    """SC 2.4.11 and 2.4.12 Focus Not Obscured: tabbing through each screen
    at 1280 by 720 never leaves the focused element under the sticky bar."""
    base, _ = live_server
    covered = []
    for path in _screens(*report):
        page = await _open(new_page, base, path)
        for _ in range(60):
            await page.keyboard.press("Tab")
            hit = await page.evaluate(
                """() => {
                  const el = document.activeElement;
                  if (!el || el === document.body || el.tagName === 'IFRAME') return null;
                  const r = el.getBoundingClientRect();
                  if (r.bottom <= 0 || r.top >= innerHeight) return null;
                  const x = Math.min(innerWidth - 1, Math.max(0, r.left + r.width / 2));
                  const top = document.elementFromPoint(x, Math.max(0, r.top + 1));
                  const bar = top && top.closest('header.sticky, [data-sticky-crumb]');
                  if (!bar || bar.contains(el)) return null;
                  return (el.innerText || el.tagName).trim().slice(0, 40);
                }"""
            )
            if hit:
                covered.append(f"{path}: {hit}")
        await page.context.close()
    assert not covered, "\n".join(sorted(set(covered)))


# The controls a Tab stop leaves hidden: for the focused control, named when any
# of three points along its middle shows something from outside its own cell (a
# heading's "?" button sits on the end of its sort button, on purpose). A control
# wider than the window, the saved copy and a link over more than one line have
# no such middle, so they are left out.
_FOCUS_COVERED = """() => {
  const el = document.activeElement;
  if (!el || el === document.body || el.tagName === 'IFRAME') return null;
  const cell = el.closest('th, td');
  if (!cell || el.getClientRects().length !== 1) return null;
  const r = el.getBoundingClientRect();
  if (r.width > innerWidth - 40) return null;
  const y = r.top + r.height / 2;
  const hidden = [r.left + 3, r.left + r.width / 2, r.right - 3].filter((x) => {
    const top = document.elementFromPoint(x, y);
    return !top || !(cell.contains(top) || top.contains(el));
  }).length;
  const name = (el.innerText || el.getAttribute('aria-label') || el.tagName).trim();
  return hidden ? `${name.slice(0, 40)}: ${hidden} of 3 points hidden` : null;
}"""


@pytest.mark.parametrize("screen", ["/scans", "issues", "documents"])
async def test_focus_in_a_table_is_never_behind_its_pinned_column(
    live_server: tuple[str, int], new_page: Any, report: tuple[int, int], screen: str
) -> None:
    """SC 2.4.11 Focus Not Obscured, Level AA, at 320 px (400% zoom of 1280).

    A table's first column stays put while the rest scrolls under it, and a
    browser takes a control under it to be in view. Until December 2026, Tab
    on Reports at this width moved to "Issue types", "Pages" and "Open latest
    scan" with each one wholly behind the Site column.
    """
    base, _ = live_server
    scan_id, _page_id = report
    path = screen if screen.startswith("/") else f"/scans/{scan_id}/{screen}"
    page = await new_page(viewport={"width": 320, "height": 720})
    await page.goto(f"{base}/app{path}", wait_until="networkidle")
    covered = []
    reached = 0
    for _ in range(70):
        await page.keyboard.press("Tab")
        reached += await page.evaluate("Number(!!document.activeElement.closest('table'))")
        if hit := await page.evaluate(_FOCUS_COVERED):
            covered.append(hit)
    await page.context.close()
    if screen == "/scans":
        assert reached, "Tab never reached the Reports table"
    assert not covered, "\n".join(sorted(set(covered)))


# Words that end past the window's edge or past the card that clips them, that
# run under New scan in the top bar, or that leave the fill of the chosen tab.
# Text in a table that scrolls by itself is left out (SC 1.4.10 excepts data
# tables), and so is text cut with dots on purpose, whose whole words are in
# a tooltip or on the page it opens.
_TEXT_RUNS_OUT = """() => {
  const out = [];
  if (document.documentElement.scrollWidth > document.documentElement.clientWidth) {
    out.push(`the page scrolls sideways: ${document.documentElement.scrollWidth} px`);
  }
  for (const fill of document.querySelectorAll('nav ul > li[aria-hidden=true]')) {
    const tab = fill.parentElement.querySelector('[aria-current=page]');
    const short = tab ? tab.getBoundingClientRect().right - fill.getBoundingClientRect().right : 0;
    if (short > 1) out.push(`${tab.textContent.trim()}: its fill is ${Math.round(short)} px short`);
  }
  const newScan = document.querySelector('[role=banner] a[aria-label="Start a new scan"]');
  const walker = document.createTreeWalker(document.querySelector('#root'), NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    if (!node.textContent.trim()) continue;
    const range = document.createRange();
    range.selectNodeContents(node);
    const r = range.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    let right = document.documentElement.clientWidth;
    const inBar = node.parentElement.closest('[role=banner]');
    if (inBar && newScan && newScan.offsetWidth && !newScan.contains(node)) {
      right = newScan.getBoundingClientRect().left;
      // A word that did not fit is on the next line, out of the logo's one line.
      const line = node.parentElement.parentElement.getBoundingClientRect();
      if (r.top >= line.bottom) continue;
    }
    let skip = false;
    for (let e = node.parentElement; e && !skip; e = e.parentElement) {
      const cs = getComputedStyle(e);
      const hidden = cs.visibility === 'hidden' || cs.opacity === '0' || cs.clipPath !== 'none';
      const scrolls = /auto|scroll/.test(cs.overflowX) && e.scrollWidth > e.clientWidth;
      if (hidden || scrolls || cs.textOverflow === 'ellipsis' || cs.clip !== 'auto') skip = true;
      const edge = e.getBoundingClientRect().right;
      if (/hidden|clip/.test(cs.overflowX)) right = Math.min(right, edge);
    }
    const past = Math.round(r.right - right);
    if (!skip && past > 1) out.push(`${node.textContent.trim().slice(0, 40)}: ${past} px cut off`);
  }
  return out;
}"""

# The four values SC 1.4.12 Text Spacing names, set the way a reader's own
# style sheet would.
_TEXT_SPACING = (
    "* { line-height: 1.5 !important; letter-spacing: 0.12em !important;"
    " word-spacing: 0.16em !important; } p { margin-bottom: 2em !important; }"
)


@pytest.mark.parametrize("spacing", ["", _TEXT_SPACING], ids=["as-set", "wide-spacing"])
async def test_no_words_run_out_of_a_phone_screen(
    live_server: tuple[str, int],
    new_page: Any,
    report: tuple[int, int],
    seeded_db: tuple[Path, Path, int],
    spacing: str,
) -> None:
    """SC 1.4.10 Reflow and SC 1.4.12 Text Spacing, both Level AA, at 320 px.

    Until December 2026 an image's page and the Rule check groups were 361 px
    wide, Coverage was 388 px with the check badges drawn over the names, and
    with wider spacing the Issues page's scan notes ran out of their card.
    """
    base, _ = live_server
    scan_id, _page_id = report
    conn = connect(seeded_db[0])
    try:
        finding = conn.execute(
            "SELECT id FROM findings WHERE scan_id = ? LIMIT 1", (scan_id,)
        ).fetchone()
    finally:
        conn.close()
    assert finding is not None, "the seeded report has no image finding to open"
    screens = [*_screens(*report), f"/scans/{scan_id}/findings/grouped", f"/findings/{finding[0]}"]
    problems = []
    for path in screens:
        page = await new_page(viewport={"width": 320, "height": 720})
        await page.goto(f"{base}/app{path}", wait_until="networkidle")
        if spacing:
            await page.add_style_tag(content=spacing)
            # The top bar's trail is measured again, in the next frame.
            await page.wait_for_timeout(300)
        problems += [f"{path}: {text}" for text in await page.evaluate(_TEXT_RUNS_OUT)]
        await page.context.close()
    assert not problems, "\n".join(sorted(set(problems)))


async def test_focus_inside_the_saved_copy_shows_a_ring(
    live_server: tuple[str, int], new_page: Any, report: tuple[int, int]
) -> None:
    """SC 2.4.7 Focus Visible, Level AA: tabbing into the Inspector's saved
    copy draws the app's ring on its frame, and tabbing out removes it."""
    base, _ = live_server
    scan_id, page_id = report
    page = await _open(new_page, base, f"/scans/{scan_id}/pages/{page_id}/inspect?issue=axe:{RULE}")
    frame = page.locator('iframe[title^="Saved copy"]')
    for _ in range(80):
        await page.keyboard.press("Tab")
        if await page.evaluate("document.activeElement.tagName") == "IFRAME":
            break
    else:
        pytest.fail("Tabbing never reached the saved copy")
    width = await frame.evaluate(
        "(f) => { const cs = getComputedStyle(f);"
        " return cs.outlineStyle === 'none' ? 0 : parseFloat(cs.outlineWidth); }"
    )
    assert width >= 2, width
    await page.keyboard.press("Shift+Tab")
    assert await frame.evaluate("(f) => getComputedStyle(f).outlineStyle") == "none"
    await page.context.close()


async def test_every_dropdown_is_named(
    live_server: tuple[str, int], new_page: Any, report: tuple[int, int]
) -> None:
    """SC 4.1.2 Name, Role, Value, Level A: every dropdown (a button with
    role="combobox") is named by aria-labelledby, not by a <label> alone,
    which Siteimprove Alfa did not count as its name."""
    base, _ = live_server
    scan_id, page_id = report
    for path in (
        f"/scans/{scan_id}/pages/{page_id}/inspect?issue=axe:{RULE}",
        "/scans/new",
        "/tracking",
        "/coverage",
    ):
        page = await _open(new_page, base, path)
        boxes = page.get_by_role("combobox")
        for i in range(await boxes.count()):
            box = boxes.nth(i)
            if not await box.is_visible():
                continue
            label = await box.evaluate(
                "(b) => (document.getElementById(b.getAttribute('aria-labelledby') || '')"
                "?.textContent || '').trim()"
            )
            assert label, f"{path}: dropdown {i} has no aria-labelledby name"
            await playwright_async.expect(box).to_have_accessible_name(re.compile(re.escape(label)))
        await page.context.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_impact_chips_are_readable_and_in_plain_words(
    live_server: tuple[str, int], new_page: Any, report: tuple[int, int], scheme: str
) -> None:
    """SC 1.4.3 Contrast (Minimum), Level AA: the impact chips were white on
    their pale colours (1.16:1). Now dark on pale, in the glossary's words
    (Critical, Serious), not axe's raw values."""
    base, _ = live_server
    scan_id, _page = report
    for path in (f"/scans/{scan_id}/a11y", f"/scans/{scan_id}/a11y/by-rule"):
        page = await _open(new_page, base, path, color_scheme=scheme)
        await playwright_async.expect(page.get_by_text("Serious", exact=True).first).to_be_visible()
        await playwright_async.expect(
            page.get_by_text("Critical", exact=True).first
        ).to_be_visible()
        assert await page.get_by_text("serious", exact=True).count() == 0
        violations = [v for v in await _run_axe(page) if v["id"].startswith("color-contrast")]
        assert not violations, (path, violations)
        await page.context.close()


async def test_not_found_has_a_level_one_heading(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Every page has one level 1 heading, Not found included."""
    base, _ = live_server
    page = await _open(new_page, base, "/no-such-page")
    await playwright_async.expect(
        page.get_by_role("heading", level=1, name="Page not found")
    ).to_be_visible()
    await page.context.close()


async def test_no_plain_element_carries_a_name(
    live_server: tuple[str, int], new_page: Any, report: tuple[int, int]
) -> None:
    """SC 4.1.2 Name, Role, Value, Level A: ARIA 1.2 forbids a name on an
    element with no role, and screen readers often leave it out. Each
    occurrence on a page's details was a named ``div`` that a link moves focus
    to, so the reader was not told where they were. axe only asks for a review
    of this, so its own runs pass."""
    base, _ = live_server
    problems = []
    for path in _screens(*report):
        page = await _open(new_page, base, path)
        found = await page.evaluate(
            """() => [...document.querySelectorAll('[aria-label], [aria-labelledby]')]
              .filter((e) => !e.hasAttribute('role')
                && /^(DIV|SPAN|P|CODE|STRONG|EM|B|I|PRE|SMALL|TIME|DT|DD)$/.test(e.tagName))
              .map((e) => e.outerHTML.slice(0, 120))"""
        )
        problems += [f"{path}: {html}" for html in found]
        await page.context.close()
    assert not problems, "\n".join(problems)


async def test_header_separators_are_drawn_not_typed(
    live_server: tuple[str, int], new_page: Any, report: tuple[int, int]
) -> None:
    """The report header's separator is a drawn line, not a light "|"
    character that contrast checks read as text (Alfa found it at 1.68:1)."""
    base, _ = live_server
    scan_id, page_id = report
    page = await _open(new_page, base, f"/scans/{scan_id}/pages/{page_id}")
    typed = await page.evaluate(
        "() => [...document.querySelectorAll('main header span')]"
        ".filter(s => /^[|·]$/.test(s.textContent.trim())).length"
    )
    assert typed == 0
    await page.context.close()
