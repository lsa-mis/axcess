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
    first-launch  the desktop app before the AI choice; AI is a stand-in
    ai-on         the desktop app with the stand-in AI set up, and the reports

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


def add_real_scans(server: Any, database: Path) -> None:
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
