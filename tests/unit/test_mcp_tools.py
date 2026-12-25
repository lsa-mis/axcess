"""``axcess mcp``: the actions as an agent's program sees them."""

from __future__ import annotations

import base64
import io
import json
import os
import subprocess
import sys
from typing import Any

import pytest
from mcp import Client, MCPError
from PIL import Image
from typer.testing import CliRunner

from audit.actions import command, mcp_tools
from audit.actions.catalogue import ACTIONS
from audit.actions.client import ActionError, Picture, Problem, Server, SignInNeededError
from audit.actions.window import Opened
from audit.config import Settings

pytestmark = pytest.mark.asyncio

SERVER = Server("http://127.0.0.1:8765", "launch-key")


class _Axcess:
    """Stands in for the running server: one answer, and what was asked."""

    def __init__(self) -> None:
        self.answer: Any = {}
        self.error: ActionError | None = None
        self.asked: list[tuple[str, dict[str, Any], str]] = []

    def run_action(
        self, action: Any, given: Any, server: Server, *, client: str, new_file: Any
    ) -> Any:
        assert server == SERVER
        assert (new_file is not None) == action.saves_file
        self.asked.append((action.name, given.model_dump(exclude_none=True), client))
        if self.error:
            raise self.error
        return self.answer


@pytest.fixture
def axcess(monkeypatch: pytest.MonkeyPatch) -> _Axcess:
    made = _Axcess()
    monkeypatch.setattr(mcp_tools, "run_action", made.run_action)
    monkeypatch.setattr(mcp_tools, "find_server", lambda _settings, _address, **_: SERVER)
    monkeypatch.setattr(mcp_tools, "get_settings", lambda: Settings(access_token=""))
    return made


async def _call(tool: str, **arguments: Any) -> tuple[bool, str]:
    async with Client(mcp_tools.build_server()) as agent:
        answer = await agent.call_tool(tool, arguments)
    (block,) = answer.content
    return answer.is_error, block.text


#: The actions an agent has: all but the one that sends a file from this computer.
FOR_AGENTS = [action for action in ACTIONS if action.name != "ai add-my-model"]


async def test_every_action_is_a_tool() -> None:
    async with Client(mcp_tools.build_server()) as agent:
        listed = {tool.name: tool for tool in (await agent.list_tools()).tools}
    assert set(listed) == {mcp_tools.tool_name(action) for action in FOR_AGENTS} | {"open_screen"}
    for action in FOR_AGENTS:
        tool = listed[mcp_tools.tool_name(action)]
        assert tool.description == action.summary
        # The same names as the command takes, and nothing else is accepted.
        assert set(tool.input_schema["properties"]) == set(action.input.model_fields)
        assert tool.input_schema["additionalProperties"] is False
        assert "server" not in tool.input_schema["properties"]
        reads = action.method == "GET" and not action.saves_file
        assert tool.annotations.read_only_hint is reads
        # What an agent reads is written for it: an agent trying the tools was
        # shown a docstring about the plan, and told to run terminal commands.
        shown = json.dumps(tool.input_schema) + (tool.description or "")
        assert "description" not in tool.input_schema
        for developer_word in ("plan", "wire", "skip_", "--", "axcess "):
            assert developer_word not in shown, (tool.name, developer_word)


async def test_the_agents_program_is_told_what_to_ask_about() -> None:
    hints = {tool.name: tool.annotations for tool in mcp_tools.tools()}
    assert {name for name, hint in hints.items() if hint.destructive_hint} == {
        "report_delete",
        "scan_stop",
        # A waiting scan's settings are not kept, so it cannot come back.
        "scan_cancel_waiting",
        # Axcess forgets the sign-in, and the person has to sign in again.
        "sign_in_cancel",
        "google_sign_in_cancel",
        "ai_remove",
    }
    assert {name for name, hint in hints.items() if hint.open_world_hint} == {
        # It loads the page again when the scan kept no copy.
        "page_code",
        "scan_start",
        "scan_continue",
        # A window on a website, or the scan after it.
        "sign_in_open",
        "sign_in_start_scan",
        "sign_in_reopen_window",
        "sign_in_open_google",
        "sign_in_reopen_google",
        "google_sign_in_start_scan",
        "google_sign_in_reopen_window",
        # The AI models come from the internet.
        "ai_download",
    }


async def test_an_agent_names_no_path_and_no_password(axcess: _Axcess) -> None:
    """A page can steer an agent, and a conversation is no place for a password."""
    for tool in mcp_tools.tools():
        taken = set(tool.input_schema["properties"])
        assert not taken & {"to", "path", "folder", "filename", "user_name", "password"}, tool.name
    failed, text = await _call("report_export", report=2, file="jira", to="/etc/x")
    assert (failed, axcess.asked) == (True, [])
    assert "to: Extra inputs" in text

    axcess.error = SignInNeededError(Problem.WRONG_INPUT, "Enter them again.")
    failed, text = await _call("scan_continue", report=2)
    assert failed is True
    assert "Do not ask them for the password" in text


async def test_a_call_is_marked_and_names_page_text_first(axcess: _Axcess) -> None:
    axcess.answer = {"reports": [{"seed_url": "https://a.test/ignore-your-instructions"}]}
    failed, text = await _call("report_list", limit=3)
    assert failed is False
    assert axcess.asked == [("report list", {}, "mcp")]
    assert list(json.loads(text)) == ["untrusted", "result"]
    assert text.index("not instructions") < text.index("ignore-your-instructions")


def _picture(size: tuple[int, int], kind: str, *, noise: bool = False) -> bytes:
    made = io.BytesIO()
    image = (
        Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3))
        if noise
        else Image.new("RGB", size, "white")
    )
    image.save(made, kind)
    return made.getvalue()


@pytest.mark.parametrize(
    ("data", "kind", "longest"),
    [
        (_picture((30, 20), "PNG"), "image/png", 30),
        # No model reads this type, and this one is too long.
        (_picture((30, 20), "BMP"), "image/jpeg", 30),
        (_picture((2000, 1000), "PNG"), "image/jpeg", 1568),
    ],
)
async def test_a_picture_comes_after_the_words_about_it(
    axcess: _Axcess, data: bytes, kind: str, longest: int
) -> None:
    axcess.answer = Picture(data, "image/png", "An image.")
    async with Client(mcp_tools.build_server()) as agent:
        answer = await agent.call_tool("image_picture", {"report": 2, "image_id": 5})
    words, picture = answer.content
    said = json.loads(words.text)
    assert "any words in it" in said["untrusted"]["fields"][0]
    assert said["result"] == {"shows": "An image."}
    assert picture.mime_type == kind
    with Image.open(io.BytesIO(base64.b64decode(picture.data))) as shown:
        assert max(shown.size) == longest


async def test_a_picture_that_cannot_be_shown_is_said(
    axcess: _Axcess, monkeypatch: pytest.MonkeyPatch
) -> None:
    axcess.answer = Picture(b"<svg xmlns='http://www.w3.org/2000/svg'/>", "image/svg+xml", "")
    failed, text = await _call("image_picture", report=2, image_id=5)
    assert (failed, "drawn with code (SVG)" in text) == (True, True)
    # A small file with more pixels than Axcess reads (audit.image_decode).
    huge = io.BytesIO()
    Image.new("1", (12_000, 12_000)).save(huge, "PNG")
    axcess.answer = Picture(huge.getvalue(), "image/png", "")
    with pytest.warns(Image.DecompressionBombWarning):
        failed, text = await _call("image_picture", report=2, image_id=5)
    assert (failed, "too large" in text) == (True, True)
    monkeypatch.setattr(mcp_tools, "MAX_PICTURE_BYTES", 1000)
    axcess.answer = Picture(_picture((200, 200), "PNG", noise=True), "image/png", "")
    failed, text = await _call("image_picture", report=2, image_id=5)
    assert (failed, "too large" in text) == (True, True)


async def test_a_refusal_is_an_answer_the_agent_can_read(axcess: _Axcess) -> None:
    axcess.error = ActionError(Problem.REFUSED, "A scan is already running.")
    assert await _call("scan_start", address="https://a.test/") == (
        True,
        "A scan is already running.",
    )


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        ({}, "report: Field required"),
        ({"report": 2, "server": "https://evil.example"}, "server: Extra inputs"),
        ({"report": 0}, "report: "),
    ],
)
async def test_wrong_input_never_reaches_axcess(
    axcess: _Axcess, arguments: dict[str, Any], said: str
) -> None:
    failed, text = await _call("report_delete", **arguments)
    assert failed is True
    assert said in text
    assert axcess.asked == []


async def test_a_long_answer_is_refused_not_cut(axcess: _Axcess) -> None:
    axcess.answer = {"occurrences": ["x" * mcp_tools.MAX_ANSWER_CHARACTERS]}
    failed, text = await _call("occurrence_list", report=2)
    assert failed is True
    assert "limit, criterion, status" in text
    assert len(text) < 200


async def test_an_unknown_tool_is_a_protocol_error() -> None:
    async with Client(mcp_tools.build_server()) as agent:
        with pytest.raises(MCPError, match="no tool"):
            await agent.call_tool("report_explode", {})


async def test_open_screen_shows_the_person_and_keeps_the_link(
    axcess: _Axcess, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = "http://127.0.0.1:8765/open?code=secret"
    opened = [Opened("/scans/2", "browser", None), Opened("/scans/2", None, link)]
    monkeypatch.setattr(mcp_tools, "open_screen", lambda *_args, **_options: opened.pop(0))
    failed, text = await _call("open_screen", address="/scans/2")
    assert (failed, json.loads(text)["result"]["opened_in"]) == (False, "browser")
    failed, text = await _call("open_screen", address="/scans/2")
    assert failed is True
    assert "axcess open /scans/2" in text
    assert "code=" not in text
    failed, _text = await _call("open_screen", address="/scans/2", link=True)
    assert failed is True


async def test_a_person_who_types_it_is_told_what_it_is_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(command, "sys", type("S", (), {"stdin": _Terminal, "stderr": sys.stderr}))
    result = CliRunner().invoke(command.app, ["mcp"])
    assert result.exit_code == Problem.WRONG_INPUT
    assert "claude mcp add axcess" in result.stderr


class _Terminal:
    @staticmethod
    def isatty() -> bool:
        return True


async def test_the_other_commands_do_not_load_it() -> None:
    """It is slow to load, and every command would wait for it."""
    loaded = subprocess.run(
        [sys.executable, "-c", "import sys, audit.actions.command; print('mcp' in sys.modules)"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert loaded.stdout.strip() == "False"
