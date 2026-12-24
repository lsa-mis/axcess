"""Per-page image extraction pipeline.

For a single page we:

1. Parse the HTML for ``<img>`` / ``<picture><source>`` refs.
2. Download each referenced image (dedupe hits the blob store).
3. Persist an ``images`` row (keyed on content hash) and a ``page_images``
   row (keyed on ``(page_id, image_id, position)``). The first is shared by
   every report, so the address this page has for the image goes in the second
   (:mod:`audit.image_addresses`).
4. Optionally OCR each raster image via the :class:`OcrPool` and persist the
   result to ``analyses``. The text-candidate flag is applied against the
   configured confidence and word-count thresholds.
5. Detect inline ``<svg>`` elements with visible ``<text>`` and record them
   as content-addressed "images" with ``has_svg_text=1`` and no blob.

Download and OCR failures are logged and swallowed, we still want the page
row and all the other images. Counts are surfaced via :class:`PageExtractionResult`.

The downloads, the OCR readings and the vision model's answers are shared by the
pages of a scan (:mod:`audit.extractor.once`). Each page still writes its own
rows from them, so the report and its counts do not depend on which page did the
work.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
from dataclasses import astuple, dataclass, field
from typing import Any

from audit import check_log, image_addresses
from audit.analyzer.ocr.base import OcrResult
from audit.analyzer.ocr.pool import OcrPool
from audit.analyzer.vlm.base import Classification, ClassifyContext, VlmProvider
from audit.analyzer.vlm.ollama import VlmError
from audit.blob_store import BlobStore
from audit.db import repo
from audit.extractor.downloader import (
    DownloadedImage,
    ImageDownloaderProtocol,
    ImageDownloadError,
)
from audit.extractor.html_images import ImageRef, extract_image_refs
from audit.extractor.once import OncePerScan
from audit.extractor.svg_text import find_inline_svg_text
from audit.logging import get_logger

log = get_logger(__name__)

_OCR_SKIP_MIMES = frozenset({"image/svg+xml", "image/x-icon", "image/vnd.microsoft.icon"})


@dataclass
class OcrConfig:
    """Wiring needed to OCR downloaded images as part of the pipeline."""

    pool: OcrPool
    blob_store: BlobStore
    min_confidence: float
    min_word_count: int
    # What was read in each file in this scan, by the file's content.
    readings: OncePerScan[str, OcrResult] = field(default_factory=OncePerScan)


@dataclass
class VlmConfig:
    """Wiring needed to run the VLM stage against OCR text-candidate images."""

    provider: VlmProvider
    # What the model answered in this scan, by question (_question). A page that
    # has the image with other alt text asks another question.
    answers: OncePerScan[str, Classification] = field(default_factory=OncePerScan)


@dataclass
class PageExtractionResult:
    images_persisted: int = 0
    svg_text_hits: int = 0
    ocr_analyzed: int = 0
    ocr_text_candidates: int = 0
    vlm_classified: int = 0
    vlm_errors: int = 0
    errors: int = 0


async def process_page(
    conn: sqlite3.Connection,
    *,
    page_id: int,
    scan_id: int,
    page_url: str,
    body: bytes,
    downloader: ImageDownloaderProtocol,
    ocr: OcrConfig | None = None,
    vlm: VlmConfig | None = None,
) -> PageExtractionResult:
    """Extract, download, OCR, VLM-classify, and persist every image in ``body``.

    However the page ends, the reads and questions it started end first. One
    left behind would go on after the scan has ended, and one that waits for
    another page's read would start its own once that page stops.
    """
    started: list[asyncio.Task[Any]] = []
    try:
        return await _process_page(
            conn,
            started,
            page_id=page_id,
            scan_id=scan_id,
            page_url=page_url,
            body=body,
            downloader=downloader,
            ocr=ocr,
            vlm=vlm,
        )
    finally:
        for task in started:
            task.cancel()
        # A second stop during this wait goes on to the tasks, and does not cut
        # the wait short.
        await asyncio.gather(*started, return_exceptions=True)


async def _process_page(
    conn: sqlite3.Connection,
    started: list[asyncio.Task[Any]],
    *,
    page_id: int,
    scan_id: int,
    page_url: str,
    body: bytes,
    downloader: ImageDownloaderProtocol,
    ocr: OcrConfig | None,
    vlm: VlmConfig | None,
) -> PageExtractionResult:
    """The work of :func:`process_page`. Each task goes in ``started`` as it starts."""
    result = PageExtractionResult()
    ocr_tasks: list[asyncio.Task[_OcrOutcome]] = []
    # Keep per-image context (ref + download) keyed on image_id so the VLM
    # stage can fetch the bytes and build the ClassifyContext. For a file that
    # is on the page twice this is its last place: ``analyses`` keeps one answer
    # for a file, so one about the first place would be overwritten at once.
    ctx_by_image: dict[int, _ImageWork] = {}

    refs = extract_image_refs(body, page_url)
    for ref in refs:
        try:
            downloaded = await downloader.download(ref.url)
        except ImageDownloadError as exc:
            check_log.not_run(
                "image",
                scope="image",
                url=ref.url,
                page_url=page_url,
                reason=check_log.failure("Downloading the image", exc),
            )
            result.errors += 1
            continue

        image_id = repo.upsert_image(
            conn,
            content_hash=downloaded.content_hash,
            src_url=ref.url,
            mime=downloaded.mime,
            bytes_len=downloaded.bytes_len,
            width=downloaded.width,
            height=downloaded.height,
            blob_path=downloaded.blob_path,
            has_svg_text=False,
            scan_id=scan_id,
        )
        repo.upsert_page_image(
            conn,
            page_id=page_id,
            image_id=image_id,
            alt_text=ref.alt,
            role=ref.role,
            context_snippet=ref.context_snippet or ref.figcaption,
            position=ref.position,
            src_url=image_addresses.file_address(ref.url),
        )
        result.images_persisted += 1

        if ocr is not None and _should_ocr(downloaded):
            ctx_by_image[image_id] = _ImageWork(ref=ref, downloaded=downloaded)
            read = asyncio.create_task(_ocr_image(ocr, image_id, downloaded))
            started.append(read)
            ocr_tasks.append(read)

    # Inline SVG text hits get positions after any downloaded images so their
    # page_images rows don't collide with the regular ones.
    position_offset = max((ref.position for ref in refs), default=-1) + 1
    for hit in find_inline_svg_text(body):
        content_hash = _svg_text_hash(hit.visible_text)
        address = image_addresses.drawing_address(page_url, hit.position)
        image_id = repo.upsert_image(
            conn,
            content_hash=content_hash,
            src_url=address,
            mime="image/svg+xml",
            bytes_len=None,
            width=None,
            height=None,
            blob_path=None,
            has_svg_text=True,
            scan_id=scan_id,
        )
        repo.upsert_page_image(
            conn,
            page_id=page_id,
            image_id=image_id,
            alt_text=hit.alt_context,
            role=None,
            context_snippet=hit.visible_text,
            position=position_offset + hit.position,
            src_url=address,
        )
        result.svg_text_hits += 1

    if not ocr_tasks:
        return result

    ocr_outcomes = await asyncio.gather(*ocr_tasks, return_exceptions=False)

    vlm_tasks: list[tuple[_OcrOutcome, asyncio.Task[Classification]]] = []
    for outcome in ocr_outcomes:
        if not outcome.succeeded:
            result.errors += 1
            continue
        result.ocr_analyzed += 1
        if outcome.has_text:
            result.ocr_text_candidates += 1

        if (
            vlm is not None
            and ocr is not None
            and outcome.has_text
            and outcome.image_id in ctx_by_image
        ):
            work = ctx_by_image[outcome.image_id]
            task = asyncio.create_task(_vlm_classify(vlm, ocr, outcome, work))
            started.append(task)
            vlm_tasks.append((outcome, task))
        else:
            repo.upsert_analysis(
                conn,
                image_id=outcome.image_id,
                ocr_text=outcome.text or None,
                ocr_confidence=outcome.confidence,
                has_text=outcome.has_text,
                model_versions={"ocr": outcome.engine_version},
            )

    for outcome, task in vlm_tasks:
        try:
            classification = await task
        except VlmError as exc:
            check_log.not_run(
                "vision",
                scope="image",
                image_id=outcome.image_id,
                reason=check_log.failure(
                    "The vision model's review of the image (its OCR result is kept)", exc
                ),
            )
            result.vlm_errors += 1
            # Fall back to the OCR-only row so we still have evidence.
            repo.upsert_analysis(
                conn,
                image_id=outcome.image_id,
                ocr_text=outcome.text or None,
                ocr_confidence=outcome.confidence,
                has_text=outcome.has_text,
                model_versions={"ocr": outcome.engine_version},
            )
            continue

        result.vlm_classified += 1
        repo.upsert_analysis(
            conn,
            image_id=outcome.image_id,
            ocr_text=outcome.text or None,
            ocr_confidence=outcome.confidence,
            vlm_classification=str(classification.label),
            vlm_rationale=classification.rationale,
            has_text=outcome.has_text,
            model_versions={
                "ocr": outcome.engine_version,
                "vlm": classification.model_version,
                "prompt": classification.prompt_version,
            },
        )

    return result


@dataclass(frozen=True)
class _ImageWork:
    """Per-image context needed by the VLM stage."""

    ref: ImageRef
    downloaded: DownloadedImage


async def _vlm_classify(
    vlm: VlmConfig,
    ocr: OcrConfig,
    outcome: _OcrOutcome,
    work: _ImageWork,
) -> Classification:
    """The model's answer about the image, asked once a scan for the same question."""
    image = work.downloaded
    context = ClassifyContext(
        alt_text=work.ref.alt,
        figcaption=work.ref.figcaption,
        context_snippet=work.ref.context_snippet,
        ocr_text=outcome.text,
    )

    async def ask() -> Classification:
        image_bytes = ocr.blob_store.path_for(image.blob_path).read_bytes()
        return await vlm.provider.classify(image_bytes, image.mime, context)

    return await vlm.answers.get(_question(image, context), ask)


def _question(image: DownloadedImage, context: ClassifyContext) -> str:
    """A digest of all that the model is asked with.

    A scan keeps one for each answer, and nothing limits how long a caption is.
    It is taken from JSON, where no alt text is not the same as an empty one, and
    no field can run into the next.
    """
    asked = json.dumps([image.content_hash, image.mime, *astuple(context)])
    return hashlib.sha256(asked.encode()).hexdigest()


def _should_ocr(image: DownloadedImage) -> bool:
    return image.mime not in _OCR_SKIP_MIMES


@dataclass(frozen=True)
class _OcrOutcome:
    image_id: int
    succeeded: bool
    text: str = ""
    confidence: float = 0.0
    has_text: bool = False
    engine_version: str = ""


async def _ocr_image(cfg: OcrConfig, image_id: int, downloaded: DownloadedImage) -> _OcrOutcome:
    """The text in the image, read once a scan, with the text-candidate gate applied."""

    async def read() -> OcrResult:
        return await cfg.pool.run(cfg.blob_store.path_for(downloaded.blob_path).read_bytes())

    try:
        result = await cfg.readings.get(downloaded.content_hash, read)
    except Exception as exc:
        check_log.not_run(
            "ocr",
            scope="image",
            url=downloaded.url,
            reason=check_log.failure("Reading text in the image (OCR)", exc),
        )
        return _OcrOutcome(image_id=image_id, succeeded=False)

    has_text = result.is_text_candidate(
        min_confidence=cfg.min_confidence, min_word_count=cfg.min_word_count
    )
    return _OcrOutcome(
        image_id=image_id,
        succeeded=True,
        text=result.text,
        confidence=result.confidence,
        has_text=has_text,
        engine_version=result.engine_version,
    )


def _svg_text_hash(visible_text: str) -> str:
    """Content hash for inline SVG text, same text anywhere hashes the same."""
    return hashlib.sha256(b"inline-svg:" + visible_text.encode("utf-8")).hexdigest()
