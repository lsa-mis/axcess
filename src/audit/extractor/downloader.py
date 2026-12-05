"""Fetch image bytes, compute content hash, persist to the blob store.

Caps at :data:`MAX_IMAGE_BYTES` so a misbehaving origin can't exhaust disk.
Both downloaders decide what a response is with one check
(:func:`image_type`):

* Declared as an image (``image/...``): kept with the declared type.
* Declared as anything else, but the bytes are a picture a browser shows
  (PNG, JPEG, GIF, WebP, AVIF, BMP, ICO, or an SVG document): kept, with the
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

import io
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol
from urllib.parse import urljoin

import httpx
from PIL import Image, UnidentifiedImageError

from audit.blob_store import BlobStore
from audit.logging import get_logger

if TYPE_CHECKING:
    from playwright.async_api import APIRequestContext

log = get_logger(__name__)

MAX_IMAGE_BYTES = 25 * 1024 * 1024


class ImageDownloadError(Exception):
    """Raised when the image cannot be fetched or is larger than ``MAX_IMAGE_BYTES``."""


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


#: Picture formats a browser shows, read from the bytes when a response is
#: not declared as an image. Pillow reads others too (PDF, EPS, MPEG, PSD);
#: those are not images on a web page and stay refused.
_SNIFFED_FORMATS: dict[str, str] = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "GIF": "image/gif",
    "WEBP": "image/webp",
    "AVIF": "image/avif",
    "BMP": "image/bmp",
    "ICO": "image/x-icon",
}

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
        with Image.open(io.BytesIO(data), formats=list(_SNIFFED_FORMATS)) as img:
            return _SNIFFED_FORMATS.get(img.format or "")
    except (UnidentifiedImageError, OSError, ValueError):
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
        try:
            resp = await self._client.get(url, follow_redirects=True)
        except httpx.HTTPError as exc:
            raise ImageDownloadError(f"{url}: {exc}") from exc
        if resp.status_code != 200:
            raise ImageDownloadError(f"{url}: HTTP {resp.status_code}")

        data = resp.content
        if len(data) > self._max_bytes:
            raise ImageDownloadError(f"{url}: {len(data)} bytes exceeds max {self._max_bytes}")

        mime = image_type(resp.headers.get("content-type"), data, url=url)
        content_hash, blob_path = self._blobs.store(data, mime)
        width, height = _dimensions(data, mime)
        return DownloadedImage(
            url=str(resp.url),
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
                raise ImageDownloadError("Protected image could not be retrieved.") from exc
            finally:
                if response is not None:
                    await response.dispose()

        raise ImageDownloadError("Protected image could not be retrieved.")


def _dimensions(data: bytes, mime: str) -> tuple[int | None, int | None]:
    """Best-effort dimension read. SVG and unknown formats return (None, None)."""
    if mime == "image/svg+xml":
        return None, None
    try:
        with Image.open(io.BytesIO(data)) as img:
            return img.width, img.height
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        log.debug("image.dimensions_failed", mime=mime, error=str(exc))
        return None, None
