"""A scan whose site stops answering mid-scan waits, then checks everything.

Report 25 (bus.umich.edu, 2026-12-10) lost its Wi-Fi mid-scan. Every page
the workers tried next failed at once and was recorded as "could not be
loaded": 508 pages in 7 minutes, then the scan ended "completed". The
fixture site here closes its port mid-scan and opens it again a moment
later. Before the connection watch, the same crawl ended in about a second
with 24 of its 31 pages failed (checked 2026-12-11 against the commit
before the watch); now it waits and saves every page.

The same goes for what a page downloads. When the port closes while a
page's image or PDF is downloading, that download dies with no answer.
Before 2026-12-11 the image was left out of the report and the PDF listed
as a broken link (11 of 12 images, 2 or 3 of 12 PDFs, checked against
commit 89db5524); now both are downloaded again once the site is back.

The fixture runs on 127.0.0.1, a local site, which the watch leaves alone
(the last test pins that), so the others treat it as public.
"""

from __future__ import annotations

import asyncio
import io
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PIL import Image
from pypdf import PdfWriter

from audit.crawler import connection
from audit.crawler.orchestrator import JOB_KIND, CrawlConfig, run_crawl

pytestmark = pytest.mark.integration

PAGES = 12
DOWN_FOR_S = 1.5


def _png(n: int) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (20 + n, 20), (n * 10 % 255, 40, 90)).save(out, "PNG")
    return out.getvalue()


def _pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


@contextmanager
def _site_that_goes_down(*, after_pages: int = 0, during: str = "") -> Iterator[str]:
    """``PAGES`` pages, each with its own image and PDF, then the port closes.

    It closes once ``after_pages`` pages have been served, or when the
    request for ``during`` (an image or PDF path) arrives. That request then
    dies with no answer, after the port has closed: the network goes first,
    then the downloads it carried. The port opens again ``DOWN_FOR_S`` later.
    """
    pdf = _pdf()
    served = {"pages": 0}
    lock = threading.Lock()
    go_down = threading.Event()
    closed = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def _send(self, body: bytes, content_type: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            path = self.path
            if path == "/robots.txt":
                self.send_response(404)
                self.end_headers()
                return
            if during and path == during and not go_down.is_set():
                go_down.set()
                closed.wait(5)
                self.close_connection = True
                self.connection.close()
                return
            time.sleep(0.05)
            if path == "/":
                links = "".join(f'<a href="/p{i}.html">Page {i}</a>' for i in range(PAGES))
                self._send(
                    f"<!doctype html><title>Index</title><main>{links}</main>".encode(), "text/html"
                )
            elif path.startswith("/p"):
                n = path[2:].split(".")[0]
                self._send(
                    f"<!doctype html><title>Page {n}</title><main>"
                    f'<img src="/i{n}.png" alt="Picture {n}"><a href="/d{n}.pdf">Report {n}</a>'
                    "</main>".encode(),
                    "text/html",
                )
            elif path.startswith("/i"):
                self._send(_png(int(path[2:].split(".")[0])), "image/png")
            elif path.startswith("/d"):
                self._send(pdf, "application/pdf")
            else:
                self.send_response(404)
                self.end_headers()
                return
            if path.startswith("/p"):
                with lock:
                    served["pages"] += 1
                    if after_pages and served["pages"] >= after_pages:
                        go_down.set()

    def serve(port: int) -> ThreadingHTTPServer:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    ThreadingHTTPServer.allow_reuse_address = True
    current = {"server": serve(0)}
    port = current["server"].server_address[1]

    def go_down_then_back() -> None:
        if not go_down.wait(30):
            return
        current["server"].shutdown()
        current["server"].server_close()
        closed.set()
        time.sleep(DOWN_FOR_S)
        current["server"] = serve(port)

    outage = threading.Thread(target=go_down_then_back, daemon=True)
    outage.start()
    try:
        yield f"http://127.0.0.1:{port}/"
    finally:
        go_down.set()
        outage.join(timeout=10)
        current["server"].shutdown()
        current["server"].server_close()


def _crawl(conn: sqlite3.Connection, base: str) -> str:
    config = CrawlConfig(
        seed_url=base,
        js_enabled=False,
        js_eager=False,
        rps=1000.0,
        workers=2,
        vlm_enabled=False,
        semantic_enabled=False,
        synthesize_enabled=False,
    )
    return asyncio.run(run_crawl(conn, config)).status


def _failed_pages(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM pages WHERE status_code IS NULL").fetchone()[0])


def _images_saved(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(DISTINCT image_id) FROM page_images").fetchone()[0])


def _documents_not_checked(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    return [
        (str(row[0]), str(row[1]))
        for row in conn.execute(
            "SELECT url, reason FROM linked_files WHERE status = 'could_not_check'"
        ).fetchall()
    ]


@pytest.fixture
def public_fixture(monkeypatch: pytest.MonkeyPatch) -> None:
    """Treat the 127.0.0.1 fixture as a public site, and check it often."""
    monkeypatch.setattr(connection, "is_local_site", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(connection, "CHECK_EVERY_SECONDS", 0.2)


@pytest.mark.usefixtures("public_fixture")
def test_a_scan_waits_for_its_site_and_checks_every_page(tmp_db: sqlite3.Connection) -> None:
    with _site_that_goes_down(after_pages=4) as base:
        status = _crawl(tmp_db, base)

    assert status == "completed"
    assert tmp_db.execute("SELECT COUNT(*) FROM pages").fetchone()[0] == PAGES + 1
    assert _failed_pages(tmp_db) == 0
    # Every job finished; none was failed or left waiting.
    states = dict(
        tmp_db.execute(
            "SELECT state, COUNT(*) FROM jobs WHERE kind = ? GROUP BY state", (JOB_KIND,)
        ).fetchall()
    )
    assert states == {"completed": PAGES + 1}
    # A page put back while the site was down kept its tries (queue.release).
    most = tmp_db.execute("SELECT MAX(attempts) FROM jobs WHERE kind = ?", (JOB_KIND,)).fetchone()
    assert most[0] == 1


@pytest.mark.usefixtures("public_fixture")
def test_an_image_cut_off_by_the_outage_is_downloaded_again(tmp_db: sqlite3.Connection) -> None:
    with _site_that_goes_down(during="/i5.png") as base:
        status = _crawl(tmp_db, base)

    assert status == "completed"
    assert _failed_pages(tmp_db) == 0
    assert _images_saved(tmp_db) == PAGES
    assert _documents_not_checked(tmp_db) == []


@pytest.mark.usefixtures("public_fixture")
def test_a_pdf_cut_off_by_the_outage_is_downloaded_again(tmp_db: sqlite3.Connection) -> None:
    with _site_that_goes_down(during="/d5.pdf") as base:
        status = _crawl(tmp_db, base)

    assert status == "completed"
    assert _failed_pages(tmp_db) == 0
    assert _images_saved(tmp_db) == PAGES
    assert _documents_not_checked(tmp_db) == []
    assert tmp_db.execute("SELECT COUNT(*) FROM linked_files").fetchone()[0] == PAGES


def test_a_local_site_still_uses_up_its_tries_at_once(tmp_db: sqlite3.Connection) -> None:
    """Losing the internet does not cut a computer off from its own network,
    so the scan does not wait: a page that got no answer used one of its 3
    tries (``load_problems``), and a later try saves it. Above, where the
    scan waits, no page used a second try."""
    with _site_that_goes_down(after_pages=4) as base:
        status = _crawl(tmp_db, base)

    assert status == "completed"
    assert tmp_db.execute("SELECT COUNT(*) FROM pages").fetchone()[0] == PAGES + 1
    assert _failed_pages(tmp_db) == 0
    most = tmp_db.execute("SELECT MAX(attempts) FROM jobs WHERE kind = ?", (JOB_KIND,)).fetchone()
    assert most[0] > 1
