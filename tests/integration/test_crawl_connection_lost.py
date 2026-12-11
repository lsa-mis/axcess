"""A scan whose site stops answering mid-scan waits, then checks every page.

Report 25 (bus.umich.edu, 2026-12-10) lost its Wi-Fi mid-scan. Every page
the workers tried next failed at once and was recorded as "could not be
loaded": 508 pages in 7 minutes, then the scan ended "completed". The
fixture site here closes its port after a few pages and opens it again
seconds later. Before the connection watch, the same crawl ended in about a
second with 24 of its 31 pages failed (checked 2026-12-11 against the
commit before the watch); now it waits and saves every page.

The fixture runs on 127.0.0.1, a local site, which the watch leaves alone
(the third test pins that), so the first two treat it as public.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from audit.crawler import connection
from audit.crawler.orchestrator import JOB_KIND, CrawlConfig, run_crawl

pytestmark = pytest.mark.integration

PAGES = 30
DOWN_AFTER = 8
DOWN_FOR_S = 1.5


@contextmanager
def _site_that_goes_down() -> Iterator[str]:
    """A site of ``PAGES + 1`` pages whose port closes for a moment mid-scan."""
    served = {"pages": 0}
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            if self.path == "/robots.txt":
                self.send_response(404)
                self.end_headers()
                return
            time.sleep(0.05)
            if self.path == "/":
                links = "".join(f'<a href="/p{i}.html">Page {i}</a>' for i in range(PAGES))
                body = f"<!doctype html><title>Index</title><main>{links}</main>"
            else:
                body = f"<!doctype html><title>{self.path}</title><main>Page</main>"
            data = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            with lock:
                served["pages"] += 1

    def serve(port: int) -> ThreadingHTTPServer:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    ThreadingHTTPServer.allow_reuse_address = True
    current = {"server": serve(0)}
    port = current["server"].server_address[1]

    def go_down_then_back() -> None:
        while served["pages"] < DOWN_AFTER:
            time.sleep(0.01)
        current["server"].shutdown()
        current["server"].server_close()
        time.sleep(DOWN_FOR_S)
        current["server"] = serve(port)

    outage = threading.Thread(target=go_down_then_back, daemon=True)
    outage.start()
    try:
        yield f"http://127.0.0.1:{port}/"
    finally:
        outage.join(timeout=10)
        current["server"].shutdown()
        current["server"].server_close()


def _crawl(conn: sqlite3.Connection, base: str) -> tuple[str, int, int]:
    config = CrawlConfig(
        seed_url=base,
        js_enabled=False,
        js_eager=False,
        rps=1000.0,
        workers=2,
        image_extraction_enabled=False,
        vlm_enabled=False,
        semantic_enabled=False,
        synthesize_enabled=False,
    )
    summary = asyncio.run(run_crawl(conn, config))
    row = conn.execute(
        "SELECT COUNT(*) AS saved, COALESCE(SUM(status_code IS NULL), 0) AS failed FROM pages"
    ).fetchone()
    return summary.status, int(row["saved"]), int(row["failed"])


@pytest.fixture
def public_fixture(monkeypatch: pytest.MonkeyPatch) -> None:
    """Treat the 127.0.0.1 fixture as a public site, and check it often."""
    monkeypatch.setattr(connection, "is_local_site", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(connection, "CHECK_EVERY_SECONDS", 0.2)


@pytest.mark.usefixtures("public_fixture")
def test_a_scan_waits_for_its_site_and_checks_every_page(tmp_db: sqlite3.Connection) -> None:
    with _site_that_goes_down() as base:
        status, saved, failed = _crawl(tmp_db, base)

    assert status == "completed"
    assert saved == PAGES + 1
    assert failed == 0
    # Every job finished; none was failed or left waiting.
    states = dict(
        tmp_db.execute(
            "SELECT state, COUNT(*) FROM jobs WHERE kind = ? GROUP BY state", (JOB_KIND,)
        ).fetchall()
    )
    assert states == {"completed": PAGES + 1}


@pytest.mark.usefixtures("public_fixture")
def test_the_wait_does_not_use_up_a_pages_tries(tmp_db: sqlite3.Connection) -> None:
    """A page put back while the site was down kept its tries (queue.release)."""
    with _site_that_goes_down() as base:
        _crawl(tmp_db, base)

    most = tmp_db.execute("SELECT MAX(attempts) FROM jobs WHERE kind = ?", (JOB_KIND,)).fetchone()[
        0
    ]
    assert most == 1


def test_a_local_site_still_records_its_failed_pages_at_once(
    tmp_db: sqlite3.Connection,
) -> None:
    """Losing the internet does not cut a computer off from its own network."""
    with _site_that_goes_down() as base:
        status, saved, failed = _crawl(tmp_db, base)

    assert status == "completed"
    assert saved == PAGES + 1
    assert failed > 0
