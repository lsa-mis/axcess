"""A scan downloads, reads and reviews each image once (:mod:`audit.extractor.once`).

Until 2026-12-23 every page did it all again for its logo, icons and banners.
These tests pin what happens when pages ask at the same moment, what is tried
again, that nothing goes on after its page has ended, and that each page still
gets its own rows in the report.
"""

from __future__ import annotations

import asyncio
import contextlib
import gc
import sqlite3
import weakref
from collections.abc import Callable, Collection
from pathlib import Path
from typing import Any

import httpx
import pytest

from audit.analyzer.ocr.base import OcrResult
from audit.analyzer.ocr.pool import OcrPool
from audit.analyzer.vlm.base import Classification, ClassifyContext, VlmLabel
from audit.analyzer.vlm.ollama import VlmError
from audit.blob_store import BlobStore
from audit.crawler.orchestrator import CrawlConfig, CrawlSummary, run_crawl
from audit.db import repo
from audit.extractor.downloader import (
    AuthenticatedImageDownloader,
    DownloadedImage,
    OncePerScanDownloader,
)
from audit.extractor.once import OncePerScan

SITE = "https://shop.example"


# --- Pages that ask at the same moment ---------------------------------------


class _Work:
    """Work that ends when it is let go, with the next of ``outcomes``."""

    def __init__(self, *outcomes: str | Exception) -> None:
        self._outcomes = list(outcomes)
        self.started = 0
        self.let_go = asyncio.Event()

    async def __call__(self) -> str:
        self.started += 1
        outcome = self._outcomes.pop(0)
        await self.let_go.wait()
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


async def _ask(work: _Work, pages: int) -> tuple[OncePerScan[str, str], list[asyncio.Task[str]]]:
    """``pages`` pages that have all asked for the same image, and are waiting."""
    once: OncePerScan[str, str] = OncePerScan()
    asked = [asyncio.create_task(once.get("logo", work)) for _ in range(pages)]
    await _a_moment()
    return once, asked


async def _a_moment() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def _for_ever() -> None:
    """Work that ends only when it is stopped. It then takes a while, however often
    it is stopped, as closing a connection can.

    It waits for a timer, which the loop holds. A task that nothing holds can be
    thrown away before a test has counted it.
    """
    try:
        await asyncio.sleep(3600)
    finally:
        for _ in range(50):
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.sleep(0)


async def test_one_page_does_the_work_and_the_others_wait_for_it() -> None:
    work = _Work("answer")
    once, pages = await _ask(work, 3)
    work.let_go.set()

    assert await asyncio.gather(*pages) == ["answer"] * 3
    assert await once.get("logo", work) == "answer"  # and a later page
    assert work.started == 1


async def test_a_failure_is_shared_by_the_pages_that_waited_and_then_tried_again() -> None:
    work = _Work(TimeoutError("no answer"), "answer")
    once, pages = await _ask(work, 3)
    work.let_go.set()

    outcomes = await asyncio.gather(*pages, return_exceptions=True)
    assert [type(outcome) for outcome in outcomes] == [TimeoutError] * 3
    assert work.started == 1
    assert await once.get("logo", work) == "answer"
    assert work.started == 2


async def test_when_the_page_doing_the_work_is_stopped_a_waiting_one_does_it() -> None:
    work = _Work("lost", "answer")
    _, (first, second, third) = await _ask(work, 3)
    first.cancel()
    await _a_moment()
    assert work.started == 2
    work.let_go.set()

    assert await asyncio.gather(second, third) == ["answer", "answer"]
    assert first.cancelled()
    assert work.started == 2


async def test_a_waiting_page_that_is_stopped_leaves_the_work_alone() -> None:
    work = _Work("answer")
    _, (first, second, third) = await _ask(work, 3)
    second.cancel()
    await _a_moment()
    work.let_go.set()

    assert await asyncio.gather(first, third) == ["answer", "answer"]
    assert second.cancelled()
    assert work.started == 1


async def test_past_the_limit_the_oldest_answer_goes() -> None:
    once: OncePerScan[str, str] = OncePerScan(keep=2)
    worked: list[str] = []

    async def ask(key: str) -> str:
        async def work() -> str:
            worked.append(key)
            return key.upper()

        return await once.get(key, work)

    assert [await ask(key) for key in "abbcba"] == list("ABBCBA")
    assert worked == ["a", "b", "c", "a"]


async def test_a_failure_does_not_stay_in_memory_with_its_image() -> None:
    """A failed read holds the image's bytes for as long as the failure lives."""

    class _Image:
        pass

    images: list[weakref.ref[_Image]] = []

    async def read() -> str:
        image = _Image()
        images.append(weakref.ref(image))
        await asyncio.sleep(0)
        raise OSError("not an image")

    once: OncePerScan[str, str] = OncePerScan()
    gc.disable()  # let go at once, not when Python next looks for unused objects
    try:
        await asyncio.gather(*(once.get("logo", read) for _ in range(3)), return_exceptions=True)
        await _a_moment()
        assert [image() for image in images] == [None]
    finally:
        gc.enable()


async def test_an_address_that_gives_another_file_later_keeps_the_first() -> None:
    class _AnotherFileEachTime:
        files = 0

        async def download(self, url: str) -> DownloadedImage:
            self.files += 1
            return DownloadedImage(url, f"file {self.files}", "path", "image/png", 1, 1, 1)

    downloader = OncePerScanDownloader(_AnotherFileEachTime())
    files = [(await downloader.download(f"{SITE}/logo.png")).content_hash for _ in range(2)]
    assert files == ["file 1", "file 1"]


# --- A whole scan ------------------------------------------------------------


def _page(*images: str, links: str = "") -> str:
    return links + "".join(f"<header>{image}</header>" for image in images)


#: The logo is on every page. One page has it again at another address, and one
#: with other alt text.
_SHOP = {
    "/": _page(
        '<img src="/logo.png" alt="Our shop">',
        links='<nav><a href="/about">About</a><a href="/sale">Sale</a></nav>',
    ),
    "/about": _page('<img src="/logo.png" alt="Our shop">', '<img src="/copy.png" alt="Our shop">'),
    "/sale": _page('<img src="/logo.png" alt="Winter sale">'),
}
#: What the report holds for them: page, address of the image there, alt text.
_PLACES = [
    ("/", "/logo.png", "Our shop"),
    ("/about", "/copy.png", "Our shop"),
    ("/about", "/logo.png", "Our shop"),
    ("/sale", "/logo.png", "Winter sale"),
]
#: The files at the image addresses. The copy is the logo at another address.
_FILES = {"/logo.png": b"a logo", "/copy.png": b"a logo", "/banner.png": b"a banner"}


class _Site:
    """A site, and what a scan downloaded from it.

    ``image_answers`` are the HTTP statuses of the first image downloads; the
    later ones work.
    """

    def __init__(
        self, *image_answers: int, pages: dict[str, str] | None = None, never_sends: str = ""
    ) -> None:
        self._image_answers = list(image_answers)
        self._pages = pages or _SHOP
        self._never_sends = never_sends
        self.downloads: list[str] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path in self._pages:
            code = f"<!doctype html><html lang=en><title>{path}</title>{self._pages[path]}</html>"
            return httpx.Response(200, headers={"content-type": "text/html"}, text=code)
        if path not in _FILES:
            return httpx.Response(404)
        self.downloads.append(path)
        await asyncio.sleep(0)
        if path == self._never_sends:
            await asyncio.Event().wait()
        status = self._image_answers.pop(0) if self._image_answers else 200
        return httpx.Response(status, headers={"content-type": "image/png"}, content=_FILES[path])


class _Vision:
    """Stands in for the vision model: notes the alt text of each question.

    It can fail. It never answers about an image whose alt text is in ``never_answers``.
    """

    model_version = "stub"
    prompt_version = "p"

    def __init__(self, *failures: Exception, never_answers: Collection[str] = ()) -> None:
        self._failures = list(failures)
        self._never_answers = never_answers
        self._contexts: list[weakref.ref[ClassifyContext]] = []
        self.asked: list[str | None] = []
        #: At each question, how many of all so far still have their texts in memory.
        self.in_memory: list[int] = []

    async def classify(
        self, image_bytes: bytes, mime: str, context: ClassifyContext
    ) -> Classification:
        self.asked.append(context.alt_text)
        self._contexts.append(weakref.ref(context))
        self.in_memory.append(sum(one() is not None for one in self._contexts))
        if context.alt_text in self._never_answers:
            await _for_ever()
        await asyncio.sleep(0)
        if self._failures:
            raise self._failures.pop(0)
        return Classification(VlmLabel.ESSENTIAL, "A logo.", "stub", "p")


@pytest.fixture
def ocr_reads(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[bytes]:
    """The files read by OCR, which finds the same words in each."""
    reads: list[bytes] = []

    async def read(self: OcrPool, image_bytes: bytes) -> OcrResult:
        reads.append(image_bytes)
        await asyncio.sleep(0)
        return OcrResult(text="Our shop", confidence=90.0, word_count=2, engine_version="stub")

    monkeypatch.setattr(OcrPool, "run", read)
    monkeypatch.setenv("AUDIT_BLOB_DIR", str(tmp_path / "blobs"))
    return reads


async def _scan(
    conn: sqlite3.Connection,
    site: _Site,
    vision: _Vision,
    *,
    workers: int = 1,
    image_downloader: AuthenticatedImageDownloader | None = None,
) -> CrawlSummary:
    config = CrawlConfig(
        seed_url=f"{SITE}/",
        max_pages=10,
        rps=1000.0,
        workers=workers,
        js_enabled=False,
        js_eager=False,
        axe_enabled=False,
        alfa_enabled=False,
        ocr_in_process=True,
        ocr_min_word_count=1,
        semantic_enabled=False,
        linked_files_enabled=False,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(site)) as client:
        return await run_crawl(
            conn,
            config,
            http_client=client,
            image_downloader=image_downloader,
            vlm_provider=vision,
        )


def _places(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    rows = conn.execute(
        "SELECT p.url_normalized, pi.src_url, pi.alt_text FROM page_images pi "
        "JOIN pages p ON p.id = pi.page_id"
    )
    return sorted((page.removeprefix(SITE), at.removeprefix(SITE), alt) for page, at, alt in rows)


@pytest.mark.parametrize("workers", [1, 3])
async def test_a_scan_does_the_work_once_and_each_page_keeps_its_rows(
    tmp_db: sqlite3.Connection, ocr_reads: list[bytes], workers: int
) -> None:
    site, vision = _Site(), _Vision()
    summary = await _scan(tmp_db, site, vision, workers=workers)

    assert sorted(site.downloads) == ["/copy.png", "/logo.png"]
    assert ocr_reads == [b"a logo"]
    # The same image with other alt text is another question.
    assert sorted(vision.asked, key=str) == ["Our shop", "Winter sale"]
    # The report and the counts are the ones of a scan where each page did it.
    assert _places(tmp_db) == _PLACES
    assert (summary.images_persisted, summary.ocr_analyzed, summary.vlm_classified) == (4, 4, 4)
    assert (summary.image_errors, summary.vlm_errors) == (0, 0)


async def test_a_sign_in_scan_does_too(
    tmp_db: sqlite3.Connection, tmp_path: Path, ocr_reads: list[bytes]
) -> None:
    asked: list[str] = []

    class _Response:
        status = 200
        headers = {"content-type": "image/png"}  # noqa: RUF012, a stand-in's fixed answer

        async def body(self) -> bytes:
            return b"a logo"

        async def dispose(self) -> None:
            return

    class _SignedInBrowser:
        async def get(self, url: str, **_options: object) -> _Response:
            asked.append(url.removeprefix(SITE))
            return _Response()

    signed_in = AuthenticatedImageDownloader(
        _SignedInBrowser(),  # type: ignore[arg-type]
        BlobStore(tmp_path / "blobs"),
        validate_url=lambda url: url,
    )
    site = _Site()
    await _scan(tmp_db, site, _Vision(), workers=3, image_downloader=signed_in)

    assert sorted(asked) == ["/copy.png", "/logo.png"]
    assert site.downloads == []
    assert _places(tmp_db) == _PLACES


async def test_an_image_that_was_not_downloaded_is_tried_again_by_the_next_page(
    tmp_db: sqlite3.Connection, ocr_reads: list[bytes]
) -> None:
    site = _Site(503)
    summary = await _scan(tmp_db, site, _Vision())

    assert site.downloads.count("/logo.png") == 2
    assert summary.image_errors == 1
    assert _places(tmp_db) == _PLACES[1:]  # all but the start page's


async def test_a_question_that_failed_is_asked_again_by_the_next_page(
    tmp_db: sqlite3.Connection, ocr_reads: list[bytes]
) -> None:
    vision = _Vision(VlmError("the model is starting"))
    summary = await _scan(tmp_db, _Site(), vision)

    assert sorted(vision.asked, key=str) == ["Our shop", "Our shop", "Winter sale"]
    assert (summary.vlm_errors, summary.vlm_classified) == (1, 3)


async def test_the_same_words_in_another_place_are_another_question(
    tmp_db: sqlite3.Connection, ocr_reads: list[bytes]
) -> None:
    """No alt text is not an empty one, and a caption is not alt text."""
    logo = '<img src="/logo.png" alt="">'
    pages = {
        "/words": '<img src="/logo.png" alt="Our shop">',
        "/empty": logo,
        "/none": '<img src="/logo.png">',
        "/near": f"<p>Our shop {logo}</p>",
        "/caption": f"<figure>{logo}<figcaption>Our shop</figcaption></figure>",
    }
    links = "".join(f'<a href="{page}">{page}</a>' for page in pages)
    vision = _Vision()
    await _scan(tmp_db, _Site(pages={"/": links, **pages}), vision)

    assert sorted(vision.asked, key=str) == ["", "", "", None, "Our shop"]


async def test_a_scan_does_not_keep_the_texts_of_its_questions(
    tmp_db: sqlite3.Connection, ocr_reads: list[bytes]
) -> None:
    """It keeps thousands of answers, and nothing limits how long a caption is."""
    vision = _Vision()
    await _scan(tmp_db, _Site(), vision)

    assert vision.in_memory == [1, 1]  # only the one asked at that moment


# --- What goes on after a page has ended ---------------------------------------


async def _stop(
    scan: asyncio.Task[CrawlSummary], when: Callable[[], bool], *, twice: bool = False
) -> int:
    """Stop the scan once ``when`` is true, and count what still runs when it has ended.

    ``twice``: a moment later its pages and their work are stopped once more, as
    when the app closes.
    """
    others = asyncio.all_tasks() - {scan}
    async with asyncio.timeout(10):
        while not when():
            await asyncio.sleep(0.01)
    scan.cancel()
    if twice:
        await _a_moment()
        for task in asyncio.all_tasks() - others - {scan}:
            task.cancel()
    assert (await scan).status == "interrupted"
    return len(asyncio.all_tasks() - others)


_TWO_IMAGES = {
    "/": _page('<img src="/logo.png" alt="Our shop">', '<img src="/banner.png" alt="Winter sale">')
}


@pytest.fixture
def endless_reads(ocr_reads: list[bytes], monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """The files OCR began to read. It never gets to the end of one."""
    reads: list[bytes] = []

    async def read(self: OcrPool, image_bytes: bytes) -> None:
        reads.append(image_bytes)
        await _for_ever()

    monkeypatch.setattr(OcrPool, "run", read)
    return reads


@pytest.mark.parametrize("twice", [False, True])
async def test_a_scan_stopped_during_its_reads_leaves_none_running(
    tmp_db: sqlite3.Connection, endless_reads: list[bytes], twice: bool
) -> None:
    site = _Site(pages=_TWO_IMAGES, never_sends="/banner.png")
    scan = asyncio.create_task(_scan(tmp_db, site, _Vision()))

    # One image is being read while the page waits for the other to download.
    def reading() -> bool:
        return bool(endless_reads) and "/banner.png" in site.downloads

    assert await _stop(scan, reading, twice=twice) == 0


async def test_a_scan_stopped_during_its_questions_leaves_none_running(
    tmp_db: sqlite3.Connection, ocr_reads: list[bytes]
) -> None:
    vision = _Vision(never_answers=["Our shop", "Winter sale"])
    scan = asyncio.create_task(_scan(tmp_db, _Site(pages=_TWO_IMAGES), vision))

    assert await _stop(scan, lambda: len(vision.asked) == 2) == 0


async def test_a_page_that_fails_during_its_reads_leaves_none_running(
    tmp_db: sqlite3.Connection, endless_reads: list[bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    save = repo.upsert_page_image

    def save_the_first(conn: sqlite3.Connection, **row: Any) -> None:
        if row["position"] > 0:
            raise sqlite3.OperationalError("database is locked")
        save(conn, **row)

    monkeypatch.setattr(repo, "upsert_page_image", save_the_first)
    others = asyncio.all_tasks()
    summary = await _scan(tmp_db, _Site(pages=_TWO_IMAGES), _Vision())

    assert asyncio.all_tasks() - others == set()
    # The page was tried three times. A read had begun the first time.
    assert (summary.errors, len(endless_reads)) == (3, 1)


async def test_a_page_that_fails_during_its_questions_leaves_none_running(
    tmp_db: sqlite3.Connection, ocr_reads: list[bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    def save(*_args: object, **_row: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(repo, "upsert_analysis", save)
    others = asyncio.all_tasks()
    vision = _Vision(never_answers=["Winter sale"])
    summary = await _scan(tmp_db, _Site(pages=_TWO_IMAGES), vision)

    assert asyncio.all_tasks() - others == set()
    # Each time the first answer could not be saved, the second was still to come.
    assert (summary.errors, vision.asked.count("Winter sale")) == (3, 3)


async def test_a_scan_continued_after_a_stop_does_the_rest(
    tmp_db: sqlite3.Connection, ocr_reads: list[bytes]
) -> None:
    stuck = _Vision(never_answers=["Our shop", "Winter sale"])
    scan = asyncio.create_task(_scan(tmp_db, _Site(), stuck, workers=3))
    await _stop(scan, lambda: bool(stuck.asked))
    asked = list(stuck.asked)
    # The pages that were cut off are free again when their lease ends.
    tmp_db.execute("UPDATE jobs SET lease_until = '2026-01-01T00:00:00' WHERE state = 'leased'")

    vision = _Vision()
    summary = await _scan(tmp_db, _Site(), vision)

    assert summary.status == "completed"
    assert _places(tmp_db) == _PLACES
    assert sorted(vision.asked, key=str) == ["Our shop", "Winter sale"]
    assert stuck.asked == asked  # nothing went on from the first run
