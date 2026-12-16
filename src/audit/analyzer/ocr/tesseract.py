"""Tesseract-backed OCR.

The :func:`run_tesseract` function is deliberately a module-level function (not
a method) so that it is picklable and can be dispatched to a ``ProcessPoolExecutor``
worker. Version detection happens lazily on first call.
"""

from __future__ import annotations

import functools

import pytesseract

from audit.analyzer.ocr.base import OcrResult
from audit.image_decode import open_web_image

# The file types pytesseract hands to tesseract as they are. It refuses any
# other with "TypeError: Unsupported image format/type", whatever tesseract
# itself could read: an AVIF image, or a camera JPEG with extra pictures in
# it, which Pillow names MPO. Read from pytesseract itself, so the list
# cannot drift from the installed version.
_PYTESSERACT_TYPES = frozenset(pytesseract.pytesseract.SUPPORTED_FORMATS)


@functools.lru_cache(maxsize=1)
def _tesseract_version() -> str:
    """Return the installed tesseract version string (cached per process)."""
    try:
        return str(pytesseract.get_tesseract_version())
    except pytesseract.TesseractNotFoundError:
        return "unknown"


def engine_version(lang: str) -> str:
    """Identifier used as part of ``analyses.model_versions_json``."""
    return f"tesseract-{_tesseract_version()}-{lang}"


def run_tesseract(image_bytes: bytes, lang: str = "eng") -> OcrResult:
    """Run Tesseract over ``image_bytes`` and return an aggregated :class:`OcrResult`.

    Uses ``image_to_data`` to get per-word confidences so we can compute a
    meaningful mean; the plain ``image_to_string`` only gives text.
    """
    with open_web_image(image_bytes) as opened:
        # Tesseract handles a lot of formats but converting to RGB up front
        # keeps us away from mode-specific surprises (palette GIFs, CMYK JPEGs).
        working = opened if opened.mode in ("RGB", "L") else opened.convert("RGB")
        if working.format and working.format not in _PYTESSERACT_TYPES:
            # A copy has no file type, and pytesseract writes it out as PNG.
            # Without this, a scan of a real site read no text in 54 of its
            # 58 AVIF images, so it never asked the vision model about them
            # either (2026-12-14). An image of a type on the list is handed over as
            # before, so the text read from it stays the same.
            working = working.copy()
        data = pytesseract.image_to_data(
            working,
            lang=lang,
            output_type=pytesseract.Output.DICT,
        )

    words: list[tuple[str, float]] = []
    for raw_text, raw_conf in zip(data.get("text", []), data.get("conf", []), strict=False):
        text = (raw_text or "").strip()
        if not text:
            continue
        try:
            conf = float(raw_conf)
        except (TypeError, ValueError):
            continue
        if conf < 0:
            # Tesseract marks non-word layout blocks with conf=-1.
            continue
        words.append((text, conf))

    if not words:
        return OcrResult(
            text="",
            confidence=0.0,
            word_count=0,
            engine_version=engine_version(lang),
        )

    joined = " ".join(w for w, _ in words)
    mean_conf = sum(c for _, c in words) / len(words)
    return OcrResult(
        text=joined,
        confidence=round(mean_conf, 2),
        word_count=len(words),
        engine_version=engine_version(lang),
    )
