"""How ``/blobs/{hash}`` serves a stored file (review H2, step 3d).

The blob store holds what scanned sites sent as images, and the type stored
with each is the one the site declared. Until 2026-12-04 ``/blobs`` served
every file inline with that type, so a site that sent HTML or an SVG with a
script, declared as an image, had it run on Axcess's own origin when the
address was opened: it could read reports through the API like the app
itself.

Now, for every blob:

* ``X-Content-Type-Options: nosniff``: the browser never guesses a type.
* ``Content-Security-Policy: sandbox``: opened directly, the file runs in an
  opaque origin with no scripts, so it cannot reach the API.
* Only raster images in :data:`INLINE_TYPES` are shown inline: they cannot
  run code.
* SVG keeps its type, so ``<img>`` still draws it (an SVG drawn by ``<img>``
  runs no scripts), but is sent as an attachment: opened directly, it is
  downloaded rather than run.
* Anything else is sent as ``application/octet-stream``, as an attachment.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Raster image types shown inline. They hold pixels, not code.
INLINE_TYPES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/gif",
        "image/webp",
        "image/avif",
        "image/bmp",
    }
)

SVG_TYPE = "image/svg+xml"

_ALWAYS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox",
}


@dataclass(frozen=True)
class BlobServing:
    media_type: str
    headers: dict[str, str]


def blob_serving(declared: str | None, content_hash: str) -> BlobServing:
    """The type and headers ``/blobs`` serves a stored file with."""
    mime = (declared or "").split(";", 1)[0].strip().lower()
    if mime in INLINE_TYPES:
        return BlobServing(mime, dict(_ALWAYS))
    attachment = {**_ALWAYS, "Content-Disposition": f'attachment; filename="{content_hash}"'}
    if mime == SVG_TYPE:
        return BlobServing(SVG_TYPE, attachment)
    return BlobServing("application/octet-stream", attachment)
