"""Bot-check detection's metric: its verdicts on real pages.

AGENTS.md ("Building a check: real pages first", steps 6 and 7). Each page
of ``bot_check_pages.py`` is loaded once with a plain request, as a scan's
first look does, and once in a hidden browser, as Axcess's scans load
pages, and Axcess's verdict on each answer is compared with the label.

It visits outside sites, so it runs only on request:

    AXCESS_REAL_PAGES=1 uv run pytest tests/real_pages/test_bot_check_real_pages.py -s

or ``make real-pages``. One page at a time, one hidden browser, no clicks.
It writes ``bot_check_real_pages.json`` and a screenshot of each page under
``AXCESS_REAL_PAGES_OUT`` (default ``build/real_pages``). A screenshot can
show the visitor's internet address (DataDome's check prints it): keep
the folder on this computer.

A page labelled as a check that answers with its real page this time is
"not shown this time": a site shows its check to some visitors only. It is
listed to look at, and not scored.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx
import pytest
from playwright.async_api import Response, async_playwright

from audit.crawler.render_detect import bot_check_from_headers, bot_check_service
from audit.crawler.scan_browser import launch_scan_browser
from audit.crawler.user_agent import chromium_user_agent

from .bot_check_pages import PAGES

pytestmark = pytest.mark.skipif(
    os.environ.get("AXCESS_REAL_PAGES") != "1",
    reason="visits outside sites; set AXCESS_REAL_PAGES=1 to run",
)

_OUT = Path(os.environ.get("AXCESS_REAL_PAGES_OUT", "build/real_pages")) / "bot_checks"


async def _plain(client: httpx.AsyncClient, url: str) -> tuple[Any, str | None]:
    answer = await client.get(url)
    return (
        bot_check_service(
            answer.status_code, answer.content, header=bot_check_from_headers(answer.headers)
        ),
        answer.headers.get("content-type"),
    )


async def _browser(browser: Any, url: str, shot: Path) -> Any:
    context = await browser.new_context(user_agent=chromium_user_agent())
    page = await context.new_page()
    answers: list[Response] = []

    def note(response: Response) -> None:
        if response.request.is_navigation_request() and response.request.frame == page.main_frame:
            answers.append(response)

    page.on("response", note)
    try:
        try:
            first = await page.goto(url, timeout=30_000, wait_until="load")
        except Exception:
            first = answers[0] if answers else None
        if first is None:
            return "no answer"
        body = (await page.content()).encode("utf-8", errors="replace")
        await page.screenshot(path=str(shot))
        return bot_check_service(first.status, body, header=bot_check_from_headers(first.headers))
    finally:
        await context.close()


@pytest.mark.asyncio
async def test_bot_checks_on_real_pages() -> None:
    _OUT.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    async with (
        httpx.AsyncClient(
            timeout=30,
            http2=True,
            follow_redirects=True,
            headers={"User-Agent": chromium_user_agent()},
        ) as client,
        async_playwright() as pw,
    ):
        browser = await launch_scan_browser(pw, headless=True)
        try:
            for index, page in enumerate(PAGES, 1):
                plain, _ = await _plain(client, page.url)
                seen = await _browser(browser, page.url, _OUT / f"{index:02d}.png")
                rows.append({"url": page.url, "how": "plain", "label": page.plain, "said": plain})
                rows.append(
                    {"url": page.url, "how": "browser", "label": page.browser, "said": seen}
                )
        finally:
            await browser.close()

    caught = missed = false_alarms = quiet = not_shown = 0
    for row in rows:
        label, said = row["label"], row["said"]
        if label is None:
            if said is None:
                quiet += 1
                row["verdict"] = "right: no check"
            else:
                false_alarms += 1
                row["verdict"] = "FALSE ALARM: look at the screenshot"
        elif said == label:
            caught += 1
            row["verdict"] = "right"
        elif said is None:
            not_shown += 1
            row["verdict"] = "not shown this time, or missed: look at the screenshot"
        else:
            missed += 1
            row["verdict"] = f"WRONG SERVICE: said {said}"
    summary = {
        "checks_caught": caught,
        "checks_wrong_service": missed,
        "checks_not_shown_or_missed": not_shown,
        "false_alarms": false_alarms,
        "real_pages_right": quiet,
    }
    (_OUT / "bot_check_real_pages.json").write_text(
        json.dumps({"summary": summary, "rows": rows}, indent=2)
    )
    for row in rows:
        print(f"{row['how']:<8} {row['url']:<50} {row['verdict']}")
    print(json.dumps(summary))
    assert false_alarms == 0
    assert missed == 0
