"""The axcess-scan skill's sign-in commands, run against the real sign-in routes.

``skills/axcess-scan/scripts/axcess_scan.py`` starts a sign-in scan from chat
with the requests the New scan form sends: ``plan``, then ``sign-in open``,
``status``, ``reopen``, ``cancel`` and ``start``.
``tests/unit/test_skill_axcess_scan.py`` pins the scripts' own rules against a
stand-in for Axcess. These tests run the same commands against the real
FastAPI app, so a route that changes its address, its answer or its Origin
rule fails here.

What is real and what is a stand-in:

* The server is real. ``live_server`` runs the app in uvicorn on 127.0.0.1
  with a seeded database. The scripts connect with ``http.client``, so they
  need a real port, which a ``TestClient`` does not have. ``live_server``
  skips when the web interface is not built, although no test here opens it.
* The sign-in browser is ``FakeSignInSession`` (``fake_sign_in``). The route
  looks the session class up in ``audit.web.server`` each time a request
  arrives, and uvicorn runs in a thread of this process, so the live app
  makes the fake. No browser opens and no outside site is contacted.
* A started scan is recorded, not run (``scan_runs``), as in the other route
  tests that start a sign-in scan from the fake (``test_routes.py``,
  ``test_search_routes.py``, ``test_sign_in_google_routes.py``): the scan
  itself needs a real signed-in browser. These tests check only what the
  start route promises, a report number and a scan row.
* The form's settings code is real. ``form_policy.mjs`` runs in Node.js with
  the esbuild of this checkout's web interface, so a plan holds exactly what
  the form would send. Without Node.js or those packages the module is
  skipped.
* The scripts only talk to a server they started themselves, so
  ``load_instance`` is replaced to name the test server, and ``screen`` to
  say a window can open here. One test says it cannot.
"""

from __future__ import annotations

import json
import shutil
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from audit.web import server
from audit.web.local_sign_in import SIGN_IN_KEEP_MINUTES

from ._fake_sign_in import SIGN_IN_BODY, FakeSignInSession

# In the browser lane, though no test here opens a browser: the form's code
# needs the web interface's packages (esbuild), and only CI's browser job
# installs them. In the "not browser" job this module would skip every test.
pytestmark = [pytest.mark.ui, pytest.mark.browser]

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "skills" / "axcess-scan" / "scripts"
FRONTEND = REPO / "src" / "audit" / "web" / "frontend"

if shutil.which("node") is None:  # pragma: no cover - gated
    pytest.skip(
        "Node.js is not installed. The skill builds each scan with the New scan form's own "
        "code, which runs in Node.js.",
        allow_module_level=True,
    )
if not (FRONTEND / "node_modules" / "esbuild" / "package.json").is_file():  # pragma: no cover
    pytest.skip(
        "The web interface's packages are not installed (run `make frontend-install`). "
        "The skill reads the form's code with the esbuild in them.",
        allow_module_level=True,
    )

sys.path.insert(0, str(SCRIPTS))

import axcess_env  # noqa: E402
import axcess_scan  # noqa: E402

# The exit codes the skill's instructions tell the agent to act on
# (skills/axcess-scan/SKILL.md), as numbers: a renumbered constant fails here.
DONE = 0
BAD_INPUT = 2
REFUSED = 4
NEEDS_PERSON = 6

# An https address on a public DNS host name, which the sign-in route asks
# for. The same one the other sign-in route tests use.
SEED = str(SIGN_IN_BODY["seed_url"])
SITE = str(urlsplit(SEED).hostname)
WAITING = {"opening_browser", "awaiting_authentication"}
# Everything a command may say about a sign-in (``axcess_scan.sign_in_view``).
SIGN_IN_FIELDS = {
    "sign_in_id",
    "state",
    "window_open",
    "site",
    "minutes_left",
    "waiting",
    "says",
    "error",
}
# What the scripts say when Axcess refuses and gives no reason.
NO_REASON = axcess_scan.refusal_text(None)


@dataclass
class Skill:
    """The skill's commands, pointed at the test server."""

    port: int
    home: Path
    capsys: pytest.CaptureFixture[str]
    #: The scripts' own ``axcess_env.call``, before it was wrapped to record.
    ask: Callable[..., tuple[int, dict[str, str], Any]]
    #: Every request a command sent, as (method, path).
    requests: list[tuple[str, str]] = field(default_factory=list)
    #: Every command run, with the JSON object it printed.
    outputs: list[tuple[tuple[str, ...], dict[str, Any]]] = field(default_factory=list)

    def run(self, *argv: str) -> tuple[int, dict[str, Any]]:
        """Run one ``axcess_scan.py`` command. Returns its exit code and its output."""
        self.capsys.readouterr()  # nothing printed earlier belongs to this command
        code = axcess_scan.main(["--home", str(self.home), *argv])
        printed = self.capsys.readouterr().out
        output = json.loads(printed)  # one JSON object and nothing else
        assert isinstance(output, dict), printed
        self.outputs.append((argv, output))
        return code, output

    def get(self, path: str) -> Any:
        """Ask the server directly. This is the test asking, so it is not in ``requests``."""
        status, _, body = self.ask(self.port, "GET", path)
        assert status == 200, (path, status, body)
        return body

    def scan_ids(self) -> set[int]:
        return {int(row["id"]) for row in self.get("/api/scans")}

    def plan_files(self) -> list[Path]:
        return sorted((self.home / "run" / "plans").glob("*.json"))

    def run_record(self, plan_id: str) -> Path:
        return self.home / "run" / "runs" / f"{plan_id}.json"


# Answers from form_policy.mjs, kept for the whole module (see ``form_answers``).
_FORM_ANSWERS: dict[str, str] = {}


@pytest.fixture
def form_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run ``form_policy.mjs`` once for each different question, not once a command.

    Starting Node.js and reading the form's code is the slow part of a
    command, and these tests ask the same few questions many times: the
    default plan, the words for an open window. The first answer to a
    question is the real one from Node.js. Later ones are a fresh copy of it.
    """
    real = axcess_scan.form_policy

    def remembered(
        source: str, command: str, request: dict[str, Any], pathway: str | None = None
    ) -> dict[str, Any]:
        question = json.dumps([source, command, pathway, request], sort_keys=True)
        if question not in _FORM_ANSWERS:
            _FORM_ANSWERS[question] = json.dumps(real(source, command, request, pathway))
        answer: dict[str, Any] = json.loads(_FORM_ANSWERS[question])
        return answer

    monkeypatch.setattr(axcess_scan, "form_policy", remembered)


@pytest.fixture
def scan_runs(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, Any]]:
    """Record each sign-in scan the server starts, instead of running it.

    Returns the ``(config, run)`` pairs the start route handed over. The scan
    row is still created by the route. See the module docstring.
    """
    runs: list[tuple[Any, Any]] = []

    async def _recorded_run(_db: object, _blobs: object, config: object, run: object) -> None:
        runs.append((config, run))

    monkeypatch.setattr(server, "_run_local_login_background", _recorded_run)
    return runs


@pytest.fixture
def skill(
    fake_sign_in: type[FakeSignInSession],
    scan_runs: list[tuple[Any, Any]],
    form_answers: None,
    live_server: tuple[str, int],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> Skill:
    """The skill's commands, as if the skill had started the test server.

    The order of the arguments is the order pytest sets them up in.
    ``fake_sign_in`` and ``scan_runs`` come before ``live_server``, as
    ``fake_sign_in`` asks, so the app is built with both stand-ins in place.
    ``capsys`` comes after it: the app makes its log handler when it starts,
    from the standard error of that moment, and one test's captured stream
    is closed when that test ends.
    """
    base, _ = live_server
    made = Skill(
        port=int(urlsplit(base).port or 0), home=tmp_path, capsys=capsys, ask=axcess_env.call
    )

    def recorded_call(
        port: int,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> tuple[int, dict[str, str], Any]:
        made.requests.append((method, path))
        return made.ask(port, method, path, body, timeout)

    monkeypatch.setattr(axcess_env, "call", recorded_call)
    # ``source`` is this checkout: form_policy.mjs reads the form's code from it.
    monkeypatch.setattr(
        axcess_env,
        "load_instance",
        lambda _home: {
            "pid": 0,
            "port": made.port,
            "source": str(REPO),
            "version": "test",
            "started_at": None,
            "app_url": f"{base}/app/",
        },
    )
    monkeypatch.setattr(axcess_env, "screen", lambda: {"available": True, "reason": None})
    return made


def plan(skill: Skill, *changes: str) -> str:
    """Save a sign-in plan the person has confirmed. Returns its plan id."""
    code, planned = skill.run(
        "plan", "--pathway", "sign-in", "--url", SEED, "--authorized", *changes
    )
    assert code == DONE, planned
    return str(planned["plan_id"])


def open_window(skill: Skill, plan_id: str) -> str:
    """``sign-in open``, then wait for the window, which the server opens in a task.

    Returns the sign-in's id.
    """
    code, opened = skill.run("sign-in", "open", "--plan-id", plan_id)
    assert code == DONE, opened
    sign_in_id = str(opened["sign_in"]["sign_in_id"])
    deadline = time.monotonic() + 5
    while True:
        state = skill.get(f"/api/local-sign-ins/{sign_in_id}")
        if state["status"] == "awaiting_authentication" or time.monotonic() > deadline:
            break
        time.sleep(0.02)
    assert state["status"] == "awaiting_authentication", state
    assert state["window_open"] is True, state
    return sign_in_id


def keys_of(value: Any) -> Iterator[str]:
    """Every key in a JSON value, at any depth."""
    if isinstance(value, dict):
        for key, inner in value.items():
            yield str(key)
            yield from keys_of(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from keys_of(inner)


# --- the plan ---------------------------------------------------------------


def test_plan_without_the_persons_confirmation_exits_6_and_saves_nothing(
    skill: Skill, fake_sign_in: type[FakeSignInSession]
) -> None:
    code, planned = skill.run("plan", "--pathway", "sign-in", "--url", SEED)

    assert code == NEEDS_PERSON, planned
    assert planned["ok"] is False
    assert [error["field"] for error in planned["errors"]] == ["authorized"]
    assert planned["confirmations"]["authorization"]["given"] is False
    # Nothing to start from: no plan id, and no request body in the output or
    # on disk. The form's sign-in body always carries
    # ``authorization_acknowledged``, so that name anywhere in the output
    # would mean a body got out.
    assert "plan_id" not in planned
    assert "body" not in planned
    assert "authorization_acknowledged" not in json.dumps(planned)
    assert skill.plan_files() == []
    # Planning only asks the server questions. It opens nothing.
    assert skill.requests
    assert {method for method, _ in skill.requests} == {"GET"}
    assert fake_sign_in.instances == []


# --- opening the sign-in window ----------------------------------------------


def test_sign_in_open_opens_one_window_and_records_the_sign_in(
    skill: Skill, fake_sign_in: type[FakeSignInSession]
) -> None:
    scans_before = skill.scan_ids()
    code, planned = skill.run("plan", "--pathway", "sign-in", "--url", SEED, "--authorized")
    assert code == DONE, planned
    plan_id = planned["plan_id"]
    assert planned["body"]["seed_url"] == SEED
    assert [path.stem for path in skill.plan_files()] == [plan_id]
    # The Website line of the summary comes from the real scope preview route.
    assert SITE in planned["text"]
    # A plan opens nothing.
    assert fake_sign_in.instances == []

    code, opened = skill.run("sign-in", "open", "--plan-id", plan_id)

    assert code == DONE, opened
    sign_in = opened["sign_in"]
    assert sign_in["state"] in WAITING
    assert sign_in["waiting"] is True
    assert sign_in["site"] == SITE
    assert sign_in["says"]
    assert all(isinstance(text, str) and text for text in sign_in["says"])
    # One sign-in browser, asked for the plan's address.
    (session,) = fake_sign_in.instances
    assert session.kwargs["seed_url"] == SEED
    # The run record ties this plan to the sign-in the server holds.
    record = json.loads(skill.run_record(plan_id).read_text(encoding="utf-8"))
    assert record["pathway"] == "sign-in"
    assert record["sign_in_id"] == sign_in["sign_in_id"]
    waiting = skill.get("/api/local-sign-ins/current")["sign_in"]
    assert waiting["sign_in_id"] == record["sign_in_id"]
    # A sign-in is not a scan yet: no report number and no scan row.
    assert "report" not in record
    assert skill.scan_ids() == scans_before


def test_sign_in_open_without_a_screen_exits_6_and_posts_nothing(
    skill: Skill, fake_sign_in: type[FakeSignInSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    plan_id = plan(skill)
    sent_by_plan = list(skill.requests)
    monkeypatch.setattr(
        axcess_env, "screen", lambda: {"available": False, "reason": "This session has no screen."}
    )

    code, refused = skill.run("sign-in", "open", "--plan-id", plan_id)

    assert code == NEEDS_PERSON, refused
    assert refused["ok"] is False
    assert "This session has no screen." in refused["message"]
    # The command sent no request at all, so nothing was posted.
    assert skill.requests == sent_by_plan
    assert not [method for method, _ in skill.requests if method != "GET"]
    assert fake_sign_in.instances == []
    assert skill.get("/api/local-sign-ins/current") == {"sign_in": None}
    assert not skill.run_record(plan_id).exists()


def test_sign_in_open_twice_with_one_plan_keeps_one_sign_in(
    skill: Skill, fake_sign_in: type[FakeSignInSession]
) -> None:
    plan_id = plan(skill)

    first_code, first = skill.run("sign-in", "open", "--plan-id", plan_id)
    again_code, again = skill.run("sign-in", "open", "--plan-id", plan_id)

    assert (first_code, again_code) == (DONE, DONE), (first, again)
    assert again["sign_in"]["sign_in_id"] == first["sign_in"]["sign_in_id"]
    assert again["sign_in"]["state"] in WAITING
    # Both commands asked the server. It answered the second with the sign-in
    # already waiting, and made no second sign-in browser.
    assert skill.requests.count(("POST", "/api/local-login-scans")) == 2
    assert len(fake_sign_in.instances) == 1


def test_a_plan_with_other_settings_cannot_take_over_the_waiting_sign_in(
    skill: Skill, fake_sign_in: type[FakeSignInSession]
) -> None:
    first_plan = plan(skill)
    other_plan = plan(skill, "--set", "max_pages=25")
    assert other_plan != first_plan
    waiting_id = open_window(skill, first_plan)

    code, refused = skill.run("sign-in", "open", "--plan-id", other_plan)

    assert code == REFUSED, refused
    assert refused["ok"] is False
    # It names the sign-in that waits, so the person can cancel that one.
    assert refused["sign_in"]["sign_in_id"] == waiting_id
    assert waiting_id in refused["message"]
    # No second sign-in browser, and the other plan has no sign-in to start:
    # the waiting one keeps the settings the person saw for it.
    assert len(fake_sign_in.instances) == 1
    # Every open is recorded before it is sent, so a lost answer can be found
    # again. This one was answered with another plan's sign-in, so the record
    # holds no sign-in and no open still waiting for an answer.
    record = json.loads(skill.run_record(other_plan).read_text(encoding="utf-8"))
    assert "sign_in_id" not in record
    assert "open_sent_at" not in record
    code, _ = skill.run("sign-in", "start", "--plan-id", other_plan)
    assert code == BAD_INPUT
    assert not [path for _, path in skill.requests if path.endswith("/start")]


# --- while the sign-in waits --------------------------------------------------


def test_status_after_the_window_closes_says_how_long_the_sign_in_is_kept(
    skill: Skill, fake_sign_in: type[FakeSignInSession]
) -> None:
    plan_id = plan(skill)
    open_window(skill, plan_id)

    code, while_open = skill.run("sign-in", "status", "--plan-id", plan_id)

    # The clock runs only while the window is closed.
    assert code == DONE, while_open
    assert while_open["sign_in"]["window_open"] is True
    assert while_open["sign_in"]["minutes_left"] is None

    # The person closes the sign-in window.
    fake_sign_in.instances[0].close_window()
    code, closed = skill.run("sign-in", "status", "--plan-id", plan_id)

    assert code == DONE, closed
    sign_in = closed["sign_in"]
    assert sign_in["state"] == "awaiting_authentication"
    assert sign_in["waiting"] is True
    assert sign_in["window_open"] is False
    minutes = sign_in["minutes_left"]
    assert isinstance(minutes, int) and not isinstance(minutes, bool)
    assert 1 <= minutes <= SIGN_IN_KEEP_MINUTES
    assert sign_in["says"]


def test_reopen_is_refused_while_the_window_is_open_and_reopens_a_closed_one(
    skill: Skill, fake_sign_in: type[FakeSignInSession]
) -> None:
    plan_id = plan(skill)
    open_window(skill, plan_id)
    session = fake_sign_in.instances[0]

    code, refused = skill.run("sign-in", "reopen", "--plan-id", plan_id)

    # Axcess says no, and the command passes on the reason Axcess gave.
    assert code == REFUSED, refused
    assert refused["status"] == 409
    assert refused["message"]
    assert refused["message"] != NO_REASON
    assert session.reopened == 0

    session.close_window()
    code, reopened = skill.run("sign-in", "reopen", "--plan-id", plan_id)

    assert code == DONE, reopened
    assert reopened["sign_in"]["state"] == "awaiting_authentication"
    assert reopened["sign_in"]["window_open"] is True
    assert reopened["sign_in"]["minutes_left"] is None
    # The same sign-in browser opened its window again. No new one was made.
    assert session.reopened == 1
    assert len(fake_sign_in.instances) == 1


def test_cancel_ends_the_sign_in_and_a_later_start_exits_4(
    skill: Skill, fake_sign_in: type[FakeSignInSession], scan_runs: list[tuple[Any, Any]]
) -> None:
    plan_id = plan(skill)
    open_window(skill, plan_id)
    scans_before = skill.scan_ids()

    code, cancelled = skill.run("sign-in", "cancel", "--plan-id", plan_id)

    assert code == DONE, cancelled
    assert cancelled["sign_in"]["state"] == "cancelled"
    assert cancelled["sign_in"]["waiting"] is False
    # Axcess closed the sign-in browser and forgot what it kept.
    session = fake_sign_in.instances[0]
    assert session.closed
    assert session.kept is None
    assert skill.get("/api/local-sign-ins/current") == {"sign_in": None}

    code, refused = skill.run("sign-in", "start", "--plan-id", plan_id)

    assert code == REFUSED, refused
    assert refused["ok"] is False
    assert refused["message"]
    assert "report" not in refused
    # No scan was started and no scan row was made.
    assert scan_runs == []
    assert skill.scan_ids() == scans_before


# --- starting the scan --------------------------------------------------------


def test_start_makes_one_report_with_the_plans_settings_and_never_a_second(
    skill: Skill, fake_sign_in: type[FakeSignInSession], scan_runs: list[tuple[Any, Any]]
) -> None:
    plan_id = plan(skill)
    sign_in_id = open_window(skill, plan_id)
    scans_before = skill.scan_ids()

    code, started = skill.run("sign-in", "start", "--plan-id", plan_id)

    assert code == DONE, started
    report = started["report"]
    assert isinstance(report, int) and not isinstance(report, bool)
    # Axcess stored the settings the plan sent.
    assert started["settings_match"] is True, started["settings_differences"]
    # The scan row exists, as a new report for the plan's address.
    assert report not in scans_before
    assert skill.scan_ids() == scans_before | {report}
    (row,) = [row for row in skill.get("/api/scans") if row["id"] == report]
    assert row["seed_url"] == SEED
    assert json.loads(skill.run_record(plan_id).read_text(encoding="utf-8"))["report"] == report
    # The route handed the scan the sign-in browser the person used, once.
    ((_config, run),) = scan_runs
    assert run.scan_id == report
    assert run.session is fake_sign_in.instances[0]
    # The sign-in is used up.
    assert skill.get("/api/local-sign-ins/current") == {"sign_in": None}

    code, again = skill.run("sign-in", "start", "--plan-id", plan_id)

    assert code == DONE, again
    assert again["already_started"] is True
    assert again["report"] == report
    # No second scan row, no second scan run and no second request to start.
    assert skill.scan_ids() == scans_before | {report}
    assert len(scan_runs) == 1
    assert skill.requests.count(("POST", f"/api/local-sign-ins/{sign_in_id}/start")) == 1


# --- what reaches chat --------------------------------------------------------


def test_no_command_output_holds_a_sign_ins_settings_or_a_password_key(
    skill: Skill, fake_sign_in: type[FakeSignInSession]
) -> None:
    """The whole pathway, every sign-in command at least once, then every output is read."""

    def step(expected: int, *argv: str) -> dict[str, Any]:
        code, output = skill.run(*argv)
        assert code == expected, (argv, output)
        return output

    step(NEEDS_PERSON, "plan", "--pathway", "sign-in", "--url", SEED)
    first_plan = plan(skill)
    other_plan = plan(skill, "--set", "max_pages=25")
    sign_in_id = open_window(skill, first_plan)
    # The route itself answers with the form's settings, so New scan can refill
    # its form. The address in them, with its path, is what must not reach chat.
    assert skill.get(f"/api/local-sign-ins/{sign_in_id}")["settings"]["url"] == SEED
    step(DONE, "sign-in", "open", "--plan-id", first_plan)  # already waiting
    step(REFUSED, "sign-in", "open", "--plan-id", other_plan)  # shows the waiting one
    step(DONE, "sign-in", "status", "--plan-id", first_plan)
    fake_sign_in.instances[0].close_window()
    step(DONE, "sign-in", "status", "--plan-id", first_plan)
    step(DONE, "sign-in", "reopen", "--plan-id", first_plan)
    step(DONE, "sign-in", "cancel", "--plan-id", first_plan)
    step(REFUSED, "sign-in", "start", "--plan-id", first_plan)  # the sign-in has ended
    open_window(skill, first_plan)  # the plan is still saved, so it opens again
    step(DONE, "sign-in", "start", "--plan-id", first_plan)
    step(DONE, "sign-in", "start", "--plan-id", first_plan)  # already started
    step(DONE, "sign-in", "status", "--plan-id", first_plan)  # says which report it became

    sign_in_steps = {argv[1] for argv, _ in skill.outputs if argv[0] == "sign-in"}
    assert sign_in_steps == {"open", "status", "reopen", "cancel", "start"}
    seed_path = urlsplit(SEED).path
    assert seed_path not in ("", "/")
    for argv, output in skill.outputs:
        keys = set(keys_of(output))
        assert "settings" not in keys, argv
        assert not [key for key in keys if "password" in key.lower()], argv
        if "sign_in" in output:
            # Only the fields a person needs. A new field is a new thing to check.
            assert set(output["sign_in"]) == SIGN_IN_FIELDS, argv
        if argv[0] == "sign-in":
            # A plan shows its own address. A sign-in command shows the site only.
            assert seed_path not in json.dumps(output), argv
