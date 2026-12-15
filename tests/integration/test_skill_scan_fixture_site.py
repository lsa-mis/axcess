"""A public scan of the local fixture site, run with the axcess-scan skill's commands.

The skill (``skills/axcess-scan``) starts scans from chat by calling the same
routes the New scan form calls. This test runs its public pathway against the
real app, start to end: plan, start, watch until the scan ends, summary,
evidence. It is the one test of the skill in which a real, small scan runs.

Two servers run for it, both on this computer and each on a free port: the
Axcess app with an empty database of its own, and the fixture site
(``tests/fixtures/site``), which is the only address scanned. Nothing outside
this computer is contacted.

The scan needs the Chromium that Axcess drives (Playwright). The scripts run
the New scan form's settings code with Node.js, so without Node.js or the web
interface's packages this module is skipped.
"""

from __future__ import annotations

import contextlib
import http.server
import io
import json
import shutil
import socketserver
import sqlite3
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from audit.db.schema import connect
from audit.exports.fix_brief import DATA_FENCE_LABEL
from audit.web.server import create_app

pytest.importorskip("playwright.async_api")
pytestmark = [pytest.mark.integration, pytest.mark.browser]

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "skills" / "axcess-scan" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(REPO / "skills" / "axcess-report" / "scripts"))

import axcess_env  # noqa: E402
import axcess_report  # noqa: E402
import axcess_scan  # noqa: E402

if shutil.which("node") is None:
    pytest.skip(
        "Node.js is not on this computer's PATH. The axcess-scan scripts run the New scan "
        "form's settings code with it.",
        allow_module_level=True,
    )
if not (REPO / axcess_env.FRONTEND / "node_modules" / "esbuild" / "package.json").is_file():
    pytest.skip(
        "The web interface's packages are not installed (run `make frontend-install`). "
        "The axcess-scan scripts read the New scan form's settings code with the esbuild "
        "in them.",
        allow_module_level=True,
    )

# A small, quick scan: three pages, one click deep, one page at a time (the
# fixture site's server answers one request at a time). The rule check (axe)
# and the page code check stay on. The checks that are slow, press keys or
# controls, download files, or need Tesseract or an AI model are off. The
# last three are off by default in a public scan. They are named here so
# that a changed default cannot turn one on.
SETTINGS = (
    "max_pages=3",
    "max_depth=1",
    "workers=1",
    "click_through=off",
    "keyboard=off",
    "focus=off",
    "responsive=off",
    "forms=off",
    "documents=off",
    "ocr=off",
    "vision=off",
    "semantic=off",
    "motion=off",
)
# How long the scan may take before the test gives up on it.
SCAN_TIME_LIMIT_S = 180
FIXTURE_SITE = REPO / "tests" / "fixtures" / "site"
# The longest the fixture site holds an answer (see ``_SiteHold``): less than
# the 30 seconds the crawler waits for a page, so a held page is late, not
# lost.
HOLD_LIMIT_S = 20


class _SiteHold:
    """Holds the fixture site's answers, so the scan cannot end until released.

    Step 3 needs the first scan still running when a second plan is sent. A
    scan of three small pages can end within a second, so checking its
    status and then sending was a race. Starting a scan asks nothing of the
    site before Axcess answers (``api_create_scan`` in audit/web/server.py
    makes the report and the scan task, then returns), so while the site
    holds its answers the scan is running, however fast this computer is.
    The hold ends after ``HOLD_LIMIT_S`` by itself, so a failed test never
    leaves the site waiting.
    """

    def __init__(self) -> None:
        self._released = threading.Event()

    def wait(self) -> None:
        self._released.wait(timeout=HOLD_LIMIT_S)

    def release(self) -> None:
        self._released.set()


@contextlib.contextmanager
def _serve(hold: _SiteHold) -> Iterator[str]:
    """Serve the fixture site on a free port of this computer, one request at a time."""

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, directory=str(FIXTURE_SITE), **kwargs)

        def log_message(self, *args: Any) -> None:
            return

        def send_head(self) -> Any:  # answers both GET and HEAD
            hold.wait()
            return super().send_head()

    with socketserver.TCPServer((axcess_env.LOOPBACK, 0), Handler) as httpd:
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://{axcess_env.LOOPBACK}:{httpd.server_address[1]}"
        finally:
            hold.release()
            httpd.shutdown()
            thread.join(timeout=5)


@pytest.fixture
def site_hold() -> _SiteHold:
    return _SiteHold()


@pytest.fixture
def fixture_site(site_hold: _SiteHold) -> Iterator[str]:
    """The address of ``tests/fixtures/site``, served on this computer. The only site scanned.

    It holds every answer until the test releases ``site_hold``.
    """
    with _serve(site_hold) as base:
        yield f"{base}/"


@pytest.fixture
def axcess(
    tmp_path: Path,
    migrate_db: Callable[[sqlite3.Connection], None],
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[int]:
    """The real Axcess app on a free port of this computer. Yields the port.

    Modeled on ``live_server`` in tests/ui/conftest.py, with an empty
    database, so the only report is the one the skill starts. The data is in
    ``<home>/data``, where the skill keeps the data of the Axcess it starts.
    Nothing is read from or written to this checkout's own ``data`` folder.
    """
    data = axcess_env.Home(tmp_path).data
    db_path = data / "audit.db"
    blob_dir = data / "blobs"
    conn = connect(db_path)
    try:
        migrate_db(conn)
    finally:
        conn.close()
    blob_dir.mkdir()
    # The five settings ``axcess_env._server_environment`` gives the Axcess
    # the skill starts. The scan saves pictures and page copies where
    # AUDIT_BLOB_DIR says, and the app serves them from the ``blob_dir`` it is
    # given, so both name one folder. The scripts send no access token.
    monkeypatch.setenv("AUDIT_DATA_DIR", str(data))
    monkeypatch.setenv("AUDIT_DB_PATH", str(db_path))
    monkeypatch.setenv("AUDIT_BLOB_DIR", str(blob_dir))
    monkeypatch.setenv("AUDIT_LOG_DIR", str(data / "logs"))
    monkeypatch.setenv("AUDIT_ACCESS_TOKEN", "")
    # ``plan`` asks Axcess which checks this computer can run, and Axcess asks
    # its AI model service. Keep that question on this computer, whatever a
    # developer's own settings say. It is fine if nothing answers there.
    monkeypatch.setenv("AUDIT_MODEL_BACKEND", "ollama")
    monkeypatch.setenv("AUDIT_OLLAMA_BASE_URL", "http://127.0.0.1:11434")

    app = create_app(db_path=db_path, blob_dir=blob_dir)
    config = uvicorn.Config(
        app, host=axcess_env.LOOPBACK, port=0, log_level="warning", access_log=False
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not (server.started and server.servers):
            assert thread.is_alive(), "Axcess stopped while it was starting"
            assert time.monotonic() < deadline, "Axcess did not start within 10 seconds"
            time.sleep(0.05)
        yield server.servers[0].sockets[0].getsockname()[1]
    finally:
        # Stopping Axcess also stops a scan that is still running and closes
        # its browser, which can take up to 15 seconds
        # (``server.CRAWL_STOP_TIMEOUT_S``). So a failed test leaves no scan
        # running into the next one.
        server.should_exit = True
        thread.join(timeout=30)


@pytest.fixture
def instance(axcess: int, monkeypatch: pytest.MonkeyPatch) -> int:
    """Make the scripts treat that Axcess as the one this skill started. Returns its port.

    The scripts talk only to a server they started themselves, which they
    find through a record of its process. Here the app runs in a thread of
    the test process, so the record is stood in for. ``source`` is this
    checkout: the scripts run the New scan form's settings code from it.
    """
    monkeypatch.setattr(
        axcess_env,
        "load_instance",
        lambda _home: {
            "pid": 0,
            "port": axcess,
            "source": str(REPO),
            "version": "test",
            "started_at": None,
            "app_url": f"http://{axcess_env.LOOPBACK}:{axcess}/app/",
        },
    )
    return axcess


def _run(home: Path, *argv: str, script: Any = axcess_scan) -> tuple[int, dict[str, Any]]:
    """Run one skill command. Returns its exit code and the JSON object it printed.

    ``script`` is ``axcess_scan`` or ``axcess_report``. Only standard output
    is redirected, and only while the command runs. The app makes its log
    handler from standard error when it starts, so that handler is never tied
    to a stream that closes when the test ends.
    """
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        code = script.main(["--home", str(home), *argv])
    try:
        payload = json.loads(printed.getvalue())
    except ValueError as error:
        raise AssertionError(
            f"{argv[0]} did not print one JSON object: {printed.getvalue()!r}"
        ) from error
    assert isinstance(payload, dict), payload
    return code, payload


def _plan(home: Path, url: str, *settings: str) -> tuple[int, dict[str, Any]]:
    """``plan`` for a public scan of ``url``, with each ``setting=value`` change in turn."""
    changes = [part for setting in settings for part in ("--set", setting)]
    return _run(home, "plan", "--pathway", "public", "--url", url, *changes)


def test_a_public_scan_runs_from_plan_to_evidence(
    fixture_site: str,
    site_hold: _SiteHold,
    instance: int,
    tmp_path: Path,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    home = tmp_path
    port = instance

    # 1. plan: the request the New scan form would send, saved under a plan
    # id, and the form's "What this scan will do" card as text.
    code, plan = _plan(home, fixture_site, *SETTINGS)
    assert code == axcess_env.EXIT_DONE, plan
    assert "What this scan will do" in plan["text"]
    assert "Up to 3 pages" in plan["text"]
    assert plan["body"]["max_pages"] == 3
    # The fixture site is the only address the scan is given.
    assert plan["body"]["url"] == fixture_site
    # A second, different plan, made now so that step 3 can send it at once.
    code, other = _plan(home, fixture_site, *SETTINGS, "max_pages=2")
    assert code == axcess_env.EXIT_DONE, other
    assert other["plan_id"] != plan["plan_id"]

    # 2. start: one report, and Axcess stored the settings of the plan.
    # Starting the same plan again returns that report and starts nothing.
    code, started = _run(home, "start", "--plan-id", plan["plan_id"])
    assert code == axcess_env.EXIT_DONE, started
    report = started["report"]
    assert isinstance(report, int), started
    assert started["settings_match"] is True, started
    code, again = _run(home, "start", "--plan-id", plan["plan_id"])
    assert code == axcess_env.EXIT_DONE, again
    assert again["already_started"] is True, again
    assert again["report"] == report, again
    status, _, scans = axcess_env.call(port, "GET", "/api/scans")
    assert status == 200, scans
    assert [scan["id"] for scan in scans] == [report], scans
    # The fixture site is holding its answers (``site_hold``), so the scan
    # is still running here.
    assert scans[0]["status"] == "running", scans

    # 3. Axcess runs one scan at a time: a different plan is refused while
    # the first scan runs, and the refusal names the running report.
    code, second = _run(home, "start", "--plan-id", other["plan_id"])
    assert code == axcess_env.EXIT_REFUSED, second
    assert second["running_report"] == report, second
    assert f"report #{report}" in second["message"], second
    # From here the site answers, so the scan can end.
    site_hold.release()

    # watch: exit code 3 while the scan runs, 0 once it has ended.
    deadline = time.monotonic() + SCAN_TIME_LIMIT_S
    while True:
        code, state = _run(home, "watch", "--report", str(report), "--for", "20")
        if code == axcess_env.EXIT_DONE:
            break
        assert code == axcess_env.EXIT_IN_PROGRESS, state
        assert state["running"] is True, state
        assert time.monotonic() < deadline, (
            f"the scan had not ended after {SCAN_TIME_LIMIT_S} seconds: {state}"
        )
    assert state["running"] is False, state

    # 4. summary: how the scan ran and what was checked, in fixed sections,
    # with counts, names and addresses only.
    code, summary = _run(home, "summary", "--report", str(report))
    assert code == axcess_env.EXIT_DONE, summary
    facts = dict(summary["how_it_ran"])
    assert "Why it failed" not in facts, facts
    assert int(facts["Pages visited"].replace(",", "")) >= 1, facts
    for section in ("How this scan ran", "What was checked", "Open the report", "Limits"):
        assert section in summary["text"], summary["text"]
    checked = summary["what_was_checked"]
    assert checked["checks_ran"] >= 1, checked
    assert any(
        check["label"].startswith("Rule check (axe)") and check["status"] == "Ran"
        for check in checked["selected"]
    ), checked
    assert isinstance(summary["issue_types"], int), summary
    assert isinstance(summary["top_issue_types"], list), summary
    # No element code reaches chat: not the field Axcess keeps it in, and not
    # a tag of the fixture pages (their links and images) in any text.
    printed = json.dumps(summary, ensure_ascii=False).lower()
    for element_code in ("html_snippet", "<img", "<a "):
        assert element_code not in printed, element_code

    # 5. evidence: this skill started the report as a public scan, so the
    # redacted fix brief is saved without asking the person first. Scanned
    # content sits in the brief's fenced blocks, which the command names.
    code, evidence = _run(home, "evidence", "--report", str(report))
    assert code == axcess_env.EXIT_DONE, evidence
    saved = Path(evidence["saved_to"])
    assert saved.is_file(), evidence
    assert saved.parent == (home / "run" / "evidence").resolve(), saved
    assert "```" + DATA_FENCE_LABEL in saved.read_text(encoding="utf-8")
    assert DATA_FENCE_LABEL in evidence["message"], evidence

    # 6. From a folder with no record that this skill started the report, the
    # same command asks for the person's yes first (exit code 6) and saves
    # nothing.
    fresh_home = tmp_path_factory.mktemp("fresh-home")
    code, unasked = _run(fresh_home, "evidence", "--report", str(report))
    assert code == axcess_env.EXIT_NEEDS_PERSON, unasked
    assert not (fresh_home / "run" / "evidence").exists()

    # 7. The axcess-report skill reads the same report through the real
    # routes: its issue list adds up to the summary's, an issue type's
    # guidance lists its pages by address only, what was checked matches,
    # and evidence for one issue type is that issue type's part of the brief.
    code, listed = _run(home, "issues", "--report", str(report), script=axcess_report)
    assert code == axcess_env.EXIT_DONE, listed
    assert listed["issue_types"] == summary["issue_types"], listed
    assert f"Found: {summary['issue_types']:,} issue type" in listed["text"], listed["text"]
    assert "html_snippet" not in json.dumps(listed), listed
    code, covered = _run(home, "coverage", "--report", str(report), script=axcess_report)
    assert code == axcess_env.EXIT_DONE, covered
    assert (
        f"What was checked: {checked['checks_ran']} of {checked['checks']} checks ran"
        in (covered["text"])
    ), covered["text"]
    assert "Of " in covered["text"] and "WCAG" in covered["text"], covered["text"]
    if listed["rows"]:
        assert "Recommended order: Mostly sure" in listed["text"], listed["text"]
        first = listed["rows"][0]
        code, issue = _run(
            home,
            "issue",
            "--report",
            str(report),
            "--issue",
            first["issue_key"],
            script=axcess_report,
        )
        assert code == axcess_env.EXIT_DONE, issue
        assert issue["text"].startswith(first["name"]), issue["text"]
        assert issue["pages"], issue
        assert all(set(page) == {"page", "occurrences"} for page in issue["pages"]), issue
        assert all(page["page"].startswith(fixture_site) for page in issue["pages"]), issue
        code, part = _run(
            home,
            "evidence",
            "--report",
            str(report),
            "--issue",
            first["issue_key"],
            script=axcess_report,
        )
        if code == axcess_env.EXIT_DONE:
            text = Path(part["saved_to"]).read_text(encoding="utf-8")
            assert "## One issue type from this brief" in text, text
            assert "```" + DATA_FENCE_LABEL in text, text
            assert text.count("\n### ") == 1, text
        else:
            # The brief holds open issue types only; this one may have none.
            assert code == axcess_env.EXIT_REFUSED, part
    code, other = _run(home, "issues", "--report", str(report + 100), script=axcess_report)
    assert code == axcess_env.EXIT_BAD_INPUT, other
