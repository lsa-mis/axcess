"""The log of a sign-in scan shows no ticket and no token of an address.

A person sends the log to someone else to look for a fault. The report keeps these
addresses whole, and stays on this computer. In the second review of PR #172 a rule for
each log line was tried first, and missed the line about an image.
"""

from __future__ import annotations

import contextvars
import logging
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import structlog

from audit.crawler.fetcher import FetchResult
from audit.crawler.orchestrator import CrawlConfig, run_crawl
from audit.extractor.downloader import DownloadedImage, ImageDownloadError
from audit.logging import configure_logging, get_logger, shown_line
from audit.protected.egress import hide_secrets

# A name of this computer (RFC 6761), so the crawl looks nothing up.
SITE = "http://site.localhost/"
PAGE = """<html lang="en"><title>App</title><main><a href="/enter">Enter</a>
<a href="/accept?token=TOKEN-1">Accept</a> <a href="/list?view=all;ticket=TICKET-2">List</a>
<a href="/go?next=/accept?token=TOKEN-2">Go</a> <img src="/logo.png"></main></html>"""


class _Browser:
    """Loads pages from memory. The site sends "/enter" on to a page with a ticket."""

    browser_closed = False

    async def __aenter__(self) -> _Browser:
        return self

    async def __aexit__(self, *_error: object) -> None:
        return None

    async def fetch(self, url: str, **_options: object) -> FetchResult:
        landed = f"{SITE}home?view=all&ticket=TICKET-1" if url.endswith("/enter") else url
        return FetchResult(
            url=landed,
            status_code=200,
            content_type="text/html",
            body=PAGE.encode(),
            retry_after=None,
        )


class _Images:
    async def download(self, url: str) -> DownloadedImage:
        raise ImageDownloadError(f"{url}?key=KEY-1: no answer")


@pytest.fixture
def log_file(tmp_path: Path) -> Iterator[Path]:
    """The log as the app writes it."""
    before, level = structlog.get_config(), logging.root.level
    path = configure_logging(log_dir=tmp_path)
    assert path is not None
    handlers = logging.root.handlers[:]
    yield path
    for handler in handlers:
        logging.root.removeHandler(handler)
        handler.close()
    logging.root.setLevel(level)
    structlog.configure(**before)


@pytest.mark.parametrize("signed_in", [True, False])
async def test_a_whole_scan_behind_a_sign_in_writes_no_secret_of_an_address(
    tmp_db: sqlite3.Connection, log_file: Path, signed_in: bool
) -> None:
    config = CrawlConfig(
        seed_url=SITE,
        browser_only=signed_in,
        max_pages=5,
        rps=1000.0,
        workers=1,
        ocr_enabled=False,
        vlm_enabled=False,
        semantic_enabled=False,
        ignore_robots=True,
        read_sitemaps=False,
    )
    pages: dict[str, Any] = {"js_fetcher": _Browser(), "static_fetcher": _Browser()}
    if signed_in:
        pages = {"signed_in_fetcher": lambda _checks: _Browser()}
    not_found = httpx.MockTransport(lambda _request: httpx.Response(404))
    async with httpx.AsyncClient(transport=not_found) as client:
        await run_crawl(tmp_db, config, http_client=client, image_downloader=_Images(), **pages)

    text = log_file.read_text()
    secrets = {"TICKET-1", "TICKET-2", "TOKEN-1", "TOKEN-2", "KEY-1"}
    assert {secret for secret in secrets if secret in text} == (set() if signed_in else secrets)
    # The rest of each address stays: of the page, of the link and of the image.
    assert {name for name in ("home?view=all", "accept", "logo.png") if name in text} == {
        "home?view=all",
        "accept",
        "logo.png",
    }
    landed = [row[0] for row in tmp_db.execute("SELECT final_url FROM pages")]
    assert f"{SITE}home?view=all&ticket=TICKET-1" in landed


def test_only_the_secret_goes_whatever_stands_around_the_address(log_file: Path) -> None:
    address = "https://site.test/o'brien?view=all&ticket=TICKET-1"

    def write() -> None:
        shown_line.set(hide_secrets)
        get_logger("test").info(
            "step", url=address, hosts=[address], reason=f"No answer ({address}).", last="kept"
        )

    contextvars.copy_context().run(write)
    line = log_file.read_text()
    shown = "https://site.test/o'brien?view=all&ticket=[redacted]"
    assert f'hosts=["{shown}"]' in line
    assert f'url="{shown}"' in line
    assert f'reason="No answer ({shown})."' in line
    assert "last=kept" in line
    assert "TICKET-1" not in line


@pytest.mark.parametrize(
    ("line", "shown"),
    [
        # An address inside another one, plain and as a browser writes it.
        (
            "url=https://site.test/?next=https://site.test/home?ticket=T1 status=200",
            "url=https://site.test/?next=https://site.test/home?ticket=[redacted] status=200",
        ),
        (
            "url='https://site.test/?next=https%3A%2F%2Fsite.test%2F%3Fticket%3DT1&page=2'",
            "url='https://site.test/?next=https%3A%2F%2Fsite.test%2F%3Fticket%3D[redacted]&page=2'",
        ),
        ("url=https://site.test/?ticket=T1;part=T2", "url=https://site.test/?ticket=[redacted]"),
        ("url=https://site.test/a;jsessionid=T1", "url=https://site.test/a;jsessionid=[redacted]"),
        # The scan may open the link to a private file, but whoever has its code can, too.
        (
            "url=https://site.test/a.pdf?rlkey=T1&dl=0 status=200",
            "url=https://site.test/a.pdf?rlkey=[redacted]&dl=0 status=200",
        ),
        # A page can have its own address in its title.
        ("title='home?ticket=T1'", "title='home?ticket=[redacted]'"),
        ("state=running key=visual token=3", "state=running key=visual token=3"),
    ],
)
def test_a_secret_is_found_wherever_it_stands_in_an_address(line: str, shown: str) -> None:
    assert hide_secrets(line) == shown
