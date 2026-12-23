"""One way to open a picture from a scanned site (review H5, step 3f)."""

from __future__ import annotations

import io

import pytest
from PIL import Image

from audit.image_decode import IMAGE_DECODE_ERRORS, open_web_image


def _saved(
    fmt: str, size: tuple[int, int] = (16, 16), mode: str = "RGB", **options: object
) -> bytes:
    buf = io.BytesIO()
    Image.new(mode, size).save(buf, format=fmt, **options)
    return buf.getvalue()


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "GIF", "WEBP", "BMP", "ICO", "TIFF"])
def test_the_formats_a_browser_shows_are_opened(fmt: str) -> None:
    with open_web_image(_saved(fmt)) as img:
        assert img.format == fmt
        assert img.size == (16, 16)


def test_a_camera_jpeg_holding_two_pictures_is_opened() -> None:
    data = _saved("MPO", save_all=True, append_images=[Image.new("RGB", (16, 16))])
    with open_web_image(data) as img:
        assert img.format == "MPO"


@pytest.mark.parametrize("fmt", ["PCX", "SGI", "TGA", "PPM"])
def test_formats_never_on_a_web_page_are_refused(fmt: str) -> None:
    # Pillow reads these; a scanned site's picture is never opened with them.
    with pytest.raises(IMAGE_DECODE_ERRORS), open_web_image(_saved(fmt)):
        pass


def test_a_small_file_that_unpacks_into_a_huge_picture_is_refused() -> None:
    # 12,000 x 12,000 one-bit pixels compress to about 17 KB. Pillow alone
    # only warns at this size (it refuses above twice its limit).
    data = _saved("PNG", (12_000, 12_000), mode="1")
    assert len(data) < 100_000
    with (
        pytest.warns(Image.DecompressionBombWarning),
        pytest.raises(Image.DecompressionBombError),
        open_web_image(data),
    ):
        pass


def test_bytes_that_are_not_a_picture_are_refused() -> None:
    with pytest.raises(IMAGE_DECODE_ERRORS), open_web_image(b"<html></html>"):
        pass
