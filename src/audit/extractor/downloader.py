"""Fetch image bytes, compute content hash, persist to the blob store.

Caps at :data:`MAX_IMAGE_BYTES` so a misbehaving origin can't exhaust disk
or memory: the public downloader reads the body in pieces and stops one
piece past the cap, as ``linked_files/fetch.py`` does for documents, rather
than holding a body of any size first (review H5). Playwright's request
client (the signed-in downloader) reads a body whole, so that one checks the
declared size first and the read size after.

Both downloaders decide what a response is with one check
(:func:`image_type`):

* Declared as an image (``image/...``): kept with the declared type.
* Declared as anything else, but the bytes are a picture a browser shows
  (``image_decode.WEB_IMAGE_FORMATS``, or an SVG document): kept, with the
  type the bytes show. Many servers send images as
  ``application/octet-stream`` or ``text/plain``; a browser still draws them,
  so a visitor sees them and they must be checked like any other image (the
  developer, 2026-12-04: "all images should be checked").
* Anything else (a site's HTML or script, say): refused.

Until 2026-12-04 only the signed-in downloader refused a response not
declared as an image, so a public scan stored a site's HTML as an "image"
blob, which ``/blobs`` then served inline on Axcess's own origin (review
H2). Reading the bytes keeps that closed: HTML is none of the formats above,
and ``/blobs`` serves only raster types inline and SVG as an attachment
(``web/blob_response.py``), so a file kept here as an image never runs as a
page on Axcess's origin.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol
from urllib.parse import urljoin

import httpx

from audit.blob_store import BlobStore
from audit.crawler.fetcher import whole_answer_in_time
from audit.extractor.once import OncePerScan
from audit.image_decode import IMAGE_DECODE_ERRORS, WEB_IMAGE_FORMATS, open_web_image
from audit.logging import get_logger

if TYPE_CHECKING:
    from playwright.async_api import APIRequestContext

log = get_logger(__name__)

MAX_IMAGE_BYTES = 25 * 1024 * 1024


class ImageDownloadError(Exception):
    """Raised when the image cannot be fetched or is larger than ``MAX_IMAGE_BYTES``."""


class ImageUnreachableError(ImageDownloadError):
    """The request for the image got no answer at all (no HTTP status).

    The one failure that may mean the scan's connection was lost, so the
    only one ``RetryingImageDownloader`` checks against the site. An HTTP
    error, a file too large, or a response that is not an image all came
    back from the server, so they are the image's own.
    """


@dataclass(frozen=True)
class DownloadedImage:
    """Successfully downloaded image with its content-addressed location."""

    url: str
    content_hash: str
    blob_path: str
    mime: str
    bytes_len: int
    width: int | None
    height: int | None


# An SVG document: an optional byte-order mark, XML declaration, comments and
# doctype, then an ``<svg`` root element.
_SVG_START = re.compile(
    rb"\A(?:\xef\xbb\xbf)?\s*(?:<\?xml[^>]*>\s*)?(?:(?:<!--.*?-->|<!DOCTYPE[^>]*>)\s*)*<svg[\s>]",
    re.IGNORECASE | re.DOTALL,
)


def _sniffed_type(data: bytes) -> str | None:
    """The image type the bytes show, or None when they are not a picture."""
    if _SVG_START.match(data[:4096]):
        return "image/svg+xml"
    try:
        with open_web_image(data) as img:
            return WEB_IMAGE_FORMATS.get(img.format or "")
    except IMAGE_DECODE_ERRORS:
        return None


def image_type(content_type: str | None, data: bytes, *, url: str | None = None) -> str:
    """The image type to store a response with, or :class:`ImageDownloadError`
    when it is not an image (see the module docstring).

    ``url`` names the address in the error for a public scan; a signed-in
    scan's error names none (its addresses stay out of messages and logs).
    """
    declared = (content_type or "application/octet-stream").split(";", 1)[0].strip().lower()
    if declared.startswith("image/"):
        return declared
    sniffed = _sniffed_type(data)
    if sniffed is None:
        where = f"{url}: " if url else "Protected image response "
        raise ImageDownloadError(f"{where}was not an image ({declared}).")
    log.debug("image.type_from_bytes", declared=declared, stored=sniffed)
    return sniffed


class ImageDownloaderProtocol(Protocol):
    """Minimal downloader seam used by the extraction pipeline."""

    async def download(self, url: str) -> DownloadedImage: ...


class ImageDownloader:
    """Wraps an ``httpx.AsyncClient`` + ``BlobStore`` to persist image bytes."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        blob_store: BlobStore,
        *,
        max_bytes: int = MAX_IMAGE_BYTES,
    ) -> None:
        self._client = client
        self._blobs = blob_store
        self._max_bytes = max_bytes

    async def download(self, url: str) -> DownloadedImage:
        """Fetch ``url`` and persist the bytes. Raises :class:`ImageDownloadError`."""
        too_large = f"{url}: larger than the {self._max_bytes} bytes Axcess downloads"
        try:
            async with (
                whole_answer_in_time(),
                self._client.stream("GET", url, follow_redirects=True) as resp,
            ):
                if resp.status_code != 200:
                    raise ImageDownloadError(f"{url}: HTTP {resp.status_code}")
                declared = resp.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > self._max_bytes:
                    raise ImageDownloadError(too_large)
                chunks: list[bytes] = []
                size = 0
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > self._max_bytes:
                        raise ImageDownloadError(too_large)
                    chunks.append(chunk)
                final_url = str(resp.url)
                content_type = resp.headers.get("content-type")
        except httpx.HTTPError as exc:
            raise ImageUnreachableError(f"{url}: {exc}") from exc
        except ImageDownloadError:
            raise
        except Exception as exc:
            # No request can be made to this address: its port is a word or
            # over 65535, its IP address does not exist, it has a control
            # character in it. For these httpx raises an InvalidURL, a
            # ValueError or a group, none of them its HTTPError, so until
            # 2026-12-23 one such image ended the page's work. Nothing was
            # asked, so this is not "unreachable".
            raise ImageDownloadError(f"{exc!r}: {url}") from exc
        data = b"".join(chunks)

        mime = image_type(content_type, data, url=url)
        content_hash, blob_path = self._blobs.store(data, mime)
        width, height = _dimensions(data, mime)
        return DownloadedImage(
            url=final_url,
            content_hash=content_hash,
            blob_path=blob_path,
            mime=mime,
            bytes_len=len(data),
            width=width,
            height=height,
        )


class AuthenticatedImageDownloader:
    """Fetch approved images through an authenticated Playwright context.

    The browser context's request client shares its in-memory cookies and
    proxy configuration. Every initial URL and redirect is independently
    validated by the scan policy supplied by ``validate_url``. No cookie,
    header, profile, or storage-state object is exposed to this class.
    """

    def __init__(
        self,
        request_context: APIRequestContext,
        blob_store: BlobStore,
        *,
        validate_url: Callable[[str], str],
        max_bytes: int = MAX_IMAGE_BYTES,
        max_redirects: int = 3,
    ) -> None:
        self._request = request_context
        self._blobs = blob_store
        self._validate_url = validate_url
        self._max_bytes = max_bytes
        self._max_redirects = max_redirects

    async def download(self, url: str) -> DownloadedImage:
        """Fetch one image without allowing scope or redirect escape."""

        try:
            current = self._validate_url(url)
        except Exception as exc:
            raise ImageDownloadError("Protected image is outside the approved scope.") from exc

        for redirect_index in range(self._max_redirects + 1):
            response = None
            try:
                response = await self._request.get(
                    current,
                    fail_on_status_code=False,
                    max_redirects=0,
                    timeout=30_000,
                )
                status = response.status
                headers = response.headers
                if status in {301, 302, 303, 307, 308}:
                    if redirect_index >= self._max_redirects:
                        raise ImageDownloadError("Protected image redirected too many times.")
                    location = headers.get("location")
                    if not location:
                        raise ImageDownloadError("Protected image redirect had no destination.")
                    try:
                        current = self._validate_url(urljoin(current, location))
                    except Exception as exc:
                        raise ImageDownloadError(
                            "Protected image redirect left the approved scope."
                        ) from exc
                    continue
                if status != 200:
                    raise ImageDownloadError(f"Protected image returned HTTP {status}.")

                declared_size = headers.get("content-length")
                if declared_size:
                    try:
                        if int(declared_size) > self._max_bytes:
                            raise ImageDownloadError("Protected image exceeds the size limit.")
                    except ValueError as exc:
                        raise ImageDownloadError(
                            "Protected image has an invalid size header."
                        ) from exc
                data = await response.body()
                if len(data) > self._max_bytes:
                    raise ImageDownloadError("Protected image exceeds the size limit.")
                mime = image_type(headers.get("content-type"), data)
                content_hash, blob_path = self._blobs.store(data, mime)
                width, height = _dimensions(data, mime)
                return DownloadedImage(
                    url=current,
                    content_hash=content_hash,
                    blob_path=blob_path,
                    mime=mime,
                    bytes_len=len(data),
                    width=width,
                    height=height,
                )
            except ImageDownloadError:
                raise
            except Exception as exc:
                # Playwright raises its own errors for a request that got no
                # answer.
                raise ImageUnreachableError("Protected image could not be retrieved.") from exc
            finally:
                if response is not None:
                    await response.dispose()

        raise ImageDownloadError("Protected image could not be retrieved.")


class RetryingImageDownloader:
    """Download an image again when its download failed because the scan's
    connection was lost.

    ``wait_if_lost`` is the scan's ``ConnectionWatch.wait_if_lost``: it
    checks the site and, if the connection is lost, waits until it is back
    and returns True. The page's image step waits with it (the scan is held
    anyway), then this downloads the image again. Before 2026-12-11 an image
    a page was still downloading when the Wi-Fi dropped was left out of the
    report for good.

    Only an ``ImageUnreachableError`` is checked; any other failure came
    back from the server and is raised at once, so a page with broken
    images does not check the connection once per image.
    """

    def __init__(
        self, inner: ImageDownloaderProtocol, wait_if_lost: Callable[[], Awaitable[bool]]
    ) -> None:
        self._inner = inner
        self._wait_if_lost = wait_if_lost

    async def download(self, url: str) -> DownloadedImage:
        while True:
            try:
                return await self._inner.download(url)
            except ImageUnreachableError:
                if not await self._wait_if_lost():
                    raise


class OncePerScanDownloader:
    """Download each image address once in a scan, for every page that has it.

    An address that gives another file later keeps its first one. It is rare:
    none of 9,363 addresses in 23 real reports gave two.
    """

    def __init__(self, inner: ImageDownloaderProtocol) -> None:
        self._inner = inner
        self._downloaded: OncePerScan[str, DownloadedImage] = OncePerScan()

    async def download(self, url: str) -> DownloadedImage:
        return await self._downloaded.get(url, lambda: self._inner.download(url))


def _dimensions(data: bytes, mime: str) -> tuple[int | None, int | None]:
    """Best-effort dimension read. SVG and unknown formats return (None, None)."""
    if mime == "image/svg+xml":
        return None, None
    try:
        with open_web_image(data) as img:
            return img.width, img.height
    except IMAGE_DECODE_ERRORS as exc:
        log.debug("image.dimensions_failed", mime=mime, error=str(exc))
        return None, None
