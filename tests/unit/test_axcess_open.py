"""``axcess open``, and the rule for which addresses are the app's screens."""

from __future__ import annotations

import json
import subprocess
import webbrowser
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from audit import installed_app
from audit.actions import client, command, window
from audit.actions.background import BackgroundStartError
from audit.config import Settings
from audit.web.launch import SERVER_FILE, RunningServer, ServerNotRunningError
from audit.web.screens import MAX_ADDRESS_LENGTH, app_path

ADDRESS = "http://127.0.0.1:8765"
LINK = f"{ADDRESS}/open?code=abc"


@pytest.mark.parametrize(
    ("address", "path"),
    [
        ("/", "/app/"),
        ("/app", "/app/"),
        ("/app/", "/app/"),
        ("/scans/12", "/app/scans/12"),
        ("/app/scans/12", "/app/scans/12"),
        ("/scans/2/pages/1#finding-1", "/app/scans/2/pages/1#finding-1"),
        ("/scans/2/issues/axe%3Aregion", "/app/scans/2/issues/axe%3Aregion"),
        # Dots and addresses in a query are text, not a path.
        ("/scans/2/pages?q=https://a.test/../b", "/app/scans/2/pages?q=https://a.test/../b"),
        # Stays in the app, which says there is no such screen.
        ("/api/scans", "/app/api/scans"),
    ],
)
def test_a_screen_is_found_by_either_address(address: str, path: str) -> None:
    assert app_path(address) == path


@pytest.mark.parametrize(
    "address",
    [
        "",
        "scans/12",
        "https://evil.example/",
        "//evil.example",
        "/\\evil.example",
        "javascript:alert(1)",
        "/app/../api/scans",
        "/scans/..",
        "/app/%2e%2e/api/scans",
        "/app/.%2E/api/scans",
        "/app/..%5Capi",
        "/app/\r\nX: 1",
        "/" + "a" * MAX_ADDRESS_LENGTH,
    ],
)
def test_anything_else_is_not_a_screen(address: str) -> None:
    assert app_path(address) is None


class _Computer:
    """Stands in for the app, the browser and the server. Nothing real opens."""

    def __init__(self) -> None:
        self.called: list[list[str]] = []
        self.environment: dict[str, str] = {}
        self.browser: list[str] = []
        self.links: list[dict[str, Any]] = []
        self.app_ends_with: int | None = 0
        self.browser_opens = True
        self.link_error: Exception | None = None
        #: Servers started in the background (plan step 10), and the one a
        #: start gives, or None for a start that fails.
        self.started = 0
        self.starts: RunningServer | None = None

    def start_in_background(self, _settings: Settings) -> RunningServer:
        self.started += 1
        if self.starts is None:
            raise BackgroundStartError("Axcess could not start in the background.")
        return self.starts

    def popen(self, args: list[str], **options: Any) -> _Computer:
        self.called.append(args)
        self.environment = options["env"]
        return self

    def wait(self, timeout: float) -> int:
        if self.app_ends_with is None:
            raise subprocess.TimeoutExpired("app", timeout)
        return self.app_ends_with

    def open_browser(self, link: str) -> bool:
        self.browser.append(link)
        return self.browser_opens

    def new_link(self, address: str, key: str, **options: Any) -> str:
        if self.link_error:
            raise ServerNotRunningError from self.link_error
        self.links.append({"address": address, "key": key, **options})
        return LINK


@pytest.fixture
def computer(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _Computer:
    made = _Computer()
    monkeypatch.setattr(window.subprocess, "Popen", made.popen)
    monkeypatch.setattr(webbrowser, "open", made.open_browser)
    monkeypatch.setattr(window, "new_link", made.new_link)
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("AXCESS_SERVER", raising=False)
    settings = Settings(data_dir=tmp_path, access_token="")
    monkeypatch.setattr(command, "get_settings", lambda: settings)
    monkeypatch.setattr(window, "start_in_background", made.start_in_background)
    # A server.json written here stands for a server that runs (holds its lock).
    running = lambda _settings: (tmp_path / SERVER_FILE).exists()  # noqa: E731
    monkeypatch.setattr(window, "server_is_running", running)
    monkeypatch.setattr(client, "server_is_running", running)
    monkeypatch.setattr(installed_app, "find", lambda: None)
    return made


def _running(tmp_path: Path, *app: str) -> None:
    (tmp_path / SERVER_FILE).write_text(
        json.dumps({"address": ADDRESS, "pid": 1, "key": "k3y", "app": app})
    )


def _open(*args: str) -> Any:
    return CliRunner().invoke(command.app, ["open", *args])


def test_the_running_app_is_asked_to_move_its_window(
    computer: _Computer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ELECTRON_RUN_AS_NODE", "1")
    _running(tmp_path, "/opt/electron", "/repo/desktop")
    result = _open("/scans/12")
    assert (result.exit_code, result.output) == (0, "Opened in the Axcess app: /scans/12\n")
    assert computer.called == [["/opt/electron", "/repo/desktop", "--open=/app/scans/12"]]
    assert "ELECTRON_RUN_AS_NODE" not in computer.environment
    assert (computer.links, computer.browser) == ([], [])


@pytest.mark.parametrize(("ends_with", "exit_code"), [(None, 0), (0, 0), (1, 1)])
def test_an_app_that_fails_is_not_called_open(
    computer: _Computer, tmp_path: Path, ends_with: int | None, exit_code: int
) -> None:
    """Still running after the wait: it was not open, and is now."""
    _running(tmp_path, "/opt/Axcess")
    computer.app_ends_with = ends_with
    assert _open("/scans/12").exit_code == exit_code


def test_without_the_app_a_one_time_link_opens_in_the_browser(
    computer: _Computer, tmp_path: Path
) -> None:
    _running(tmp_path)
    shown = json.loads(_open("/scans/12", "--json").stdout)
    assert shown == {"result": {"app_address": "/scans/12", "opened_in": "browser", "link": None}}
    assert computer.browser == [LINK]
    assert computer.links == [
        {
            "address": ADDRESS,
            "key": "k3y",
            "next_path": "/app/scans/12",
            "base": None,
            "client": "command-line",
        }
    ]


def test_link_prints_only_the_link(computer: _Computer, tmp_path: Path) -> None:
    _running(tmp_path, "/opt/Axcess")
    assert _open("/scans/12", "--link").stdout == f"{LINK}\n"
    assert (computer.called, computer.browser) == ([], [])


def test_dev_uses_the_development_server(computer: _Computer, tmp_path: Path) -> None:
    _running(tmp_path, "/opt/Axcess")
    _open("--dev")
    assert computer.links[0]["base"] == window.DEV_ADDRESS
    assert computer.called == []


def test_where_no_browser_can_open_the_link_is_printed(
    computer: _Computer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _running(tmp_path)
    computer.browser_opens = False
    assert _open("/scans/12").stdout == f"{LINK}\n"
    monkeypatch.setattr(window.sys, "platform", "linux")
    for name in ("DISPLAY", "WAYLAND_DISPLAY", "BROWSER"):
        monkeypatch.delenv(name, raising=False)
    computer.browser.clear()
    assert _open("/scans/12").stdout == f"{LINK}\n"
    assert computer.browser == []


def test_refusals(computer: _Computer, tmp_path: Path) -> None:
    assert _open("/scans/12").exit_code == 3
    assert computer.started == 1, "a server was tried in the background first"
    _running(tmp_path)
    outside = _open("https://evil.example/")
    assert outside.exit_code == 2
    assert "not a screen of Axcess" in outside.stderr
    computer.link_error = httpx.ConnectError("refused")
    assert _open("/scans/12").exit_code == 3
    request = httpx.Request("POST", ADDRESS)
    computer.link_error = httpx.HTTPStatusError(
        "401", request=request, response=httpx.Response(401, request=request)
    )
    refused = _open("/scans/12")
    assert refused.exit_code == 1
    assert "did not accept" in refused.stderr
    assert (computer.called, computer.browser) == ([], [])


def test_from_source_a_server_starts_in_the_background_first(computer: _Computer) -> None:
    computer.starts = RunningServer(address=ADDRESS, pid=1, key="k3y")
    result = _open("/scans/12")
    assert result.exit_code == 0
    assert computer.started == 1
    assert computer.links[0]["address"] == ADDRESS
    assert computer.browser == [LINK]


def test_the_installed_app_is_started_when_it_is_closed(
    computer: _Computer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No server runs: the app itself opens at the screen, and it starts its
    server or uses one the command started (desktop/src/main.cjs)."""
    app = installed_app.InstalledApp(
        resources=tmp_path / "resources",
        program=tmp_path / "Axcess",
        programs=tmp_path / "resources" / "backend-dist" / "axcess-server",
        appimage=None,
    )
    monkeypatch.setattr(installed_app, "find", lambda: app)
    monkeypatch.setattr(
        installed_app,
        "server_environment",
        lambda _app: {"AUDIT_APP_COMMAND": json.dumps(["/home/a/Axcess.AppImage"])},
    )
    computer.app_ends_with = None  # the app keeps running: it was not open
    result = _open("/scans/12")
    assert (result.exit_code, result.output) == (0, "Opened in the Axcess app: /scans/12\n")
    assert computer.called == [["/home/a/Axcess.AppImage", "--open=/app/scans/12"]]
    assert (computer.started, computer.links) == (0, [])
