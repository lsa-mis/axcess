"""Shared parts of the inspector edge-case tests (``test_inspector_<case>.py``).

Each test seeds its own saved copy into ``pages.rendered_html`` with one
Rule check (axe) occurrence per flagged element, opens the inspector on that
rule, and reads the saved copy from the inspector page. The saved copy is
sandboxed without scripts, so nothing can wait inside it: a timer there never
fires, and ``frame.wait_for_function`` never re-polls. Every wait runs on the
inspector page and reads the saved copy's document from there (``DOC``).
"""

from __future__ import annotations

import asyncio
import gzip
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from audit.db.schema import connect

DOC = "document.querySelector('iframe[title^=\"Saved copy\"]').contentDocument"

# The numbered box's rectangle in the saved copy's view, or null when it is
# not drawn (absent or hidden).
BOX_RECT = f"""() => {{
  const box = {DOC}.getElementById('axcess-spotlight');
  if (!box || getComputedStyle(box).display === 'none') return null;
  const r = box.getBoundingClientRect();
  return {{left: r.left, top: r.top, right: r.right, bottom: r.bottom}};
}}"""


# The elements with a yellow ring in the saved copy, by id and in its order. A
# ring is drawn over the page, larger than what it is round, on the same middle.
RINGED = f"""() => {{
  const doc = {DOC};
  const middle = (el) => {{
    const at = el.getBoundingClientRect();
    return [at.left + at.width / 2, at.top + at.height / 2];
  }};
  // The layer is in a shadow root, and the rings are the first thing in it.
  const layer = doc.getElementById('axcess-marks')?.shadowRoot;
  const rings = [...(layer?.firstElementChild.children ?? [])].map(middle);
  const ringed = [...doc.querySelectorAll('.axcess-inspect-highlight')].filter((el) => {{
    const [x, y] = middle(el);
    return rings.some(([left, top]) => Math.abs(left - x) < 1.5 && Math.abs(top - y) < 1.5);
  }});
  return rings.length === ringed.length ? ringed.map((el) => el.id) : `${{rings.length}} rings`;
}}"""

# One issue type with two different problems, mixed as on a real page: links
# that are hard to read, some grey and some yellow.
CONTRAST = "color-contrast"
GREY, YELLOW = "#999999", "#ffe066"
LINKS = (
    ("partners", "Partners", GREY),
    ("news", "News", GREY),
    ("map", "Map", YELLOW),
    ("contact", "Contact", GREY),
    ("hours", "Hours", YELLOW),
)


def seed_links(
    db_path: Path,
    scan_id: int,
    links: Sequence[tuple[str, str, str]] = LINKS,
    *,
    nth_page: int = 0,
    style: str = "",
    around: str = "",
) -> int:
    """A page of links with too little contrast: each one's id, words and color.

    ``style``: of each link's paragraph. ``around``: of what they are all in."""
    parts = [
        f'<a id="{name}" href="/{name}" style="color:{color}">{words}</a>'
        for name, words, color in links
    ]
    lines = "".join(f'<p style="{style}">{part}</p>' for part in parts)
    return seed(
        db_path,
        scan_id,
        f'<!doctype html><html><body><main style="{around}">{lines}</main></body></html>',
        CONTRAST,
        [(f"#{name}", part) for (name, _, _), part in zip(links, parts, strict=True)],
        nth_page=nth_page,
        # As axe says it. The two colors in it are what makes links one kind.
        summaries=[
            "Fix any of the following:\n  Element has insufficient color contrast of 1.9 "
            f"(foreground color: {color}, background color: #ffffff, font size: 12.0pt (16px), "
            "font weight: normal). Expected contrast ratio of 4.5:1"
            for _, _, color in links
        ],
    )


def seed(
    db_path: Path,
    scan_id: int,
    capture: str,
    rule: str,
    findings: list[tuple[str, str]],
    *,
    nth_page: int = 0,
    summaries: Sequence[str] = (),
) -> int:
    """Give one of the scan's pages ``capture`` and one axe occurrence per (selector, snippet).

    It is the first page, or ``nth_page``, from 0. ``summaries``: what axe said
    about each of them, where that matters to the test.
    """
    conn = connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        page = conn.execute(
            "SELECT id FROM pages WHERE scan_id = ? ORDER BY id LIMIT 1 OFFSET ?",
            (scan_id, nth_page),
        ).fetchone()
        conn.execute(
            "UPDATE pages SET rendered_html = ? WHERE id = ?",
            (gzip.compress(capture.encode()), page["id"]),
        )
        for n, (selector, snippet) in enumerate(findings):
            conn.execute(
                "INSERT INTO page_a11y_findings (page_id, scan_id, pipeline, rule_id, wcag_sc, "
                "wcag_level, impact, help, target_selector, failure_summary, html_snippet, "
                "target_hash) VALUES (?, ?, 'axe', ?, '4.1.2', 'A', 'serious', 'Edge case', "
                "?, ?, ?, ?)",
                (
                    page["id"],
                    scan_id,
                    rule,
                    selector,
                    summaries[n] if summaries else "edge",
                    snippet,
                    f"edge-{rule}-{n}",
                ),
            )
        conn.commit()
        return int(page["id"])
    finally:
        conn.close()


async def open_inspector(
    new_page: Any, base: str, scan_id: int, page_id: int, rule: str, **options: Any
) -> Any:
    page = await new_page(viewport={"width": 1280, "height": 900}, **options)
    await page.goto(
        f"{base}/app/scans/{scan_id}/pages/{page_id}/inspect?issue=axe:{rule}",
        wait_until="networkidle",
    )
    return page


def box_note(page: Any) -> Any:
    """The line in the View bar, right under its controls,
    that says where the highlight is when it is not simply around the
    element ("Where the highlight is: ..."). It was under the copy until
    2026-12-03, and over the copy, in the Page view panel, until 2026-12-15.

    It followed the key to the marks until 2026-11-27, when the key moved
    into the "?" beside Hide highlights (see ``highlight_key``).
    """
    return page.locator("#inspect-box-note")


async def open_manual_review(page: Any) -> None:
    """Open the inspector's "Manual review" drawer, so the review of the
    element you are on can be used. All drawers start closed (2026-11-27),
    and the one left open is open again on the next page (2026-12-15), so it
    is pressed only when closed: pressing an open drawer's button closes it.
    """
    button = page.get_by_role("button", name="Manual review", exact=True)
    await button.wait_for()
    if await button.get_attribute("aria-expanded") != "true":
        await button.click()
    await page.get_by_role("group", name="The flagged element you are on").wait_for()


async def highlight_key(page: Any) -> Any:
    """Open the "?" beside Hide highlights and return its panel: the key to
    the marks ("A blue box with a yellow ring marks the flagged element.")."""
    await page.get_by_role("button", name="What do the highlights mean?", exact=True).click()
    return page.locator("[popover]:popover-open")


def element_status(page: Any) -> Any:
    """The toolbar status that names the flagged element you are on."""
    return page.get_by_role("group", name="Flagged elements", exact=True).get_by_role("status")


async def rings_round(page: Any, *ids: str) -> None:
    """Wait until the yellow rings are round these elements, and round no others."""
    found = None
    for _ in range(60):
        found = await page.evaluate(RINGED)
        if found == list(ids):
            return
        await asyncio.sleep(0.05)
    assert found == list(ids)


def rect_of(selector: str) -> str:
    """A script for one saved-copy element's rectangle in the frame's view."""
    return f"""{DOC}.querySelector({selector!r}).getBoundingClientRect()"""


async def settled(page: Any) -> None:
    """Wait until the inspector stops scrolling the saved copy and moving the box."""
    view = f"{DOC}.defaultView"
    read = f"() => [{view}.scrollY, {view}.scrollX, JSON.stringify(({BOX_RECT})())]"
    previous = await page.evaluate(read)
    for _ in range(40):
        await asyncio.sleep(0.7)
        current = await page.evaluate(read)
        if current == previous:
            return
        previous = current
    raise AssertionError("the saved copy never stopped moving")
