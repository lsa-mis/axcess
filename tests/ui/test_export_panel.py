"""The report's Export panel, driven the way a keyboard or screen-reader user would.

The panel offers two Excel files, which list only the problems a person
confirmed (the developer's decision, 2026-12-21). It names the report
and says, before any download, how many occurrences that is and how many are
left out, how large each file is, and when the files will be marked DRAFT.
Each download then reports its progress and its outcome in words, in the row
and in a live region.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from audit.db.schema import connect
from audit.occurrence_reviews import StatusTable, save_review, set_status

from ._inspector_case import open_manual_review, seed
from .test_accessibility_axe import _AXE_TAGS, _AXE_TEXT, _render_violations

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect

_FORMATS = ("LSA audit report (Excel)", "ITS technical review (Excel)")


def _nothing_to_report(not_checked: int) -> str:
    """The panel's words while no problem is confirmed."""
    return (
        "No problem is confirmed yet, so both files will list no issues. "
        f"Left out: {not_checked} not checked yet. "
        "To confirm one, open an issue type, open one of its pages, then choose "
        "“Yes, confirm it” under Manual review."
    )


# One rule with two flagged elements on the seeded report's first page.
_RULE = "export-panel-case"
_CAPTURE = (
    "<!doctype html><html><body><main>"
    '<button id="one"></button><p>Some text between.</p><button id="two"></button>'
    "</main></body></html>"
)
_FINDINGS = [("#one", '<button id="one"></button>'), ("#two", '<button id="two"></button>')]


async def _open_by_keyboard(page: Any) -> Any:
    trigger = page.get_by_role("button", name="Export")
    await trigger.focus()
    await page.keyboard.press("ArrowDown")
    await expect(trigger).to_have_attribute("aria-expanded", "true")
    return trigger


async def _review_counts(page: Any, base: str, scan_id: int) -> dict[str, int]:
    answer = await page.request.get(f"{base}/api/scans/{scan_id}/issues")
    counts: dict[str, int] = (await answer.json())["review_counts"]
    return counts


async def _panel_axe(page: Any) -> None:
    # Scoped to the panel: the rest of the page has its own axe coverage.
    await page.add_script_tag(content=_AXE_TEXT)
    violations = await page.evaluate(
        """async (tags) => (await window.axe.run(
            document.querySelector('[role=group][aria-labelledby]'),
            { runOnly: { type: 'tag', values: tags } },
        )).violations""",
        _AXE_TAGS,
    )
    assert not violations, _render_violations(violations)


async def test_panel_says_what_each_download_delivers(
    live_server: tuple[str, int], new_page: Any
) -> None:
    base, scan_id = live_server
    page = await new_page()
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    await _open_by_keyboard(page)

    panel = page.get_by_role("group", name=f"Export Report #{scan_id}")
    await expect(panel.get_by_role("heading", name=f"Export Report #{scan_id}")).to_be_visible()
    # Two files, and nothing else: the Markdown, CSV and JSON files hold
    # results nobody has checked, so they left the panel.
    await expect(panel.get_by_role("link")).to_have_count(len(_FORMATS))
    await expect(panel.get_by_role("button")).to_have_count(0)
    # Each link's name is its label alone; the format and the size are its
    # description, so a links list stays short. Nobody has reviewed the seeded
    # report, so the description says too that the file will list no issues,
    # and how many occurrences nobody has checked.
    counts = await _review_counts(page, base, scan_id)
    assert (counts["to_report"], counts["repeats"]) == (0, 0) and counts["not_checked"] > 0
    nothing_to_report = _nothing_to_report(counts["not_checked"])
    for name in _FORMATS:
        link = panel.get_by_role("link", name=name, exact=True)
        await expect(link).to_have_accessible_description(
            re.compile(re.escape(nothing_to_report) + r".* about \d+(\.\d)? (B|KB|MB)$")
        )
    await expect(panel).to_contain_text(nothing_to_report)
    # The seeded scan's expert review is unfinished.
    await expect(panel).to_contain_text("each file is marked DRAFT")
    await expect(panel).to_contain_text(
        "The table's filters do not change the files. The LSA audit report lists open "
        "issue types only. Its About this file sheet says what it left out."
    )
    await expect(panel).to_contain_text("never prove")
    await _panel_axe(page)


async def test_panel_counts_what_a_person_checked(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """How many the files list, and how many they leave out, before a download."""
    base, scan_id = live_server
    page_id = seed(seeded_db[0], scan_id, _CAPTURE, _RULE, _FINDINGS)
    conn = sqlite3.connect(seeded_db[0])
    try:
        one, two = (
            int(row[0])
            for row in conn.execute(
                "SELECT id FROM page_a11y_findings WHERE scan_id = ? AND rule_id = ? ORDER BY id",
                (scan_id, _RULE),
            )
        )
        for finding_id, decision in ((one, "report"), (two, "repeat")):
            save_review(
                conn,
                scan_id=scan_id,
                page_id=page_id,
                a11y_finding_ids=[finding_id],
                page_image_ids=[],
                decision=decision,  # type: ignore[arg-type]
                notes="",
            )
        conn.commit()
    finally:
        conn.close()
    page = await new_page()
    counts = await _review_counts(page, base, scan_id)
    assert (counts["to_report"], counts["repeats"]) == (1, 1)
    assert counts["not_checked"] > 0  # the seeded images

    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    await _open_by_keyboard(page)
    panel = page.get_by_role("group", name=f"Export Report #{scan_id}")
    await expect(panel).to_contain_text(
        "A person confirmed 1 occurrence as a problem. Both files list nothing else. "
        f"Left out: 1 repeat and {counts['not_checked']} not checked yet."
    )
    await expect(panel).not_to_contain_text("No problem is confirmed")
    await _panel_axe(page)


async def test_panel_asks_for_no_more_reviews_once_everything_is_checked(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Every result is "not a problem": nothing to list, nothing left out, nothing to do."""
    base, scan_id = live_server
    seed(seeded_db[0], scan_id, _CAPTURE, _RULE, _FINDINGS)
    conn = connect(seeded_db[0])
    try:
        tables: tuple[StatusTable, ...] = ("page_a11y_findings", "findings")
        for table in tables:
            ids = conn.execute(f"SELECT id FROM {table} WHERE scan_id = ?", (scan_id,))  # noqa: S608
            set_status(
                conn,
                table=table,
                finding_ids=[int(row[0]) for row in ids.fetchall()],
                status="false_positive",
                rationale="A person looked at each one.",
            )
    finally:
        conn.close()
    page = await new_page()
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    await _open_by_keyboard(page)
    panel = page.get_by_role("group", name=f"Export Report #{scan_id}")
    await expect(panel).to_contain_text(
        "No problem was confirmed, so both files will list no issues."
    )
    await expect(panel).not_to_contain_text("To confirm one")
    await expect(panel).not_to_contain_text("Left out")
    await _panel_axe(page)


async def test_the_count_follows_a_review_without_a_reload(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The panel's own steps work, and going back shows the new count at once."""
    base, scan_id = live_server
    seed(seeded_db[0], scan_id, _CAPTURE, _RULE, _FINDINGS)
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    await page.evaluate("window.__sameDocument = true")
    await _open_by_keyboard(page)
    panel = page.get_by_role("group", name=f"Export Report #{scan_id}")
    counts = await _review_counts(page, base, scan_id)
    await expect(panel).to_contain_text(_nothing_to_report(counts["not_checked"]))
    await page.keyboard.press("Escape")

    # "Open an issue type, open one of its pages, then choose “Yes, confirm it”
    # under Manual review."
    await page.get_by_role("rowheader").get_by_role("link", name="Edge case").click()
    await page.wait_for_url("**/issues/axe*")
    # The address changes before the screen does. Until the issue type's page has
    # loaded, the list is still shown, so "the first link" was sometimes the one
    # just pressed. These words are only on the new page's links.
    await page.get_by_role("link", name="opens the saved copy with this issue").first.click()
    await page.wait_for_url("**/inspect**")
    await open_manual_review(page)
    review = page.get_by_role("group", name="The flagged element you are on")
    await review.get_by_role("button", name="Yes, confirm it").click()
    # The first of the section's status messages, the one that shows. The two
    # buttons are alike, so the answer includes the second as a repeat.
    said = review.get_by_role("status").first
    await expect(said).to_contain_text("Saved 2 elements as “Button”.")

    await page.go_back()
    await page.wait_for_url("**/issues/axe*")
    await page.go_back()
    await page.wait_for_url("**/issues")
    await _open_by_keyboard(page)
    await expect(panel).to_contain_text(
        "A person confirmed 1 occurrence as a problem. Both files list nothing else. "
        f"Left out: 1 repeat and {counts['not_checked'] - 2} not checked yet."
    )
    assert await page.evaluate("window.__sameDocument") is True


async def test_arrow_keys_move_between_downloads(
    live_server: tuple[str, int], new_page: Any
) -> None:
    base, scan_id = live_server
    page = await new_page()
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    trigger = await _open_by_keyboard(page)

    link = lambda name: page.get_by_role("link", name=name, exact=True)  # noqa: E731
    # The redaction choice comes first, before the files it applies to.
    redact = page.get_by_role("checkbox", name="Remove private details (redact)")
    await expect(redact).to_be_focused()
    await page.keyboard.press("ArrowDown")
    await expect(link("LSA audit report (Excel)")).to_be_focused()
    await page.keyboard.press("ArrowDown")
    await expect(link("ITS technical review (Excel)")).to_be_focused()
    await page.keyboard.press("Home")
    await expect(redact).to_be_focused()
    await page.keyboard.press("End")
    await expect(link("ITS technical review (Excel)")).to_be_focused()
    await page.keyboard.press("ArrowUp")
    await expect(link("LSA audit report (Excel)")).to_be_focused()
    await page.keyboard.press("Escape")
    await expect(trigger).to_be_focused()
    await expect(trigger).to_have_attribute("aria-expanded", "false")


async def test_download_reports_its_outcome_and_keeps_focus(
    live_server: tuple[str, int], new_page: Any
) -> None:
    base, scan_id = live_server
    page = await new_page(accept_downloads=True)
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    await _open_by_keyboard(page)
    workbook = page.get_by_role("link", name="LSA audit report (Excel)", exact=True)
    # The redaction choice is the first stop; the first file is the next.
    await page.keyboard.press("ArrowDown")
    await expect(workbook).to_be_focused()

    async with page.expect_download() as download_info:
        await page.keyboard.press("Enter")
    download = await download_info.value

    assert download.suggested_filename == f"scan_{scan_id}_DRAFT.xlsx"
    await expect(workbook).to_contain_text(f"Downloaded scan_{scan_id}_DRAFT.xlsx")
    await expect(page.get_by_role("status").filter(has_text="Downloading")).to_have_text(
        re.compile(rf"^Downloading scan_{scan_id}_DRAFT\.xlsx, \d+ KB\.$")
    )
    # The panel stays open with focus where it was, ready for a second file.
    await expect(workbook).to_be_focused()


async def test_redacted_copy_by_keyboard_says_its_limits_and_names_the_file(
    live_server: tuple[str, int], new_page: Any
) -> None:
    base, scan_id = live_server
    page = await new_page(accept_downloads=True)
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    await _open_by_keyboard(page)
    panel = page.get_by_role("group", name=f"Export Report #{scan_id}")
    redact = panel.get_by_role("checkbox", name="Remove private details (redact)")
    await expect(redact).to_have_accessible_description(re.compile(r"with \[redacted\]"))
    # Unticked, nothing is redacted, so the limits of redaction do not show.
    await expect(panel).not_to_contain_text("Removing private details is best effort")
    await expect(panel).not_to_contain_text("Check each file before you share it.")

    await page.keyboard.press("Space")
    await expect(redact).to_be_checked()
    # Never shortened away: what it can miss, and to check before sharing.
    await expect(panel).to_contain_text("Removing private details is best effort.")
    await expect(panel).to_contain_text("names and other private text")
    await expect(panel).to_contain_text("text inside images")
    # A kept locator can quote a value from the page (PR #58 review).
    await expect(panel).to_contain_text(
        "The files keep element locators (CSS selectors) whole, so they still find the "
        "element, even when one quotes a value from the page."
    )
    await expect(panel).to_contain_text("The links back to Axcess open the full report.")
    await expect(panel).to_contain_text("Check each file before you share it.")

    await page.keyboard.press("ArrowDown")
    workbook = panel.get_by_role("link", name="LSA audit report (Excel)", exact=True)
    await expect(workbook).to_be_focused()
    await expect(workbook).to_have_attribute("href", re.compile(r"redact=true"))
    async with page.expect_download() as download_info:
        await page.keyboard.press("Enter")
    download = await download_info.value

    assert download.suggested_filename == f"scan_{scan_id}_DRAFT_REDACTED.xlsx"
    await expect(page.get_by_role("status").filter(has_text="Downloading")).to_have_text(
        re.compile(rf"^Downloading scan_{scan_id}_DRAFT_REDACTED\.xlsx, a redacted copy, \d+ KB\.$")
    )
    await expect(workbook).to_be_focused()

    # Now showing the checked choice and its notice.
    await _panel_axe(page)


async def test_a_failed_download_is_reported_in_words(
    live_server: tuple[str, int], new_page: Any
) -> None:
    base, scan_id = live_server
    page = await new_page(accept_downloads=True)
    await page.route(
        re.compile(r"/api/scans/\d+/export/its"),
        lambda route: route.fulfill(
            status=500,
            content_type="application/json",
            body='{"detail": "Export renderer crashed."}',
        ),
    )
    downloads: list[Any] = []
    page.on("download", lambda download: downloads.append(download))
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    await page.get_by_role("button", name="Export").click()

    review = page.get_by_role("link", name="ITS technical review (Excel)", exact=True)
    await review.click()

    await expect(review).to_contain_text(
        "Axcess could not download this file. Export renderer crashed."
    )
    announcement = page.get_by_role("status").filter(has_text="could not download")
    await expect(announcement).to_have_text(
        "Axcess could not download \u201cITS technical review (Excel)\u201d. "
        "Export renderer crashed."
    )
    assert downloads == []


async def test_panel_stays_beside_the_content_when_the_header_wraps(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """A right-hung panel reached back under the sidebar once the button wrapped."""
    base, scan_id = live_server
    page = await new_page(viewport={"width": 900, "height": 800})
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    await page.get_by_role("button", name="Export").click()

    panel = await page.get_by_role("group", name=f"Export Report #{scan_id}").bounding_box()
    main = await page.locator("main").bounding_box()
    assert panel is not None and main is not None
    assert panel["x"] >= main["x"]
    assert panel["x"] + panel["width"] <= main["x"] + main["width"]


async def test_missing_sizes_are_explained_and_downloads_still_offered(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """A server without the sizes endpoint left the size column silently blank."""
    base, scan_id = live_server
    page = await new_page()
    await page.route(
        re.compile(r"/api/scans/\d+/exports$"),
        lambda route: route.fulfill(
            status=404, content_type="application/json", body='{"detail": "Not Found"}'
        ),
    )
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    await page.get_by_role("button", name="Export").click()

    panel = page.get_by_role("group", name=f"Export Report #{scan_id}")
    await expect(panel).to_contain_text(
        "Axcess could not check the file sizes, or whether the files are drafts. "
        "The downloads still work."
    )
    for name in _FORMATS:
        await expect(panel.get_by_role("link", name=name, exact=True)).to_be_visible()


async def test_focus_moving_to_what_holds_the_menu_does_not_close_it(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Every panel closes the same way (hooks/useDismiss.ts, 2026-12-04).

    Pressing text inside a panel focuses the nearest focusable ancestor,
    <main>, before the click lands. The Filter menu kept its panel open for
    that; the Export menu closed, swallowing the press. Focus that really
    leaves (to a control outside) still closes it.
    """
    base, scan_id = live_server
    page = await new_page()
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    trigger = await _open_by_keyboard(page)
    await page.evaluate("document.getElementById('main').focus()")
    await expect(trigger).to_have_attribute("aria-expanded", "true")
    await page.evaluate("document.body.focus()")
    await expect(trigger).to_have_attribute("aria-expanded", "true")
    await page.get_by_role("link", name="Skip to main content").focus()
    await expect(trigger).to_have_attribute("aria-expanded", "false")
