"""Unit tests for ImageDownloader."""

from __future__ import annotations

import io
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import respx
from PIL import Image

from audit.blob_store import BlobStore
from audit.extractor.downloader import (
    AuthenticatedImageDownloader,
    ImageDownloader,
    ImageDownloadError,
    ImageUnreachableError,
    image_type,
)


def _png_bytes(size: tuple[int, int] = (10, 10)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color=(200, 200, 200)).save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.asyncio
@respx.mock
async def test_download_persists_to_blob_store(tmp_path: Path) -> None:
    png = _png_bytes((20, 30))
    respx.get("https://example.com/i.png").mock(
        return_value=httpx.Response(200, content=png, headers={"content-type": "image/png"})
    )

    store = BlobStore(tmp_path)
    async with httpx.AsyncClient() as client:
        dl = ImageDownloader(client, store)
        result = await dl.download("https://example.com/i.png")

    assert result.mime == "image/png"
    assert result.bytes_len == len(png)
    assert result.width == 20
    assert result.height == 30
    assert (tmp_path / result.blob_path).read_bytes() == png


@pytest.mark.asyncio
@respx.mock
async def test_download_is_idempotent_for_same_bytes(tmp_path: Path) -> None:
    png = _png_bytes()
    respx.get("https://example.com/a.png").mock(
        return_value=httpx.Response(200, content=png, headers={"content-type": "image/png"})
    )
    respx.get("https://example.com/b.png").mock(
        return_value=httpx.Response(200, content=png, headers={"content-type": "image/png"})
    )

    store = BlobStore(tmp_path)
    async with httpx.AsyncClient() as client:
        dl = ImageDownloader(client, store)
        a = await dl.download("https://example.com/a.png")
        b = await dl.download("https://example.com/b.png")

    assert a.content_hash == b.content_hash
    assert a.blob_path == b.blob_path
    # Only one blob file total.
    files = list(tmp_path.rglob("*.png"))
    assert len(files) == 1


@pytest.mark.asyncio
@respx.mock
async def test_download_404_raises(tmp_path: Path) -> None:
    respx.get("https://example.com/missing.png").mock(return_value=httpx.Response(404))

    store = BlobStore(tmp_path)
    async with httpx.AsyncClient() as client:
        dl = ImageDownloader(client, store)
        with pytest.raises(ImageDownloadError):
            await dl.download("https://example.com/missing.png")


@pytest.mark.asyncio
@respx.mock
async def test_download_network_error_raises(tmp_path: Path) -> None:
    respx.get("https://example.com/i.png").mock(side_effect=httpx.ConnectError("boom"))
    store = BlobStore(tmp_path)
    async with httpx.AsyncClient() as client:
        dl = ImageDownloader(client, store)
        with pytest.raises(ImageDownloadError):
            await dl.download("https://example.com/i.png")


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("http://site.test:port/i.png", id="port is a word"),
        pytest.param("http://127.0.0.1:99999/i.png", id="no such port"),
        pytest.param("http://999.1.1.1/i.png", id="no such IP address"),
        pytest.param("http://site.test/i\x01.png", id="control character"),
        pytest.param("http://xn--a.test/i.png", id="name cannot be decoded"),
        pytest.param("http://site.test/" + "A" * 70_000, id="too long"),
    ],
)
async def test_an_address_no_request_can_be_made_to_is_a_failed_image(
    tmp_path: Path, url: str
) -> None:
    """httpx raises its own error for none of these (see ``download``)."""
    async with httpx.AsyncClient(trust_env=False) as client:
        with pytest.raises(ImageDownloadError) as failed:
            await ImageDownloader(client, BlobStore(tmp_path)).download(url)
    # Not "unreachable", which would check the connection to the site.
    assert not isinstance(failed.value, ImageUnreachableError)


@pytest.mark.asyncio
@respx.mock
async def test_download_size_cap_enforced(tmp_path: Path) -> None:
    big = b"x" * 5000
    respx.get("https://example.com/big.png").mock(
        return_value=httpx.Response(200, content=big, headers={"content-type": "image/png"})
    )

    store = BlobStore(tmp_path)
    async with httpx.AsyncClient() as client:
        dl = ImageDownloader(client, store, max_bytes=1000)
        with pytest.raises(ImageDownloadError, match="larger than the 1000 bytes"):
            await dl.download("https://example.com/big.png")


@pytest.mark.asyncio
@respx.mock
async def test_a_body_with_no_declared_size_is_cut_off_at_the_cap(tmp_path: Path) -> None:
    """Review H5: the body is read in pieces and the download stops past the
    cap, so a server that declares no size cannot fill memory first."""
    sent: list[int] = []

    async def endless() -> AsyncIterator[bytes]:
        for _ in range(1000):
            sent.append(1)
            yield b"x" * 1000

    respx.get("https://example.com/huge.png").mock(
        return_value=httpx.Response(200, content=endless(), headers={"content-type": "image/png"})
    )
    async with httpx.AsyncClient() as client:
        dl = ImageDownloader(client, BlobStore(tmp_path), max_bytes=5000)
        with pytest.raises(ImageDownloadError, match="larger than the 5000 bytes"):
            await dl.download("https://example.com/huge.png")
    assert len(sent) < 10
    assert not any(tmp_path.rglob("*.*"))


@pytest.mark.asyncio
@respx.mock
async def test_download_svg_has_no_dimensions(tmp_path: Path) -> None:
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"><text>x</text></svg>'
    respx.get("https://example.com/a.svg").mock(
        return_value=httpx.Response(200, content=svg, headers={"content-type": "image/svg+xml"})
    )
    store = BlobStore(tmp_path)
    async with httpx.AsyncClient() as client:
        dl = ImageDownloader(client, store)
        result = await dl.download("https://example.com/a.svg")
    assert result.width is None
    assert result.height is None
    assert result.blob_path.endswith(".svg")


class _BrowserResponse:
    def __init__(self, status: int, body: bytes, headers: dict[str, str]) -> None:
        self.status = status
        self.headers = headers
        self._body = body
        self.disposed = False

    async def body(self) -> bytes:
        return self._body

    async def dispose(self) -> None:
        self.disposed = True


class _BrowserRequest:
    def __init__(self, responses: list[_BrowserResponse]) -> None:
        self.responses = responses
        self.urls: list[str] = []

    async def get(self, url: str, **_kwargs: object) -> _BrowserResponse:
        self.urls.append(url)
        return self.responses.pop(0)


@pytest.mark.asyncio
async def test_authenticated_download_validates_redirect_and_persists_image(
    tmp_path: Path,
) -> None:
    png = _png_bytes((16, 12))
    redirect = _BrowserResponse(302, b"", {"location": "/media/final.png"})
    image = _BrowserResponse(
        200,
        png,
        {"content-type": "image/png", "content-length": str(len(png))},
    )
    request = _BrowserRequest([redirect, image])
    approved: list[str] = []

    def validate(url: str) -> str:
        if not url.startswith("https://app.example.test/"):
            raise ValueError("outside scope")
        approved.append(url)
        return url

    downloader = AuthenticatedImageDownloader(
        request,  # type: ignore[arg-type]
        BlobStore(tmp_path),
        validate_url=validate,
    )
    result = await downloader.download("https://app.example.test/media/start.png")

    assert result.width == 16
    assert result.height == 12
    assert request.urls == [
        "https://app.example.test/media/start.png",
        "https://app.example.test/media/final.png",
    ]
    assert approved == request.urls
    assert redirect.disposed is True
    assert image.disposed is True


@pytest.mark.asyncio
async def test_authenticated_download_rejects_redirect_scope_escape(tmp_path: Path) -> None:
    redirect = _BrowserResponse(
        302,
        b"",
        {"location": "https://outside.example.test/private.png"},
    )
    request = _BrowserRequest([redirect])

    def validate(url: str) -> str:
        if not url.startswith("https://app.example.test/"):
            raise ValueError("outside scope")
        return url

    downloader = AuthenticatedImageDownloader(
        request,  # type: ignore[arg-type]
        BlobStore(tmp_path),
        validate_url=validate,
    )
    with pytest.raises(ImageDownloadError, match="left the approved scope"):
        await downloader.download("https://app.example.test/media/start.png")
    assert redirect.disposed is True


@pytest.mark.asyncio
@respx.mock
async def test_a_response_not_declared_as_an_image_is_not_stored(tmp_path: Path) -> None:
    """A public scan refuses it as a signed-in scan does (one check, review
    H2): it used to be stored and served inline by ``/blobs``."""
    respx.get("https://example.com/logo.png").mock(
        return_value=httpx.Response(
            200, content=b"<script>alert(1)</script>", headers={"content-type": "text/html"}
        )
    )
    store = BlobStore(tmp_path)
    async with httpx.AsyncClient() as client:
        dl = ImageDownloader(client, store)
        with pytest.raises(ImageDownloadError, match="was not an image"):
            await dl.download("https://example.com/logo.png")
    assert not any(tmp_path.rglob("*.*"))


# All images are checked (the developer, 2026-12-04): a picture whose server
# declares it as something else is kept, with the type its bytes show. A
# browser draws it, so a visitor sees it. Anything that is not a picture
# stays refused (review H2).


def _image_bytes(fmt: str, size: tuple[int, int] = (16, 16)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color=(200, 200, 200)).save(buf, format=fmt)
    return buf.getvalue()


_SVG = (
    b'<?xml version="1.0"?>\n<!-- logo -->\n'
    b'<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"/>'
)


@pytest.mark.parametrize(
    ("declared", "data", "stored"),
    [
        ("application/octet-stream", _image_bytes("PNG"), "image/png"),
        ("binary/octet-stream", _image_bytes("JPEG"), "image/jpeg"),
        ("text/plain", _image_bytes("GIF"), "image/gif"),
        (None, _image_bytes("WEBP"), "image/webp"),
        ("application/octet-stream", _image_bytes("ICO"), "image/x-icon"),
        ("text/plain; charset=utf-8", _SVG, "image/svg+xml"),
        # A declared image type is kept as declared.
        ("image/png", b"not read", "image/png"),
    ],
)
def test_a_picture_is_kept_whatever_type_it_was_sent_as(
    declared: str | None, data: bytes, stored: str
) -> None:
    assert image_type(declared, data) == stored


@pytest.mark.parametrize(
    ("declared", "data"),
    [
        ("text/html", b"<script>fetch('/api/scans')</script>"),
        # An SVG inside an HTML page is a page, not an SVG document.
        ("text/html", b"<html><body><svg></svg></body></html>"),
        # Pillow can read these, but they are not pictures on a web page.
        ("application/pdf", b"%PDF-1.4\n%%EOF\n"),
        ("application/octet-stream", b""),
    ],
)
def test_what_is_not_a_picture_is_still_refused(declared: str, data: bytes) -> None:
    with pytest.raises(ImageDownloadError, match="was not an image"):
        image_type(declared, data)


@pytest.mark.asyncio
@respx.mock
async def test_a_png_sent_as_octet_stream_is_stored_as_a_png(tmp_path: Path) -> None:
    png = _png_bytes((20, 30))
    respx.get("https://example.com/photo").mock(
        return_value=httpx.Response(
            200, content=png, headers={"content-type": "application/octet-stream"}
        )
    )
    async with httpx.AsyncClient() as client:
        result = await ImageDownloader(client, BlobStore(tmp_path)).download(
            "https://example.com/photo"
        )
    assert result.mime == "image/png"
    assert (result.width, result.height) == (20, 30)


@pytest.mark.asyncio
async def test_a_signed_in_scan_keeps_a_png_sent_as_octet_stream(tmp_path: Path) -> None:
    png = _png_bytes((16, 12))
    request = _BrowserRequest(
        [_BrowserResponse(200, png, {"content-type": "application/octet-stream"})]
    )
    downloader = AuthenticatedImageDownloader(
        request,  # type: ignore[arg-type]
        BlobStore(tmp_path),
        validate_url=lambda url: url,
    )
    result = await downloader.download("https://app.example.test/media/photo")
    assert result.mime == "image/png"
    assert (result.width, result.height) == (16, 12)
