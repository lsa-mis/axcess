"""Shared fixtures for UI tests.

Builds a fresh tmp DB and blob store, seeds them with a few findings, and
exposes a FastAPI ``TestClient`` so route-level tests don't need a browser.
Playwright-based tests in ``test_accessibility_axe.py`` use the same seed
data via a live uvicorn server, and open their pages with ``new_page``.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import pytest_asyncio
import uvicorn
from fastapi.testclient import TestClient

from audit.blob_store import BlobStore
from audit.db import repo
from audit.db.schema import connect
from audit.synthesizer.findings import synthesize_findings
from audit.web import server as web_server
from audit.web.server import create_app

if TYPE_CHECKING:
    from playwright.async_api import Browser, BrowserContext, Page


def _seed(conn: sqlite3.Connection, blob_dir: Path) -> int:
    """Create a scan with a mix of findings. Returns the scan id."""
    store = BlobStore(blob_dir)

    cur = conn.execute(
        "INSERT INTO scans (seed_url, status, page_count, finding_count, config_json) "
        "VALUES ('http://example.com/', 'completed', 2, 0, '{}')"
    )
    scan_id = int(cur.lastrowid or 0)

    page_a = repo.upsert_page(
        conn,
        scan_id=scan_id,
        url_normalized="http://example.com/",
        status_code=200,
        title="Home",
        render_mode="static",
        html_hash="0" * 64,
    )
    page_b = repo.upsert_page(
        conn,
        scan_id=scan_id,
        url_normalized="http://example.com/about",
        status_code=200,
        title="About",
        render_mode="static",
        html_hash="1" * 64,
    )

    # Essential banner with missing alt — will become high severity.
    png_bytes = _pixel_png()
    png_hash, png_rel = store.store(png_bytes, "image/png")
    banner_id = repo.upsert_image(
        conn,
        content_hash=png_hash,
        src_url="http://example.com/banner.png",
        mime="image/png",
        bytes_len=len(png_bytes),
        width=40,
        height=40,
        blob_path=png_rel,
        has_svg_text=False,
        scan_id=scan_id,
    )
    repo.upsert_page_image(
        conn,
        page_id=page_a,
        image_id=banner_id,
        alt_text=None,
        role=None,
        context_snippet="Buy our widgets",
        position=0,
        above_fold=True,
        src_url="http://example.com/banner.png",
    )
    repo.upsert_page_image(
        conn,
        page_id=page_b,
        image_id=banner_id,
        alt_text=None,
        role=None,
        context_snippet="Buy our widgets",
        position=1,
        above_fold=False,
        src_url="http://example.com/banner.png",
    )
    repo.upsert_analysis(
        conn,
        image_id=banner_id,
        ocr_text="BUY OUR WIDGETS TODAY",
        ocr_confidence=92.5,
        vlm_classification="essential",
        vlm_rationale="Clearly text-as-image promoting an offer.",
        has_text=True,
        model_versions={"ocr": "tesseract-test", "vlm": "stub:1", "prompt": "v1-stub"},
    )

    # Logo with correct alt — will become info.
    logo_bytes = _pixel_png(color=(50, 50, 200))
    logo_hash, logo_rel = store.store(logo_bytes, "image/png")
    logo_id = repo.upsert_image(
        conn,
        content_hash=logo_hash,
        src_url="http://example.com/logo.png",
        mime="image/png",
        bytes_len=len(logo_bytes),
        width=40,
        height=40,
        blob_path=logo_rel,
        has_svg_text=False,
        scan_id=scan_id,
    )
    repo.upsert_page_image(
        conn,
        page_id=page_a,
        image_id=logo_id,
        alt_text="Acme Corp",
        role=None,
        context_snippet=None,
        position=2,
        src_url="http://example.com/logo.png",
    )
    repo.upsert_analysis(
        conn,
        image_id=logo_id,
        ocr_text="Acme Corp",
        ocr_confidence=88.0,
        vlm_classification="logo",
        vlm_rationale="Brand mark.",
        has_text=True,
        model_versions={"ocr": "tesseract-test", "vlm": "stub:1", "prompt": "v1-stub"},
    )

    synthesize_findings(conn, scan_id=scan_id)
    return scan_id


def _pixel_png(color: tuple[int, int, int] = (200, 200, 200)) -> bytes:
    from io import BytesIO

    from PIL import Image

    buf = BytesIO()
    Image.new("RGB", (40, 40), color=color).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture(autouse=True)
def _no_graphics_card_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reading the graphics cards runs llama-server; UI tests never do."""
    from audit.ai.runtime import LlamaRuntime

    monkeypatch.setattr(LlamaRuntime, "devices", lambda self: [])


@pytest.fixture
def seeded_db(
    tmp_path: Path, migrate_db: Callable[[sqlite3.Connection], None]
) -> tuple[Path, Path, int]:
    """Return ``(db_path, blob_dir, scan_id)`` with a seeded schema."""
    db_path = tmp_path / "audit.db"
    blob_dir = tmp_path / "blobs"
    blob_dir.mkdir()
    conn = connect(db_path)
    try:
        migrate_db(conn)
        scan_id = _seed(conn, blob_dir)
    finally:
        conn.close()
    return db_path, blob_dir, scan_id


@pytest.fixture
def client(seeded_db: tuple[Path, Path, int]) -> TestClient:
    """FastAPI TestClient pointed at the seeded DB + blob store."""
    db_path, blob_dir, _ = seeded_db
    return TestClient(create_app(db_path=db_path, blob_dir=blob_dir))


def through(client: TestClient) -> httpx.MockTransport:
    """Send the ``axcess`` command's requests to the app under test.

    The test client may be built on another HTTP library than the command
    (Starlette uses ``httpx2`` when it is installed), so requests and answers are
    passed on as plain values.
    """

    def send(request: httpx.Request) -> httpx.Response:
        answer = client.request(
            request.method,
            str(request.url),
            headers=dict(request.headers),
            content=request.content,
        )
        return httpx.Response(
            answer.status_code, headers=dict(answer.headers), content=answer.content
        )

    return httpx.MockTransport(send)


@pytest.fixture
def live_server(seeded_db: tuple[Path, Path, int]) -> Iterator[tuple[str, int]]:
    """Run the FastAPI app on an ephemeral port in a background thread.

    Yielded as ``(base_url, scan_id)``. Used by Playwright tests, which all
    drive the SPA at /app/: without a built bundle the server answers the
    shell with a 503 page, and each test would wait out its locator timeouts
    (30 s apiece) instead of saying why.
    """
    if not (web_server._FRONTEND_DIST / "index.html").exists():
        pytest.skip("SPA bundle not built (run `npm run build`)")
    db_path, blob_dir, scan_id = seeded_db
    app = create_app(db_path=db_path, blob_dir=blob_dir)
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    # Wait for uvicorn to bind a port and start.
    for _ in range(100):
        if server.started and server.servers:
            break
        time.sleep(0.05)
    sock = server.servers[0].sockets[0]
    port = sock.getsockname()[1]
    try:
        yield (f"http://127.0.0.1:{port}", scan_id)
    finally:
        server.should_exit = True
        thread.join(timeout=5)


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def browser() -> AsyncIterator[Browser]:
    """One Chromium for every test in a module.

    Launching it costs more than many of the tests that use it. Tests reach it
    through ``new_page``, never directly, so each one still starts from a
    context of its own. Playwright objects belong to the event loop that
    created them, so a module using this runs its tests on the module's loop:
    ``pytest.mark.asyncio(loop_scope="module")``. Off that loop they hang
    rather than fail. A bare ``@pytest.mark.asyncio`` on a test overrides the
    module's mark and does exactly that, so tests/conftest.py refuses to
    collect one.
    """
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            yield browser
        finally:
            await browser.close()


@pytest_asyncio.fixture(loop_scope="module")
async def new_page(browser: Browser) -> AsyncIterator[Callable[..., Awaitable[Page]]]:
    """``Browser.new_page`` for one test: a fresh context per page, closed after.

    Takes the same options, so cookies, storage, permissions, routes and the
    viewport never carry from one test, or one page, to the next. A helper
    done with its page may close ``page.context`` itself; closing twice is a
    no-op.

    The page asks for reduced motion unless the test says otherwise: menus and
    dialogs slide in over 160 ms, and a test that measures one as it opens
    would otherwise read a position on the way.
    """
    contexts: list[BrowserContext] = []

    async def open_page(**options: Any) -> Page:
        options.setdefault("reduced_motion", "reduce")
        context = await browser.new_context(**options)
        contexts.append(context)
        return await context.new_page()

    try:
        yield open_page
    finally:
        for context in contexts:
            await context.close()


@pytest.fixture
def choose_option() -> Callable[[Page, str, str], Awaitable[None]]:
    """Pick ``value`` in the app's ``Select`` named ``label``, the way a pointer user does.

    The app's dropdown is a custom combobox, not a native ``<select>``, so
    Playwright's ``select_option`` does not apply. Options carry their raw
    value in ``data-value``, so tests do not depend on option wording.
    """

    async def choose(page: Page, label: str, value: str) -> None:
        box = page.get_by_role("combobox", name=label, exact=True)
        await box.click()
        list_id = await box.get_attribute("aria-controls")
        await page.locator(f'[id="{list_id}"] [role="option"][data-value="{value}"]').click()
        # The list closes under the pointer, leaving it over whatever was
        # beneath the option; park it so no hover state leaks into the test.
        await page.mouse.move(0, 0)

    return choose


# The Issues table opens on "Mostly sure" and "Measured" and holds the other
# two "How sure" values back (audit.labels.DEFAULT_REVIEW_LANES). A test that
# is about the held-back rows, not about that default, opens the page with
# every value checked: the URL "Show hidden issue types" writes.
ALL_HOW_SURE = "type=likely_barrier,measured,expert_review,informational"


@pytest.fixture
def choose_filter() -> Callable[..., Awaitable[None]]:
    """Make ``value`` the only choice in group ``group`` of a table's Filter menu.

    See components/table/FilterMenu.tsx. Opens the menu if it is closed. In
    a radio group it picks ``value``; in a checkbox group it checks
    ``value`` and unchecks the rest, so a test reads the same either way.
    ``""`` is "All": the radio of that name, or no box checked. Closes the
    menu with Escape, as a keyboard user would, so it no longer covers the
    table. Pass ``menu`` when a table names its button something other
    than "Filter".
    """
    from playwright.async_api import expect

    async def choose(page: Page, group: str, value: str, *, menu: str = "Filter") -> None:
        # The button's name gains " 2 active" once filters apply.
        button = page.get_by_role("button", name=re.compile(rf"^{re.escape(menu)}\b")).and_(
            page.locator("[aria-controls][aria-expanded]")
        )
        if await button.get_attribute("aria-expanded") != "true":
            await button.click()
        panel = page.locator(f'[id="{await button.get_attribute("aria-controls")}"]')
        fieldset = panel.get_by_role("group", name=group, exact=True)
        # Click, then wait: the controls follow the table's state (often the
        # URL, which the router updates after the click), so Playwright's
        # `check()`, which reads the state at once, would fail.
        boxes = fieldset.locator('input[type="checkbox"]')
        if await boxes.count():
            for index in range(await boxes.count()):
                box = boxes.nth(index)
                want = await box.get_attribute("data-value") == value
                if await box.is_checked() != want:
                    await box.click()
                    await expect(box).to_be_checked(checked=want)
        else:
            radio = fieldset.locator(f'input[type="radio"][data-value="{value}"]')
            await radio.click()
            await expect(radio).to_be_checked()
        await page.keyboard.press("Escape")
        await page.mouse.move(0, 0)

    return choose


@pytest.fixture
def fake_sign_in(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Swap the sign-in browser for ``FakeSignInSession`` in apps made after this.

    List it before ``live_server`` or ``create_app`` so the app is built with
    the fake. Returns the class; ``instances`` holds each session it made.
    """
    from ._fake_sign_in import FakeSignInSession

    monkeypatch.setattr(FakeSignInSession, "instances", [])
    monkeypatch.setattr(FakeSignInSession, "fail_start", False)
    monkeypatch.setattr(web_server, "ManualAuthenticationSession", FakeSignInSession)
    return FakeSignInSession
