"""Unit tests for the OCR layer.

The Tesseract path is exercised against real tesseract when the binary is
available; the pool and threshold logic are tested with in-memory generated
images to keep the suite hermetic.
"""

from __future__ import annotations

import io
import shutil
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from audit.analyzer.ocr.base import OcrResult
from audit.analyzer.ocr.pool import OcrPool
from audit.analyzer.ocr.tesseract import run_tesseract

_HAS_TESSERACT = shutil.which("tesseract") is not None
requires_tesseract = pytest.mark.skipif(not _HAS_TESSERACT, reason="tesseract binary not installed")


def _text_png(text: str, size: tuple[int, int] = (400, 120)) -> bytes:
    """Produce a PNG with the given text rendered large-ish for tesseract."""
    img = Image.new("RGB", size, color="white")
    draw = ImageDraw.Draw(img)
    font = _pick_font(48)
    draw.text((20, 20), text, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _pick_font(size: int) -> ImageFont.ImageFont:
    for candidate in (
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/Library/Fonts/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def _blank_png(size: tuple[int, int] = (100, 100)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color=(180, 180, 180)).save(buf, format="PNG")
    return buf.getvalue()


def test_is_text_candidate_respects_both_thresholds() -> None:
    base = OcrResult(text="hi there", confidence=75.0, word_count=5, engine_version="v")
    assert base.is_text_candidate(min_confidence=60.0, min_word_count=3)
    # Below confidence cutoff.
    assert not base.is_text_candidate(min_confidence=80.0, min_word_count=3)
    # Below word-count cutoff.
    assert not base.is_text_candidate(min_confidence=60.0, min_word_count=10)


def test_is_text_candidate_treats_equal_threshold_as_inclusive() -> None:
    r = OcrResult(text="a b c", confidence=60.0, word_count=3, engine_version="v")
    assert r.is_text_candidate(min_confidence=60.0, min_word_count=3)


@requires_tesseract
def test_run_tesseract_detects_known_text() -> None:
    png = _text_png("BUY NOW TODAY")
    result = run_tesseract(png)
    assert result.word_count >= 2
    assert result.confidence > 40.0
    # Tesseract may vary in case/spelling; at least one expected token should land.
    lowered = result.text.lower()
    assert any(tok in lowered for tok in ("buy", "now", "today"))


@requires_tesseract
def test_run_tesseract_blank_image_returns_empty() -> None:
    result = run_tesseract(_blank_png())
    assert result.text == ""
    assert result.word_count == 0
    assert result.confidence == 0.0


@requires_tesseract
def test_run_tesseract_engine_version_identifies_lang() -> None:
    result = run_tesseract(_blank_png())
    assert result.engine_version.startswith("tesseract-")
    assert result.engine_version.endswith("-eng")


@requires_tesseract
@pytest.mark.asyncio
async def test_pool_in_process_mode_runs_ocr() -> None:
    async with OcrPool(in_process=True) as pool:
        result = await pool.run(_text_png("HELLO WORLD"))
    assert result.word_count >= 1


@requires_tesseract
@pytest.mark.asyncio
async def test_pool_process_mode_runs_ocr() -> None:
    async with OcrPool(max_workers=1) as pool:
        result = await pool.run(_text_png("HELLO WORLD"))
    assert result.word_count >= 1


def _stuck_helper(image_bytes: bytes, lang: str) -> OcrResult:
    """Stands in for a helper that never finishes (report 77's stuck pool)."""
    import time

    time.sleep(60)
    raise AssertionError("the pool should have stopped this helper")


def test_pool_starts_fresh_helpers_not_copies_of_the_server() -> None:
    """A copied ("forked") server can inherit a held lock and hang forever."""
    pool = OcrPool(max_workers=1)
    try:
        assert pool._executor is not None
        assert pool._executor._mp_context.get_start_method() == "spawn"
    finally:
        pool.shutdown()


@pytest.mark.asyncio
async def test_a_stuck_image_is_skipped_and_the_pool_replaced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import time

    from audit.analyzer.ocr import pool as pool_module

    monkeypatch.setattr(pool_module, "run_tesseract", _stuck_helper)
    pool = OcrPool(max_workers=1, timeout_s=10.0)
    stuck = pool._executor
    try:
        started = time.monotonic()
        with pytest.raises(pool_module.OcrTimeoutError, match="skipped this image"):
            await pool.run(b"not read")
        assert time.monotonic() - started < 30
        # The next image gets a fresh pool, not the one with the stuck helper.
        assert pool._executor is not None and pool._executor is not stuck
    finally:
        started = time.monotonic()
        pool.shutdown()
        assert time.monotonic() - started < 15


def _pillow_writes_avif() -> bool:
    from PIL import features

    return "avif" in features.get_supported_modules()


def _text_image(kind: str) -> bytes:
    """``_text_png``'s picture, saved as ``kind``. An MPO file gets a second
    picture: with only one, Pillow writes a plain JPEG."""
    with Image.open(io.BytesIO(_text_png("BUY NOW TODAY"))) as png:
        img = png.convert("RGB")
    buf = io.BytesIO()
    if kind == "MPO":
        img.save(buf, format=kind, save_all=True, append_images=[img.copy()])
    else:
        img.save(buf, format=kind)
    return buf.getvalue()


@requires_tesseract
@pytest.mark.skipif(not _pillow_writes_avif(), reason="Pillow without AVIF")
def test_run_tesseract_reads_text_in_an_avif_image() -> None:
    """pytesseract refused an AVIF image ("Unsupported image format/type"),
    so a scan of a real site read no text in 54 of its 58 AVIF images and
    never asked the vision model about them (2026-12-14)."""
    result = run_tesseract(_text_image("AVIF"))
    lowered = result.text.lower()
    assert result.word_count >= 2
    assert any(tok in lowered for tok in ("buy", "now", "today"))


@pytest.mark.parametrize(
    ("kind", "handed_over_as"),
    [
        pytest.param(
            "AVIF",
            None,
            marks=pytest.mark.skipif(not _pillow_writes_avif(), reason="Pillow without AVIF"),
        ),
        # A camera JPEG with extra pictures in it: Pillow names it MPO.
        ("MPO", None),
        # The types on pytesseract's own list go as before, so the text a
        # scan reads in them does not change.
        ("JPEG", "JPEG"),
        ("PNG", "PNG"),
        ("WEBP", "WEBP"),
    ],
)
def test_an_image_type_pytesseract_refuses_is_handed_over_without_one(
    monkeypatch: pytest.MonkeyPatch, kind: str, handed_over_as: str | None
) -> None:
    """No file type: pytesseract then writes the image out as PNG."""
    import pytesseract

    from audit.analyzer.ocr import tesseract as tesseract_module

    seen: list[str | None] = []

    def image_to_data(image: Image.Image, **_kwargs: object) -> dict[str, list[str]]:
        seen.append(image.format)
        return {"text": [], "conf": []}

    monkeypatch.setattr(pytesseract, "image_to_data", image_to_data)
    monkeypatch.setattr(tesseract_module, "_tesseract_version", lambda: "test")

    run_tesseract(_text_image(kind))

    assert seen == [handed_over_as]
