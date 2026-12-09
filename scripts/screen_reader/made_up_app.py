"""Axcess on made-up data, for ``listen.py``. Never the person's own reports.

    made_up_app.py DATA_SET FOLDER

Each start copies the data set afresh into FOLDER, so two recordings begin
from the same reports. The sets are built once, in ``build/screen_reader/sets``:

    reports       the test suite's report (tests/ui/conftest.py), then real
                  scans of tests/fixtures/site on this computer: two that
                  completed, one that was stopped, one that Axcess closed
                  during ("Not finished"), one of an address that does not
                  answer; and one that failed to start
    empty         no reports
    many          60 websites, for page numbers
    long          one report with more than ten of everything: issue types,
                  pages and occurrences of a type, and images, in every status
    documents     the test suite's report with its documents (Documents tab),
                  30 more PDFs for page numbers, and saved copies of the pages
                  that link to them
    first-launch  the desktop app before the AI choice; AI is a stand-in
    ai-on         the desktop app with the stand-in AI set up, and the reports
    states        one real scan, on this computer, of the fixture site's
                  notifications menu, so Click-Through saves page states for
                  the Page inspector's page-state picker

Two copies of the fixture site are served: a quick one, and a slow one for
listening to a scan while it runs. The sign-in windows are the test suite's
stand-ins, so nothing here leaves this computer. ``/api/made-up/...`` plays the
part of the person in those windows.
"""

from __future__ import annotations

import contextlib
import functools
import http.server
import json
import os
import shutil
import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SETS = ROOT / "build" / "screen_reader" / "sets"
PORT = 8793
QUICK_SITE, SLOW_SITE = 8794, 8795
sys.path.insert(0, str(ROOT))


def serve_site(port: int, seconds_a_page: float) -> None:
    class Handler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            if self.path.endswith(("/", ".html")):
                time.sleep(seconds_a_page)
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                super().do_GET()

    handler = functools.partial(Handler, directory=str(ROOT / "tests" / "fixtures" / "site"))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()


def new_database(folder: Path) -> sqlite3.Connection:
    from audit.db.schema import connect

    folder.mkdir(parents=True, exist_ok=True)
    (folder / "blobs").mkdir(exist_ok=True)
    connection = connect(folder / "audit.db")
    for path in sorted((ROOT / "src" / "audit" / "db" / "migrations").glob("*.sql")):
        if not path.name.endswith(".rollback.sql"):
            connection.executescript(path.read_text())
    return connection


def seed_long_report(connection: sqlite3.Connection, blob_dir: Path) -> None:
    """Report 1, with page numbers on every table of rounds 2 and 3."""
    from audit.blob_store import BlobStore
    from audit.db import repo
    from audit.synthesizer.findings import synthesize_findings
    from tests.ui.conftest import _pixel_png

    statuses = ("new", "new", "reviewing", "in_progress", "remediated", "accepted_risk",
                "false_positive")  # fmt: skip
    # Real axe rules, so the app has its own words for each: rule, criterion,
    # level, impact, outcome, axe's sentence.
    rules = (
        ("image-alt", "1.1.1", "A", "critical", "failed", "Images must have alternative text"),
        ("label", "4.1.2", "A", "critical", "failed", "Form elements must have labels"),
        ("button-name", "4.1.2", "A", "critical", "failed", "Buttons must have discernible text"),
        ("link-name", "2.4.4", "A", "serious", "failed", "Links must have discernible text"),
        ("color-contrast", "1.4.3", "AA", "serious", "cant_tell",
         "Elements must meet minimum color contrast ratio thresholds"),
        ("html-has-lang", "3.1.1", "A", "serious", "failed", "<html> element must have a lang"),
        ("document-title", "2.4.2", "A", "serious", "failed", "Documents must have <title>"),
        ("list", "1.3.1", "A", "serious", "failed", "<ul> must only directly contain <li>"),
        ("frame-title", "4.1.2", "A", "serious", "failed", "Frames must have a title"),
        ("target-size", "2.5.8", "AA", "serious", "failed", "Targets must be 24px"),
        ("region", None, None, "moderate", "failed", "Content must be contained by landmarks"),
        ("heading-order", None, None, "moderate", "failed", "Heading levels should increase by 1"),
        ("landmark-one-main", None, None, "moderate", "failed", "Document should have one main"),
    )  # fmt: skip
    connection.execute(
        "INSERT INTO scans (seed_url, status, page_count, axe_pages_scanned, config_json) "
        "VALUES ('https://shop.example/', 'completed', 24, 24, '{}')"
    )
    store = BlobStore(blob_dir)
    shot, _ = store.store(_pixel_png((250, 240, 230)), "image/png")
    for number in range(1, 25):
        page = repo.upsert_page(
            connection,
            scan_id=1,
            url_normalized=f"https://shop.example/products/{number}",
            status_code=200,
            title=f"Product {number}" if number != 3 else None,
            render_mode="static",
            html_hash=f"{number:064}",
        )
        for at, (rule, sc, level, impact, outcome, words) in enumerate(rules):
            # The first rule is on every page, twice; each next one on fewer.
            for copy in range((2 if at == 0 else 1) if number <= 24 - at * 2 else 0):
                connection.execute(
                    "INSERT INTO page_a11y_findings (page_id, scan_id, rule_id, wcag_sc, wcag_scs,"
                    " wcag_level, impact, help, help_url, target_selector, target_hash,"
                    " failure_summary, html_snippet, status, engine_outcome, screenshot_hash,"
                    " pipeline) VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'axe')",
                    (
                        page, rule, sc, sc, level, impact, words,
                        f"https://dequeuniversity.com/rules/axe/4.10/{rule}",
                        f"main > div:nth-child({copy + 1})", f"{rule}-{number}-{copy}",
                        "Fix any of the following: " + words, f'<div class="item-{number}"></div>',
                        statuses[(number + copy) % len(statuses)], outcome,
                        shot if number % 3 else None,
                    ),
                )  # fmt: skip
        if number <= 14:
            png = _pixel_png((number * 15, 90, 120))
            content_hash, stored = store.store(png, "image/png")
            image = repo.upsert_image(
                connection,
                content_hash=content_hash,
                src_url=f"https://shop.example/img/offer-{number}.png",
                mime="image/png",
                bytes_len=len(png),
                width=40,
                height=40,
                blob_path=stored if number != 2 else None,
                has_svg_text=number == 2,
                scan_id=1,
            )
            repo.upsert_page_image(
                connection,
                page_id=page,
                image_id=image,
                alt_text=None if number <= 12 else "Shop",
                role=None,
                context_snippet="This week only",
                position=0,
                above_fold=number % 2 == 0,
            )
            repo.upsert_analysis(
                connection,
                image_id=image,
                ocr_text=f"OFFER {number}: HALF PRICE",
                ocr_confidence=91.0,
                vlm_classification="essential" if number <= 12 else "logo",
                vlm_rationale="Text that tells the price.",
                has_text=True,
                model_versions={"ocr": "tesseract-test", "vlm": "stub:1", "prompt": "v1-stub"},
            )
    synthesize_findings(connection, scan_id=1)
    for (finding,) in connection.execute("SELECT id FROM findings").fetchall():
        connection.execute(
            "UPDATE findings SET status = ? WHERE id = ?",
            (statuses[finding % len(statuses)], finding),
        )


def seed_documents(database: Path, blob_dir: Path, scan: int) -> None:
    """Report 1 with the test suite's documents, saved copies of the two pages
    that link to them, and 30 more PDFs, so the Documents table has pages."""
    from audit.db import linked_files as store
    from tests.ui.test_documents_route import (
        ABOUT,
        HOME,
        _file,
        _page_id,
        _save_copy,
        _seed_documents,
    )

    _seed_documents(database, scan, blob_dir)
    with sqlite3.connect(database) as connection:
        home = _page_id(connection, scan, HOME)
        for number in range(1, 31):
            _file(
                connection,
                scan,
                f"http://example.com/files/leaflet-{number:02}.pdf",
                "pdf",
                store.CheckResult(
                    ("mostly_sure", "not_sure")[number % 2],
                    failed_checks=["no_title"] if number % 2 else ["not_tagged"],
                    http_status=200,
                ),
                [(home, "link", f"Leaflet {number} (PDF)", None)],
            )
    links = {
        HOME: ["no-title.pdf", "permit-form.pdf", "welcome-guide.docx", "report.xlsx",
               "missing.pdf", *(f"leaflet-{n:02}.pdf" for n in range(1, 31))],
        ABOUT: ["budget.xls"],
    }  # fmt: skip
    for url, files in links.items():
        items = "".join(f'<li><a href="/files/{f}">{f}</a></li>' for f in files)
        frame = '<iframe title="Course map" src="/files/map.pdf"></iframe>' if url == HOME else ""
        html = (
            '<!doctype html><html lang="en"><title>Home</title>'
            f"<main><h1>Files</h1><ul>{items}</ul>{frame}</main>"
        )
        _save_copy(database, scan, url, html.encode())


def seed(name: str, folder: Path) -> None:
    """The rows each set starts with, before any scan."""
    from tests.ui._seed_evidence import (
        add_form_error_finding,
        add_landmark_finding,
        add_screenshot_finding,
    )
    from tests.ui.conftest import _seed

    connection = new_database(folder)
    try:
        if name in ("reports", "ai-on"):
            scan = _seed(connection, folder / "blobs")
            connection.commit()
            database = folder / "audit.db"
            add_screenshot_finding(database, folder / "blobs", scan)
            add_form_error_finding(database, folder / "blobs", scan)
            add_landmark_finding(database, scan)
            connection.execute(
                "INSERT INTO scans (seed_url, status, config_json, failure_reason, finished_at) "
                "VALUES ('http://failed.example/', 'failed', '{}', "
                "'The browser could not start.', CURRENT_TIMESTAMP)"
            )
        elif name == "documents":
            scan = _seed(connection, folder / "blobs")
            connection.commit()
            seed_documents(folder / "audit.db", folder / "blobs", scan)
        elif name == "long":
            seed_long_report(connection, folder / "blobs")
        elif name == "many":
            for site in range(1, 61):
                connection.execute(
                    "INSERT INTO scans (seed_url, status, page_count, config_json, started_at, "
                    "finished_at) VALUES (?, 'completed', ?, '{}', ?, ?)",
                    (
                        f"https://site{site:02}.example/",
                        site,
                        f"2026-12-01 09:{site % 60:02}:00",
                        f"2026-12-01 10:{site % 60:02}:00",
                    ),
                )
        connection.commit()
    finally:
        connection.close()


def add_real_scans(server: Any, database: Path, states_only: bool = False) -> None:
    """Scan the fixture site as a person would: through the app's own server."""
    import httpx

    with httpx.Client(
        base_url=server.address,
        headers={"X-Access-Token": server.key},
        timeout=60,
        trust_env=False,
    ) as api:

        def scan(url: str, stop_after_pages: int = 0, leave: bool = False, **choices: Any) -> None:
            body = {"url": url, "rps": 10, "workers": 4, **choices}
            answer = api.post("/api/scans", json=body).raise_for_status()
            number = answer.json()["scan_id"]
            until = time.monotonic() + 400
            while time.monotonic() < until:
                time.sleep(1)
                now = next(s for s in api.get("/api/scans").json() if s["id"] == number)
                if now["status"] != "running":
                    return
                # The scan's own row counts its pages only when it ends.
                with sqlite3.connect(database) as connection:
                    saved = connection.execute(
                        "SELECT COUNT(*) FROM pages WHERE scan_id = ?", (number,)
                    ).fetchone()[0]
                if stop_after_pages and saved >= stop_after_pages:
                    if leave:
                        return
                    api.post(f"/api/scans/{number}/cancel").raise_for_status()
                    stop_after_pages = 0
            raise RuntimeError(f"The scan of {url} did not finish")

        site = f"http://localhost:{QUICK_SITE}/"
        if states_only:
            scan(f"{site}interaction/notifications_menu.html", max_pages=1)
            return
        scan(site, max_pages=6)
        scan(site, max_pages=14, scan_engine="both")
        scan(f"http://localhost:{SLOW_SITE}/", stop_after_pages=2, workers=1)
        scan("http://localhost:9/")
        scan(f"http://127.0.0.1:{SLOW_SITE}/", stop_after_pages=2, leave=True, workers=1)


def main() -> None:
    name, folder = sys.argv[1], Path(sys.argv[2])
    building = not (SETS / name).exists()
    shutil.rmtree(folder, ignore_errors=True)
    if building:
        seed(name, folder)
    else:
        shutil.copytree(SETS / name, folder)
    os.environ.update(
        AUDIT_DATA_DIR=str(folder),
        AUDIT_DB_PATH=str(folder / "audit.db"),
        AUDIT_BLOB_DIR=str(folder / "blobs"),
        AUDIT_LOG_DIR=str(folder / "logs"),
        AUDIT_ACCESS_TOKEN="",
    )
    desktop = name in ("first-launch", "ai-on")
    if desktop:
        os.environ["AUDIT_DESKTOP"] = "1"

    import uvicorn

    from audit.ai.state import AIPreferences, save_preferences
    from audit.config import get_settings
    from audit.web import server as web_server
    from audit.web.launch import launched, new_link, wait_until_ready
    from tests.ui._fake_ai import use_fake_ai
    from tests.ui._fake_google_sign_in import FakeGoogleSession
    from tests.ui._fake_sign_in import FakeSignInSession

    use_fake_ai(setattr)
    vars(web_server).update(
        ManualAuthenticationSession=FakeSignInSession, GoogleBrowserSession=FakeGoogleSession
    )
    settings = get_settings()
    settings.ensure_dirs()
    if desktop:
        chosen = name == "ai-on"
        save_preferences(settings, AIPreferences(enabled=chosen, choice_recorded=chosen))
    serve_site(QUICK_SITE, 0)
    serve_site(SLOW_SITE, 2)

    with launched(settings, host="127.0.0.1", port=PORT) as running:
        if running is None:
            raise SystemExit("AUDIT_ACCESS_TOKEN must not be set")
        app = web_server.create_app()

        @app.post("/api/made-up/{what}")
        async def made_up(what: str) -> dict[str, str]:
            """What a person would do in a window that is not really there."""
            if what == "google-signed-in":
                FakeGoogleSession.signed_in = True
            elif what == "close-window":
                for kind in (FakeSignInSession, FakeGoogleSession):
                    for session in kind.instances:
                        session.close_window()
            return {"did": what}

        config = uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        if not wait_until_ready(running):
            raise SystemExit("The server did not start")
        if building and name in ("reports", "ai-on"):
            add_real_scans(running, folder / "audit.db")
        if building and name == "states":
            add_real_scans(running, folder / "audit.db", states_only=True)
        if building:
            copy = SETS / f"{name}.part"
            shutil.rmtree(copy, ignore_errors=True)
            shutil.copytree(folder, copy, ignore=shutil.ignore_patterns("server.json", "audit.db*"))
            with (
                sqlite3.connect(folder / "audit.db") as used,
                sqlite3.connect(copy / "audit.db") as made,
            ):
                used.backup(made)
                # "14 seconds ago" would be said differently in every recording.
                if name != "many":
                    made.execute(
                        "UPDATE scans SET started_at = printf('2026-11-%02d 14:05:00', "
                        "10 + id), finished_at = CASE WHEN finished_at IS NOT NULL "
                        "THEN printf('2026-11-%02d 14:09:30', 10 + id) END"
                    )
            copy.rename(SETS / name)
            # Start again from the copy. This ends the last scan part-way, as
            # closing Axcess does.
            os.execv(sys.executable, [sys.executable, *sys.argv])  # noqa: S606
        with sqlite3.connect(folder / "audit.db") as connection:
            # The server ended the "Not finished" scan just now.
            connection.execute(
                "UPDATE scans SET finished_at = printf('2026-11-%02d 14:09:30', 10 + id) "
                "WHERE finished_at > '2026-12-02'"
            )
        note = folder.with_name("app.json")
        part = note.with_suffix(".part")
        part.write_text(json.dumps({"link": new_link(running.address, running.key)}))
        part.rename(note)
        thread.join()


if __name__ == "__main__":
    main()
