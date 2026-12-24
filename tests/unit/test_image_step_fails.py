"""A page whose images cannot be read keeps everything else found on it.

Until 2026-12-24 an error in the image step ended the page's work: the page
was loaded three times, the results of its other checks were not saved, and
its links and documents were lost.
"""

from __future__ import annotations

import sqlite3
from typing import Any, cast

import httpx
import pytest
from structlog.testing import capture_logs

from audit.analyzer.axe import AxeViolation
from audit.crawler import live_progress
from audit.crawler.fetcher import FetchResult
from audit.crawler.orchestrator import CrawlConfig, run_crawl
from audit.extractor.downloader import DownloadedImage

# A name of this computer (RFC 6761), so the crawl looks nothing up.
SITE = "http://site.localhost/"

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


class _Browser:
    """Loads pages from memory, as the scan's browser does, with one issue on each."""

    browser_closed = False

    def __init__(self) -> None:
        self.loaded: list[str] = []

    async def __aenter__(self) -> _Browser:
        return self

    async def __aexit__(self, *_error: object) -> None:
        return None

    async def fetch(self, url: str, **_options: object) -> FetchResult:
        self.loaded.append(url)
        return FetchResult(
            url=url,
            status_code=200,
            content_type="text/html",
            body=b'<html lang="en"><title>Shop</title><main><img src="/photo.png">'
            b'<a href="/next">Next page</a><a href="/guide.pdf">Guide</a></main></html>',
            retry_after=None,
            axe_violations=(ISSUE,),
            axe_checked=True,
        )


class _Images:
    """An image downloader with a fault that is not the image's."""

    async def download(self, url: str) -> DownloadedImage:
        raise OSError("No space left on device")


async def test_the_page_keeps_its_issues_links_and_documents(
    tmp_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    progress: list[dict[str, Any]] = []
    forget = live_progress.forget

    def read_progress_then_forget(scan_id: int) -> None:
        progress.extend(live_progress.snapshot(scan_id))
        forget(scan_id)

    monkeypatch.setattr(live_progress, "forget", read_progress_then_forget)
    browser = _Browser()
    config = CrawlConfig(
        seed_url=SITE,
        max_pages=5,
        rps=1000.0,
        workers=1,
        ocr_in_process=True,  # on, so the progress page has a row for images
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
                static_fetcher=_Browser(),
                image_downloader=_Images(),
            )

    assert browser.loaded == [SITE, SITE + "next"]  # each page once, the link followed
    assert summary.errors == 0
    issues = tmp_db.execute(
        "SELECT p.url_normalized, f.rule_id FROM page_a11y_findings f"
        " JOIN pages p ON p.id = f.page_id ORDER BY p.id"
    ).fetchall()
    assert [tuple(row) for row in issues] == [(SITE, "image-alt"), (SITE + "next", "image-alt")]
    documents = tmp_db.execute("SELECT url FROM linked_files").fetchall()
    assert [row["url"] for row in documents] == [SITE + "guide.pdf"]
    # Not silent: the progress page says the check did not run on either page,
    # and the log names each page whose images were not read, and why.
    assert [page["checks"]["image"] for page in progress] == ["not_run", "not_run"]
    failed = [line for line in logs if line.get("check") == "image"]
    assert [(line["scope"], line["url"]) for line in failed] == [
        ("page", SITE),
        ("page", SITE + "next"),
    ]
    assert all("No space left on device" in line["reason"] for line in failed)
    assert summary.image_errors == 2
