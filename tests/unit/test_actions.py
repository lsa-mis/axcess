"""The action catalogue, its client and the generated ``axcess`` command."""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from audit.actions import client, command, plain
from audit.actions.catalogue import (
    _SCAN_STATUS_FIELDS,
    ACTIONS,
    GROUPS,
    Action,
    ReportCompare,
    ReportExport,
    ScanStart,
    SignInOpen,
)
from audit.actions.client import (
    ActionError,
    Problem,
    Server,
    SignInNeededError,
    find_server,
    run_action,
)
from audit.actions.files import chosen, downloads, downloads_folder
from audit.actions.plain import text
from audit.config import Settings
from audit.crawler.search import SearchConfig
from audit.db.schema import MAX_STATUS_CHANGES
from audit.labels import document_reason
from audit.scan_defaults import SCAN_DEFAULTS, SIGN_IN_DEFAULTS
from audit.web.ai_api import SAMPLING_RANGES, UseMyModelRequest
from audit.web.comparison import MAX_PAGE_SIZE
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
    # Not ``json=body``: httpx sends nothing for None, and the server sends "null".
    return lambda _request: httpx.Response(
        status, content=json.dumps(body), headers={"content-type": "application/json"}
    )


# ---------------------------------------------------------------- catalogue


def test_each_action_is_described_once() -> None:
    names = [action.name for action in ACTIONS]
    assert len(set(names)) == len(names)
    assert {name.split(" ")[0] for name in names} == set(GROUPS)
    for action in ACTIONS:
        assert action.summary.endswith(".")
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
    [
        {"max_pages": 5, "every_page": True},
        {"form_check": False, "send_empty_forms": True},
        {"click_through": False, "let_buttons_send": True},
        {"max_documents": 5, "every_document": True},
        {"document_check": False, "every_document": True},
        {"document_check": False, "max_documents": 5},
    ],
)
def test_two_choices_that_disagree_are_refused(choices: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ScanStart(address="https://a.test/", **choices)


def test_a_choice_of_a_check_that_is_off_is_not_left_out_in_silence() -> None:
    """The form check is off by default in a sign-in scan, so sending empty forms did
    nothing there, and nothing said so (until 2026-12-31)."""
    ScanStart(address="https://a.test/", send_empty_forms=True)
    with pytest.raises(ValidationError, match="Turn it on too"):
        SignInOpen(address="a.test", send_empty_forms=True)
    sent = SignInOpen(address="a.test", form_check=True, send_empty_forms=True).wire()
    assert (sent["skip_forms"], sent["send_empty_forms"]) == (False, True)
    SignInOpen(address="a.test", send_empty_forms=False)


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
    """In the list that is read first too, whose address has it in the query."""
    seen: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.raw_path)
        if "/issues/" in request.url.path:
            return httpx.Response(404, json={"detail": "x"})
        return httpx.Response(200, json={"confirmed": [], "total_confirmed": 0})

    with pytest.raises(ActionError, match="no issue type"):
        _run("issue show", handler, report=3, issue="axe:a/../b?c")
    assert seen == [
        b"/api/scans/3/confirmed-problems?issue_key=axe%3Aa%2F..%2Fb%3Fc&limit=50&offset=0",
        b"/api/scans/3/issues/axe%3Aa%2F..%2Fb%3Fc",
    ]


@pytest.mark.parametrize(
    ("status", "body", "problem", "message"),
    [
        (400, {"detail": "Give a reason."}, Problem.WRONG_INPUT, "Give a reason."),
        (401, {"error": "No key"}, Problem.OTHER, "did not accept"),
        (404, {"detail": "Scan not found"}, Problem.NOT_FOUND, "There is no report #9."),
        (409, {"detail": "Stop the scan"}, Problem.REFUSED, "Stop the scan"),
        (422, {"detail": [{"msg": "Too big"}]}, Problem.WRONG_INPUT, "Too big"),
        (507, {"detail": "Disk full"}, Problem.REFUSED, "Disk full"),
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


def test_a_scan_started_while_another_runs_waits_in_line() -> None:
    """Since 2026-12-19 a second scan waits (audit.web.scan_queue): no report
    yet, its place in line, and how to see or cancel it."""
    waiting = {
        "id": 3,
        "address": "https://a.test/",
        "continues_report": None,
        "place": 2,
        "added_at": "2026-12-19T10:00:00+00:00",
        "kept_if_axcess_quits": True,
    }
    result = _run(
        "scan start", _answer(202, {"scan_id": None, "waiting": waiting}), address="https://a.test/"
    )
    assert result == {"scan_id": None, "waiting": waiting, "app_address": "/scans"}
    lines = list(plain.scan_started(None, result))
    assert "It is number 2 in line. It starts when the scans before it end." in lines
    assert "To cancel it: axcess scan cancel-waiting 3" in lines
    assert plain.WAITING_KEPT in lines


def test_a_waiting_scan_with_a_password_in_its_address_says_a_quit_forgets_it() -> None:
    """Axcess never saves a start address's password (review M5), so that
    waiting scan is the one a quit forgets (2026-12-22)."""
    waiting = {
        "id": 3,
        "address": "https://a.test/",
        "continues_report": None,
        "place": 1,
        "added_at": "2026-12-19T10:00:00+00:00",
        "kept_if_axcess_quits": False,
    }
    started = {"scan_id": None, "waiting": waiting, "app_address": "/scans"}
    lines = list(plain.scan_started(None, started))
    assert plain.WAITING_SIGN_IN_FORGOTTEN in lines
    assert plain.WAITING_KEPT not in lines

    line = {
        "running_scan_id": 4,
        "running_address": "https://r.test/",
        "running_app_address": "/scans/4",
        "waiting": [waiting],
        "max_waiting": 10,
        "app_address": "/scans",
    }
    said = list(plain.scan_line(None, line))
    assert any("https://a.test/" in text and "forgotten if Axcess quits" in text for text in said)
    assert plain.WAITING_KEPT in said
    assert plain.RUNNING_AT_QUIT in said


def test_a_refusal_says_everything_that_is_missing() -> None:
    detail = {
        "code": "evaluation_not_ready",
        "message": "The expert review cannot be complete yet.",
        "blockers": ["Still to write: purpose.", "2 manual checks not started: 1.1.1, 1.2.1."],
    }
    with pytest.raises(ActionError) as caught:
        _run("expert-review update", _answer(409, {"detail": detail}), report=2, status="complete")
    assert caught.value.problem == Problem.REFUSED
    assert caught.value.message.splitlines() == [detail["message"], *detail["blockers"]]


def test_a_criterion_without_a_manual_check_is_not_found() -> None:
    with pytest.raises(ActionError, match=r"no manual check for “9\.9\.9”") as caught:
        _run("manual-check show", _answer(200, {"checks": []}), report=2, criterion="9.9.9")
    assert caught.value.problem == Problem.NOT_FOUND


def test_an_expert_review_is_sent_only_what_changes() -> None:
    update = _action("expert-review update").input
    sent = update(report=2, status="complete", methods_used="NVDA").wire()
    assert sent == {
        "scan_id": 2,
        "status": "completed",
        "methods_note": "NVDA",
    }
    with pytest.raises(ValidationError, match="at least one thing"):
        update(report=2)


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


# ------------------------------------------------------------- saving files


def _file(name: str = "scan_2_DRAFT.csv", body: bytes = b"a,b\n", **headers: str) -> Handler:
    sent = {"Content-Disposition": f'attachment; filename="{name}"', **headers}
    return lambda _request: httpx.Response(200, headers=sent, content=body)


def _export(new_file: Any, handler: Handler) -> Any:
    action = _action("report export")
    return run_action(
        action,
        action.input(report=2, file="occurrence-list"),
        SERVER,
        client="command-line",
        new_file=new_file,
        transport=httpx.MockTransport(handler),
    )


def test_a_file_is_asked_for_by_the_servers_name_and_may_be_a_draft() -> None:
    path, rest = _action("report export").request(
        ReportExport(report=2, file="written-report", redact=True)
    )
    assert path == "/api/scans/2/export/audit"
    assert rest == {"draft": "acknowledged", "redact": True}


def test_a_file_is_saved_and_never_replaces_one(tmp_path: Path) -> None:
    marks = {"X-Axcess-Export-State": "draft", "X-Axcess-Export-Redaction": "best-effort"}
    first = _export(chosen(str(tmp_path)), _file(**marks))
    assert first == {
        "file": str(tmp_path / "scan_2_DRAFT.csv"),
        "size_bytes": 4,
        "draft": True,
        "redacted": True,
    }
    second = _export(chosen(str(tmp_path)), _file(body=b"new"))
    assert second["file"] == str(tmp_path / "scan_2_DRAFT (2).csv")
    assert (second["draft"], second["redacted"]) == (False, False)
    assert (tmp_path / "scan_2_DRAFT.csv").read_bytes() == b"a,b\n"

    named = tmp_path / "mine.csv"
    assert _export(chosen(str(named)), _file())["file"] == str(named)
    with pytest.raises(ActionError, match="does not replace files") as caught:
        chosen(str(named))
    assert caught.value.problem == Problem.REFUSED


def test_a_link_that_is_there_is_not_written_through(tmp_path: Path) -> None:
    (tmp_path / "scan_2_DRAFT.csv").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(ActionError, match="does not replace files"):
        chosen(str(tmp_path / "scan_2_DRAFT.csv"))
    assert _export(chosen(str(tmp_path)), _file())["file"].endswith("scan_2_DRAFT (2).csv")
    assert not (tmp_path / "elsewhere").exists()


@pytest.mark.parametrize("to", ["missing/", "missing/file.csv"])
def test_a_folder_that_is_not_there_is_refused(tmp_path: Path, to: str) -> None:
    with pytest.raises(ActionError, match="There is no folder") as caught:
        chosen(f"{tmp_path}/{to}")
    assert caught.value.problem == Problem.WRONG_INPUT


@pytest.mark.parametrize("name", ["../up.csv", "/etc/x", ".bashrc", "a/b.csv", ""])
def test_the_answer_cannot_choose_the_folder(tmp_path: Path, name: str) -> None:
    with pytest.raises(ActionError, match="did not answer as Axcess does"):
        _export(chosen(str(tmp_path)), _file(name))
    assert list(tmp_path.iterdir()) == []


def test_half_a_file_is_not_kept(tmp_path: Path) -> None:
    class CutOff(httpx.SyncByteStream):
        def __iter__(self) -> Any:
            yield b"half"
            raise httpx.ReadError("cut off")

    sent = {"Content-Disposition": 'attachment; filename="a.csv"'}
    with pytest.raises(ActionError, match="cut off"):
        _export(
            chosen(str(tmp_path)),
            lambda _request: httpx.Response(200, headers=sent, stream=CutOff()),
        )
    assert list(tmp_path.iterdir()) == []


def test_a_refused_export_makes_no_file(tmp_path: Path) -> None:
    with pytest.raises(ActionError, match="There is no report #2"):
        _export(chosen(str(tmp_path)), _answer(404, {"detail": "x"}))
    assert list(tmp_path.iterdir()) == []


def test_an_agents_file_goes_to_the_downloads_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert _export(downloads(), _file())["file"] == str(tmp_path / "Downloads/scan_2_DRAFT.csv")
    monkeypatch.setattr("audit.actions.files.sys.platform", "linux")
    (tmp_path / ".config").mkdir()
    named = tmp_path / ".config/user-dirs.dirs"
    named.write_text('# x\nXDG_DOWNLOAD_DIR="$HOME/Téléchargements"\n', encoding="utf-8")
    assert downloads_folder() == tmp_path / "Téléchargements"
    named.write_text('XDG_DOWNLOAD_DIR="/mnt/big/dl"\n', encoding="utf-8")
    assert downloads_folder() == Path("/mnt/big/dl")


# ------------------------------------------------------- comparing, continuing


def test_a_comparison_asks_for_every_issue_type() -> None:
    assert ReportCompare(report=2, earlier=1, change="new", limit=3).wire() == {
        "scan_id": 2,
        "compare_to": 1,
        "page_size": MAX_PAGE_SIZE,
    }


NEEDS_SIGN_IN = {"error": "Enter them again.", "fields": ["user_name", "password"]}


def test_a_site_password_is_asked_for_by_name_and_sent_once() -> None:
    with pytest.raises(SignInNeededError) as caught:
        _run("scan continue", _answer(422, NEEDS_SIGN_IN), report=2)
    assert caught.value.problem == Problem.WRONG_INPUT

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(202, json={"scan_id": 2})

    action = _action("scan continue")
    run_action(
        action,
        action.input(report=2),
        SERVER,
        client="command-line",
        sign_in={"user_name": "ann", "password": "s3cret"},
        transport=httpx.MockTransport(handler),
    )
    assert json.loads(seen[0].content) == {"user_name": "ann", "password": "s3cret"}
    assert "s3cret" not in str(seen[0].url)


def test_continuing_sends_only_the_choices_changed_under_the_server_names() -> None:
    """``axcess scan continue 2 --no-pages --every-document``: the server's
    defaults are the command's, so only what was changed is sent."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(202, json={"scan_id": 2})

    action = _action("scan continue")
    run_action(
        action,
        action.input(report=2, pages=False, every_document=True, max_depth=4),
        SERVER,
        client="command-line",
        transport=httpx.MockTransport(handler),
    )
    assert seen[0].url.path == "/api/scans/2/continue"
    assert json.loads(seen[0].content) == {
        "visit_pages": False,
        "all_documents": True,
        "max_depth": 4,
    }


def test_continuing_refuses_two_answers_for_one_limit() -> None:
    with pytest.raises(ValidationError, match="page limit or every page"):
        _action("scan continue").input(report=2, max_pages=10, every_page=True)


def test_continuing_with_google_waits_for_the_person_to_sign_in() -> None:
    """``axcess scan continue 2 --google-sign-in`` (2026-12-19): the server
    opens the Google window and answers with the sign-in; the command says
    what to do next and where, and that it continues report 2."""
    seen: list[httpx.Request] = []
    waiting = {
        "sign_in_id": "abc123",
        "status": "awaiting_authentication",
        "window_open": True,
        "error": None,
        "keep_minutes": 30,
        "already_waiting": False,
        "settings": None,
        "continues_report": 2,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(202, json={"google_sign_in": waiting})

    action = _action("scan continue")
    given = action.input(report=2, google_sign_in=True)
    result = run_action(
        action, given, SERVER, client="command-line", transport=httpx.MockTransport(handler)
    )
    assert json.loads(seen[0].content) == {"google_sign_in": True}
    assert result["scan_id"] is None
    lines = list(action.lines(given, result))
    assert lines[0] == "Report #2 is not continued yet: it waits for a person to sign in to Google."
    assert "It continues report #2." in lines
    assert "When you are signed in: axcess google-sign-in start-scan" in lines
    # It waits in that report's Continue scan dialog, not on New scan.
    assert lines[-1] == "In the app: /scans/2"


def test_continuing_a_sign_in_report_waits_for_the_person_to_sign_in() -> None:
    """The server opens the site's sign-in window again (2026-12-22)."""
    waiting = {
        "sign_in_id": "abc123",
        "status": "awaiting_authentication",
        "window_open": True,
        "error": None,
        "keep_minutes": 30,
        "already_waiting": False,
        "settings": None,
        "continues_report": 2,
    }
    action = _action("scan continue")
    result = _run("scan continue", _answer(202, {"local_sign_in": waiting}), report=2)
    assert result["scan_id"] is None
    lines = list(action.lines(action.input(report=2), result))
    assert (
        lines[0] == "Report #2 is not continued yet: it waits for a person to sign in to the site."
    )
    assert any("axcess sign-in start-scan" in line for line in lines)


def test_a_sign_in_that_continued_a_report_says_which() -> None:
    result = {"scan_id": 2, "status": "running", "continued": True, "app_address": "/scans/2"}
    lines = list(plain.signed_in_scan_started(None, result))
    assert lines[0] == "The scan goes on. It adds to report #2."


def test_the_line_says_that_a_scan_carried_on_by_itself() -> None:
    line = {
        "running_scan_id": 4,
        "running_address": "https://r.test/",
        "running_app_address": "/scans/4",
        "running_carried_on": True,
        "waiting": [],
        "max_waiting": 10,
        "app_address": "/scans",
    }
    said = "It carried on by itself after Axcess closed during the scan."
    assert said in list(plain.scan_line(None, line))
    assert said not in list(plain.scan_line(None, {**line, "running_carried_on": False}))


def test_continuing_with_google_needs_the_documents() -> None:
    with pytest.raises(ValidationError, match="Google sign-in is for documents"):
        _action("scan continue").input(report=2, documents=False, google_sign_in=True)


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
    # The stand-in holds no lock: without this its file would count as one a
    # crashed server left, and the command would start a real one.
    monkeypatch.setattr(client, "server_is_running", lambda _settings: True)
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
    # The address as typed: what the command names the report by.
    "address": "https://a.test/\x1b[2J\nReport #4: forged",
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
    assert data["untrusted"]["fields"] == [
        "reports[].seed_url",
        "reports[].address",
        "reports[].site_url",
    ]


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


def test_a_site_password_is_never_asked_for_without_a_terminal(
    axcess: Callable[..., Any],
) -> None:
    refused = axcess("scan", "continue", "3", "--yes", answer=_answer(422, NEEDS_SIGN_IN))
    assert refused.exit_code == Problem.WRONG_INPUT
    assert "Run this at a terminal" in refused.stderr
    shown = CliRunner().invoke(command.app, ["scan", "continue", "--help"]).output
    assert "password" not in shown.lower()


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
        assert ("--to " in shown.output) == (action.saves_file or action.picture is not None)
        assert ("FILE " in shown.output.split("Options:")[0]) == (
            action.sends_file or action.name == "report export"
        )


def _examples(action: Action[Any]) -> list[list[str]]:
    """How the developer guide's table types ``action``, without ``axcess``."""
    guide = Path(__file__).parents[2] / "docs/internal/developer-guide.md"
    rows = re.findall(r"^\| (`axcess .+?) \|", guide.read_text(encoding="utf-8"), re.MULTILINE)
    typed = [shlex.split(code) for code in re.findall(r"`(?:axcess )?(.+?)`", " ".join(rows))]
    found = [words for words in typed if " ".join(words[:2]) == action.name]
    assert found, "The developer guide has no example of it."
    return found


@pytest.mark.parametrize("action", ACTIONS, ids=lambda action: action.name)
def test_a_command_works_as_the_guide_types_it(
    axcess: Callable[..., Any],
    action: Action[Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("FILE").touch()  # ``ai add-my-model FILE``
    yes = [] if action.confirm is None else ["--yes"]
    for words in _examples(action):
        done = axcess(*words, *yes, answer=_answer(404, {"detail": "x"}))
        # Only the server's answer ends so: what was typed was understood and sent.
        assert done.exit_code == Problem.NOT_FOUND, done.output


@pytest.mark.parametrize(
    "action",
    [action for action in ACTIONS if action.saves_file or action.picture],
    ids=lambda action: action.name,
)
def test_a_command_that_saves_a_file_saves_it(
    axcess: Callable[..., Any], action: Action[Any], tmp_path: Path
) -> None:
    """Typed, as a person does it. ``report export`` refused every file for two
    weeks, and the tests that ran its action without the command all passed."""
    folder = tmp_path / "saved"
    folder.mkdir()
    # Where a picture is looked up first: an occurrence on its page, or an image.
    seen = {"id": 40, "before_screenshot_hash": None, "screenshot_focused": False}
    looked_up = {
        "a11y_findings": [{**seen, "screenshot_hash": "a" * 64}],
        "image": {"content_hash": "a" * 64, "has_svg_text": False},
    }

    def server(request: httpx.Request) -> httpx.Response:
        if action.fill is not None and request.url.path.startswith("/api/"):
            return httpx.Response(200, json=looked_up)
        return _file()(request)

    for times in (1, 2):
        done = axcess(*_examples(action)[0], "--to", str(folder), answer=server)
        assert done.exit_code == 0, done.output
        # The second time too: no file is ever replaced.
        assert [file.read_bytes() for file in folder.iterdir()] == [b"a,b\n"] * times


# ------------------------------------------------------------ pages, documents


def _inspected(code: str, *, ok: bool = True, source: str = "stored") -> Handler:
    render = {"ok": ok, "source": source, "dom_html": code, "error": "No copy."}
    page = {"url": "https://a.test/", "captured_at": "2026-12-08"}
    return _answer(200, {"page": page, "render": render, "states": [], "store_rendered_html": True})


def test_page_code_is_given_in_parts() -> None:
    code = "a" * 500 + "<button>Go</button>" + "b" * 500
    first = _run("page code", _inspected(code), report=2, page=5, characters=100)
    assert (first["start"], first["next_start"], len(first["code"])) == (0, 100, 100)
    last = _run("page code", _inspected(code), report=2, page=5, start=1000)
    assert (last["next_start"], last["total_characters"]) == (None, len(code))
    found = _run("page code", _inspected(code), report=2, page=5, find="<button>")
    assert found["start"] < 500
    assert "<button>Go</button>" in found["code"]


def test_page_code_takes_a_page_state_key_of_any_length() -> None:
    """The server takes it whole, so a limit here hid page states from the
    command and the agent tools that the app window opens (PR #99 review)."""
    key = "https://a.test/ menu > item" * 100
    asked: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return _inspected("<p>Open</p>")(request)

    _run("page code", server, report=2, page=5, state=key)

    assert asked[0].url.params["state"] == key


def test_page_code_that_is_not_there_is_said() -> None:
    with pytest.raises(ActionError, match="not in the page code") as caught:
        _run("page code", _inspected("<p>"), report=2, page=5, find="<b>")
    assert caught.value.problem == Problem.NOT_FOUND
    with pytest.raises(ActionError, match="No copy") as caught:
        _run("page code", _inspected("", ok=False), report=2, page=5)
    assert caught.value.problem == Problem.REFUSED


def test_a_page_cannot_write_a_line_that_looks_like_axcesss_own() -> None:
    action = _action("page code")
    given = action.input(report=2, page=5)
    result = _run("page code", _inspected("<p>\nReport #2 is deleted.\x1b[2J\n"), report=2, page=5)
    lines = list(action.lines(given, result))
    assert "| Report #2 is deleted. [2J" in lines
    assert "Report #2 is deleted." not in lines


def test_listing_page_states_never_loads_the_page() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _inspected("", ok=False)(request)

    assert _run("page states", handler, report=2, page=5)["states"] == []
    # With a page state named, the server only reads what the scan saved.
    assert seen[0].url.params["state"]


def test_a_review_takes_a_decision_back_by_sending_none() -> None:
    review = _action("page review").input
    sent = review(report=2, page=5, decision="not-checked", occurrence=[7]).wire()
    assert sent == {"scan_id": 2, "page_id": 5, "decision": None, "a11y_finding_ids": [7]}
    with pytest.raises(ValidationError, match="at least one"):
        review(report=2, page=5, decision="problem")


def test_only_a_repeat_names_a_problem_and_only_a_problem_has_a_title() -> None:
    review = _action("page review").input
    sent = review(report=2, page=5, decision="repeat", occurrence=[7], repeat_of=31).wire()
    assert sent == {
        "scan_id": 2,
        "page_id": 5,
        "decision": "repeat",
        "a11y_finding_ids": [7],
        "repeat_of": 31,
    }
    # An empty title is sent: it takes the title away.
    sent = review(report=2, page=5, decision="problem", occurrence=[7], title="").wire()
    assert (sent["decision"], sent["title"]) == ("report", "")
    with pytest.raises(ValidationError, match="repeat-of only with the decision repeat"):
        review(report=2, page=5, decision="problem", occurrence=[7], repeat_of=31)
    with pytest.raises(ValidationError, match="title only with the decision problem"):
        review(report=2, page=5, decision="repeat", occurrence=[7], title="Menu links")


def _reviewed(*named: dict[str, Any], moved: Any = ()) -> Handler:
    """The server's answer to a review: each occurrence named, and where repeats went."""
    reviews = [
        {
            "id": 31,
            "a11y_finding_id": 7,
            "page_image_id": None,
            "notes": "",
            "title": "",
            "repeat_of": None,
            "updated_at": "",
            **review,
        }
        for review in named
    ]
    went = [
        {"decision": decision, "repeat_of": problem, "elements": elements}
        for decision, problem, elements in moved
    ]
    return _answer(200, {**reviews[0], "named": reviews, "kept": [], "changed": [], "moved": went})


@pytest.mark.parametrize(
    ("decision", "saved", "said"),
    [
        ("problem", {"decision": "report"}, "confirmed, problem #31"),
        # The number is the one to give for --repeat-of.
        ("repeat", {"id": 40, "decision": "repeat", "repeat_of": 31}, "a repeat of problem #31"),
        ("repeat", {"id": 40, "decision": "repeat"}, "a repeat"),
    ],
)
def test_a_review_says_which_problem(decision: str, saved: dict[str, Any], said: str) -> None:
    given = {"report": 2, "page": 5, "decision": decision, "occurrence": [7]}
    if saved.get("repeat_of"):
        given["repeat_of"] = saved["repeat_of"]
    lines, _ = _review_lines(_reviewed(saved), **given)
    assert lines[0] == f"Occurrence #7: Checked: {said}"
    assert lines[1].startswith("In the app: ")
    assert len(lines) == 2


def _review_lines(handler: Handler, **given: Any) -> tuple[list[str], Any]:
    action = _action("page review")
    result = _run("page review", handler, **given)
    return list(action.lines(action.input(**given), result)), result


@pytest.mark.parametrize(
    ("decision", "saved", "moved", "said"),
    [
        (
            "not-a-problem",
            "not_a_problem",
            [("repeat", 29, 2), ("repeat", 30, 3), (None, None, 1)],
            ["Moved to another problem: 5 repeats", "To check again: 1 repeat"],
        ),
        # Without --repeat-of it names no problem, so they name none either.
        (
            "repeat",
            "repeat",
            [("repeat", None, 2)],
            ["With no problem number now: 2 repeats"],
        ),
    ],
)
def test_a_review_says_what_became_of_its_repeats(
    decision: str, saved: str, moved: list[tuple[str | None, int | None, int]], said: list[str]
) -> None:
    """They followed it. The numbers are the server's, of elements: this counted an
    element with two results twice, and the page inspector once (2026-12-24)."""
    lines, result = _review_lines(
        _reviewed({"decision": saved}, moved=moved),
        report=2,
        page=5,
        decision=decision,
        occurrence=[7],
    )
    assert lines[1:-1] == said
    assert sum(elements for _, _, elements in moved) == (
        result["repeats_moved"]
        + result["repeats_without_problem"]
        + result["repeats_to_check_again"]
    )


def test_a_review_of_several_gives_each_one_its_own_number_and_notes() -> None:
    """A repeat that names the number of another one would be counted at the wrong problem."""
    lines, result = _review_lines(
        _reviewed(
            {"decision": "report", "title": "Menu links", "notes": "Too pale.\nSee it."},
            {"id": 32, "a11y_finding_id": 8, "decision": "report", "notes": "Too pale.\nSee it."},
            {"id": 35, "a11y_finding_id": None, "page_image_id": 7, "decision": "report"},
        ),
        report=2,
        page=5,
        decision="problem",
        occurrence=[7, 8],
        image_on_page=[7],
    )
    assert lines[:4] == [
        "Occurrence #7: Checked: confirmed, problem #31, “Menu links”",
        "Occurrence #8: Checked: confirmed, problem #32",
        "Notes: Too pale. See it.",
        "Image on page #7: Checked: confirmed, problem #35",
    ]
    assert [
        (one["occurrence"], one["image_on_page"], one["problem"]) for one in result["answers"]
    ] == [
        (7, None, 31),
        (8, None, 32),
        (None, 7, 35),
    ]
    # A title and suggested notes start with the element's own words.
    assert lines[-1] == plain.PAGE_TEXT_NOTICE
    data = _action("page review").as_data(result)
    assert {"answers[].title", "answers[].notes"} <= set(data["untrusted"]["fields"])


@pytest.mark.parametrize(
    ("action", "fields"),
    [
        ("issue show", {"confirmed[].title"}),
        (
            "page show",
            {
                "occurrences[].review.title",
                "occurrences[].review.notes",
                "images[].review.title",
                "images[].review.notes",
            },
        ),
    ],
)
def test_what_a_person_saved_is_named_as_page_text_too(action: str, fields: set[str]) -> None:
    assert fields <= set(_action(action).page_text)


def test_documents_that_were_not_looked_for_are_not_called_none() -> None:
    with pytest.raises(ActionError, match="did not look for documents") as caught:
        _run("document list", _answer(200, {"recorded": False, "files": []}), report=2)
    assert caught.value.problem == Problem.REFUSED


@pytest.mark.parametrize(
    ("document", "said"),
    [
        ({"reason": "http_error", "http_status": 404}, "answered with an error (HTTP 404)."),
        ({"reason": "http_error", "http_status": 403}, "needs a sign-in"),
        ({"reason": "not_a_pdf", "file_type": "docx"}, "a file Axcess can check"),
        (
            {
                "reason": "google_file",
                "file_type": "google_doc",
                "url": "https://docs.google.com/document/d/1234567890ab/edit",
            },
            "Scan again",
        ),
        (
            {
                "reason": "google_file",
                "file_type": "google_doc",
                "url": "https://docs.google.com/document/d/e/1234567890ab/pub",
            },
            "published to the web",
        ),
        ({"reason": "password"}, "needs a password"),
        ({"reason": None}, ""),
    ],
)
def test_why_a_document_was_not_checked(document: dict[str, Any], said: str) -> None:
    full = {"http_status": None, "file_type": "pdf", "url": "https://a.test/a.pdf", **document}
    assert said in document_reason(full)


# --------------------------------------------------------- occurrences, images


@pytest.mark.parametrize(
    ("sent", "said"),
    [
        ({"total": 2}, "There are more occurrences: 2 in all. To see them, add --offset 1."),
        # ``--server`` can name an Axcess from before it sent how many there are.
        ({}, "There may be more. To see them, add --offset 1."),
    ],
)
def test_a_part_of_the_occurrences_is_not_said_to_be_all(sent: dict[str, int], said: str) -> None:
    row = {
        "id": 4,
        "page_id": 2,
        "page_url": "https://a.test/",
        "help": "Add a label",
        "status": "new",
        "revealed_by": None,
        "target_selector": "#a",
    }
    action = _action("occurrence list")
    given = {"report": 3, "limit": 1}
    result = _run(action.name, _answer(200, {"findings": [row], **sent}), **given)
    assert said in list(action.lines(action.input(**given), result))


def test_several_statuses_are_sent_at_once_and_what_did_not_change_is_said() -> None:
    sent: list[Any] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"updated": 1, "status": "remediated"})

    action = _action("occurrence set-status-many")
    result = _run(action.name, handler, occurrences=[7, 8, 8], status="fixed")
    assert sent == [{"finding_ids": [7, 8, 8], "status": "remediated"}]
    assert result["asked_for"] == 2
    lines = list(action.lines(action.input(occurrences=[7, 8], status="fixed"), result))
    assert lines[0] == "Changed to Fixed: 1 occurrence."
    assert lines[1].startswith("Not changed: 1.")


@pytest.mark.parametrize(
    ("name", "what"),
    [("occurrence set-status-many", "occurrences"), ("image set-status-many", "images")],
)
def test_as_many_statuses_as_the_app_changes_at_once(name: str, what: str) -> None:
    """The command and the MCP tools stopped at 500, as the server did."""
    sent: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.extend(json.loads(request.content)["finding_ids"])
        return httpx.Response(200, json={"updated": len(sent), "status": "reviewing"})

    numbers = list(range(1, MAX_STATUS_CHANGES + 1))
    assert _run(name, handler, **{what: numbers}, status="reviewing")["updated"] == len(numbers)
    assert sent == numbers
    with pytest.raises(ValidationError, match="at most 100000 items"):
        _run(name, handler, **{what: [*numbers, 0]}, status="reviewing")


@pytest.mark.parametrize("name", ["occurrence set-status-many", "image set-status-many"])
def test_several_numbers_are_typed_one_after_another(name: str) -> None:
    shown = CliRunner().invoke(command.app, [*name.split(), "--help"], env={"COLUMNS": "200"})
    assert f"{name.split()[0].upper()}S..." in shown.output


def test_no_alt_text_and_empty_alt_text_are_told_apart() -> None:
    assert plain._alt(None) == "no alt text"
    assert plain._alt("") == "empty alt text (marked decorative)"
    assert plain._alt("Campus") == "alt text “Campus”"


# --------------------------------------------------------------- suggestions


def test_a_full_queue_is_a_refusal_not_a_fault() -> None:
    with pytest.raises(ActionError, match="Too many") as caught:
        _run(
            "suggestion start",
            _answer(429, {"detail": "Too many AI suggestions are waiting."}),
            report=2,
            number=7,
        )
    assert caught.value.problem == Problem.REFUSED


def test_no_suggestion_yet_is_not_found() -> None:
    with pytest.raises(ActionError, match="no AI suggestion for image on page #7") as caught:
        _run("suggestion latest", _answer(200, None), report=2, number=7, kind="image-on-page")
    assert caught.value.problem == Problem.NOT_FOUND


def test_a_rating_is_taken_back_by_sending_none() -> None:
    rate = _action("suggestion rate").input
    assert rate(report=2, suggestion=5, rating="none").wire() == {
        "scan_id": 2,
        "suggestion_id": 5,
        "feedback": None,
    }


# ------------------------------------------------------------------ new scan


def test_a_site_search_is_sent_as_the_form_sends_it() -> None:
    sent = ScanStart(
        address="a.test",
        search_for=["css:input[name=q]=parking"],
        search_choose=["Campus=Ann Arbor"],
        search_button="Go",
        search_page="a.test/find",
    ).wire()
    assert sent == {
        "url": "https://a.test",
        "search": {
            "confirmed": True,
            "fields": [
                {"by": "selector", "target": "input[name=q]", "value": "parking", "kind": "text"},
                {"by": "label", "target": "Campus", "value": "Ann Arbor", "kind": "select"},
            ],
            "page_url": "https://a.test/find",
            "submit": {"by": "label", "target": "Go"},
        },
    }
    SearchConfig.model_validate(sent["search"])


@pytest.mark.parametrize(
    "choices", [{"search_for": ["parking"]}, {"search_for": ["=a"]}, {"search_button": "Go"}]
)
def test_half_a_site_search_is_refused(choices: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ScanStart(address="a.test", **choices)


def _stored_settings(**changed: Any) -> dict[str, Any]:
    settings = {
        "url": "https://old.test/",
        "user_agent": "",
        "user_agent_choice": "chrome",
        "google_sign_in": False,
        "all_pages": True,
        "max_pages": 2500,
        "skip_keyboard": True,
        "search": None,
    }
    return {"mode": "public", "settings": {**settings, **changed}}


def _start_like(stored: dict[str, Any], **choices: Any) -> dict[str, Any]:
    sent: list[Any] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.path == "/api/scans/2/settings"
            return httpx.Response(200, json=stored)
        sent.append(json.loads(request.content))
        return httpx.Response(201, json={"scan_id": 3})

    _run("scan start", handler, address="https://a.test/", settings_of=2, **choices)
    return dict(sent[0])


def test_a_reports_settings_are_used_where_nothing_is_chosen() -> None:
    sent = _start_like(_stored_settings())
    assert (sent["url"], sent["all_pages"]) == ("https://a.test/", True)
    assert sent["skip_keyboard"] is True
    assert "scan_id" not in sent

    sent = _start_like(_stored_settings(), max_pages=5, keyboard_check=True)
    assert "all_pages" not in sent
    assert (sent["max_pages"], sent["skip_keyboard"]) == (5, False)


def test_a_reports_check_that_is_off_or_turned_off_takes_its_choices_along() -> None:
    sending = _stored_settings(skip_forms=False, send_empty_forms=True)
    assert "send_empty_forms" not in _start_like(sending, form_check=False)
    assert _start_like(sending, workers=2)["send_empty_forms"] is True
    without = _stored_settings(skip_forms=True, send_empty_forms=False)
    with pytest.raises(ActionError, match="Turn it on too"):
        _start_like(without, send_empty_forms=True)
    assert _start_like(without, form_check=True, send_empty_forms=True)["skip_forms"] is False


def test_a_document_limit_is_sent_by_its_own_name_and_beats_a_stored_one() -> None:
    """``--max-documents`` and ``--every-document`` (2026-12-18); a number
    chosen now replaces a report's "every document"."""
    sent = ScanStart(address="https://a.test/", max_documents=40).wire()
    assert sent == {"url": "https://a.test/", "max_documents": 40}
    sent = ScanStart(address="https://a.test/", every_document=True).wire()
    assert sent == {"url": "https://a.test/", "all_documents": True}
    stored = _stored_settings(all_documents=True, max_documents=200)
    sent = _start_like(stored, max_documents=40)
    assert "all_documents" not in sent
    assert sent["max_documents"] == 40


def test_settings_that_cannot_be_repeated_are_refused() -> None:
    with pytest.raises(ActionError, match="with a sign-in"):
        _start_like({**_stored_settings(), "mode": "login"})
    typed = _stored_settings(user_agent_choice="custom")
    with pytest.raises(ActionError, match="browser name"):
        _start_like(typed)
    assert _start_like(typed, browser_name="axcess")["user_agent_choice"] == "axcess"


def test_a_part_of_a_site_is_not_asked_for_as_the_whole() -> None:
    check = _action("scan check-address").input
    assert check(address="a.test/b").wire() == {"url": "https://a.test/b"}
    assert check(address="a.test/b", whole_site=True).wire()["whole_host"] == "1"


# ------------------------------------------------------------------ sign-ins


def test_choosing_to_read_images_is_the_yes_to_saving_them() -> None:
    sent = SignInOpen(address="a.test").wire()
    assert sent == {
        "seed_url": "https://a.test",
        "authorization_acknowledged": True,
        "image_analysis_acknowledged": False,
    }
    sent = SignInOpen(address="a.test", image_text_check=True).wire()
    assert (sent["skip_ocr"], sent["image_analysis_acknowledged"]) == (False, True)
    with pytest.raises(ValidationError, match="Choose both"):
        SignInOpen(address="a.test", ai_image_check=True)


def test_a_sign_in_scans_choices_have_its_own_defaults() -> None:
    """Each choice whose default differs is described again."""
    for setting in SIGN_IN_DEFAULTS:
        if SIGN_IN_DEFAULTS[setting] == SCAN_DEFAULTS[setting]:
            continue
        (name,) = [
            name
            for name, field in SignInOpen.model_fields.items()
            if field.serialization_alias == setting
        ]
        field = SignInOpen.model_fields[name]
        assert field.description != ScanStart.model_fields[name].description, name


def _open_like(stored: dict[str, Any], **choices: Any) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=stored)
        return httpx.Response(201, json={"sign_in_id": "x", **json.loads(request.content)})

    return _run("sign-in open", handler, address="a.test", settings_of=2, **choices)


def test_the_yes_to_saving_images_is_not_taken_from_a_report() -> None:
    stored = {**_stored_settings(skip_ocr=False), "mode": "login"}
    with pytest.raises(ActionError, match="Say again"):
        _open_like(stored)
    assert _open_like(stored, image_text_check=True)["image_analysis_acknowledged"] is True
    assert _open_like(stored, image_text_check=False)["skip_ocr"] is True
    with pytest.raises(ActionError, match="without a sign-in"):
        _open_like(_stored_settings())


def test_the_waiting_sign_in_needs_no_id() -> None:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(f"{request.method} {request.url.path}")
        if request.method == "GET":
            return httpx.Response(200, json={"sign_in": {"sign_in_id": "waiting"}})
        return httpx.Response(201, json={"scan_id": 3})

    _run("sign-in start-scan", handler)
    _run("sign-in start-scan", handler, sign_in="mine")
    assert [path for path in asked if path.startswith("POST")] == [
        "POST /api/local-sign-ins/waiting/start",
        "POST /api/local-sign-ins/mine/start",
    ]
    with pytest.raises(ActionError, match="No sign-in is waiting") as caught:
        _run("sign-in start-scan", _answer(200, {"sign_in": None}))
    assert caught.value.problem == Problem.NOT_FOUND


# --------------------------------------------------------------- AI features


def _use_my_model(files: list[dict[str, Any]], model: str, **settings: Any) -> dict[str, Any]:
    """What is sent to use ``model`` when these files were added."""
    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"my_models": files})
        sent.append(json.loads(request.content))
        return httpx.Response(503, json={"detail": "Sent"})

    with pytest.raises(ActionError) as caught:
        _run("ai use-my-model", handler, model=model, **settings)
    if not sent:
        raise caught.value
    return sent[0]


def _model_file(letter: str, name: str, **rest: Any) -> dict[str, Any]:
    return {
        "sha256": letter * 64,
        "name": name,
        "file": f"{letter}.gguf",
        "kind": "model",
        "for_model": None,
        **rest,
    }


def test_your_own_model_is_found_by_name_and_keeps_its_image_addon() -> None:
    files = [
        _model_file("c", "Projector", kind="image_addon", for_model="a" * 64),
        _model_file("a", "Tiny"),
        _model_file("b", "Twin"),
        _model_file("d", "Twin"),
    ]
    assert _use_my_model(files, "Tiny", temperature=0.6, top_k=20) == {
        "model": "a" * 64,
        "image_addon": "c" * 64,
        "sampling": {"temp": 0.6, "top-k": 20},
        "confirm": True,
    }
    plain_one = _use_my_model(files, "b.gguf")
    assert (plain_one["image_addon"], plain_one["sampling"]) == (None, None)
    with pytest.raises(ActionError, match="2 model files") as caught:
        _use_my_model(files, "Twin")
    assert caught.value.problem == Problem.REFUSED
    with pytest.raises(ActionError, match="There are: Tiny") as caught:
        _use_my_model(files, "Projector")
    assert caught.value.problem == Problem.NOT_FOUND
    with pytest.raises(ActionError, match="A person adds one in the app"):
        _use_my_model([], "Tiny")


def test_the_answer_settings_have_the_servers_names_and_ranges() -> None:
    given = _action("ai use-my-model").input
    names = [name for name in given.model_fields if name != "model"]
    assert len(names) == len(SAMPLING_RANGES)
    for name, (setting, (low, high)) in zip(names, SAMPLING_RANGES.items(), strict=True):
        for value in (low, high):
            sent = given(model="a" * 64, **{name: value}).wire()
            assert sent["sampling"] == {setting: value}
            UseMyModelRequest(**sent)
        for value in (low - 1, high + 1):
            with pytest.raises(ValidationError):
                given(model="a" * 64, **{name: value})


def test_loading_an_ai_model_is_given_time() -> None:
    waited: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        waited[request.url.path] = request.extensions["timeout"]["read"]
        return httpx.Response(200, json={"state": "started", "enabled": True, "reports": []})

    _run("ai start", handler)
    _run("ai turn", handler, state="on")
    # The server waits three minutes for a model, for each way it can run it.
    assert min(waited.values()) >= 600


def test_a_model_file_is_sent_as_it_is(axcess: Callable[..., Any], tmp_path: Path) -> None:
    model = {**_model_file("a", "Tiny"), "size": 5}
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"my_models": [model]})
        request.read()
        sent.append(request)
        return httpx.Response(200, json=model)

    file = tmp_path / "my model.gguf"
    file.write_bytes(b"GGUF\n")
    add = ("ai", "add-my-model", str(file))
    added = axcess(*add, answer=handler)
    assert added.exit_code == 0
    assert added.stdout.startswith("Added: Tiny")
    axcess(*add, "--image-addon-for", "Tiny", answer=handler)
    assert [dict(request.url.params) for request in sent] == [
        {"kind": "model", "name": "my model.gguf"},
        {"kind": "image_addon", "for_model": "a" * 64, "name": "my model.gguf"},
    ]
    assert [request.content for request in sent] == [b"GGUF\n"] * 2

    for wrong in (tmp_path, tmp_path / "gone.gguf"):
        refused = axcess("ai", "add-my-model", str(wrong), answer=handler)
        assert refused.exit_code == Problem.WRONG_INPUT
        assert "There is no file" in refused.stderr
    assert len(sent) == 2
