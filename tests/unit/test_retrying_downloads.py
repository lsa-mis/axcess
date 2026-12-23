"""Images and documents cut off by a lost connection are downloaded again.

Before 2026-12-11 an image a page was downloading when the Wi-Fi dropped
was left out of the report, and a PDF was listed as a broken link, even
though the scan itself now waits for the connection (audit.crawler.connection).
Only a download that got no answer is checked against the connection: an
HTTP error came back from the server and is the file's own, so a page with
broken images does not check the connection once per image.
"""

from __future__ import annotations

import asyncio
import io
from pathlib import Path

import httpx
import pytest
from PIL import Image

from audit.blob_store import BlobStore
from audit.extractor.downloader import (
    DownloadedImage,
    ImageDownloader,
    ImageDownloadError,
    ImageUnreachableError,
    RetryingImageDownloader,
)
from audit.linked_files.fetch import FetchedFile
from audit.linked_files.tracker import LinkedFileTracker, _Downloads


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (2, 2), (10, 20, 30)).save(out, "PNG")
    return out.getvalue()


def _image(url: str) -> DownloadedImage:
    return DownloadedImage(url, "hash", "path", "image/png", 1, 1, 1)


class _Flaky:
    """Fails with ``errors`` in turn, then downloads."""

    def __init__(self, *errors: ImageDownloadError) -> None:
        self.errors = list(errors)
        self.calls = 0

    async def download(self, url: str) -> DownloadedImage:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return _image(url)


class _Watch:
    """Stands in for ``ConnectionWatch.wait_if_lost``."""

    def __init__(self, *answers: bool) -> None:
        self.answers = list(answers)
        self.asked = 0

    async def __call__(self) -> bool:
        self.asked += 1
        return self.answers.pop(0)


def test_an_image_cut_off_by_a_lost_connection_is_downloaded_again() -> None:
    inner = _Flaky(ImageUnreachableError("no answer"), ImageUnreachableError("no answer"))
    watch = _Watch(True, True)

    image = asyncio.run(RetryingImageDownloader(inner, watch).download("https://a.test/i.png"))

    assert image.url == "https://a.test/i.png"
    assert inner.calls == 3
    assert watch.asked == 2


def test_an_image_that_got_no_answer_while_the_site_answers_fails() -> None:
    inner = _Flaky(ImageUnreachableError("no answer"))
    watch = _Watch(False)

    with pytest.raises(ImageUnreachableError):
        asyncio.run(RetryingImageDownloader(inner, watch).download("https://a.test/i.png"))
    assert inner.calls == 1


def test_an_http_error_is_the_images_own_and_checks_nothing() -> None:
    inner = _Flaky(ImageDownloadError("HTTP 404"))
    watch = _Watch()

    with pytest.raises(ImageDownloadError):
        asyncio.run(RetryingImageDownloader(inner, watch).download("https://a.test/i.png"))
    assert watch.asked == 0


def test_the_downloader_tells_no_answer_from_an_http_error(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/gone.png":
            return httpx.Response(404)
        if request.url.path == "/ok.png":
            return httpx.Response(200, content=_png(), headers={"content-type": "image/png"})
        raise httpx.ConnectError("no connection", request=request)

    async def run() -> list[str]:
        seen: list[str] = []
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            downloader = ImageDownloader(client, BlobStore(tmp_path))
            for path in ("/gone.png", "/down.png"):
                try:
                    await downloader.download(f"https://a.test{path}")
                except ImageDownloadError as exc:
                    seen.append(type(exc).__name__)
            await downloader.download("https://a.test/ok.png")
        return seen

    assert asyncio.run(run()) == ["ImageDownloadError", "ImageUnreachableError"]


@pytest.mark.parametrize(
    ("outcome", "asked"),
    [
        ("broken_link", True),
        ("timed_out", True),
        ("http_error", False),
        ("too_large", False),
        ("blocked", False),
        ("ok", False),
    ],
)
def test_only_a_document_download_with_no_answer_checks_the_connection(
    outcome: str, asked: bool
) -> None:
    watch = _Watch(True)
    downloads = _Downloads(
        client=None,  # type: ignore[arg-type]
        limiter=None,  # type: ignore[arg-type]
        robots=None,  # type: ignore[arg-type]
        ignore_robots=True,
        blocked_url_patterns=(),
        excluded_scopes=(),
        wait_if_lost=watch,
    )

    again = asyncio.run(
        LinkedFileTracker._lost_connection(FetchedFile(outcome), downloads)  # type: ignore[arg-type]
    )

    assert again is asked
    assert watch.asked == int(asked)


def test_without_a_watch_a_document_failure_is_recorded_at_once() -> None:
    downloads = _Downloads(
        client=None,  # type: ignore[arg-type]
        limiter=None,  # type: ignore[arg-type]
        robots=None,  # type: ignore[arg-type]
        ignore_robots=True,
        blocked_url_patterns=(),
        excluded_scopes=(),
    )

    assert not asyncio.run(
        LinkedFileTracker._lost_connection(FetchedFile("broken_link"), downloads)
    )
