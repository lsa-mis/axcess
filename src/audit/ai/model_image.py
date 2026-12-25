"""Images sent to a local model: a JPEG or PNG file, no larger than it needs.

A vision model splits an image into pieces it reads one by one, so the time
an answer takes grows with the pixel count. A 1536 x 1024 infographic took
Bonsai-2-9B about 163 s on integrated graphics and ran past the 2-minute
limit for a fix suggestion (end-to-end test, 2026-11-17). At most 1024 px
on the longer side keeps text in a screenshot or infographic legible while
sending about 2.3 times fewer pieces.

Only a JPEG or PNG file is sent as it is. The app's own model service
(llama.cpp, release b12284) cannot open WebP or AVIF files: in a real run on
2026-12-08 it answered HTTP 400, "Failed to load image or audio file", for
all 105 of them that were 1024 px or smaller, while the 13 larger ones were
answered, because fitting them had re-encoded them. So a file of any other
type (WebP, AVIF, GIF, BMP, TIFF) is re-encoded. Rejected: re-encoding only
WebP and AVIF, which would leave every type no one has tried to fail in the
same way.

Two ways in:

* :func:`fit_for_model` also scales the image down to 1024 px. For checks a
  person asks for while they wait: the alt text check and fix suggestions.
* :func:`as_jpeg_or_png` keeps the image's own size. For a scan's own image
  check, which has always sent the whole image: a JPEG or PNG image is sent
  with the same bytes as before, so its answers do not change.

Both raise ``Image.DecompressionBombError`` for a picture with more pixels than
Axcess reads (``open_web_image``). Its bytes were once handed back, like those
of a file that is no image, and so went to the model service, which would then
unpack what Axcess had refused to (PR #92 review).
"""

from __future__ import annotations

import io

from PIL import Image

from audit.image_decode import IMAGE_DECODE_ERRORS, open_web_image

MAX_SIDE = 1024
#: The only file types sent as they are: the ones the model services here
#: have been seen to open.
SENT_AS_IS = frozenset({"JPEG", "PNG"})


def fit_for_model(data: bytes, max_side: int = MAX_SIDE) -> tuple[bytes, str | None]:
    """The image as a JPEG or PNG file of at most ``max_side``, and its MIME type.

    A JPEG or PNG file that fits is returned as it is. Any other image is
    re-encoded, scaled down first if it is larger: as a PNG when it has an
    alpha channel or a palette, otherwise as a JPEG. An animated file gives
    its first frame.

    Unchanged (with no type) when it cannot be read as an image: the model
    service then decides, as before.
    """
    return _jpeg_or_png(data, max_side)


def as_jpeg_or_png(data: bytes) -> tuple[bytes, str | None]:
    """The image as a JPEG or PNG file of its own size, and its MIME type.

    A JPEG or PNG file is returned as it is. Any other image is re-encoded
    as :func:`fit_for_model` does, without scaling it.

    Unchanged (with no type) when it cannot be read as an image: the model
    service then decides, as before.
    """
    return _jpeg_or_png(data, None)


def _jpeg_or_png(data: bytes, max_side: int | None) -> tuple[bytes, str | None]:
    try:
        with open_web_image(data) as im:
            fmt = (im.format or "").upper()
            fits = max_side is None or max(im.size) <= max_side
            if fmt in SENT_AS_IS and fits:
                return data, Image.MIME.get(fmt)
            if max_side is not None:
                # Leaves an image that already fits as it is.
                im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            if im.mode in ("RGBA", "LA", "P"):
                im.convert("RGBA").save(out, format="PNG")
                return out.getvalue(), "image/png"
            im.convert("RGB").save(out, format="JPEG", quality=90)
            return out.getvalue(), "image/jpeg"
    except Image.DecompressionBombError:
        raise
    except IMAGE_DECODE_ERRORS:
        return data, None
