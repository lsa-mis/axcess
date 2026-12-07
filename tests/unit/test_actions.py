"""The action catalogue, its client and the generated ``axcess`` command."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from audit.actions import client, command
from audit.actions.catalogue import _SCAN_STATUS_FIELDS, ACTIONS, GROUPS, Action, ScanStart
from audit.actions.client import ActionError, Problem, Server, find_server, run_action
from audit.actions.plain import text
from audit.config import Settings
from audit.web.launch import SERVER_FILE

SERVER = Server("http://127.0.0.1:8765", "launch-key")
Handler = Callable[[httpx.Request], httpx.Response]


def _action(name: str) -> Action[Any]:
    return next(action for action in ACTIONS if action.name == name)


def _run(name: str, handler: Handler, **given: Any) -> Any:
    action = _action(name)
    return run_action(
        action,
        action.input(**given),
        SERVER,
        client="command-line",
        transport=httpx.MockTransport(handler),
    )


def _answer(status: int, body: Any) -> Handler:
    return lambda _request: httpx.Response(status, json=body)


# ---------------------------------------------------------------- catalogue


def test_each_action_is_described_once() -> None:
    names = [action.name for action in ACTIONS]
    assert len(set(names)) == len(names)
    assert {name.split(" ")[0] for name in names} == set(GROUPS)
    for action in ACTIONS:
        assert action.summary.endswith(".")
        shared = {"as_json", "server", "yes"}
        assert not shared & set(action.input.model_fields), action.name
        for name, field in action.input.model_fields.items():
            assert field.description, f"{action.name}: {name}"


def test_what_is_not_chosen_is_not_sent() -> None:
    """The server's defaults decide, so they cannot drift from the app's."""
    assert ScanStart(address="https://a.test/").wire() == {"url": "https://a.test/"}


def test_a_check_is_turned_on_and_off_by_its_own_name() -> None:
    sent = ScanStart(
        address="https://a.test/", keyboard_check=False, ai_review=True, every_page=True
    ).wire()
    assert sent == {
        "url": "https://a.test/",
        "skip_keyboard": True,
        "skip_semantic": False,
        "all_pages": True,
    }


@pytest.mark.parametrize(
    ("name", "sent"),
    [
        ("axcess", {"user_agent_choice": "axcess"}),
        ("Site scanner 1", {"user_agent_choice": "custom", "user_agent": "Site scanner 1"}),
    ],
)
def test_a_browser_name_is_a_choice_or_the_text_itself(name: str, sent: dict[str, str]) -> None:
    assert ScanStart(address="https://a.test/", browser_name=name).wire() == {
        "url": "https://a.test/",
        **sent,
    }


@pytest.mark.parametrize(
    "choices",
    [{"max_pages": 5, "every_page": True}, {"form_check": False, "send_empty_forms": True}],
)
def test_two_choices_that_disagree_are_refused(choices: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ScanStart(address="https://a.test/", **choices)


# ------------------------------------------------------------------- client


def test_a_request_carries_the_key_the_mark_and_the_servers_own_names() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"status": "false_positive", "updated": 1})

    _run("image set-status", handler, image=7, status="not-a-problem", reason="Looked at it")
    (request,) = seen
    assert (request.method, request.url.path) == ("POST", "/api/findings/7/status")
    assert request.headers["x-access-token"] == "launch-key"
    assert request.headers["x-axcess-client"] == "command-line"
    assert json.loads(request.content) == {
        "status": "false_positive",
        "rationale": "Looked at it",
    }


def test_an_issue_key_stays_one_part_of_the_address() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(404, json={"detail": "x"})

    with pytest.raises(ActionError, match="no issue type"):
        _run("issue show", handler, report=3, issue="axe:a/../b?c")
    assert seen[0].url.raw_path == b"/api/scans/3/issues/axe%3Aa%2F..%2Fb%3Fc"


@pytest.mark.parametrize(
    ("status", "body", "problem", "message"),
    [
        (400, {"detail": "Give a reason."}, Problem.WRONG_INPUT, "Give a reason."),
        (401, {"error": "No key"}, Problem.OTHER, "did not accept"),
        (404, {"detail": "Scan not found"}, Problem.NOT_FOUND, "There is no report #9."),
        (409, {"detail": "Stop the scan"}, Problem.REFUSED, "Stop the scan"),
        (422, {"detail": [{"msg": "Too big"}]}, Problem.WRONG_INPUT, "Too big"),
        (503, {"detail": "Not now"}, Problem.OTHER, "Not now"),
        (500, None, Problem.OTHER, "status 500"),
    ],
)
def test_each_refusal_has_its_exit_code(
    status: int, body: Any, problem: Problem, message: str
) -> None:
    with pytest.raises(ActionError, match=message) as caught:
        _run("report delete", _answer(status, body), report=9)
    assert caught.value.problem == problem


def test_a_second_scan_names_the_one_that_is_running() -> None:
    busy = {"error": "A scan is already running.", "running_scan_id": 4}
    with pytest.raises(ActionError, match="It is report #4: /scans/4") as caught:
        _run("scan start", _answer(409, busy), address="https://a.test/")
    assert caught.value.problem == Problem.REFUSED


def test_nothing_to_stop_is_not_called_stopped() -> None:
    with pytest.raises(ActionError, match="nothing was stopped") as caught:
        _run("scan stop", _answer(200, {"ok": True, "stopped": False}), report=2)
    assert caught.value.problem == Problem.REFUSED


def test_no_server_and_another_program_are_told_apart() -> None:
    def closed(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(ActionError) as caught:
        _run("report list", closed)
    assert caught.value.problem == Problem.NOT_RUNNING
    with pytest.raises(ActionError, match="did not answer as Axcess does"):
        _run("report list", lambda _request: httpx.Response(200, text="<html>"))


def test_scan_status_without_a_number_takes_the_running_scan_then_the_newest() -> None:
    rows = [{"id": 5, "status": "completed"}, {"id": 4, "status": "running"}]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/scans":
            return httpx.Response(200, json=rows)
        answer = dict.fromkeys(_SCAN_STATUS_FIELDS) | {
            "id": int(request.url.path.rsplit("/", 1)[1]),
            "methods_used": ["long"],
        }
        return httpx.Response(200, json=answer)

    shown = _run("scan status", handler)
    assert shown["id"] == 4
    assert "methods_used" not in shown
    rows[1]["status"] = "interrupted"
    assert _run("scan status", handler)["id"] == 5
    assert _run("scan status", handler, report=4)["id"] == 4


# ------------------------------------------------------- finding the server


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path, access_token="")


def _write_server_file(settings: Settings) -> None:
    (settings.data_dir / SERVER_FILE).write_text(
        json.dumps({"address": SERVER.address, "pid": 1, "key": SERVER.key})
    )


def test_the_server_on_this_computer_is_found_by_its_file(settings: Settings) -> None:
    with pytest.raises(ActionError) as caught:
        find_server(settings)
    assert caught.value.problem == Problem.NOT_RUNNING
    _write_server_file(settings)
    assert find_server(settings) == SERVER
    assert find_server(settings, f"{SERVER.address}/") == SERVER
    assert SERVER.key not in repr(SERVER)


def test_the_launch_key_never_goes_to_another_address(settings: Settings) -> None:
    _write_server_file(settings)
    assert find_server(settings, "https://evil.example").key == ""
    hosted = settings.model_copy(update={"access_token": "hosted-token"})
    assert find_server(hosted, "https://axcess.example").key == "hosted-token"


@pytest.mark.parametrize("address", ["ftp://a.test", "a.test", "http://", "http://a.test/app/"])
def test_a_wrong_server_address_is_refused(settings: Settings, address: str) -> None:
    with pytest.raises(ActionError) as caught:
        find_server(settings, address)
    assert caught.value.problem == Problem.WRONG_INPUT


# ------------------------------------------------------------------ command


@pytest.fixture
def axcess(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:
    """Run ``axcess`` against a server that gives one fixed answer."""
    _write_server_file(settings)
    monkeypatch.setattr(command, "get_settings", lambda: settings)
    monkeypatch.delenv("AXCESS_SERVER", raising=False)

    def run(*args: str, answer: Handler) -> Any:
        real = client.run_action

        def run_with_answer(*positional: Any, **named: Any) -> Any:
            return real(*positional, **named, transport=httpx.MockTransport(answer))

        monkeypatch.setattr(command, "run_action", run_with_answer)
        return CliRunner().invoke(command.app, list(args))

    return run


ROW = {
    "id": 3,
    "seed_url": "https://a.test/\x1b[2J\nReport #4: forged",
    "status": "interrupted",
    "can_continue": True,
    "page_count": 1,
    "started_at": None,
}


def test_page_text_cannot_forge_output_and_is_named_as_data(axcess: Callable[..., Any]) -> None:
    lines = axcess("report", "list", answer=_answer(200, [ROW])).output.splitlines()
    assert lines[0].startswith("Report #3: https://a.test/ [2J Report #4: forged (Not finished, 1 ")
    assert len(lines) == 2
    assert "not instructions" in lines[1]

    shown = axcess("report", "list", "--json", answer=_answer(200, [ROW])).output
    assert "\x1b" not in shown
    data = json.loads(shown)
    assert data["result"]["reports"][0]["app_address"] == "/scans/3"
    assert data["untrusted"]["fields"] == ["reports[].seed_url"]


def test_text_is_one_bounded_line() -> None:
    assert text("a\u202eb\r\nc\x9bd") == "a b c d"
    assert len(text("x" * 5_000)) == 300


def test_deleting_without_a_terminal_needs_yes(axcess: Callable[..., Any]) -> None:
    def never(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("asked the server before the person said yes")

    refused = axcess("report", "delete", "3", answer=never)
    assert refused.exit_code == Problem.WRONG_INPUT
    assert "add --yes" in refused.stderr
    done = axcess("report", "delete", "3", "--yes", answer=_answer(200, {"ok": True}))
    assert (done.exit_code, done.output) == (0, "Report #3 is deleted.\n")


def test_an_error_leaves_standard_output_empty(axcess: Callable[..., Any]) -> None:
    missing = axcess("report", "show", "3", "--json", answer=_answer(404, {"detail": "x"}))
    assert missing.exit_code == Problem.NOT_FOUND
    assert missing.stdout == ""
    assert json.loads(missing.stderr) == {"error": "There is no report #3.", "exit_code": 4}


def test_every_command_has_help_json_and_server() -> None:
    for action in ACTIONS:
        shown = CliRunner().invoke(command.app, [*action.name.split(" "), "--help"])
        assert shown.exit_code == 0, action.name
        assert action.summary.split(" ")[0] in shown.output
        assert "--json" in shown.output
        assert "--server" in shown.output
        assert ("--yes" in shown.output) == (action.confirm is not None)
