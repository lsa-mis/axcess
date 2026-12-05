"""One way to open a picture from a scanned site (review H5, step 3f).

Every image Axcess reads comes from a site it does not control, and Pillow,
the image library, can read about forty formats. Most of them (PSD, PCX,
SGI, FLI and others) never appear on a web page, and a decoder that is
rarely used is where decoding bugs are found. So a scanned picture is opened
only as one of the formats a browser shows (:data:`WEB_IMAGE_FORMATS`).

A small file can also unpack into a huge picture (a "decompression bomb"):
a 1 MB PNG can declare 50,000 x 50,000 pixels. Pillow refuses one above
twice its limit (``Image.MAX_IMAGE_PIXELS``, about 89 million pixels) and
only warns between one and two times it, so a picture of up to about 179
million pixels was decoded in full, over half a gigabyte for each OCR helper.
:func:`open_web_image` refuses anything above the limit itself.

Pictures Axcess makes itself (its own screenshots) are not opened here: a
full-page screenshot of a long page can be taller than a scanned picture
should ever be, and it is not untrusted.
"""

from __future__ import annotations

import io
from collections.abc import Iterator
from contextlib import contextmanager

from PIL import Image, UnidentifiedImageError

#: Pillow format name -> the image type it is stored and served as. The
#: formats a browser shows: PNG, JPEG (MPO is a camera JPEG holding more than
#: one picture), GIF, WebP, AVIF, BMP, ICO, and TIFF (Safari shows it). SVG
#: is not a Pillow format; ``extractor/downloader.py`` recognises it as text.
WEB_IMAGE_FORMATS: dict[str, str] = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "MPO": "image/jpeg",
    "GIF": "image/gif",
    "WEBP": "image/webp",
    "AVIF": "image/avif",
    "BMP": "image/bmp",
    "ICO": "image/x-icon",
    "TIFF": "image/tiff",
}

# The readers asked to open a picture. Not "MPO": Pillow has no reader of
# that name; its JPEG reader opens such a file and names it MPO.
_OPEN_WITH = [name for name in WEB_IMAGE_FORMATS if name != "MPO"]

#: What opening or reading a picture can raise when the bytes are not a
#: picture, are broken, are too large, or are in a format left out above.
IMAGE_DECODE_ERRORS: tuple[type[Exception], ...] = (
    UnidentifiedImageError,
    OSError,
    ValueError,
    Image.DecompressionBombError,
)


@contextmanager
def open_web_image(data: bytes) -> Iterator[Image.Image]:
    """Open ``data`` as a picture in one of :data:`WEB_IMAGE_FORMATS`.

    Raises one of :data:`IMAGE_DECODE_ERRORS` when it is not one, or when it
    has more pixels than ``Image.MAX_IMAGE_PIXELS``.
    """
    with Image.open(io.BytesIO(data), formats=_OPEN_WITH) as img:
        limit = Image.MAX_IMAGE_PIXELS
        if limit is not None and img.width * img.height > limit:
            raise Image.DecompressionBombError(
                f"The picture is {img.width} x {img.height} pixels, more than "
                f"the {limit:,} Axcess reads."
            )
        yield img
