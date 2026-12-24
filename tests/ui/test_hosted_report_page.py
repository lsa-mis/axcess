"""The page of a hosted sign-in scan's report, as its owner sees it.

The report is a real one, from the scan in ``test_companion_scan.py``. The
identity proxy is a stand-in: it signs what the browser asks for.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import pytest

from audit import labels

from .test_accessibility_axe import _render_violations, _run_axe
from .test_companion_scan import Hosted, _ask, _scan
from .test_protected_routes import protected_client  # noqa: F401 - the fixture

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect


async def test_it_says_what_was_left_out_in_the_words_of_the_download(
    live_server: tuple[str, int],
    protected_client: Hosted,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    new_page: Any,
) -> None:
    """``leftOutLines`` in the app mirrors ``labels.left_out_lines``."""
    _, scan_id = await _scan(protected_client, monkeypatch)
    address = f"/api/protected-scans/{scan_id}"
    report = _ask(protected_client, "GET", address).json()
    page = await new_page()

    async def identity_proxy(route: Any) -> None:
        path = urlsplit(route.request.url).path
        answer = _ask(protected_client, route.request.method, path)
        body = report if path == address else answer.json()
        await route.fulfill(status=answer.status_code, json=body)

    await page.route("**/api/**", identity_proxy)

    in_this_scan = report["left_out"]
    nothing = in_this_scan | {"pages": dict.fromkeys(in_this_scan["pages"], 0), "documents": 0}
    the_other_sentences = {
        "pages": nothing["pages"] | {"not_html": 1200},
        "documents": 1200,
        "pages_without_alfa": 1,
        "pages_without_ai": 1,
        "ai_off_reason": "loopback_required",
        "pages_ai_unanswered": 1,
    }
    for left_out in (in_this_scan, the_other_sentences, nothing):
        report["left_out"] = left_out
        await page.goto(f"{live_server[0]}/app/scans/{scan_id}/protected")
        await expect(page.get_by_role("heading", name="Sign-in scan progress")).to_be_visible()

        said = labels.left_out_lines(**left_out)
        heading = page.get_by_role("heading", name=labels.LEFT_OUT_TITLE, exact=True, level=3)
        await expect(heading).to_have_count(1 if said else 0)
        await expect(heading.locator("xpath=following-sibling::ul/li")).to_have_text(said)
        violations = await _run_axe(page)
        assert not violations, _render_violations(violations)
