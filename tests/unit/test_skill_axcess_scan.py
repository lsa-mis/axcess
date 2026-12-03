"""The axcess-scan skill's scripts keep their own rules.

``skills/axcess-scan/scripts`` starts scans from chat. These tests pin what
the scripts must never get wrong, against a stand-in for Axcess's API and a
stand-in for the form's settings code (``form_policy.mjs`` needs Node.js,
which this lane does not have):

* a person's yes is tied to the exact settings they saw (the plan id);
* a plan that was never confirmed, or was changed afterwards, starts nothing;
* a repeated command never starts a second scan, and a new plan is a new
  scan;
* the Axcess the skill starts takes no settings from the agent's
  environment, and never shares another Axcess's data folder;
* ``stop`` ends only the server this skill launched, and only when Axcess
  says clearly that no scan or sign-in would be lost;
* requests go to this computer only, with the app's own Origin;
* nothing that can quote a scanned page reaches the output, and evidence
  for a sign-in scan report needs the person's yes.

The form itself is compared with the scripts in
``tests/ui/test_skill_form_parity.py``.
"""

from __future__ import annotations

import ast
import contextlib
import http.client
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

REPO = Path(__file__).resolve().parents[2]
SKILLS = REPO / "skills"
SCRIPTS = SKILLS / "axcess-scan" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import axcess_env  # noqa: E402
import axcess_scan  # noqa: E402

AUTHORIZATION_ERROR = {
    "field": "authorized",
    "message": "Confirm that the site owner allows this accessibility scan.",
}
# The Issues table's "How sure" names (REVIEW_TYPE_LABEL in lib/terms.ts).
HOW_SURE = {
    "likely_barrier": "Mostly sure",
    "measured": "Measured",
    "expert_review": "Not sure",
    "informational": "For information",
    None: "",
}
SUMMARY = {
    "title": "What this scan will do",
    "state": "Default settings",
    "labels": {
        "website": "Website",
        "pages": "Pages to scan",
        "standard": "Standard",
        "checks": "Checks that run",
        "not_included": "Not included",
    },
    "website": {"scope": "example.test/", "note": "This section only, public pages"},
    "pages": ["Up to 5 pages, 2 clicks deep", "Follows robots.txt"],
    "standard": "WCAG 2.1 Level AA, checked with Rule check (axe)",
    "checks": ["Keyboard check"],
    "not_included": ["Pages behind a sign-in"],
    "notes": [],
    "footnote": "Automated checks find only about a third of accessibility problems.",
}
ELEMENT_CODE = "<img src=secret-element-code>"
PAGE_TEXT = "secret page text"
ALFA_QUOTE = "PAGE TEXT QUOTED BY ALFA"


class FakeApi:
    """A stand-in for Axcess's API that records every request it gets."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.routes: dict[tuple[str, str], tuple[int, Any, dict[str, str]]] = {}
        self.port = 0

    def on(
        self, method: str, path: str, status: int, body: Any, headers: dict[str, str] | None = None
    ) -> None:
        self.routes[(method, path)] = (status, body, headers or {})

    def sent(self, method: str, path: str) -> list[dict[str, Any]]:
        return [r for r in self.requests if r["method"] == method and r["path"] == path]


@pytest.fixture
def api() -> Iterator[FakeApi]:
    fake = FakeApi()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            return

        def _answer(self, method: str) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            path = urlsplit(self.path).path
            fake.requests.append(
                {
                    "method": method,
                    "path": path,
                    "query": urlsplit(self.path).query,
                    "origin": self.headers.get("Origin"),
                    "host": self.headers.get("Host"),
                    "body": json.loads(raw) if raw else None,
                }
            )
            status, body, headers = fake.routes.get(
                (method, path), (404, {"detail": "Not Found"}, {})
            )
            if callable(body):
                body = body()  # an answer that depends on what was sent before
            text = isinstance(body, str)
            payload = body.encode() if text else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/markdown" if text else "application/json")
            self.send_header("Content-Length", str(len(payload)))
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            self._answer("GET")

        def do_POST(self) -> None:
            self._answer("POST")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    fake.port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    fake.on("GET", "/api/capabilities/alfa", 200, {"available": False, "reason": "not installed"})
    fake.on("GET", "/api/capabilities/local-analysis", 200, {"ocr": {"available": True}})
    fake.on(
        "GET",
        "/api/scope-preview",
        200,
        {"host": "example.test", "path_prefix": "/", "whole_host": False, "error": None},
    )
    try:
        yield fake
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def form(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any], str | None]]:
    """Stand in for form_policy.mjs. Returns the calls it received."""
    calls: list[tuple[str, dict[str, Any], str | None]] = []

    def fake_form_policy(
        source: str, command: str, request: dict[str, Any], pathway: str | None = None
    ) -> dict[str, Any]:
        calls.append((command, request, pathway))
        if command == "build":
            sign_in = pathway == "sign-in"
            changes = dict(request.get("changes", []))
            errors = []
            if sign_in and not request.get("authorized"):
                errors.append(AUTHORIZATION_ERROR)
            if int(changes.get("max_pages", 5)) > 20000:
                errors.append(
                    {"field": "max_pages", "message": "Maximum pages can be at most 20,000."}
                )
            pages = int(changes.get("max_pages", 5))
            body: dict[str, Any] = {
                "max_pages": pages,
                "max_depth": 2,
                "rps": 2,
                "all_pages": False,
            }
            if sign_in:
                body.update(
                    {"seed_url": "https://example.test/", "authorization_acknowledged": True}
                )
            if changes.get("static_only") == "on":
                # "Load pages without running scripts": a fast scan.
                body["static_only"] = True
            else:
                body.update({"url": "https://example.test/", "user_agent": ""})
            built: dict[str, Any] = {
                "ok": not errors,
                "errors": errors,
                "route": "/api/local-login-scans" if sign_in else "/api/scans",
                "scope_query": {"url": "https://example.test/", "whole_host": False},
                "body": None if errors else body,
                "changed": [],
                "summary": SUMMARY,
            }
            if sign_in:
                built["confirmations"] = {
                    "authorization": {"label": "The site owner allows this scan.", "given": False}
                }
            return built
        if command == "words":
            if request.get("kind") == "fix_brief":
                return {"ok": True, "limits": "Best effort.", "scope": "Not the whole report."}
            return {"ok": True, "site": None, "title": "Title", "detail": "Detail", "notes": []}
        if command == "report":
            return {
                "ok": True,
                "status": "Complete",
                "how_it_ran": [["Pages visited", "5"]],
                "progress": (
                    {
                        "percent": 55,
                        "says": "55% checked: 5 of 9 pages found so far. 0 being checked now.",
                        "time_left": "Estimate appears after two pages are checked",
                    }
                    if request["scan"].get("progress")
                    else None
                ),
                "by_how_sure": [
                    {
                        "how_sure": HOW_SURE[i["lane"]],
                        "issue_types": i["issue_types"],
                        "occurrences": i["occurrences"],
                    }
                    for i in request.get("by_how_sure", [])
                ],
                "rows": [
                    {
                        "name": row["name"],
                        "criterion": "WCAG 1.1.1 Non-text Content, Level A",
                        # As the form's code answers: a name for a rating the
                        # interface has one for, and nothing for any other.
                        "impact": {"critical": "Critical", "serious": "Serious"}.get(
                            row.get("impact")
                        ),
                        "how_sure": HOW_SURE[row.get("review_lane")],
                        "where": "At page load",
                        "occurrences": row["occurrence_count"],
                        "pages": row["page_count"],
                    }
                    for row in request.get("rows", [])
                ],
                "footnote": SUMMARY["footnote"],
            }
        raise AssertionError(command)

    monkeypatch.setattr(axcess_scan, "form_policy", fake_form_policy)
    return calls


@pytest.fixture(autouse=True)
def no_wait_for_a_late_report(monkeypatch: pytest.MonkeyPatch) -> None:
    """A start retried after a lost answer looks once, not for EARLIER_START_WAIT_S."""
    monkeypatch.setattr(axcess_scan, "EARLIER_START_WAIT_S", 0.0)


@pytest.fixture
def instance(api: FakeApi, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the scripts at the stand-in API, as if this skill had started it."""
    monkeypatch.setattr(
        axcess_env,
        "load_instance",
        lambda _home: {
            "pid": 0,
            "port": api.port,
            "source": str(REPO),
            "version": "test",
            "started_at": None,
            "app_url": f"http://127.0.0.1:{api.port}/app/",
        },
    )
    monkeypatch.setattr(axcess_env, "screen", lambda: {"available": True, "reason": None})


def run(capsys: pytest.CaptureFixture[str], home: Path, *argv: str) -> tuple[int, dict[str, Any]]:
    code = axcess_scan.main(["--home", str(home), *argv])
    return code, json.loads(capsys.readouterr().out)


def public_plan(capsys: pytest.CaptureFixture[str], home: Path, *extra: str) -> str:
    code, plan = run(capsys, home, "plan", "--pathway", "public", "--url", "example.test", *extra)
    assert code == axcess_env.EXIT_DONE
    return str(plan["plan_id"])


def sign_in_plan(capsys: pytest.CaptureFixture[str], home: Path, *extra: str) -> str:
    code, plan = run(
        capsys,
        home,
        "plan",
        "--pathway",
        "sign-in",
        "--url",
        "example.test",
        "--authorized",
        *extra,
    )
    assert code == axcess_env.EXIT_DONE
    return str(plan["plan_id"])


# --- the plan ties a yes to exact settings ----------------------------------


@pytest.mark.usefixtures("instance", "form")
def test_plan_is_saved_under_a_hash_of_its_body_and_a_random_part(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, plan = run(capsys, tmp_path, "plan", "--pathway", "public", "--url", "example.test")

    assert code == axcess_env.EXIT_DONE
    saved = json.loads((tmp_path / "run" / "plans" / f"{plan['plan_id']}.json").read_text())
    assert saved["body"] == plan["body"]
    assert re.fullmatch(r"[0-9a-f]{16}", saved["nonce"])
    assert plan["plan_id"] == axcess_scan.plan_id_for(
        "public", "/api/scans", plan["body"], saved["nonce"]
    )
    assert plan["text"].startswith("What this scan will do")


@pytest.mark.usefixtures("instance", "form")
def test_two_different_settings_never_share_a_plan_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert public_plan(capsys, tmp_path) != public_plan(capsys, tmp_path, "--set", "max_pages=6")


@pytest.mark.usefixtures("instance", "form")
def test_unconfirmed_sign_in_plan_saves_nothing_and_shows_no_body(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, plan = run(capsys, tmp_path, "plan", "--pathway", "sign-in", "--url", "example.test")

    assert code == axcess_env.EXIT_NEEDS_PERSON
    assert "plan_id" not in plan
    assert "body" not in plan
    assert not list((tmp_path / "run" / "plans").glob("*.json"))


@pytest.mark.usefixtures("instance", "form")
def test_plan_with_a_setting_the_form_refuses_exits_2_and_saves_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, plan = run(
        capsys,
        tmp_path,
        "plan",
        "--pathway",
        "public",
        "--url",
        "example.test",
        "--set",
        "max_pages=50000",
    )

    assert code == axcess_env.EXIT_BAD_INPUT
    assert plan["errors"][0]["field"] == "max_pages"
    assert not list((tmp_path / "run" / "plans").glob("*.json"))


@pytest.mark.usefixtures("instance", "form")
def test_start_refuses_an_id_no_plan_has(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    code, _ = run(capsys, tmp_path, "start", "--plan-id", "0123456789ab")

    assert code == axcess_env.EXIT_BAD_INPUT
    assert not api.sent("POST", "/api/scans")


@pytest.mark.usefixtures("instance", "form")
def test_start_refuses_a_plan_changed_after_the_person_saw_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    plan_id = public_plan(capsys, tmp_path)
    path = tmp_path / "run" / "plans" / f"{plan_id}.json"
    saved = json.loads(path.read_text())
    saved["body"]["max_pages"] = 9999
    path.write_text(json.dumps(saved))

    code, _ = run(capsys, tmp_path, "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_BAD_INPUT
    assert not api.sent("POST", "/api/scans")


# --- starting ---------------------------------------------------------------


@pytest.mark.usefixtures("instance", "form")
def test_start_sends_the_plan_body_to_this_computer_with_the_apps_origin(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    api.on("POST", "/api/scans", 201, {"scan_id": 7})
    plan_id = public_plan(capsys, tmp_path)
    body = json.loads((tmp_path / "run" / "plans" / f"{plan_id}.json").read_text())["body"]
    api.on("GET", "/api/scans/7/settings", 200, {"scan_id": 7, "mode": "public", "settings": body})

    code, started = run(capsys, tmp_path, "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_DONE
    assert started["report"] == 7
    assert started["settings_match"] is True
    (request,) = api.sent("POST", "/api/scans")
    assert request["body"] == body
    assert request["origin"] == f"http://127.0.0.1:{api.port}"
    assert request["host"] == f"127.0.0.1:{api.port}"


@pytest.mark.usefixtures("instance", "form")
def test_a_repeated_start_never_starts_a_second_scan(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    api.on("POST", "/api/scans", 201, {"scan_id": 7})
    plan_id = public_plan(capsys, tmp_path)
    run(capsys, tmp_path, "start", "--plan-id", plan_id)

    code, again = run(capsys, tmp_path, "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_DONE
    assert again["already_started"] is True
    assert again["report"] == 7
    assert len(api.sent("POST", "/api/scans")) == 1


@pytest.mark.usefixtures("instance", "form")
def test_planning_the_same_settings_again_starts_a_new_scan(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    # "Scan again later" (SKILL.md, Phase 6): a new plan is a new scan, even
    # with the same settings, while one plan started twice is still one.
    api.on("POST", "/api/scans", 201, {"scan_id": 7})
    first = public_plan(capsys, tmp_path)
    run(capsys, tmp_path, "start", "--plan-id", first)
    api.on("POST", "/api/scans", 201, {"scan_id": 8})
    second = public_plan(capsys, tmp_path)

    code, started = run(capsys, tmp_path, "start", "--plan-id", second)
    code_again, again = run(capsys, tmp_path, "start", "--plan-id", second)

    assert second != first
    assert code == code_again == axcess_env.EXIT_DONE
    assert started["report"] == 8
    assert again["already_started"] is True
    assert again["report"] == 8
    sent = api.sent("POST", "/api/scans")
    assert len(sent) == 2
    assert sent[0]["body"] == sent[1]["body"]


def lose_the_answer_to_one_start(
    monkeypatch: pytest.MonkeyPatch, *, arrived: bool, route: str = "/api/scans"
) -> None:
    """The next start request gets no answer, as when a connection drops.

    With ``arrived`` the stand-in API gets the request first, so Axcess has
    made the report; without it, the request never reached Axcess, though
    nothing tells the skill so.
    """
    real: Callable[..., tuple[Any, ...]] = axcess_env.call
    lost: list[bool] = []

    def call(
        port: int, method: str, path: str, body: Any = None, timeout: float = 30.0
    ) -> tuple[Any, ...]:
        if method == "POST" and path == route and not lost:
            lost.append(True)
            if arrived:
                real(port, method, path, body, timeout)
            raise axcess_env.Stop(axcess_env.EXIT_UNREACHABLE, "Axcess did not answer: timed out")
        return real(port, method, path, body, timeout)

    monkeypatch.setattr(axcess_env, "call", call)


def refuse_the_connection_of_one_start(
    monkeypatch: pytest.MonkeyPatch, route: str = "/api/scans"
) -> None:
    """The next start request's connection is refused, as when Axcess is not running.

    The request goes through the real ``call`` to a port where nothing
    listens, so it fails the way a stopped Axcess makes it fail.
    """
    real: Callable[..., tuple[Any, ...]] = axcess_env.call
    refused: list[bool] = []

    def call(
        port: int, method: str, path: str, body: Any = None, timeout: float = 30.0
    ) -> tuple[Any, ...]:
        if method == "POST" and path == route and not refused:
            refused.append(True)
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                closed = int(probe.getsockname()[1])
            return real(closed, method, path, body, timeout)
        return real(port, method, path, body, timeout)

    monkeypatch.setattr(axcess_env, "call", call)


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())


def stored_as(api: FakeApi, report: int, mode: str, body: dict[str, Any]) -> None:
    """Axcess's read-back of a report's settings: its kind (``mode``) and settings."""
    api.on("GET", f"/api/scans/{report}/settings", 200, {"mode": mode, "settings": body})


def plan_body(home: Path, plan_id: str) -> dict[str, Any]:
    saved = json.loads((home / "run" / "plans" / f"{plan_id}.json").read_text())
    return dict(saved["body"])


@pytest.mark.usefixtures("instance", "form")
def test_a_start_waits_for_another_command_of_the_same_plan(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Two starts of one plan at once could both send it, and the refused one
    # could write over the report the other recorded. One waits instead.
    api.on("POST", "/api/scans", 201, {"scan_id": 7})
    plan_id = public_plan(capsys, tmp_path)
    monkeypatch.setattr(axcess_scan, "PLAN_LOCK_WAIT_S", 0.5)
    home = axcess_env.home_from(str(tmp_path))

    with axcess_scan._plan_lock(home, plan_id):
        code, waited = run(capsys, tmp_path, "start", "--plan-id", plan_id)
        # The other command finishes, having started report 7.
        axcess_scan.save_run(home, {"plan_id": plan_id, "pathway": "public", "report": 7})
    code_after, after = run(capsys, tmp_path, "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_IN_PROGRESS
    assert "Another command for this plan" in waited["message"]
    assert code_after == axcess_env.EXIT_DONE
    assert after["already_started"] is True
    assert after["report"] == 7
    assert api.sent("POST", "/api/scans") == []


@pytest.mark.usefixtures("instance", "form")
def test_a_start_whose_answer_was_lost_finds_its_report_and_sends_nothing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api.on("POST", "/api/scans", 201, {"scan_id": 7})
    plan_id = public_plan(capsys, tmp_path)
    lose_the_answer_to_one_start(monkeypatch, arrived=True)

    code, lost = run(capsys, tmp_path, "start", "--plan-id", plan_id)
    # Axcess made report 7, with this plan's settings, before its answer was
    # lost. Report 6, of the same address, is older than this plan's start.
    api.on(
        "GET",
        "/api/scans",
        200,
        [
            {"id": 7, "seed_url": "https://example.test/", "started_at": utc_now()},
            {"id": 6, "seed_url": "https://example.test/", "started_at": "2026-01-05T10:00:00"},
        ],
    )
    stored_as(api, 7, "public", plan_body(tmp_path, plan_id))
    code_again, found = run(capsys, tmp_path, "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_UNREACHABLE
    assert "cannot tell whether the scan started" in lost["message"]
    assert code_again == axcess_env.EXIT_DONE
    assert found["already_started"] is True
    assert found["report"] == 7
    assert len(api.sent("POST", "/api/scans")) == 1

    # This skill cannot be sure it started report 7, so its evidence needs
    # the person's yes, as for any report it did not start.
    api.on("GET", "/api/scans/7", 200, scan_detail("completed"))
    evidence_code, asked = run(capsys, tmp_path, "evidence", "--report", "7")

    assert evidence_code == axcess_env.EXIT_NEEDS_PERSON, asked
    assert not api.sent("GET", "/api/scans/7/export/brief")


@pytest.mark.usefixtures("instance", "form")
def test_a_lost_start_never_takes_a_sign_in_scan_of_the_same_address(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Meanwhile someone started a sign-in scan of the same address from the
    # app. It is not this plan's report, so it is not taken, and that
    # report's evidence keeps its own question. The plan is not sent either.
    api.on("POST", "/api/scans", 201, {"scan_id": 8})
    plan_id = public_plan(capsys, tmp_path)
    record = tmp_path / "run" / "runs" / f"{plan_id}.json"
    lose_the_answer_to_one_start(monkeypatch, arrived=False)
    run(capsys, tmp_path, "start", "--plan-id", plan_id)
    api.on(
        "GET",
        "/api/scans",
        200,
        [{"id": 7, "seed_url": "https://example.test/", "started_at": utc_now()}],
    )
    stored_as(api, 7, "login", plan_body(tmp_path, plan_id))

    code, asked = run(capsys, tmp_path, "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_NEEDS_PERSON
    assert "shows no report from it" in asked["message"]
    assert "report" not in asked
    assert "report" not in json.loads(record.read_text())
    assert api.sent("POST", "/api/scans") == []


@pytest.mark.usefixtures("instance", "form")
def test_a_lost_start_never_sends_the_plan_again(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A start with no answer may still be on its way, or waiting in Axcess,
    # and begin a scan later. So a retry that finds no report sends nothing
    # and asks the person, and a report that appears later is still found.
    api.on("POST", "/api/scans", 201, {"scan_id": 8})
    api.on("GET", "/api/scans", 200, [])
    plan_id = public_plan(capsys, tmp_path)
    record = tmp_path / "run" / "runs" / f"{plan_id}.json"
    lose_the_answer_to_one_start(monkeypatch, arrived=False)

    code, lost = run(capsys, tmp_path, "start", "--plan-id", plan_id)
    first = json.loads(record.read_text())["sent_at"]
    code_again, asked = run(capsys, tmp_path, "start", "--plan-id", plan_id)
    kept = json.loads(record.read_text())["sent_at"]
    # Axcess handles the first request late, and makes report 7.
    api.on(
        "GET",
        "/api/scans",
        200,
        [{"id": 7, "seed_url": "https://example.test/", "started_at": utc_now()}],
    )
    stored_as(api, 7, "public", plan_body(tmp_path, plan_id))
    code_late, found = run(capsys, tmp_path, "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_UNREACHABLE
    assert "never sends the plan again" in lost["message"]
    assert code_again == axcess_env.EXIT_NEEDS_PERSON
    assert "shows no report from it" in asked["message"]
    assert kept == first
    assert code_late == axcess_env.EXIT_DONE
    assert found["already_started"] is True
    assert found["report"] == 7
    assert api.sent("POST", "/api/scans") == []


@pytest.mark.usefixtures("instance", "form")
def test_a_start_whose_connection_was_refused_can_be_sent_again(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A refused connection, as when Axcess is not running, shows that nothing
    # reached Axcess. Unlike a start with no answer, it cannot begin a scan
    # later, so the plan may be sent again, without looking for a report.
    api.on("POST", "/api/scans", 201, {"scan_id": 8})
    plan_id = public_plan(capsys, tmp_path)
    record = tmp_path / "run" / "runs" / f"{plan_id}.json"
    refuse_the_connection_of_one_start(monkeypatch)

    code, refused = run(capsys, tmp_path, "start", "--plan-id", plan_id)
    forgotten = "sent_at" not in json.loads(record.read_text())
    code_again, started = run(capsys, tmp_path, "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_UNREACHABLE
    assert "Nothing reached Axcess" in refused["message"]
    assert forgotten
    assert code_again == axcess_env.EXIT_DONE
    assert started["report"] == 8
    assert len(api.sent("POST", "/api/scans")) == 1
    assert api.sent("GET", "/api/scans") == []


@pytest.mark.usefixtures("instance", "form")
def test_a_lost_start_asks_when_a_report_agrees_on_only_its_settings(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Axcess stores an address after one more normalization than the scope
    # preview gives, so this plan's own report can show another spelling of
    # its address. Sending again could start a second scan, so the person
    # decides.
    api.on("POST", "/api/scans", 201, {"scan_id": 7})
    plan_id = public_plan(capsys, tmp_path)
    lose_the_answer_to_one_start(monkeypatch, arrived=True)
    run(capsys, tmp_path, "start", "--plan-id", plan_id)
    api.on(
        "GET",
        "/api/scans",
        200,
        [{"id": 7, "seed_url": "https://EXAMPLE.test/", "started_at": utc_now()}],
    )
    stored_as(api, 7, "public", plan_body(tmp_path, plan_id))

    code, asked = run(capsys, tmp_path, "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_NEEDS_PERSON
    assert asked["reports"] == [7]
    assert len(api.sent("POST", "/api/scans")) == 1


@pytest.mark.usefixtures("instance", "form")
def test_a_lost_start_never_takes_a_scan_that_uses_the_search_box(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Same address, same settings, but the site's search box on: a scan
    # started from the app, never one of this skill's plans.
    api.on("POST", "/api/scans", 201, {"scan_id": 7})
    plan_id = public_plan(capsys, tmp_path)
    lose_the_answer_to_one_start(monkeypatch, arrived=False)
    run(capsys, tmp_path, "start", "--plan-id", plan_id)
    api.on(
        "GET",
        "/api/scans",
        200,
        [{"id": 7, "seed_url": "https://example.test/", "started_at": utc_now()}],
    )
    searched = dict(plan_body(tmp_path, plan_id), search={"terms": ["admissions"]})
    stored_as(api, 7, "public", searched)

    code, asked = run(capsys, tmp_path, "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_NEEDS_PERSON
    assert asked["reports"] == [7]
    assert api.sent("POST", "/api/scans") == []


@pytest.mark.usefixtures("instance", "form")
def test_a_lost_start_never_takes_another_sites_scan(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A scan of another address with other settings started meanwhile, from
    # the app. It cannot be this plan's report, so it is not taken, and the
    # plan is not sent again either.
    api.on("POST", "/api/scans", 201, {"scan_id": 8})
    plan_id = public_plan(capsys, tmp_path)
    lose_the_answer_to_one_start(monkeypatch, arrived=False)
    run(capsys, tmp_path, "start", "--plan-id", plan_id)
    api.on(
        "GET",
        "/api/scans",
        200,
        [{"id": 7, "seed_url": "https://other.test/", "started_at": utc_now()}],
    )
    other = dict(plan_body(tmp_path, plan_id), url="https://other.test/", max_pages=3)
    stored_as(api, 7, "public", other)

    code, asked = run(capsys, tmp_path, "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_NEEDS_PERSON
    assert "shows no report from it" in asked["message"]
    assert "report" not in asked
    assert api.sent("POST", "/api/scans") == []


@pytest.mark.usefixtures("instance", "form")
def test_a_start_refused_while_a_scan_runs_can_be_sent_once_it_ends(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    # Axcess answered with a refusal, so it made no report from this start.
    # No earlier start of this plan is in doubt: after a start with no
    # answer, a later start never sends. So the plan may be sent again.
    running = {"error": "A crawl is already running.", "running_scan_id": 7}
    api.on("POST", "/api/scans", 409, running)
    plan_id = public_plan(capsys, tmp_path)
    code, refused = run(capsys, tmp_path, "start", "--plan-id", plan_id)
    # Report 7 ends, so Axcess accepts the next start.
    api.on("POST", "/api/scans", 201, {"scan_id": 8})

    code_again, started = run(capsys, tmp_path, "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_REFUSED
    assert refused["running_report"] == 7
    assert code_again == axcess_env.EXIT_DONE
    assert started["report"] == 8
    assert len(api.sent("POST", "/api/scans")) == 2
    assert api.sent("GET", "/api/scans") == []


@pytest.mark.usefixtures("instance", "form")
def test_a_lost_start_with_two_possible_reports_asks_the_person(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api.on("POST", "/api/scans", 201, {"scan_id": 7})
    plan_id = public_plan(capsys, tmp_path)
    lose_the_answer_to_one_start(monkeypatch, arrived=True)
    run(capsys, tmp_path, "start", "--plan-id", plan_id)
    api.on(
        "GET",
        "/api/scans",
        200,
        [
            {"id": 8, "seed_url": "https://example.test/", "started_at": utc_now()},
            {"id": 7, "seed_url": "https://example.test/", "started_at": utc_now()},
        ],
    )
    stored_as(api, 8, "public", plan_body(tmp_path, plan_id))
    stored_as(api, 7, "public", plan_body(tmp_path, plan_id))

    code, asked = run(capsys, tmp_path, "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_NEEDS_PERSON
    assert asked["reports"] == [8, 7]
    assert len(api.sent("POST", "/api/scans")) == 1


@pytest.mark.usefixtures("instance", "form")
def test_a_running_scan_is_reported_in_the_interfaces_words(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    api.on(
        "POST", "/api/scans", 409, {"error": "A crawl is already running.", "running_scan_id": 3}
    )
    plan_id = public_plan(capsys, tmp_path)

    code, refused = run(capsys, tmp_path, "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_REFUSED
    assert refused["running_report"] == 3
    assert "crawl" not in refused["message"].lower()
    assert "A scan is already running (report #3)" in refused["message"]


@pytest.mark.usefixtures("instance", "form")
def test_settings_axcess_stored_differently_are_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    api.on("POST", "/api/scans", 201, {"scan_id": 7})
    plan_id = public_plan(capsys, tmp_path)
    body = json.loads((tmp_path / "run" / "plans" / f"{plan_id}.json").read_text())["body"]
    api.on("GET", "/api/scans/7/settings", 200, {"settings": dict(body, max_depth=9, rps=2.0)})

    _, started = run(capsys, tmp_path, "start", "--plan-id", plan_id)

    assert started["settings_match"] is False
    assert started["settings_differences"] == [{"setting": "max_depth", "sent": 2, "stored": 9}]


@pytest.mark.usefixtures("instance", "form")
def test_each_pathway_refuses_the_other_pathways_plan(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    public_id = public_plan(capsys, tmp_path)
    sign_in_id = sign_in_plan(capsys, tmp_path)

    code, _ = run(capsys, tmp_path, "start", "--plan-id", sign_in_id)
    assert code == axcess_env.EXIT_BAD_INPUT
    code, _ = run(capsys, tmp_path, "sign-in", "open", "--plan-id", public_id)
    assert code == axcess_env.EXIT_BAD_INPUT
    assert not [r for r in api.requests if r["method"] == "POST"]


# --- the sign-in pathway ----------------------------------------------------


def waiting(sign_in_id: str = "abc123", **changes: Any) -> dict[str, Any]:
    state: dict[str, Any] = {
        "sign_in_id": sign_in_id,
        "status": "awaiting_authentication",
        "site": "example.test",
        "window_open": True,
        "error": None,
        "keep_minutes": 30,
        "forget_in_seconds": None,
        "already_waiting": False,
        "settings": {"url": "https://example.test/private-settings"},
    }
    state.update(changes)
    return state


@pytest.mark.usefixtures("instance", "form")
def test_sign_in_open_needs_a_screen_and_sends_nothing_without_one(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan_id = sign_in_plan(capsys, tmp_path)
    monkeypatch.setattr(axcess_env, "screen", lambda: {"available": False, "reason": "No screen."})

    code, refused = run(capsys, tmp_path, "sign-in", "open", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_NEEDS_PERSON
    assert "No screen." in refused["message"]
    assert not api.sent("POST", "/api/local-login-scans")


@pytest.mark.usefixtures("instance", "form")
def test_sign_in_open_records_the_sign_in_and_never_shows_its_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    api.on("POST", "/api/local-login-scans", 201, waiting())
    plan_id = sign_in_plan(capsys, tmp_path)

    code, opened = run(capsys, tmp_path, "sign-in", "open", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_DONE
    assert opened["sign_in"]["state"] == "awaiting_authentication"
    assert "private-settings" not in json.dumps(opened)
    record = json.loads((tmp_path / "run" / "runs" / f"{plan_id}.json").read_text())
    assert record["sign_in_id"] == "abc123"
    assert record["pathway"] == "sign-in"


@pytest.mark.usefixtures("instance", "form")
def test_a_sign_in_another_plan_opened_is_never_adopted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    # Even with exactly this plan's settings: this plan opened no window.
    plan_id = sign_in_plan(capsys, tmp_path)
    same = dict(plan_body(tmp_path, plan_id), url="https://example.test/")
    api.on(
        "POST",
        "/api/local-login-scans",
        200,
        waiting("other999", already_waiting=True, settings=same),
    )

    code, refused = run(capsys, tmp_path, "sign-in", "open", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_REFUSED
    assert "other999" in refused["message"]
    assert "It was not opened by this plan" in refused["message"]
    record = json.loads((tmp_path / "run" / "runs" / f"{plan_id}.json").read_text())
    assert "sign_in_id" not in record
    assert "open_sent_at" not in record


@pytest.mark.usefixtures("instance", "form")
def test_a_sign_in_open_whose_answer_was_lost_finds_its_window(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Axcess opened the window, but its answer was lost. The next open gets
    # that window back as "already waiting". It is this plan's own: this
    # plan's last open got no answer, and Axcess shows the window with
    # exactly this plan's address and settings.
    plan_id = sign_in_plan(capsys, tmp_path)
    same = dict(plan_body(tmp_path, plan_id), url="https://example.test/")
    api.on("POST", "/api/local-login-scans", 201, waiting("lost123", settings=same))
    lose_the_answer_to_one_start(monkeypatch, arrived=True, route="/api/local-login-scans")

    code, lost = run(capsys, tmp_path, "sign-in", "open", "--plan-id", plan_id)
    api.on(
        "POST",
        "/api/local-login-scans",
        200,
        waiting("lost123", already_waiting=True, settings=same),
    )
    code_again, found = run(capsys, tmp_path, "sign-in", "open", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_UNREACHABLE
    assert "cannot tell whether the sign-in window opened" in lost["message"]
    assert code_again == axcess_env.EXIT_DONE, found
    assert "did not arrive" in found["message"]
    record = json.loads((tmp_path / "run" / "runs" / f"{plan_id}.json").read_text())
    assert record["sign_in_id"] == "lost123"
    assert "open_sent_at" not in record


@pytest.mark.usefixtures("instance", "form")
@pytest.mark.parametrize(
    "differs",
    [
        {"max_pages": 6},
        {"url": "https://example.test/another-section/"},
        # A plan never uses the site's search box.
        {"search": {"terms": ["admissions"]}},
    ],
)
def test_a_lost_sign_in_open_never_takes_a_window_with_other_settings(
    differs: dict[str, Any],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan_id = sign_in_plan(capsys, tmp_path)
    other = {**plan_body(tmp_path, plan_id), "url": "https://example.test/", **differs}
    api.on("POST", "/api/local-login-scans", 201, waiting("lost123"))
    lose_the_answer_to_one_start(monkeypatch, arrived=False, route="/api/local-login-scans")
    run(capsys, tmp_path, "sign-in", "open", "--plan-id", plan_id)
    api.on(
        "POST",
        "/api/local-login-scans",
        200,
        waiting("other999", already_waiting=True, settings=other),
    )

    code, refused = run(capsys, tmp_path, "sign-in", "open", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_REFUSED
    assert "does not show exactly this plan's address and settings" in refused["message"]
    record = json.loads((tmp_path / "run" / "runs" / f"{plan_id}.json").read_text())
    assert "sign_in_id" not in record


@pytest.mark.usefixtures("instance", "form")
def test_sign_in_start_before_open_sends_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    plan_id = sign_in_plan(capsys, tmp_path)

    code, _ = run(capsys, tmp_path, "sign-in", "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_BAD_INPUT
    assert not [r for r in api.requests if r["method"] == "POST"]


@pytest.mark.usefixtures("instance", "form")
def test_sign_in_start_records_the_report_and_starts_only_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    api.on("POST", "/api/local-login-scans", 201, waiting())
    api.on(
        "POST",
        "/api/local-sign-ins/abc123/start",
        201,
        {
            "scan_id": 21,
            "status": "verifying_authentication",
            "error": None,
            "browser_backgrounded": True,
        },
    )
    plan_id = sign_in_plan(capsys, tmp_path)
    run(capsys, tmp_path, "sign-in", "open", "--plan-id", plan_id)

    code, started = run(capsys, tmp_path, "sign-in", "start", "--plan-id", plan_id)
    again_code, again = run(capsys, tmp_path, "sign-in", "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_DONE
    assert started["report"] == 21
    assert again_code == axcess_env.EXIT_DONE
    assert again["already_started"] is True
    assert len(api.sent("POST", "/api/local-sign-ins/abc123/start")) == 1
    assert axcess_scan.pathway_of_report(axcess_env.home_from(str(tmp_path)), 21) == "sign-in"


@pytest.mark.usefixtures("instance", "form")
def test_a_sign_in_that_has_ended_is_reported_not_retried(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    api.on("POST", "/api/local-login-scans", 201, waiting())
    plan_id = sign_in_plan(capsys, tmp_path)
    run(capsys, tmp_path, "sign-in", "open", "--plan-id", plan_id)
    # No start route is registered, so the stand-in answers 404, as Axcess
    # does once a sign-in has expired or been cancelled.

    code, _ = run(capsys, tmp_path, "sign-in", "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_REFUSED
    assert len(api.sent("POST", "/api/local-sign-ins/abc123/start")) == 1


SIGN_IN_START = "/api/local-sign-ins/abc123/start"


def opened_sign_in(
    capsys: pytest.CaptureFixture[str], home: Path, api: FakeApi, *extra: str
) -> str:
    """A sign-in plan whose sign-in window this plan opened."""
    api.on("POST", "/api/local-login-scans", 201, waiting())
    plan_id = sign_in_plan(capsys, home, *extra)
    code, _ = run(capsys, home, "sign-in", "open", "--plan-id", plan_id)
    assert code == axcess_env.EXIT_DONE
    return plan_id


@pytest.mark.usefixtures("instance", "form")
def test_a_sign_in_start_whose_answer_was_lost_finds_its_report_and_sends_nothing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Axcess started the scan, but its answer was lost. A retry that sent the
    # start again would get "sign-in ended", and the person might start over.
    api.on("POST", SIGN_IN_START, 201, {"scan_id": 21})
    plan_id = opened_sign_in(capsys, tmp_path, api)
    lose_the_answer_to_one_start(monkeypatch, arrived=True, route=SIGN_IN_START)

    code, lost = run(capsys, tmp_path, "sign-in", "start", "--plan-id", plan_id)
    api.on(
        "GET",
        "/api/scans",
        200,
        [{"id": 21, "seed_url": "https://example.test/", "started_at": utc_now()}],
    )
    stored_as(api, 21, "login", plan_body(tmp_path, plan_id))
    code_again, found = run(capsys, tmp_path, "sign-in", "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_UNREACHABLE
    assert "cannot tell whether the sign-in scan started" in lost["message"]
    assert code_again == axcess_env.EXIT_DONE
    assert found["already_started"] is True
    assert found["report"] == 21
    assert len(api.sent("POST", SIGN_IN_START)) == 1
    # This skill cannot be sure it started report 21.
    assert axcess_scan.pathway_of_report(axcess_env.home_from(str(tmp_path)), 21) is None


@pytest.mark.usefixtures("instance", "form")
def test_a_lost_sign_in_start_is_never_sent_again(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The start may still be on its way, or under way in Axcess. A retry that
    # finds no report sends nothing and asks; a report that appears later is
    # still found.
    api.on("POST", SIGN_IN_START, 201, {"scan_id": 21})
    api.on("GET", "/api/scans", 200, [])
    plan_id = opened_sign_in(capsys, tmp_path, api)
    record = tmp_path / "run" / "runs" / f"{plan_id}.json"
    lose_the_answer_to_one_start(monkeypatch, arrived=False, route=SIGN_IN_START)

    run(capsys, tmp_path, "sign-in", "start", "--plan-id", plan_id)
    first = json.loads(record.read_text())["start_sent_at"]
    code, asked = run(capsys, tmp_path, "sign-in", "start", "--plan-id", plan_id)
    kept = json.loads(record.read_text())["start_sent_at"]
    api.on(
        "GET",
        "/api/scans",
        200,
        [{"id": 21, "seed_url": "https://example.test/", "started_at": utc_now()}],
    )
    stored_as(api, 21, "login", plan_body(tmp_path, plan_id))
    code_late, found = run(capsys, tmp_path, "sign-in", "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_NEEDS_PERSON
    assert "shows no report from it" in asked["message"]
    assert kept == first
    assert code_late == axcess_env.EXIT_DONE
    assert found["report"] == 21
    assert api.sent("POST", SIGN_IN_START) == []


@pytest.mark.usefixtures("instance", "form")
def test_a_lost_fast_sign_in_start_finds_its_report_that_reads_back_as_public(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Axcess calls a scan "login" only when it loads every page in the
    # signed-in browser (_mode in audit/web/scan_settings.py), so a sign-in
    # scan that loads pages without running scripts reads back as "public".
    api.on("POST", SIGN_IN_START, 201, {"scan_id": 21})
    plan_id = opened_sign_in(capsys, tmp_path, api, "--set", "static_only=on")
    lose_the_answer_to_one_start(monkeypatch, arrived=True, route=SIGN_IN_START)

    run(capsys, tmp_path, "sign-in", "start", "--plan-id", plan_id)
    api.on(
        "GET",
        "/api/scans",
        200,
        [{"id": 21, "seed_url": "https://example.test/", "started_at": utc_now()}],
    )
    body = plan_body(tmp_path, plan_id)
    stored_as(api, 21, "public", body)
    code, found = run(capsys, tmp_path, "sign-in", "start", "--plan-id", plan_id)

    assert body["static_only"] is True
    assert code == axcess_env.EXIT_DONE, found
    assert found["already_started"] is True
    assert found["report"] == 21
    assert len(api.sent("POST", SIGN_IN_START)) == 1


@pytest.mark.usefixtures("instance", "form")
def test_a_lost_sign_in_start_never_takes_a_public_scan_of_the_same_address(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api.on("POST", SIGN_IN_START, 201, {"scan_id": 21})
    plan_id = opened_sign_in(capsys, tmp_path, api)
    lose_the_answer_to_one_start(monkeypatch, arrived=False, route=SIGN_IN_START)
    run(capsys, tmp_path, "sign-in", "start", "--plan-id", plan_id)
    api.on(
        "GET",
        "/api/scans",
        200,
        [{"id": 7, "seed_url": "https://example.test/", "started_at": utc_now()}],
    )
    stored_as(api, 7, "public", plan_body(tmp_path, plan_id))

    code, asked = run(capsys, tmp_path, "sign-in", "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_NEEDS_PERSON
    assert "report" not in asked
    assert api.sent("POST", SIGN_IN_START) == []


@pytest.mark.usefixtures("instance", "form")
def test_a_sign_in_start_whose_connection_was_refused_can_be_sent_again(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api.on("POST", SIGN_IN_START, 201, {"scan_id": 21})
    plan_id = opened_sign_in(capsys, tmp_path, api)
    record = tmp_path / "run" / "runs" / f"{plan_id}.json"
    refuse_the_connection_of_one_start(monkeypatch, route=SIGN_IN_START)

    code, refused = run(capsys, tmp_path, "sign-in", "start", "--plan-id", plan_id)
    forgotten = "start_sent_at" not in json.loads(record.read_text())
    code_again, started = run(capsys, tmp_path, "sign-in", "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_UNREACHABLE
    assert "Nothing reached Axcess" in refused["message"]
    assert forgotten
    assert code_again == axcess_env.EXIT_DONE
    assert started["report"] == 21
    assert len(api.sent("POST", SIGN_IN_START)) == 1
    assert api.sent("GET", "/api/scans") == []


@pytest.mark.usefixtures("instance", "form")
def test_a_sign_in_start_refused_while_a_scan_runs_can_be_sent_once_it_ends(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    # Axcess answered with a refusal and kept the sign-in waiting, so it
    # made no report from this start.
    running = {"error": "A scan is already running.", "running_scan_id": 7}
    api.on("POST", SIGN_IN_START, 409, running)
    plan_id = opened_sign_in(capsys, tmp_path, api)

    code, refused = run(capsys, tmp_path, "sign-in", "start", "--plan-id", plan_id)
    api.on("POST", SIGN_IN_START, 201, {"scan_id": 21})
    code_again, started = run(capsys, tmp_path, "sign-in", "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_REFUSED
    assert refused["running_report"] == 7
    assert code_again == axcess_env.EXIT_DONE
    assert started["report"] == 21
    assert len(api.sent("POST", SIGN_IN_START)) == 2
    assert api.sent("GET", "/api/scans") == []


# --- progress and results ---------------------------------------------------


def ended_after_a_stop(api: FakeApi, ended: str) -> str:
    """A scan that runs until a stop is sent for it, then shows ``ended``."""
    return ended if api.sent("POST", "/api/scans/7/cancel") else "running"


def scan_detail(status: str) -> dict[str, Any]:
    return {
        "id": 7,
        "seed_url": "https://example.test/",
        "status": status,
        "can_continue": False,
        "coverage": {
            "ended": "running" if status == "running" else "all_found",
            "pages_visited": 5,
        },
        "progress": {"stage": "scanning", "discovered": 9, "completed": 5}
        if status == "running"
        else None,
        "methods_used": [
            {
                "label": "Rule check (axe)",
                "state": "checked",
                "result": "5 pages checked",
                "caveat": "c",
            },
            {"label": "Rule check (Alfa)", "state": "not_selected", "result": "Not selected"},
            {
                "label": "Form error check",
                "state": "not_run",
                "result": "Selected, but did not run",
            },
        ],
    }


@pytest.mark.usefixtures("instance", "form")
def test_watch_exits_3_while_a_scan_runs_and_0_when_it_has_ended(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    api.on("GET", "/api/scans/7", 200, scan_detail("running"))
    code, running = run(capsys, tmp_path, "watch", "--report", "7", "--for", "0")
    assert code == axcess_env.EXIT_IN_PROGRESS
    assert running["progress"]["stage"] == "Scanning pages"
    # The progress card's own words, not a time worked out from raw seconds.
    assert running["progress"]["says"].startswith("55% checked: 5 of 9 pages")
    assert running["progress"]["time_left"] == "Estimate appears after two pages are checked"
    assert "estimated_time_left" not in running["progress"]

    api.on("GET", "/api/scans/7", 200, scan_detail("completed"))
    code, ended = run(capsys, tmp_path, "watch", "--report", "7", "--for", "0")
    assert code == axcess_env.EXIT_DONE
    assert ended["running"] is False


@pytest.mark.usefixtures("instance", "form")
def test_stop_stops_a_running_scan(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    # As Axcess does: a stop marks a running scan "interrupted".
    api.on("GET", "/api/scans/7", 200, lambda: scan_detail(ended_after_a_stop(api, "interrupted")))
    api.on("POST", "/api/scans/7/cancel", 200, {"ok": True})

    code, stopped = run(capsys, tmp_path, "stop", "--report", "7")

    assert code == axcess_env.EXIT_DONE
    assert stopped["stopped"] is True
    assert len(api.sent("POST", "/api/scans/7/cancel")) == 1


@pytest.mark.usefixtures("instance", "form")
@pytest.mark.parametrize("ended", ["completed", "failed"])
def test_stop_never_calls_a_scan_that_ended_meanwhile_stopped(
    ended: str, tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    # The scan ended by itself between the look and the stop. Axcess still
    # answers "ok", and leaves the scan's own end in place.
    api.on("GET", "/api/scans/7", 200, lambda: scan_detail(ended_after_a_stop(api, ended)))
    api.on("POST", "/api/scans/7/cancel", 200, {"ok": True})

    code, answer = run(capsys, tmp_path, "stop", "--report", "7")

    assert code == axcess_env.EXIT_DONE
    assert answer["stopped"] is False
    assert "ended by itself before the stop reached it" in answer["message"]
    assert len(api.sent("POST", "/api/scans/7/cancel")) == 1


@pytest.mark.usefixtures("instance", "form")
def test_stop_says_so_when_the_scan_had_already_ended(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    # Axcess answers "ok" to a stop for any report (seen on a real instance,
    # 2026-12-02), so the skill must not report an ended scan as stopped.
    api.on("GET", "/api/scans/7", 200, scan_detail("completed"))
    api.on("POST", "/api/scans/7/cancel", 200, {"ok": True})

    code, answer = run(capsys, tmp_path, "stop", "--report", "7")

    assert code == axcess_env.EXIT_DONE
    assert answer["stopped"] is False
    assert answer["status"] == "Complete"
    assert "was not running" in answer["message"]
    assert api.sent("POST", "/api/scans/7/cancel") == []


@pytest.mark.usefixtures("instance")
def test_summary_passes_on_no_element_code_and_no_text_a_page_wrote(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    form: list[tuple[str, dict[str, Any], str | None]],
) -> None:
    api.on("GET", "/api/scans/7", 200, scan_detail("completed"))
    api.on(
        "GET",
        "/api/scans/7/issues",
        200,
        {
            "rows": [
                {
                    "pipeline": "axe",
                    "issue_key": "axe:image-alt",
                    "title": "Images must have alternative text",
                    "impact": "critical",
                    "review_lane": "likely_barrier",
                    "occurrence_count": 24,
                    "page_count": 5,
                    "locations": [{"html_snippet": ELEMENT_CODE}],
                    "evidence_summary": PAGE_TEXT,
                },
                {
                    "pipeline": "alfa",
                    "issue_key": "alfa:sia-r12:cant_tell",
                    "title": f"{ALFA_QUOTE}, the button has no name (Alfa sia-r12)",
                    "wcag_name": "Name, Role, Value",
                    "impact": None,
                    "review_lane": "expert_review",
                    "occurrence_count": 11,
                    "page_count": 3,
                    "locations": [{"html_snippet": ELEMENT_CODE}],
                },
                {
                    # An image issue type carries a level the interface has no
                    # impact name for (seen on a real report, 2026-12-02).
                    "pipeline": "image",
                    "issue_key": "image:unclassified_adequate",
                    "title": "Image with words has matching alt text",
                    "impact": "info",
                    "review_lane": "informational",
                    "occurrence_count": 1,
                    "page_count": 1,
                },
            ]
        },
    )

    code, summary = run(capsys, tmp_path, "summary", "--report", "7")

    assert code == axcess_env.EXIT_DONE
    everything = json.dumps(summary)
    assert ELEMENT_CODE not in everything
    assert PAGE_TEXT not in everything
    assert ALFA_QUOTE not in everything
    assert "Name, Role, Value, a person must decide (Alfa sia-r12)" in summary["text"]
    assert summary["what_was_checked"]["not_selected"] == ["Rule check (Alfa)"]
    # Each check with its status and result, and its limit under them, as
    # the report's own table shows it: the text is shown as printed.
    assert "What was checked: 1 of 3 checks ran\n" in summary["text"]
    assert "  Rule check (axe) | Ran | 5 pages checked\n    Limit: c\n" in summary["text"]
    assert "  Form error check | Did not run | Selected, but did not run\n" in summary["text"]
    # The groups under "Found" are the Issues table's "How sure" groups, and
    # they add up to the totals: every issue type is in exactly one.
    groups = summary["by_how_sure"]
    assert sum(group["issue_types"] for group in groups) == summary["issue_types"] == 3
    assert sum(group["occurrences"] for group in groups) == summary["occurrences"] == 36
    assert "  For information: 1 issue type, 1 occurrence" in summary["text"]
    # An impact is printed only where the interface has a name for it.
    # The numbered rows only: the check lines above them use " | " too.
    lines = {
        line.split(". ", 1)[1].split(" | ")[0]: line
        for line in summary["text"].splitlines()
        if re.match(r"\s+\d+\. ", line)
    }
    assert "| Impact: Critical |" in lines["Images must have alternative text"]
    assert "Impact:" not in lines["Image with words has matching alt text"]
    assert "Impact:" not in lines["Name, Role, Value, a person must decide (Alfa sia-r12)"]
    # The form's code is handed only the fields that are safe to print.
    (report_call,) = [request for command, request, _ in form if command == "report"]
    for row in report_call["rows"]:
        assert set(row) <= {*axcess_scan.ROW_FIELDS, "name"}
        assert row["title"] is None


@pytest.mark.usefixtures("instance", "form")
def test_only_a_check_that_ran_counts_as_ran(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    # Mirrors the report's table: waiting or still checking is not "ran",
    # and "Not recorded" (an older report) is not "did not run".
    scan = scan_detail("running")
    scan["methods_used"] = [
        {"label": "Opened in a browser", "state": "running", "result": "2 pages rendered so far"},
        {"label": "Keyboard check", "state": "waiting", "result": "Selected; waiting to run"},
        {
            "label": "Page code check",
            "state": "coverage_unknown",
            "result": "Coverage not recorded for this older scan",
        },
        {"label": "AI review", "state": "not_selected", "result": "Not selected"},
    ]
    api.on("GET", "/api/scans/7", 200, scan)
    api.on("GET", "/api/scans/7/issues", 200, {"rows": []})

    code, summary = run(capsys, tmp_path, "summary", "--report", "7")

    assert code == axcess_env.EXIT_DONE
    assert summary["what_was_checked"]["checks_ran"] == 0
    assert "What was checked: 0 of 4 checks ran\n" in summary["text"]
    assert "  Opened in a browser | Checking | 2 pages rendered so far\n" in summary["text"]
    assert "  Keyboard check | Waiting | Selected; waiting to run\n" in summary["text"]
    assert "  Page code check | Not recorded |" in summary["text"]
    assert "Not selected for this scan: AI review" in summary["text"]


@pytest.mark.usefixtures("instance", "form")
def test_summary_totals_and_groups_come_from_one_answer(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    # A second request for the totals could see another list: a scan still
    # running, or a person changing an occurrence's status in Axcess. Then
    # the groups by "How sure" would not add up to the totals.
    api.on("GET", "/api/scans/7", 200, scan_detail("running"))
    api.on("GET", "/api/scans/7/issue-counts", 200, {"issue_count": 9, "occurrence_count": 99})
    api.on(
        "GET",
        "/api/scans/7/issues",
        200,
        {
            "rows": [
                {
                    "pipeline": "axe",
                    "issue_key": "axe:image-alt",
                    "title": "Images must have alternative text",
                    "review_lane": "likely_barrier",
                    "occurrence_count": 4,
                    "page_count": 2,
                },
                {
                    "pipeline": "axe",
                    "issue_key": "axe:label",
                    "title": "Form elements must have labels",
                    "review_lane": "expert_review",
                    "occurrence_count": 3,
                    "page_count": 1,
                },
            ]
        },
    )

    code, summary = run(capsys, tmp_path, "summary", "--report", "7")

    assert code == axcess_env.EXIT_DONE, summary
    assert (summary["issue_types"], summary["occurrences"]) == (2, 7)
    groups = summary["by_how_sure"]
    assert sum(group["issue_types"] for group in groups) == 2
    assert sum(group["occurrences"] for group in groups) == 7
    assert api.sent("GET", "/api/scans/7/issue-counts") == []


@pytest.mark.parametrize(
    ("path", "status", "body"),
    [
        ("/api/scans/7/issues", 500, {"detail": "Internal Server Error"}),
        ("/api/scans/7/issues", 200, {"rows": None}),
        (
            "/api/scans/7/issues",
            200,
            {"rows": [{"issue_key": "axe:x", "occurrence_count": "many"}]},
        ),
    ],
)
@pytest.mark.usefixtures("instance", "form")
def test_no_summary_is_made_when_axcess_does_not_return_the_results(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    path: str,
    status: int,
    body: Any,
) -> None:
    # A failed answer read as empty would tell the person nothing was found.
    api.on("GET", "/api/scans/7", 200, scan_detail("completed"))
    api.on("GET", "/api/scans/7/issues", 200, {"rows": []})
    api.on("GET", path, status, body)

    code, refused = run(capsys, tmp_path, "summary", "--report", "7")

    assert code == axcess_env.EXIT_REFUSED
    assert "no summary was made" in refused["message"]
    assert "text" not in refused


@pytest.mark.parametrize(
    ("row", "name"),
    [
        (
            {"pipeline": "axe", "issue_key": "axe:image-alt", "title": "Images  must\nhave alt"},
            "Images must have alt",
        ),
        (
            {
                "pipeline": "alfa",
                "issue_key": "alfa:sia-r1:failed",
                "title": "quoted",
                "wcag_name": "Page Titled",
            },
            "Page Titled (Alfa sia-r1)",
        ),
        (
            {
                "pipeline": "alfa",
                "issue_key": "alfa:sia-r1:cant_tell",
                "title": "quoted",
                "wcag_name": "Page Titled",
            },
            "Page Titled, a person must decide (Alfa sia-r1)",
        ),
        (
            {"pipeline": "alfa", "issue_key": "alfa:sia-r1", "title": "quoted", "wcag_name": None},
            "Rule check (Alfa) (Alfa sia-r1)",
        ),
        (
            {
                "pipeline": "alfa",
                "issue_key": "alfa:<b>x</b>:failed",
                "title": "quoted",
                "wcag_name": "N",
            },
            "N",
        ),
    ],
)
def test_an_issue_type_is_named_from_the_rule_never_from_an_alfa_title(
    row: dict[str, Any], name: str
) -> None:
    """Mirrors ``_heading`` in ``audit/exports/fix_brief.py``."""
    assert axcess_scan.issue_name(row) == name


# --- evidence ---------------------------------------------------------------

REDACTED = {"X-Axcess-Export-Redaction": "best-effort"}


@pytest.mark.usefixtures("instance", "form")
def test_evidence_for_a_report_this_skill_did_not_start_needs_the_persons_yes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    api.on("GET", "/api/scans/7", 200, scan_detail("completed"))
    api.on("GET", "/api/scans/7/export/brief", 200, "# Fix brief\n", REDACTED)

    code, asked = run(capsys, tmp_path, "evidence", "--report", "7")
    assert code == axcess_env.EXIT_NEEDS_PERSON
    assert not api.sent("GET", "/api/scans/7/export/brief")
    assert asked["limits"]

    code, saved = run(capsys, tmp_path, "evidence", "--report", "7", "--agree")
    assert code == axcess_env.EXIT_DONE
    assert Path(saved["saved_to"]).read_text() == "# Fix brief\n"
    # Only its owner can read it.
    assert Path(saved["saved_to"]).stat().st_mode & 0o777 == 0o600


@pytest.mark.usefixtures("instance", "form")
def test_evidence_for_a_sign_in_scan_report_needs_the_persons_yes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    api.on("GET", "/api/scans/21", 200, dict(scan_detail("completed"), id=21))
    home = axcess_env.home_from(str(tmp_path))
    axcess_scan.save_run(home, {"plan_id": "a" * 12, "pathway": "sign-in", "report": 21})

    code, _ = run(capsys, tmp_path, "evidence", "--report", "21")

    assert code == axcess_env.EXIT_NEEDS_PERSON


@pytest.mark.usefixtures("instance", "form")
def test_evidence_for_a_public_scan_this_skill_started_needs_no_second_yes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    api.on("GET", "/api/scans/7", 200, scan_detail("completed"))
    api.on("GET", "/api/scans/7/export/brief", 200, "# Fix brief\n", REDACTED)
    home = axcess_env.home_from(str(tmp_path))
    axcess_scan.save_run(home, {"plan_id": "b" * 12, "pathway": "public", "report": 7})

    code, _ = run(capsys, tmp_path, "evidence", "--report", "7")

    assert code == axcess_env.EXIT_DONE
    (request,) = api.sent("GET", "/api/scans/7/export/brief")
    assert request["query"] == "draft=acknowledged"


@pytest.mark.usefixtures("instance", "form")
def test_a_brief_axcess_did_not_mark_redacted_is_never_saved(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    api.on("GET", "/api/scans/7", 200, scan_detail("completed"))
    api.on("GET", "/api/scans/7/export/brief", 200, "# Not redacted\n")

    code, _ = run(capsys, tmp_path, "evidence", "--report", "7", "--agree")

    assert code == axcess_env.EXIT_REFUSED
    assert not list((tmp_path / "run" / "evidence").glob("*"))


# --- this computer only -----------------------------------------------------


def test_requests_can_only_go_to_this_computer(monkeypatch: pytest.MonkeyPatch) -> None:
    hosts: list[str] = []

    class Recorder(http.client.HTTPConnection):
        def __init__(self, host: str, *args: Any, **kwargs: Any) -> None:
            hosts.append(host)
            super().__init__(host, *args, **kwargs)

        def request(self, *args: Any, **kwargs: Any) -> None:
            raise OSError("not sent")

    monkeypatch.setattr(axcess_env.http.client, "HTTPConnection", Recorder)

    with pytest.raises(axcess_env.Stop) as stopped:
        axcess_env.call(8765, "GET", "/health")

    assert hosts == ["127.0.0.1"]
    assert stopped.value.code == axcess_env.EXIT_UNREACHABLE
    assert axcess_env.health(8765) is None
    assert set(hosts) == {"127.0.0.1"}


def test_without_this_skills_own_instance_nothing_is_sent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, refused = run(capsys, tmp_path, "plan", "--pathway", "public", "--url", "example.test")

    assert code == axcess_env.EXIT_UNREACHABLE
    assert refused["ok"] is False


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        ("A crawl is already running.", "A scan is already running."),
        ("Login scan not found.", "Sign-in scan not found."),
        ("Start a new login scan.", "Start a new sign-in scan."),
    ],
)
def test_server_messages_are_shown_in_the_interfaces_words(said: str, shown: str) -> None:
    assert axcess_scan.plain(said) == shown


# --- the instance -----------------------------------------------------------


def all_tools_found() -> list[dict[str, Any]]:
    return [{"name": name, "required": True, "ok": True} for name in ("git", "uv", "node", "npm")]


def built_checkout(_source: Path) -> dict[str, bool]:
    return {"code": True, "web_packages": True, "web_interface": True, "python_environment": True}


def test_install_without_the_persons_yes_changes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(axcess_env, "find_tools", all_tools_found)
    home = tmp_path / "axcess"

    code = axcess_env.main(["--home", str(home), "install"])
    asked = json.loads(capsys.readouterr().out)

    assert code == axcess_env.EXIT_NEEDS_PERSON
    assert asked["install_would"]
    assert not home.exists()


def test_install_names_a_missing_tool_and_never_installs_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = all_tools_found()
    tools[1]["ok"] = False
    monkeypatch.setattr(axcess_env, "find_tools", lambda: tools)

    code = axcess_env.main(["--home", str(tmp_path / "axcess"), "install", "--agree"])
    asked = json.loads(capsys.readouterr().out)

    assert code == axcess_env.EXIT_NEEDS_PERSON
    assert "uv" in asked["message"]
    assert not (tmp_path / "axcess").exists()


def test_install_refuses_the_data_folder_of_the_code_it_would_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # With --home and --source naming one checkout, the skill's data folder
    # would be the checkout's own, which `make run` there also uses.
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    monkeypatch.setattr(axcess_env, "source_state", built_checkout)

    code = axcess_env.main(
        ["--home", str(checkout), "install", "--source", str(checkout), "--agree"]
    )
    refused = json.loads(capsys.readouterr().out)

    assert code == axcess_env.EXIT_REFUSED
    assert "Two Axcess servers on one data folder" in refused["message"]
    assert not (checkout / "run").exists()


def test_install_refuses_a_database_this_skill_did_not_set_up(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    monkeypatch.setattr(axcess_env, "source_state", built_checkout)
    monkeypatch.setattr(axcess_env, "find_tools", all_tools_found)
    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    (home / "data" / "audit.db").write_bytes(b"")

    for argv in (["install", "--source", str(checkout), "--agree"], ["install", "--agree"]):
        code = axcess_env.main(["--home", str(home), *argv])
        refused = json.loads(capsys.readouterr().out)

        assert code == axcess_env.EXIT_REFUSED, argv
        assert "did not set up" in refused["message"], argv
    assert not (home / "run").exists()


def test_the_axcess_the_skill_starts_takes_no_settings_from_the_agents_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Each of these would send scan content off this computer if Axcess read
    # it. Axcess reads its settings in any letter case.
    monkeypatch.setenv("AUDIT_OLLAMA_BASE_URL", "https://models.example.test")
    monkeypatch.setenv("AUDIT_LLAMA_CPP_ROUTES", '{"vision": "https://models.example.test"}')
    monkeypatch.setenv("audit_webhook_url", "https://hooks.example.test/")
    monkeypatch.setenv("SKILL_TEST_KEPT", "kept")
    home = axcess_env.home_from(str(tmp_path))

    environment = axcess_env._server_environment(home, tmp_path / "app")

    settings = {key for key in environment if key.upper().startswith("AUDIT_")}
    assert settings == {
        "AUDIT_DATA_DIR",
        "AUDIT_DB_PATH",
        "AUDIT_BLOB_DIR",
        "AUDIT_LOG_DIR",
        "AUDIT_ACCESS_TOKEN",
    }
    assert environment["AUDIT_DATA_DIR"] == str(home.data)
    assert environment["SKILL_TEST_KEPT"] == "kept"


def test_start_refuses_while_a_settings_file_is_in_the_data_folder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    home = axcess_env.home_from(str(tmp_path))
    axcess_env.write_json(home.install_record, {"source": str(tmp_path / "app")})
    home.data.mkdir(parents=True)
    (home.data / ".env").write_text("AUDIT_OLLAMA_BASE_URL=https://models.example.test\n")
    monkeypatch.setattr(axcess_env, "source_state", built_checkout)
    monkeypatch.setattr(axcess_env, "load_instance", lambda _home: None)
    started: list[Any] = []
    monkeypatch.setattr(
        axcess_env.subprocess, "Popen", lambda *args, **kwargs: started.append(args)
    )

    code = axcess_env.main(["--home", str(tmp_path), "start"])
    refused = json.loads(capsys.readouterr().out)

    assert code == axcess_env.EXIT_NEEDS_PERSON
    assert refused["settings_file"] == str(home.data / ".env")
    assert started == []


@pytest.mark.parametrize("port", ["0", "80", "65536", "70000", "-5"])
def test_start_refuses_a_port_outside_1024_to_65535(
    port: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started: list[Any] = []
    monkeypatch.setattr(
        axcess_env.subprocess, "Popen", lambda *args, **kwargs: started.append(args)
    )

    code = axcess_env.main(["--home", str(tmp_path / "axcess"), "start", "--port", port])
    refused = json.loads(capsys.readouterr().out)

    assert code == axcess_env.EXIT_BAD_INPUT
    assert "from 1024 to 65535" in refused["message"]
    assert started == []
    assert not (tmp_path / "axcess").exists()


def test_the_ports_start_tries_end_at_65535(monkeypatch: pytest.MonkeyPatch) -> None:
    # Python refuses a port past 65535 with OverflowError, which is not an
    # OSError, so trying one would end start with a traceback.
    tried: list[int] = []

    class TakenPort:
        def __init__(self, *args: object) -> None:
            pass

        def __enter__(self) -> TakenPort:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

        def bind(self, address: tuple[str, int]) -> None:
            tried.append(address[1])
            if not 0 <= address[1] <= 65535:
                raise OverflowError("bind(): port must be 0-65535.")
            raise OSError("Address already in use")

    monkeypatch.setattr(axcess_env.socket, "socket", TakenPort)

    with pytest.raises(axcess_env.Stop) as stopped:
        axcess_env._free_port(65530)

    assert tried == list(range(65530, 65536))
    assert stopped.value.code == axcess_env.EXIT_FAILED
    assert stopped.value.payload["message"] == "No free port was found from 65530 to 65535."


def test_a_failure_report_reads_only_the_end_of_a_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The install and server logs gain a part with every install and start,
    # so reading a whole log to report its last lines would grow with it.
    log = tmp_path / "install.log"
    log.write_text("".join(f"line {n}\n" for n in range(200_000)), encoding="utf-8")
    sizes: list[int] = []

    class CountedReads:
        def __init__(self, handle: Any) -> None:
            self.handle = handle

        def __enter__(self) -> CountedReads:
            return self

        def __exit__(self, *exc: object) -> None:
            self.handle.close()

        def seek(self, *args: int) -> int:
            return int(self.handle.seek(*args))

        def read(self, size: int = -1) -> bytes:
            data = self.handle.read(size)
            sizes.append(len(data))
            return bytes(data)

    monkeypatch.setattr(
        axcess_env,
        "open",
        # CountedReads closes the file it wraps.
        lambda *args, **kwargs: CountedReads(open(*args, **kwargs)),  # noqa: SIM115
        raising=False,
    )

    found = axcess_env.tail(log)

    assert found == [f"line {n}" for n in range(199_975, 200_000)]
    assert sizes
    assert sum(sizes) <= axcess_env.TAIL_BYTES


def test_a_short_log_is_reported_from_its_first_line(tmp_path: Path) -> None:
    log = tmp_path / "server.log"
    log.write_text("first\nsecond\nthird\n", encoding="utf-8")

    assert axcess_env.tail(log) == ["first", "second", "third"]
    assert axcess_env.tail(tmp_path / "missing.log") == []


def test_a_log_tail_after_a_mark_holds_only_what_came_after_it(tmp_path: Path) -> None:
    log = tmp_path / "server.log"
    log.write_text(
        "=== start earlier ===\n"
        "scanned https://example.test/account?session=not-a-real-secret#top\n"
        "=== start now ===\n"
        "Could not open https://example.test/?code=not-a-real-secret.\n",
        encoding="utf-8",
    )

    assert axcess_env.tail(log, since="=== start ") == [
        "Could not open https://example.test/?code=[redacted]."
    ]
    # Every line a failure report shows has its values hidden.
    assert (
        axcess_env.tail(log)[1]
        == "scanned https://example.test/account?session=[redacted]#[redacted]"
    )


def test_a_failed_start_shows_only_its_own_log_lines(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The server log keeps the output of every start, with the page addresses
    # of earlier scans. A failed start shows what this start wrote, and the
    # values in an address never reach chat.
    monkeypatch.setattr(axcess_env, "source_state", built_checkout)
    home = axcess_env.home_from(str(tmp_path))
    axcess_env.write_json(home.install_record, {"source": str(tmp_path / "app")})
    home.server_log.parent.mkdir(parents=True, exist_ok=True)
    home.server_log.write_text(
        "\n=== start earlier ===\nscanned https://example.test/account?session=earlier-secret\n",
        encoding="utf-8",
    )
    real: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen

    def launch(command: list[str], *args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
        if axcess_env.SERVER_MODULE not in command:
            return real(command, *args, **kwargs)
        fails = (
            "print('Could not open https://example.test/?code=this-start-secret'); "
            "raise SystemExit(1)"
        )
        return real([sys.executable, "-c", fails], *args, **kwargs)

    monkeypatch.setattr(axcess_env.subprocess, "Popen", launch)

    code = axcess_env.main(["--home", str(tmp_path), "start"])
    failed = json.loads(capsys.readouterr().out)

    assert code == axcess_env.EXIT_FAILED
    assert failed["message"] == "Axcess stopped while it was starting."
    assert failed["log_tail"] == ["Could not open https://example.test/?code=[redacted]"]
    assert "secret" not in json.dumps(failed)


def test_stop_refuses_while_a_scan_runs(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    quiet_axcess(api)
    api.on("GET", "/api/scans", 200, [{"id": 4, "status": "running"}])
    monkeypatch.setattr(axcess_env, "load_instance", lambda _home: {"pid": 0, "port": api.port})
    killed: list[int] = []
    monkeypatch.setattr(axcess_env.os, "kill", lambda pid, _signal: killed.append(pid))

    code = axcess_env.main(["--home", str(tmp_path), "stop"])
    refused = json.loads(capsys.readouterr().out)

    assert code == axcess_env.EXIT_REFUSED
    assert refused["running_reports"] == [4]
    assert killed == []


def quiet_axcess(api: FakeApi) -> None:
    """Axcess saying clearly that nothing would be lost: no scan runs, no sign-in waits."""
    api.on("GET", "/api/scans", 200, [{"id": 3, "status": "completed"}])
    api.on("GET", "/api/local-sign-ins/current", 200, {"sign_in": None})
    api.on("GET", "/api/google-sign-ins/current", 200, {"sign_in": None})


def test_stop_refuses_while_a_google_sign_in_waits(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # "Sign in to Google for Google files", opened from the New scan form of
    # this Axcess, waits in its own window until the person starts the scan.
    quiet_axcess(api)
    waiting = {"sign_in_id": "g1", "status": "awaiting_authentication", "window_open": True}
    api.on("GET", "/api/google-sign-ins/current", 200, {"sign_in": waiting})
    monkeypatch.setattr(axcess_env, "load_instance", lambda _home: {"pid": 0, "port": api.port})
    killed: list[int] = []
    monkeypatch.setattr(axcess_env.os, "kill", lambda pid, _signal: killed.append(pid))

    code = axcess_env.main(["--home", str(tmp_path), "stop"])
    refused = json.loads(capsys.readouterr().out)

    assert code == axcess_env.EXIT_REFUSED
    assert refused["google_sign_in_waiting"] is True
    assert killed == []


@pytest.mark.parametrize(
    ("path", "status", "body"),
    [
        ("/api/scans", 500, {"detail": "Internal Server Error"}),
        ("/api/scans", 200, {"rows": []}),
        ("/api/local-sign-ins/current", 503, {"detail": "Service Unavailable"}),
        ("/api/google-sign-ins/current", 200, ["not", "an", "answer"]),
    ],
)
def test_stop_refuses_when_axcess_does_not_say_what_would_be_lost(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    status: int,
    body: Any,
) -> None:
    quiet_axcess(api)
    api.on("GET", path, status, body)
    monkeypatch.setattr(axcess_env, "load_instance", lambda _home: {"pid": 0, "port": api.port})
    killed: list[int] = []
    monkeypatch.setattr(axcess_env.os, "kill", lambda pid, _signal: killed.append(pid))

    code = axcess_env.main(["--home", str(tmp_path), "stop"])
    refused = json.loads(capsys.readouterr().out)

    assert code == axcess_env.EXIT_REFUSED
    assert refused["activity_known"] is False
    assert "did not say clearly" in refused["message"]
    assert killed == []


def test_stop_ends_the_server_when_axcess_says_nothing_would_be_lost(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    quiet_axcess(api)
    monkeypatch.setattr(
        axcess_env,
        "load_instance",
        lambda _home: {"pid": 4242, "port": api.port, "process_started": "then"},
    )
    killed: list[int] = []
    monkeypatch.setattr(axcess_env.os, "kill", lambda pid, _signal: killed.append(pid))
    # The server has ended by the time stop looks again.
    monkeypatch.setattr(axcess_env, "_is_our_server", lambda *_args: False)

    code = axcess_env.main(["--home", str(tmp_path), "stop"])
    stopped = json.loads(capsys.readouterr().out)

    assert code == axcess_env.EXIT_DONE
    assert stopped["running"] is False
    assert killed == [4242]


def test_stop_force_never_waits_on_a_question_axcess_does_not_answer(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # /health answers, but the questions about scans and sign-ins time out.
    # An ordinary stop refuses, since nobody can say what would be lost.
    # --force does not ask, so it still stops the server.
    asked: list[str] = []

    def no_answer(_port: int, _method: str, path: str, *_args: Any, **_kwargs: Any) -> Any:
        asked.append(path)
        raise axcess_env.Stop(axcess_env.EXIT_UNREACHABLE, "Axcess did not answer: timed out")

    monkeypatch.setattr(axcess_env, "call", no_answer)
    monkeypatch.setattr(
        axcess_env,
        "load_instance",
        lambda _home: {"pid": 4242, "port": 9, "process_started": "then"},
    )
    killed: list[int] = []
    monkeypatch.setattr(axcess_env.os, "kill", lambda pid, _signal: killed.append(pid))
    # The server has ended by the time stop looks again.
    monkeypatch.setattr(axcess_env, "_is_our_server", lambda *_args: False)

    code = axcess_env.main(["--home", str(tmp_path), "stop"])
    refused = json.loads(capsys.readouterr().out)
    asked_without_force = list(asked)
    force_code = axcess_env.main(["--home", str(tmp_path), "stop", "--force"])
    stopped = json.loads(capsys.readouterr().out)

    assert code == axcess_env.EXIT_REFUSED
    assert refused["activity_known"] is False
    assert "--force" in refused["message"]
    assert asked_without_force == ["/api/scans"]
    assert force_code == axcess_env.EXIT_DONE, stopped
    assert killed == [4242]
    assert asked == asked_without_force


def test_a_record_is_removed_only_while_no_server_holds_the_lock(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A start that ran meanwhile holds the lock, and the record may now be
    # its new server's. Removing it then would leave that server with
    # nothing that can find it.
    home = axcess_env.home_from(str(tmp_path))
    axcess_env.write_json(home.instance_record, {"pid": 0, "port": 9, "data": str(home.data)})

    with axcess_env._holding_the_lock(home):
        held_code = axcess_env.main(["--home", str(tmp_path), "stop"])
        capsys.readouterr()
        kept = home.instance_record.exists()
    free_code = axcess_env.main(["--home", str(tmp_path), "stop"])
    capsys.readouterr()

    assert held_code == free_code == axcess_env.EXIT_DONE
    assert kept is True
    assert not home.instance_record.exists()


def test_another_program_on_the_port_is_not_taken_for_this_skills_axcess(
    tmp_path: Path,
    stand_in_server: subprocess.Popen[bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The port is free when start picks it, but the server binds it seconds
    # later. A program that took it meanwhile answers /health in its place.
    monkeypatch.setattr(
        axcess_env, "health", lambda _port, timeout=2.0: {"status": "ok", "version": "other"}
    )
    home = axcess_env.home_from(str(tmp_path))
    pid = stand_in_server.pid
    axcess_env.write_json(
        home.instance_record,
        {
            "pid": pid,
            "port": 9,
            "process_started": axcess_env._ps(pid, "lstart"),
            "data": str(home.data),
        },
    )
    found: dict[str, Any] = {}
    for name, owners in (("other", {pid + 1}), ("ours", {pid}), ("unknown", None), ("none", set())):
        monkeypatch.setattr(axcess_env, "_listening_pids", lambda _port, owners=owners: owners)
        found[name] = axcess_env.load_instance(home)

    assert found["other"] is None
    assert found["ours"] is not None
    assert found["ours"]["pid"] == pid
    # The server runs as this account, so its own listener is always seen.
    # When none can be seen, or none can be read, it may be another
    # installation's, and no scan is sent to it.
    assert found["unknown"] is None
    assert found["none"] is None


def test_this_process_is_seen_listening_on_its_own_port() -> None:
    # With lsof, or from /proc on Linux without it.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        seen = axcess_env._listening_pids(port)
        from_proc = axcess_env._listening_pids_proc(port)

    assert os.getpid() in (seen or set())
    # /proc exists only on Linux; elsewhere it gives no answer.
    assert from_proc is None or os.getpid() in from_proc


def test_stop_waits_longer_than_axcess_may_take_to_shut_down() -> None:
    source = (REPO / "src" / "audit" / "desktop_server.py").read_text(encoding="utf-8")
    (deadline,) = [
        node.value.value
        for node in ast.parse(source).body
        if isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Constant)
        and any(
            isinstance(target, ast.Name) and target.id == "SHUTDOWN_DEADLINE_S"
            for target in node.targets
        )
    ]
    assert deadline < axcess_env.STOP_WAIT_S


@pytest.fixture
def stand_in_server() -> Iterator[subprocess.Popen[bytes]]:
    """A process whose command line reads like the Axcess this skill starts, on port 9."""
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)", "audit.desktop_server", "--port", "9"]
    )
    try:
        yield process
    finally:
        process.kill()
        process.wait(timeout=10)


def test_only_the_process_launched_then_counts_as_this_skills_server(
    stand_in_server: subprocess.Popen[bytes],
) -> None:
    pid = stand_in_server.pid
    started = axcess_env._ps(pid, "lstart")

    assert started
    assert axcess_env._is_our_server(pid, 9, started) is True
    # A record from before launches were marked, or of an earlier process
    # that had this id: the start time does not match.
    assert axcess_env._is_our_server(pid, 9, None) is False
    assert axcess_env._is_our_server(pid, 9, "Thu Jan 1 00:00:00 1970") is False
    # The same program, given another port, is not the recorded server.
    assert axcess_env._is_our_server(pid, 8765, started) is False
    assert axcess_env._is_our_server(0, 9, started) is False


def test_a_server_that_does_not_answer_keeps_its_record_and_runs_on(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    stand_in_server: subprocess.Popen[bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A busy server is still this skill's. Forgetting it would leave it
    # running with nothing that can find it again.
    monkeypatch.setattr(axcess_env, "health", lambda _port, timeout=2.0: None)
    monkeypatch.setattr(axcess_env, "source_state", built_checkout)
    home = axcess_env.home_from(str(tmp_path))
    pid = stand_in_server.pid
    axcess_env.write_json(home.install_record, {"source": str(tmp_path / "app")})
    record = {
        "pid": pid,
        "port": 9,
        "process_started": axcess_env._ps(pid, "lstart"),
        "data": str(home.data),
    }
    axcess_env.write_json(home.instance_record, record)

    status_code = axcess_env.main(["--home", str(tmp_path), "status"])
    status = json.loads(capsys.readouterr().out)
    stop_code = axcess_env.main(["--home", str(tmp_path), "stop"])
    refused = json.loads(capsys.readouterr().out)
    start_code = axcess_env.main(["--home", str(tmp_path), "start"])
    busy = json.loads(capsys.readouterr().out)

    assert status_code == axcess_env.EXIT_DONE
    assert status["running"] is False
    assert status["not_answering"] is True
    assert stop_code == axcess_env.EXIT_REFUSED
    assert refused["not_answering"] is True
    assert start_code == axcess_env.EXIT_UNREACHABLE
    assert busy["not_answering"] is True
    assert home.instance_record.exists()
    assert stand_in_server.poll() is None

    # With the person's --force, stop ends it and forgets it.
    forced_code = axcess_env.main(["--home", str(tmp_path), "stop", "--force"])
    forced = json.loads(capsys.readouterr().out)

    assert forced_code == axcess_env.EXIT_DONE, forced
    assert stand_in_server.wait(timeout=10) is not None
    assert not home.instance_record.exists()


def launch_stand_ins(monkeypatch: pytest.MonkeyPatch) -> list[subprocess.Popen[bytes]]:
    """Make start launch a stand-in for the Axcess server, on its port and with its lock.

    Every other process starts as usual (``_ps`` runs ``ps``). Returns the
    stand-ins launched, so the test can end them.
    """
    real: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen
    launched: list[subprocess.Popen[bytes]] = []

    def launch(command: list[str], *args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
        if axcess_env.SERVER_MODULE not in command:
            return real(command, *args, **kwargs)
        port = command[command.index("--port") + 1]
        stand_in = [
            sys.executable,
            "-c",
            "import time; time.sleep(60)",
            axcess_env.SERVER_MODULE,
            "--port",
            port,
        ]
        process = real(stand_in, *args, **kwargs)
        launched.append(process)
        return process

    monkeypatch.setattr(axcess_env.subprocess, "Popen", launch)
    return launched


def end_stand_ins(launched: list[subprocess.Popen[bytes]]) -> None:
    for process in launched:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=10)


def test_a_start_cut_off_while_it_waits_leaves_a_server_status_and_stop_can_find(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The server runs in its own session and holds the instance lock. If the
    # start command is cut off while it waits for the first answer (a tool's
    # time limit, Ctrl-C), the record written at launch is how status, stop
    # and the next start find it.
    launched = launch_stand_ins(monkeypatch)
    monkeypatch.setattr(axcess_env, "source_state", built_checkout)
    home = axcess_env.home_from(str(tmp_path))
    axcess_env.write_json(home.install_record, {"source": str(tmp_path / "app")})

    def cut_off(_port: int, timeout: float = 2.0) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(axcess_env, "health", cut_off)
    try:
        with pytest.raises(KeyboardInterrupt):
            axcess_env.main(["--home", str(tmp_path), "start"])
        capsys.readouterr()
        (server,) = launched
        record = axcess_env.read_json(home.instance_record)

        assert record is not None
        assert record["pid"] == server.pid
        assert server.poll() is None
        assert axcess_env._lock_held(home) is True

        monkeypatch.setattr(axcess_env, "health", lambda _port, timeout=2.0: None)
        status_code = axcess_env.main(["--home", str(tmp_path), "status"])
        status = json.loads(capsys.readouterr().out)
        start_code = axcess_env.main(["--home", str(tmp_path), "start"])
        busy = json.loads(capsys.readouterr().out)

        assert status_code == axcess_env.EXIT_DONE
        assert status["not_answering"] is True
        assert status["pid"] == server.pid
        assert "may still be starting" in status["message"]
        assert start_code == axcess_env.EXIT_UNREACHABLE
        assert busy["pid"] == server.pid
        assert len(launched) == 1

        forced_code = axcess_env.main(["--home", str(tmp_path), "stop", "--force"])
        forced = json.loads(capsys.readouterr().out)

        assert forced_code == axcess_env.EXIT_DONE, forced
        assert server.wait(timeout=10) is not None
        assert not home.instance_record.exists()
    finally:
        end_stand_ins(launched)


def test_a_start_that_cannot_record_its_server_stops_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Until its record is written, nothing could find the server again, so a
    # failure before then stops it rather than leaving it holding the lock.
    launched = launch_stand_ins(monkeypatch)
    monkeypatch.setattr(axcess_env, "source_state", built_checkout)
    home = axcess_env.home_from(str(tmp_path))
    axcess_env.write_json(home.install_record, {"source": str(tmp_path / "app")})
    real_ps = axcess_env._ps

    def cut_off_reading_the_start_time(pid: int, field: str) -> str | None:
        if field == "lstart":
            raise KeyboardInterrupt
        return real_ps(pid, field)

    monkeypatch.setattr(axcess_env, "_ps", cut_off_reading_the_start_time)
    try:
        with pytest.raises(KeyboardInterrupt):
            axcess_env.main(["--home", str(tmp_path), "start"])
        capsys.readouterr()
        (server,) = launched

        assert server.wait(timeout=10) is not None
        assert not home.instance_record.exists()
        assert axcess_env._lock_held(home) is False
    finally:
        end_stand_ins(launched)


def test_install_refuses_while_axcess_runs_from_that_home(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import fcntl

    monkeypatch.setattr(axcess_env, "find_tools", all_tools_found)
    home = axcess_env.home_from(str(tmp_path / "axcess"))
    home.run.mkdir(parents=True)
    # A running server holds this lock for as long as it runs.
    with open(home.lock, "a+b") as held:
        fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        code = axcess_env.main(["--home", str(home.root), "install", "--agree"])
    refused = json.loads(capsys.readouterr().out)

    assert code == axcess_env.EXIT_REFUSED
    assert "axcess_env.py stop" in refused["message"]
    assert not home.app.exists()


def test_install_holds_the_instance_lock_while_it_works(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # A start during an install would launch a server on half-installed code.
    monkeypatch.setattr(axcess_env, "find_tools", all_tools_found)
    home = axcess_env.home_from(str(tmp_path / "axcess"))
    held_while_working: list[bool] = []

    def first_step(_home: Any, _commit: str, resuming: bool = False) -> list[dict[str, Any]]:
        held_while_working.append(axcess_env._lock_held(home))
        raise axcess_env.Stop(axcess_env.EXIT_FAILED, "Stopped here for this test.")

    monkeypatch.setattr(axcess_env, "_fetch_code", first_step)

    code = axcess_env.main(["--home", str(home.root), "install", "--agree"])
    capsys.readouterr()

    assert code == axcess_env.EXIT_FAILED
    assert held_while_working == [True]
    assert axcess_env._lock_held(home) is False


def test_an_unfinished_install_is_never_started(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # An install that stopped partway, an upgrade included, can hold code,
    # packages and a web interface from different versions.
    monkeypatch.setattr(axcess_env, "source_state", built_checkout)
    monkeypatch.setattr(axcess_env, "load_instance", lambda _home: None)
    home = axcess_env.home_from(str(tmp_path))
    axcess_env.write_json(
        home.install_record,
        {
            "source": str(tmp_path / "app"),
            "commit": "c" * 40,
            "own_download": True,
            "state": "installing",
        },
    )

    code = axcess_env.main(["--home", str(tmp_path), "start"])
    refused = json.loads(capsys.readouterr().out)
    status_code = axcess_env.main(["--home", str(tmp_path), "status"])
    status = json.loads(capsys.readouterr().out)

    assert code == axcess_env.EXIT_NEEDS_PERSON
    assert "did not finish" in refused["message"]
    assert not home.instance_record.exists()
    assert axcess_env.installed(home) is None
    assert status_code == axcess_env.EXIT_DONE
    assert status["installed"] is False
    assert status["install_unfinished"] is True


def test_install_marks_itself_unfinished_until_its_last_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(axcess_env, "find_tools", all_tools_found)
    monkeypatch.setattr(axcess_env, "source_state", built_checkout)
    home = axcess_env.home_from(str(tmp_path / "axcess"))
    seen: list[Any] = []

    def first_step_fails(_home: Any, _commit: str, resuming: bool = False) -> list[dict[str, Any]]:
        seen.append((axcess_env.read_json(home.install_record) or {}).get("state"))
        raise axcess_env.Stop(axcess_env.EXIT_FAILED, "The download stopped.")

    monkeypatch.setattr(axcess_env, "_fetch_code", first_step_fails)

    code = axcess_env.main(["--home", str(home.root), "install", "--agree"])
    capsys.readouterr()

    assert code == axcess_env.EXIT_FAILED
    assert seen == ["installing"]
    assert (axcess_env.read_json(home.install_record) or {}).get("state") == "installing"
    assert axcess_env.installed(home) is None


def test_a_refused_install_leaves_the_previous_install_as_it_was(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(axcess_env, "find_tools", all_tools_found)
    home = axcess_env.home_from(str(tmp_path / "axcess"))
    previous = {
        "source": str(home.app),
        "commit": "a" * 40,
        "own_download": True,
        "state": "installed",
    }
    axcess_env.write_json(home.install_record, previous)

    def refused(_home: Any, _commit: str, resuming: bool = False) -> list[dict[str, Any]]:
        raise axcess_env.Stop(axcess_env.EXIT_REFUSED, "The code folder was left alone.")

    monkeypatch.setattr(axcess_env, "_fetch_code", refused)

    code = axcess_env.main(["--home", str(home.root), "install", "--agree"])
    capsys.readouterr()

    assert code == axcess_env.EXIT_REFUSED
    assert axcess_env.read_json(home.install_record) == previous


def test_install_steps_use_axcess_own_environment(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # uv sync installs into the environment these name, and removes every
    # package that Axcess's lock does not list.
    other = tmp_path / "other"
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", str(other / ".venv"))
    monkeypatch.setenv("VIRTUAL_ENV", str(other / ".venv"))
    monkeypatch.setenv("UV_PROJECT", str(other))
    monkeypatch.setattr(axcess_env, "find_tools", all_tools_found)
    monkeypatch.setattr(axcess_env, "_fetch_code", lambda _home, _commit, resuming=False: [])
    monkeypatch.setattr(
        axcess_env,
        "source_state",
        lambda _source: {
            "code": True,
            "web_packages": False,
            "web_interface": False,
            "python_environment": False,
        },
    )
    steps: list[tuple[list[str], dict[str, str]]] = []

    def step(
        _home: Any, name: str, command: list[str], _cwd: Path, env: dict[str, str] | None = None
    ) -> dict[str, Any]:
        steps.append((command, dict(env or {})))
        return {"step": name, "seconds": 0.0}

    monkeypatch.setattr(axcess_env, "_step", step)
    home = axcess_env.home_from(str(tmp_path / "axcess"))

    code = axcess_env.main(["--home", str(home.root), "install", "--agree"])
    capsys.readouterr()

    (uv_env,) = [env for command, env in steps if command[:2] == ["uv", "sync"]]
    assert code == axcess_env.EXIT_DONE
    assert uv_env["UV_PROJECT_ENVIRONMENT"] == str(home.app / ".venv")
    assert "VIRTUAL_ENV" not in uv_env
    assert "UV_PROJECT" not in uv_env
    assert (axcess_env.read_json(home.install_record) or {}).get("state") == "installed"


def test_start_launches_nothing_when_an_install_changed_axcess_meanwhile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # start reads the install record before it takes the lock that an
    # install holds while it changes the code. An install that stopped
    # part-way in between would have the server start mismatched code and
    # packages, so the record is read again under the lock.
    home = axcess_env.home_from(str(tmp_path))
    before = {"source": str(tmp_path / "app"), "commit": "a" * 40, "state": "installed"}
    reads: list[dict[str, Any] | None] = [before, None]
    monkeypatch.setattr(axcess_env, "installed", lambda _home: reads.pop(0))
    monkeypatch.setattr(axcess_env, "load_instance", lambda _home: None)
    monkeypatch.setattr(axcess_env, "_refuse_shared_data", lambda _home, _source: None)
    launched: list[Any] = []
    monkeypatch.setattr(
        axcess_env.subprocess, "Popen", lambda *args, **_kwargs: launched.append(args)
    )

    code = axcess_env.main(["--home", str(tmp_path), "start"])
    refused = json.loads(capsys.readouterr().out)

    assert code == axcess_env.EXIT_REFUSED
    assert "Run start again" in refused["message"]
    assert launched == []
    assert reads == []
    assert not axcess_env._lock_held(home)


def test_start_says_to_wait_while_an_install_is_running(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # "The last install did not finish" would be wrong while it still runs.
    home = axcess_env.home_from(str(tmp_path))
    axcess_env.write_json(
        home.install_record, {"source": str(tmp_path / "app"), "state": "installing"}
    )

    with axcess_env._holding_the_lock(home):
        code = axcess_env.main(["--home", str(tmp_path), "start"])
    waiting = json.loads(capsys.readouterr().out)

    assert code == axcess_env.EXIT_IN_PROGRESS
    assert "being installed right now" in waiting["message"]


def test_start_waits_for_an_install_under_way(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(axcess_env, "source_state", built_checkout)
    monkeypatch.setattr(axcess_env, "load_instance", lambda _home: None)
    home = axcess_env.home_from(str(tmp_path))
    axcess_env.write_json(home.install_record, {"source": str(tmp_path / "app")})

    with axcess_env._holding_the_lock(home):
        code = axcess_env.main(["--home", str(tmp_path), "start"])
    refused = json.loads(capsys.readouterr().out)

    assert code == axcess_env.EXIT_UNREACHABLE
    assert "an install that is under way" in refused["message"]
    assert not home.instance_record.exists()


def test_a_record_from_another_home_is_never_used(
    tmp_path: Path, stand_in_server: subprocess.Popen[bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        axcess_env, "health", lambda _port, timeout=2.0: {"status": "ok", "version": "test"}
    )
    pid = stand_in_server.pid
    # The stand-in is the process listening on its port.
    monkeypatch.setattr(axcess_env, "_listening_pids", lambda _port: {pid})
    this = axcess_env.home_from(str(tmp_path / "this"))
    other = axcess_env.home_from(str(tmp_path / "other"))
    record = {"pid": pid, "port": 9, "process_started": axcess_env._ps(pid, "lstart")}
    axcess_env.write_json(this.instance_record, dict(record, data=str(this.data)))
    # The same record copied to another home still names this home's data.
    axcess_env.write_json(other.instance_record, dict(record, data=str(this.data)))

    found = axcess_env.load_instance(this)

    assert found is not None
    assert found["pid"] == pid
    assert axcess_env.load_instance(other) is None


def test_a_session_on_another_computer_has_no_screen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SSH_CONNECTION", "192.0.2.1 50000 192.0.2.2 22")

    assert axcess_env.screen()["available"] is False


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("v24.8.0", (24, 8, 0)),
        ("git version 2.54.0 (Apple Git-157)", (2, 54, 0)),
        ("uv 0.11.7 (Homebrew)", (0, 11, 7)),
        (None, ()),
    ],
)
def test_version_numbers_are_read_from_what_a_tool_prints(
    text: str | None, numbers: tuple[int, ...]
) -> None:
    assert axcess_env._numbers(text) == numbers


def test_the_home_folder_can_be_set_by_the_person(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AXCESS_HOME", str(tmp_path / "elsewhere"))

    assert axcess_env.home_from(None).root == (tmp_path / "elsewhere").resolve()
    assert axcess_env.home_from(str(tmp_path / "named")).root == (tmp_path / "named").resolve()


# --- the files themselves ---------------------------------------------------


@pytest.mark.parametrize("script", ["axcess_env.py", "axcess_scan.py"])
def test_the_scripts_run_on_the_python_a_mac_ships(script: str) -> None:
    """They run before Axcess is installed, on ``python3`` 3.9 at the oldest."""
    ast.parse((SCRIPTS / script).read_text(encoding="utf-8"), feature_version=(3, 9))


def test_the_pinned_version_is_one_full_commit_id() -> None:
    assert re.fullmatch(r"[0-9a-f]{40}", axcess_env.PINNED_COMMIT)


def skill_folders() -> list[Path]:
    return sorted(path.parent for path in SKILLS.glob("*/SKILL.md"))


def test_there_is_at_least_the_scan_skill() -> None:
    assert SKILLS / "axcess-scan" in skill_folders()


@pytest.mark.parametrize("folder", skill_folders(), ids=lambda path: path.name)
def test_each_skill_names_itself_as_its_folder_and_says_when_to_use_it(folder: Path) -> None:
    text = (folder / "SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---\n")
    front = text.split("---\n", 2)[1]
    fields = dict(re.findall(r'^(name|description): "(.*)"$', front, flags=re.MULTILINE))
    assert fields["name"] == folder.name
    assert 0 < len(fields["description"]) <= 1024
    # Only these two keys: other agents that read skills expect no more.
    assert re.findall(r"^(\w+):", front, flags=re.MULTILINE) == ["name", "description"]


def test_nothing_under_skills_uses_an_em_dash_or_an_en_dash() -> None:
    """CONTRIBUTING.md: plain punctuation in everything a person reads."""
    found = []
    for path in sorted(SKILLS.rglob("*")):
        if path.is_file() and path.suffix in {".md", ".py", ".mjs", ".json", ".yaml", ".sh"}:
            text = path.read_text(encoding="utf-8")
            if "\u2014" in text or "\u2013" in text:
                found.append(str(path.relative_to(REPO)))
    assert found == []


def test_the_plugin_manifest_loads_every_skill_folder() -> None:
    manifest = json.loads((SKILLS / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    marketplace = json.loads(
        (REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8")
    )

    assert manifest["skills"] == "."
    (entry,) = marketplace["plugins"]
    assert entry["source"] == "./skills"
    assert entry["name"] == manifest["name"]


# --- a stop that has to be forced --------------------------------------------


@pytest.fixture
def stubborn_server() -> Iterator[subprocess.Popen[bytes]]:
    """A stand-in server that ignores the request to stop (SIGTERM), as a hung Axcess can.

    Started in a session of its own, as ``start`` launches the real one, so
    it leads its own process group.
    """
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            "print('ready', flush=True); time.sleep(60)",
            "audit.desktop_server",
            "--port",
            "9",
        ],
        stdout=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        assert process.stdout is not None
        assert process.stdout.readline().strip() == b"ready"
        yield process
    finally:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        process.wait(timeout=10)


def test_stop_force_ends_an_axcess_that_ignores_the_request_to_stop(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    stubborn_server: subprocess.Popen[bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # --force is for a server that does not answer, and such a server may
    # ignore SIGTERM too. After the wait, it is ended at once (SIGKILL).
    monkeypatch.setattr(axcess_env, "STOP_WAIT_S", 1)
    monkeypatch.setattr(axcess_env, "health", lambda _port, timeout=2.0: None)
    home = axcess_env.home_from(str(tmp_path))
    pid = stubborn_server.pid
    axcess_env.write_json(
        home.instance_record,
        {
            "pid": pid,
            "port": 9,
            "process_started": axcess_env._ps(pid, "lstart"),
            "data": str(home.data),
        },
    )

    code = axcess_env.main(["--home", str(tmp_path), "stop", "--force"])
    stopped = json.loads(capsys.readouterr().out)

    assert code == axcess_env.EXIT_DONE, stopped
    assert stopped["ended_at_once"] is True
    assert stubborn_server.wait(timeout=10) == -signal.SIGKILL
    assert not home.instance_record.exists()


# --- Alfa packages and the version they belong to ----------------------------


@pytest.fixture
def quiet_install(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Install with every download stood in for. Returns the names of the steps run."""
    names: list[str] = []
    monkeypatch.setattr(axcess_env, "find_tools", all_tools_found)
    monkeypatch.setattr(axcess_env, "_fetch_code", lambda _home, _commit, resuming=False: [])
    monkeypatch.setattr(axcess_env, "source_state", built_checkout)

    def step(
        _home: Any, name: str, _command: list[str], _cwd: Path, env: dict[str, str] | None = None
    ) -> dict[str, Any]:
        names.append(name)
        return {"step": name, "seconds": 0.0}

    monkeypatch.setattr(axcess_env, "_step", step)
    return names


def old_alfa_install(home: axcess_env.Home, commit: str) -> Path:
    """A finished install of ``commit`` that set up Alfa: its record, and its packages."""
    packages = home.app / axcess_env.ALFA_RUNNER / "node_modules"
    (packages / "@siteimprove" / "alfa-act").mkdir(parents=True)
    axcess_env.write_json(
        home.install_record,
        {
            "source": str(home.app),
            "commit": commit,
            "own_download": True,
            "alfa": True,
            "state": "installed",
        },
    )
    return packages


def test_installing_another_version_removes_the_old_versions_alfa(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], quiet_install: list[str]
) -> None:
    # Alfa's packages sit outside git, so a new version would otherwise run
    # with the old version's: Axcess offers Alfa whenever they are there.
    home = axcess_env.home_from(str(tmp_path / "axcess"))
    packages = old_alfa_install(home, "a" * 40)

    asked_code = axcess_env.main(["--home", str(home.root), "install", "--commit", "b" * 40])
    asked = json.loads(capsys.readouterr().out)
    code = axcess_env.main(["--home", str(home.root), "install", "--agree", "--commit", "b" * 40])
    done = json.loads(capsys.readouterr().out)

    assert asked_code == axcess_env.EXIT_NEEDS_PERSON
    assert any("Remove the second rule check tool" in line for line in asked["install_would"])
    assert code == axcess_env.EXIT_DONE, done
    assert not packages.exists()
    assert "--with-alfa" in done["message"]
    record = axcess_env.read_json(home.install_record) or {}
    assert record["alfa"] is False
    assert record["alfa_commit"] is None
    assert "Download the second rule check tool" not in quiet_install


def test_installing_the_same_version_again_keeps_its_alfa(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], quiet_install: list[str]
) -> None:
    home = axcess_env.home_from(str(tmp_path / "axcess"))
    packages = old_alfa_install(home, "a" * 40)

    code = axcess_env.main(["--home", str(home.root), "install", "--agree", "--commit", "a" * 40])
    done = json.loads(capsys.readouterr().out)

    assert code == axcess_env.EXIT_DONE, done
    assert packages.is_dir()
    record = axcess_env.read_json(home.install_record) or {}
    assert record["alfa"] is True
    assert record["alfa_commit"] == "a" * 40
    assert "Download the second rule check tool" not in quiet_install


# --- evidence stays with its owner -------------------------------------------


def test_the_evidence_folders_are_kept_to_their_owner(tmp_path: Path) -> None:
    # The database, screenshots and saved fix briefs can show pages from
    # behind a sign-in. Other accounts on this computer must not read them,
    # including in folders made before this was kept.
    for name in ("data", "run"):
        (tmp_path / name).mkdir()
        os.chmod(tmp_path / name, 0o755)  # noqa: S103 - as an older install left it
    os.chmod(tmp_path, 0o755)  # noqa: S103 - a home folder others may read
    axcess_env.write_json(tmp_path / "run" / "install.json", {"source": str(tmp_path / "app")})

    home = axcess_env.home_from(str(tmp_path))

    assert home.data.stat().st_mode & 0o777 == 0o700
    assert home.run.stat().st_mode & 0o777 == 0o700
    # The home folder itself is left alone: AXCESS_HOME may name a shared one.
    assert tmp_path.stat().st_mode & 0o777 == 0o755


def test_folders_outside_a_skill_home_are_left_as_they_are(tmp_path: Path) -> None:
    # A home this skill did not install, such as a checkout named with
    # --home, may keep data that another Axcess or a service account reads.
    for name in ("data", "run"):
        (tmp_path / name).mkdir()
        os.chmod(tmp_path / name, 0o755)  # noqa: S103 - another Axcess's folders

    axcess_env.home_from(str(tmp_path))

    assert (tmp_path / "data").stat().st_mode & 0o777 == 0o755
    assert (tmp_path / "run").stat().st_mode & 0o777 == 0o755


def test_install_makes_its_folders_for_their_owner_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], quiet_install: list[str]
) -> None:
    home = axcess_env.home_from(str(tmp_path / "axcess"))

    code = axcess_env.main(["--home", str(home.root), "install", "--agree"])
    capsys.readouterr()

    assert code == axcess_env.EXIT_DONE
    assert home.data.stat().st_mode & 0o777 == 0o700
    assert home.run.stat().st_mode & 0o777 == 0o700


# --- an install that was stopped part-way ------------------------------------

GIT = shutil.which("git")


def _git_here(cwd: Path, *args: str) -> str:
    """One of this test's own git commands, on a temporary repository."""
    assert GIT is not None
    done = subprocess.run(  # noqa: S603 - fixed commands on a temporary repository
        [GIT, *args], cwd=cwd, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


@pytest.fixture
def local_origin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    """A stand-in for Axcess's repository: two versions, fetched by commit id."""
    if GIT is None:
        pytest.skip("git is not installed")
    work = tmp_path / "work"
    work.mkdir()
    _git_here(work, "init", "-q")
    _git_here(work, "config", "user.email", "tests@example.test")
    _git_here(work, "config", "user.name", "Tests")
    (work / "a.txt").write_text("one\n")
    _git_here(work, "add", ".")
    _git_here(work, "commit", "-qm", "one")
    first = _git_here(work, "rev-parse", "HEAD")
    (work / "a.txt").write_text("two\n")
    _git_here(work, "commit", "-qam", "two")
    second = _git_here(work, "rev-parse", "HEAD")
    bare = tmp_path / "origin.git"
    _git_here(tmp_path, "clone", "-q", "--bare", str(work), str(bare))
    _git_here(bare, "config", "uploadpack.allowAnySHA1InWant", "true")
    monkeypatch.setattr(axcess_env, "REPO_URL", "file://" + str(bare))
    monkeypatch.setattr(axcess_env, "say", lambda _text: None)
    return first, second


def test_an_install_stopped_after_making_its_folder_continues(
    tmp_path: Path, local_origin: tuple[str, str]
) -> None:
    first, _second = local_origin
    home = axcess_env.home_from(str(tmp_path / "axcess"))
    home.app.mkdir(parents=True)
    _git_here(home.app, "init", "-q")

    # Without an unfinished install, it could be someone else's repository.
    with pytest.raises(axcess_env.Stop):
        axcess_env._fetch_code(home, first)
    axcess_env._fetch_code(home, first, resuming=True)

    assert _git_here(home.app, "rev-parse", "HEAD") == first


def test_an_install_stopped_while_switching_versions_puts_the_files_back(
    tmp_path: Path, local_origin: tuple[str, str]
) -> None:
    first, second = local_origin
    home = axcess_env.home_from(str(tmp_path / "axcess"))
    axcess_env._fetch_code(home, first)
    (home.app / "a.txt").write_text("tw")  # half-written by the stopped switch

    with pytest.raises(axcess_env.Stop) as refused:
        axcess_env._fetch_code(home, second)
    axcess_env._fetch_code(home, second, resuming=True)

    # Without an unfinished install, the change could be someone's own work.
    assert "changed by hand" in refused.value.payload["message"]
    assert _git_here(home.app, "rev-parse", "HEAD") == second
    assert (home.app / "a.txt").read_text() == "two\n"


def test_a_stopped_installs_git_lock_is_cleared_once_it_is_old(
    tmp_path: Path, local_origin: tuple[str, str]
) -> None:
    first, second = local_origin
    home = axcess_env.home_from(str(tmp_path / "axcess"))
    axcess_env._fetch_code(home, first)
    lock = home.app / ".git" / "index.lock"
    lock.write_text("")

    # A young lock may belong to a git command still at work.
    with pytest.raises(axcess_env.Stop) as waiting:
        axcess_env._fetch_code(home, second, resuming=True)
    old = time.time() - axcess_env.GIT_LOCK_STALE_S - 60
    os.utime(lock, (old, old))
    axcess_env._fetch_code(home, second, resuming=True)

    assert "may still be working" in waiting.value.payload["message"]
    assert _git_here(home.app, "rev-parse", "HEAD") == second


# --- a quick retry, and passwords in web addresses ---------------------------


@pytest.mark.usefixtures("instance", "form")
def test_a_quick_retry_keeps_looking_for_a_report_on_its_way(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Axcess makes the report while it handles the start, which a quick
    # retry can get to first. The retry looks again before saying none.
    api.on("POST", "/api/scans", 201, {"scan_id": 7})
    plan_id = public_plan(capsys, tmp_path)
    lose_the_answer_to_one_start(monkeypatch, arrived=False)
    run(capsys, tmp_path, "start", "--plan-id", plan_id)
    looks: list[int | None] = [None, None, 7]
    monkeypatch.setattr(axcess_scan, "_earlier_start", lambda _port, _plan, _sent: looks.pop(0))
    monkeypatch.setattr(axcess_scan, "EARLIER_START_WAIT_S", 60.0)
    monkeypatch.setattr(axcess_scan.time, "sleep", lambda _seconds: None)
    stored_as(api, 7, "public", plan_body(tmp_path, plan_id))

    code, found = run(capsys, tmp_path, "start", "--plan-id", plan_id)

    assert code == axcess_env.EXIT_DONE, found
    assert found["report"] == 7
    assert looks == []
    assert api.sent("POST", "/api/scans") == []


@pytest.mark.usefixtures("instance", "form")
@pytest.mark.parametrize(
    "address",
    [
        "https://someone:not-a-real-secret@example.test/",
        "someone:not-a-real-secret@example.test",
        # The form completes "//host" to "https://host", and a browser reads
        # "https:/host" and "https:\\host" as "https://host".
        "//someone:not-a-real-secret@example.test/",
        "https:/someone:not-a-real-secret@example.test/",
        "https:\\someone:not-a-real-secret@example.test/",
        "https://someone:not-a-real-secret\t@example.test/",
    ],
)
def test_an_address_with_a_password_is_never_planned_saved_or_sent(
    address: str, tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    code, refused = run(capsys, tmp_path, "plan", "--pathway", "public", "--url", address)

    assert code == axcess_env.EXIT_BAD_INPUT
    assert "not-a-real-secret" not in json.dumps(refused)
    assert api.requests == []
    assert not (tmp_path / "run" / "plans").exists() or not any(
        (tmp_path / "run" / "plans").iterdir()
    )


@pytest.mark.usefixtures("instance", "form")
def test_summary_and_evidence_never_pass_on_a_password_in_an_address(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], api: FakeApi
) -> None:
    # A report started elsewhere, for example from the app, may carry one.
    with_userinfo = "https://someone:not-a-real-secret@example.test/"
    api.on("GET", "/api/scans/7", 200, dict(scan_detail("completed"), seed_url=with_userinfo))
    api.on("GET", "/api/scans/7/issues", 200, {"rows": []})
    brief = (
        f"# Fix brief for {with_userinfo}\n"
        '<a href="//someone:not-a-real-secret@example.test/a">A</a>\n'
        "Also: _https://someone:not@a-real-secret@example.test/b_\n"
    )
    api.on("GET", "/api/scans/7/export/brief", 200, brief, REDACTED)

    code, summary = run(capsys, tmp_path, "summary", "--report", "7")
    evidence_code, saved = run(capsys, tmp_path, "evidence", "--report", "7", "--agree")

    assert code == axcess_env.EXIT_DONE, summary
    assert "not-a-real-secret" not in json.dumps(summary)
    assert "https://example.test/" in summary["text"]
    assert evidence_code == axcess_env.EXIT_DONE, saved
    saved_text = Path(saved["saved_to"]).read_text()
    assert "real-secret" not in saved_text
    assert '<a href="//example.test/a">A</a>' in saved_text


@pytest.mark.parametrize(
    ("address", "carries", "without"),
    [
        ("https://someone:not-a-real-secret@example.test/", True, "https://example.test/"),
        ("someone:not-a-real-secret@example.test", True, "example.test"),
        ("https://someone@example.test/", True, "https://example.test/"),
        # A password can hold "(", ")" and "'" as they are.
        ("https://someone:it's(not-a-real-secret)@example.test/", True, "https://example.test/"),
        ("//someone:not-a-real-secret@example.test/", True, "//example.test/"),
        ("https:/someone:not-a-real-secret@example.test/", True, "https:/example.test/"),
        ("https:\\\\someone:not-a-real-secret@example.test\\", True, "https:\\\\example.test\\"),
        ("https:someone:not-a-real-secret@example.test", True, "https:example.test"),
        # The last "@" ends the password, as a browser reads it.
        ("HTTPS://someone:not@a-real-secret@example.test/", True, "HTTPS://example.test/"),
        # A browser drops a tab or line break anywhere in an address.
        ("https://some\tone:not-a-real-secret@example.test/", True, "https://example.test/"),
        ("https://example.test/a@b", False, "https://example.test/a@b"),
        ("https://example.test/?next=a@b", False, "https://example.test/?next=a@b"),
        ("example.test/path", False, "example.test/path"),
        ("localhost:8000/a@b", False, "localhost:8000/a@b"),
    ],
)
def test_a_user_name_or_password_in_an_address_is_recognized(
    address: str, carries: bool, without: str
) -> None:
    assert axcess_env.has_credentials(address) is carries
    assert axcess_env.without_credentials(address) == without


def test_addresses_in_text_lose_their_user_name_and_password() -> None:
    text = (
        "Page: [Home](https://someone:not-a-real-secret@example.test/a)\n"
        '<a href="//someone:not-a-real-secret@example.test/">Home</a> '
        "_https://someone:not@a-real-secret@example.test_ "
        "(https://someone:it's(not-a-real-secret)@example.test) "
        "Write to someone@example.test."
    )

    assert axcess_env.without_credentials(text) == (
        "Page: [Home](https://example.test/a)\n"
        '<a href="//example.test/">Home</a> '
        "_https://example.test_ "
        "(https://example.test) "
        "Write to someone@example.test."
    )


def test_nothing_printed_repeats_a_password_in_an_address(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Whatever a result holds, from Axcess or a scanned page, passes here.
    axcess_env.emit(
        {
            "message": "Could not open https://someone:not-a-real-secret@example.test/.",
            "pages": ["//someone:not-a-real-secret@example.test/a"],
        }
    )
    axcess_env.say("Fetching https://someone:not-a-real-secret@example.test/")

    printed = capsys.readouterr()
    assert "not-a-real-secret" not in printed.out + printed.err
    assert json.loads(printed.out)["message"] == "Could not open https://example.test/."
    assert "https://example.test/" in printed.err


@pytest.mark.parametrize(
    ("text", "hidden"),
    [
        (
            "https://example.test/a?token=not-a-real-secret&page=2",
            "https://example.test/a?token=[redacted]&page=[redacted]",
        ),
        (
            "https://example.test/#access_token=not-a-real-secret",
            "https://example.test/#[redacted]",
        ),
        (
            "Could not open https://example.test/?sid=not-a-real-secret.",
            "Could not open https://example.test/?sid=[redacted].",
        ),
        (
            'navigating to "//example.test/?code=not-a-real-secret", waiting',
            'navigating to "//example.test/?code=[redacted]", waiting',
        ),
        ("https://example.test/?not-a-real-secret", "https://example.test/?[redacted]"),
        ("https://example.test/?q=&page=", "https://example.test/?q=&page="),
        ("https://example.test/a/b.html", "https://example.test/a/b.html"),
        ("Why? Step #2 failed.", "Why? Step #2 failed."),
        # A query or fragment can hold brackets and quotes as they are. Only
        # the brackets and punctuation that close the sentence stay outside.
        (
            "https://example.test/#/account?session=(not-a-real-secret)",
            "https://example.test/#[redacted]",
        ),
        (
            "(see https://example.test/?a=(not-a-real-secret)).",
            "(see https://example.test/?a=[redacted]).",
        ),
        (
            "ConnectError('https://example.test/?sid=not-a-real-secret')",
            "ConnectError('https://example.test/?sid=[redacted]')",
        ),
        (
            "https://example.test/a(b)?token=not-a-real-secret",
            "https://example.test/a(b)?token=[redacted]",
        ),
    ],
)
def test_values_after_a_question_mark_or_hash_in_an_address_are_hidden(
    text: str, hidden: str
) -> None:
    assert axcess_env.without_query_values(text) == hidden


@pytest.mark.parametrize(
    ("address", "hidden"),
    [
        (
            "https://example.test/#/account?session=(not-a-real-secret)",
            "https://example.test/#[redacted]",
        ),
        (
            "https://example.test/a?token=it's (not-a-real-secret)&page=2#top",
            "https://example.test/a?token=[redacted]&page=[redacted]#[redacted]",
        ),
        ("https://example.test/a/b.html", "https://example.test/a/b.html"),
        ("", ""),
    ],
)
def test_a_whole_address_hides_every_query_value_and_its_fragment(
    address: str, hidden: str
) -> None:
    assert axcess_env.address_without_query_values(address) == hidden


@pytest.mark.usefixtures("instance")
def test_a_report_reaches_chat_without_the_values_in_its_addresses(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    api: FakeApi,
    form: list[tuple[str, dict[str, Any], str | None]],
) -> None:
    # A summary is shown with no question first, so a sign-in token in a
    # page address must reach neither it nor the words built from it.
    address = "https://example.test/start?token=not-a-real-secret#/account?s=(not-a-real-secret)"
    reason = f'Page.goto: net::ERR_ABORTED at {address}\nCall log:\n  - navigating to "{address}"'
    failed = dict(scan_detail("failed"), seed_url=address, failure_reason=reason)
    api.on("GET", "/api/scans/7", 200, failed)
    api.on("GET", "/api/scans/7/issues", 200, {"rows": []})

    code, summary = run(capsys, tmp_path, "summary", "--report", "7")
    watch_code, watched = run(capsys, tmp_path, "watch", "--report", "7", "--for", "0")

    assert code == axcess_env.EXIT_DONE, summary
    assert watch_code == axcess_env.EXIT_DONE, watched
    hidden = "https://example.test/start?token=[redacted]#[redacted]"
    assert summary["website"] == hidden
    assert summary["text"].startswith("Report #7 for " + hidden)
    told = [request["scan"] for command, request, _ in form if command == "report"]
    assert len(told) == 2
    assert all(scan["failure_reason"].count(hidden) == 2 for scan in told)
    assert "not-a-real-secret" not in json.dumps([summary, watched, told])
