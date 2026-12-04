"""``/blobs`` serves only raster images inline (review H2, step 3d)."""

from __future__ import annotations

import pytest

from audit.web.blob_response import blob_serving

HASH = "a" * 64


@pytest.mark.parametrize(
    "mime", ["image/png", "image/jpeg", "image/gif", "image/webp", "IMAGE/PNG"]
)
def test_raster_images_are_inline(mime: str) -> None:
    serving = blob_serving(mime, HASH)
    assert serving.media_type == mime.lower()
    assert "Content-Disposition" not in serving.headers
    assert serving.headers["X-Content-Type-Options"] == "nosniff"
    assert serving.headers["Content-Security-Policy"] == "sandbox"


def test_svg_keeps_its_type_but_is_a_download() -> None:
    serving = blob_serving("image/svg+xml; charset=utf-8", HASH)
    assert serving.media_type == "image/svg+xml"
    assert serving.headers["Content-Disposition"] == f'attachment; filename="{HASH}"'


@pytest.mark.parametrize("mime", ["text/html", "application/xhtml+xml", "image/x-icon", "", None])
def test_anything_else_is_an_opaque_download(mime: str | None) -> None:
    serving = blob_serving(mime, HASH)
    assert serving.media_type == "application/octet-stream"
    assert serving.headers["Content-Disposition"].startswith("attachment")
    assert serving.headers["Content-Security-Policy"] == "sandbox"
