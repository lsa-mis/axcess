"""One image whose address cannot be read costs its page nothing else.

Until 2026-12-23 an ``<img src="http://site.test:port/banner.png">`` ended
the page's work in the middle: the results of its checks, its links and its
documents were lost, while the report listed the page as loaded, with no
issues.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from structlog.testing import capture_logs

from audit.analyzer.axe import AxeViolation
from audit.crawler.fetcher import FetchResult
from audit.crawler.orchestrator import CrawlConfig, run_crawl

SITE = "http://127.0.0.1/"
BAD = "http://127.0.0.1:port/banner.png"

ISSUE = AxeViolation(
    rule_id="image-alt",
    impact="critical",
    help="Images must have alternative text",
    help_url="https://example.test/image-alt",
    wcag_sc="1.1.1",
    wcag_scs="1.1.1",
    wcag_level="A",
    target_selector="img",
    failure_summary="Element does not have an alt attribute",
    html_snippet="<img>",
)


class _Site:
    """Loads pages from memory, as the scan's browser does. The first shows ``image``."""

    browser_closed = False

    def __init__(self, image: str) -> None:
        self.first = f'{image}<a href="/next">Next page</a><a href="/guide.pdf">Guide</a>'
        self.loaded: list[str] = []

    async def __aenter__(self) -> _Site:
        return self

    async def __aexit__(self, *_error: object) -> None:
        return None

    async def fetch(self, url: str, **_options: object) -> FetchResult:
        self.loaded.append(url)
        content = self.first if url == SITE else "<p>Next page</p>"
        return FetchResult(
            url=url,
            status_code=200,
            content_type="text/html",
            body=f'<html lang="en"><title>Shop</title><main>{content}</main></html>'.encode(),
            retry_after=None,
            axe_violations=(ISSUE,) if url == SITE else (),
            axe_checked=True,
        )


@pytest.mark.parametrize(
    "image",
    [
        pytest.param(f'<img src="{BAD}">', id="src"),
        pytest.param(f'<img src="/photo.png" srcset="{BAD} 2x">', id="srcset"),
        pytest.param(
            f'<picture><source srcset="{BAD}"><img src="/photo.png"></picture>', id="picture"
        ),
    ],
)
async def test_the_page_keeps_its_issues_links_and_documents(
    tmp_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, image: str
) -> None:
    monkeypatch.setenv("AUDIT_BLOB_DIR", str(tmp_path / "blobs"))
    browser = _Site(image)
    config = CrawlConfig(
        seed_url=SITE,
        max_pages=5,
        rps=1000.0,
        workers=1,
        ocr_enabled=False,
        vlm_enabled=False,
        semantic_enabled=False,
        ignore_robots=True,
        read_sitemaps=False,
    )
    not_found = httpx.MockTransport(lambda _request: httpx.Response(404))
    with capture_logs() as logs:
        async with httpx.AsyncClient(transport=not_found) as client:
            summary = await run_crawl(
                tmp_db,
                config,
                http_client=client,
                js_fetcher=cast(Any, browser),
                static_fetcher=_Site(image),
            )

    assert browser.loaded == [SITE, SITE + "next"]  # each page once, the link followed
    assert summary.errors == 0
    issues = tmp_db.execute("SELECT rule_id FROM page_a11y_findings").fetchall()
    assert [row["rule_id"] for row in issues] == ["image-alt"]
    documents = tmp_db.execute("SELECT url FROM linked_files").fetchall()
    assert [row["url"] for row in documents] == [SITE + "guide.pdf"]
    # Counted and logged like every other image that could not be downloaded.
    failed = [line["reason"] for line in logs if line.get("check") == "image"]
    assert len(failed) == summary.image_errors
    assert [reason for reason in failed if BAD in reason and "Invalid port" in reason]
