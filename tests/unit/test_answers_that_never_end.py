"""A site that sends a little now and then, and never ends its answer.

httpx's time limit is for the wait between two pieces, so none of these ended
by itself: one such page held a real scan for as long as it sent (2026-12-25).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import httpx
import pytest

from audit.blob_store import BlobStore
from audit.crawler import fetcher
from audit.crawler.fetcher import FetchError, StaticFetcher
from audit.crawler.robots import RobotsChecker
from audit.crawler.sitemap import urls_from_sitemap
from audit.extractor.downloader import ImageDownloader, ImageUnreachableError

SITE = "https://trickle.test/"


@pytest.fixture
async def client(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.setattr(fetcher, "ANSWER_LIMIT_S", 0.2)

    async def for_ever() -> AsyncIterator[bytes]:
        while True:
            yield b"<p>more</p>"
            await asyncio.sleep(0.01)

    transport = httpx.MockTransport(lambda _request: httpx.Response(200, content=for_ever()))
    async with httpx.AsyncClient(transport=transport) as opened:
        yield opened


async def _page(client: httpx.AsyncClient, _folder: Path) -> None:
    with pytest.raises(FetchError, match="not complete"):
        await StaticFetcher(client).fetch(SITE)


async def _robots(client: httpx.AsyncClient, _folder: Path) -> None:
    assert (await RobotsChecker(client, user_agent="Axcess").get_info(SITE)).failed


async def _sitemap(client: httpx.AsyncClient, _folder: Path) -> None:
    assert not await urls_from_sitemap(client, SITE + "sitemap.xml")


async def _image(client: httpx.AsyncClient, folder: Path) -> None:
    with pytest.raises(ImageUnreachableError, match="not complete"):
        await ImageDownloader(client, BlobStore(folder)).download(SITE + "a.png")


@pytest.mark.parametrize("read", [_page, _robots, _sitemap, _image])
async def test_the_scan_does_not_wait_for_ever(
    client: httpx.AsyncClient,
    tmp_path: Path,
    read: Callable[[httpx.AsyncClient, Path], Awaitable[None]],
) -> None:
    await asyncio.wait_for(read(client, tmp_path), timeout=5)


async def test_a_long_page_is_read_only_to_its_limit(client: httpx.AsyncClient) -> None:
    page = await StaticFetcher(client, max_body_bytes=30).fetch(SITE)
    assert len(page.body) == 30
