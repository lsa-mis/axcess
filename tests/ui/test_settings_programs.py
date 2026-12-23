"""Settings, "Command and AI agents": the person's choice, kept by the server."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from audit.config import get_settings
from audit.web import program_access

playwright_async = pytest.importorskip("playwright.async_api")

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]


@pytest.fixture(autouse=True)
def _own_data_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Before ``live_server`` reads its settings: never the developer's own."""
    monkeypatch.setenv("AUDIT_DATA_DIR", str(tmp_path / "data"))


def _allowed() -> bool:
    return program_access.load(get_settings()).sign_in_reports


async def test_the_choice_is_saved_by_keyboard_and_reset_turns_it_off(
    _own_data_folder: None, live_server: tuple[str, int], new_page: Any
) -> None:
    base, _ = live_server
    page = await new_page(viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/app/settings", wait_until="networkidle")
    group = page.get_by_role("radiogroup", name="Reports made with a sign-in")
    off = group.get_by_role("radio", name="Don\u2019t allow", exact=True)
    on = group.get_by_role("radio", name="Allow", exact=True)
    await playwright_async.expect(off).to_be_checked()
    assert _allowed() is False

    async with page.expect_response("**/api/program-access"):
        await off.focus()
        await page.keyboard.press("ArrowRight")
    await playwright_async.expect(on).to_be_checked()
    assert _allowed() is True
    await page.reload(wait_until="networkidle")
    await playwright_async.expect(on).to_be_checked()

    async with page.expect_response("**/api/program-access"):
        await page.get_by_role("button", name="Reset to defaults").click()
    await playwright_async.expect(off).to_be_checked()
    assert _allowed() is False


async def test_a_choice_that_was_not_saved_is_not_shown(
    _own_data_folder: None, live_server: tuple[str, int], new_page: Any
) -> None:
    base, _ = live_server
    page = await new_page(viewport={"width": 320, "height": 800})

    async def fail_changes(route: Any) -> None:
        if route.request.method == "PUT":
            await route.fulfill(status=500, json={"error": "x"})
        else:
            await route.continue_()

    await page.route("**/api/program-access", fail_changes)
    await page.goto(f"{base}/app/settings", wait_until="networkidle")
    group = page.get_by_role("radiogroup", name="Reports made with a sign-in")
    # Pressed, not ``check()``: that also asks that it stays chosen, and the
    # failed save can put the choice back before it looks.
    await group.get_by_role("radio", name="Allow", exact=True).click(force=True)
    await playwright_async.expect(page.get_by_role("alert")).to_contain_text("was not saved")
    await playwright_async.expect(
        group.get_by_role("radio", name="Don\u2019t allow", exact=True)
    ).to_be_checked()
    # Fits a narrow screen (SC 1.4.10 Reflow, Level AA).
    assert await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
