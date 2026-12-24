"""Keyboard and state-safety tests for the simplified expert report."""

from __future__ import annotations

from typing import Any

import pytest

from audit.exports.audit_report import load_report_rules

from .conftest import ALL_HOW_SURE

# One browser per module (tests/ui/conftest.py), so the tests run on the
# module's event loop. Each ``new_page`` call still opens its own context.
pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")


@pytest.mark.parametrize("legacy_suffix", ("review", "manual-checks", "handoff"))
async def test_removed_workflow_routes_redirect_to_the_issue_table(
    live_server: tuple[str, int],
    legacy_suffix: str,
    new_page: Any,
) -> None:
    """Saved links remain safe without preserving the removed multi-step UI."""
    base, scan_id = live_server
    page = await new_page()
    await page.goto(
        f"{base}/app/scans/{scan_id}/{legacy_suffix}",
        wait_until="networkidle",
    )
    await page.wait_for_url(f"**/app/scans/{scan_id}/issues")
    await playwright_async.expect(
        page.get_by_role("heading", name="Issues", exact=True, level=1)
    ).to_be_visible()
    assert await page.get_by_role("listbox").count() == 0
    assert await page.get_by_role("button", name="Apply decision").count() == 0
    assert await page.get_by_role("button", name="Save decision").count() == 0


async def test_export_menu_offers_every_format_with_the_draft_label_in_urls(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """One control carries both downloads, each acknowledging draft state."""
    base, scan_id = live_server
    page = await new_page()
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    trigger = page.get_by_role("button", name="Export report")
    await playwright_async.expect(trigger).to_have_attribute("aria-expanded", "false")
    await trigger.click()
    await playwright_async.expect(trigger).to_have_attribute("aria-expanded", "true")
    for name, fmt in (
        ("LSA audit report (Excel)", "xlsx"),
        ("ITS technical review (Excel)", "its"),
    ):
        link = page.get_by_role("link", name=name)
        await playwright_async.expect(link).to_be_visible()
        href = await link.get_attribute("href")
        assert href is not None
        assert f"/export/{fmt}" in href
        assert "draft=acknowledged" in href


async def test_export_menu_closes_on_escape_and_returns_focus(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Dismissing the disclosure never drops focus to the top of the document."""
    base, scan_id = live_server
    page = await new_page()
    await page.goto(f"{base}/app/scans/{scan_id}/issues", wait_until="networkidle")
    trigger = page.get_by_role("button", name="Export report")
    await trigger.click()
    await playwright_async.expect(
        page.get_by_role("link", name="LSA audit report (Excel)")
    ).to_be_visible()
    await page.keyboard.press("Escape")
    await playwright_async.expect(
        page.get_by_role("link", name="LSA audit report (Excel)")
    ).to_be_hidden()
    await playwright_async.expect(trigger).to_be_focused()


async def test_issue_table_filters_are_keyboard_operable(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """The simplified table needs only ordinary form and link interactions."""
    base, scan_id = live_server
    page = await new_page()
    # Every "How sure" value shown: the logo row is For information, which
    # the table holds back when it opens.
    await page.goto(f"{base}/app/scans/{scan_id}/issues?{ALL_HOW_SURE}", wait_until="networkidle")
    search = page.get_by_label("Search issues")
    await search.focus()
    await search.fill("logo")
    await page.wait_for_url("**q=logo*")
    # The row header holds the issue's own link; the count link beside
    # it names the issue too, so its purpose stands alone (SC 2.4.9).
    await playwright_async.expect(
        page.get_by_role("rowheader").get_by_role(
            "link", name=load_report_rules()["image_findings"]["logo_adequate"]["title"]
        )
    ).to_be_visible()
    await search.press("Tab")
    # The next stop is the one Filter menu (Level, Type, Finding type). Its
    # visible text is its accessible name; there is no second, different
    # one via aria-label. "1 active" is the badge for the How sure group
    # this page was opened with.
    filters = page.get_by_role("button", name="Filter issues 1 active", exact=True)
    await playwright_async.expect(filters).to_be_focused()
    await playwright_async.expect(filters).to_have_attribute("aria-expanded", "false")


async def test_cancelled_legacy_rationale_keeps_the_persisted_status(
    live_server: tuple[str, int],
    new_page: Any,
    choose_option: Any,
) -> None:
    """Specialized legacy evidence remains safe even though it is not primary navigation."""
    base, _ = live_server
    page = await new_page()
    await page.goto(f"{base}/app/findings/1", wait_until="networkidle")
    status = page.get_by_role("combobox", name="Change status to:")
    persisted = await status.get_attribute("data-value")
    await choose_option(page, "Change status to:", "in_progress")
    save = page.get_by_role("button", name="Save status", exact=True)
    await save.click()
    await page.get_by_role("button", name="Cancel status change", exact=True).click()
    await page.get_by_text("Status not changed", exact=True).wait_for()
    assert await status.get_attribute("data-value") == persisted
    # Nothing is left to save, but the button that asked still gets focus back.
    await playwright_async.expect(save).to_be_disabled()
    await playwright_async.expect(save).to_be_focused()
