"""The command inside the installed app and without a window (plan steps 10, 12).

The real installed programs are checked on each system by
``desktop/scripts/verify-packaged.cjs`` in the desktop build. These check the
rules around them without building the app.
"""

from __future__ import annotations

import json
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from audit import desktop_server, installed_app, terminal_command
from audit.actions import background
from audit.actions.client import ActionError, Problem, Server, find_server
from audit.config import Settings, get_settings
from audit.installed_app import InstalledApp
from audit.web.launch import (
    KEY_ENV,
    SERVER_FILE,
    RunningServer,
    ServerAlreadyRunningError,
    launched,
)

STARTED = RunningServer(address="http://127.0.0.1:4321", pid=7, key="new-key")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path, access_token="")


def _fake_app(root: Path, *, appimage: Path | None = None) -> InstalledApp:
    resources = root / "resources"
    return InstalledApp(
        resources=resources,
        program=root / "Axcess",
        programs=resources / "backend-dist" / "axcess-server",
        appimage=appimage,
    )


# --- Finding a server, or starting one (step 10) -----------------------------


def test_with_no_server_running_one_is_started(settings: Settings) -> None:
    asked: list[Settings] = []

    def start(given: Settings) -> RunningServer:
        asked.append(given)
        return STARTED

    assert find_server(settings, start=start) == Server(STARTED.address, STARTED.key)
    assert asked == [settings]


def test_a_file_left_by_a_crashed_server_is_replaced(settings: Settings) -> None:
    (settings.data_dir / SERVER_FILE).write_text(
        json.dumps({"address": "http://127.0.0.1:1", "pid": 1, "key": "old"})
    )
    assert find_server(settings, start=lambda _settings: STARTED).key == "new-key"
    # Without ``start`` the file is used as it is, as before.
    assert find_server(settings).key == "old"


def test_a_running_server_is_used_and_none_is_started(settings: Settings) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])

    def start(_settings: Settings) -> RunningServer:
        raise AssertionError("started a second server")

    with launched(settings, host="127.0.0.1", port=port) as running:
        assert running is not None
        assert find_server(settings, start=start).key == running.key


def test_a_hosted_server_or_an_address_is_never_started(settings: Settings) -> None:
    def start(_settings: Settings) -> RunningServer:
        raise AssertionError("started a server for a hosted one")

    hosted = settings.model_copy(update={"access_token": "token"})
    assert find_server(hosted, start=start).key == "token"
    assert find_server(settings, "http://192.0.2.1:8765", start=start).key == ""


def test_a_start_that_fails_says_axcess_is_not_running(settings: Settings) -> None:
    def start(_settings: Settings) -> RunningServer:
        raise background.BackgroundStartError("It said why in its log.")

    with pytest.raises(ActionError) as caught:
        find_server(settings, start=start)
    assert caught.value.problem == Problem.NOT_RUNNING
    assert "in its log" in caught.value.message


# --- What the command starts -------------------------------------------------


def test_from_source_the_server_is_this_python(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(installed_app, "find", lambda: None)
    command = background._server_command(4321)
    assert command[:3] == [sys.executable, "-m", "audit.desktop_server"]
    assert "--background" in command
    assert command[command.index("--stop-when-idle") + 1] == str(background.BACKGROUND_IDLE_MINUTES)


def test_installed_the_server_is_the_one_beside_the_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _fake_app(tmp_path)
    monkeypatch.setattr(installed_app, "find", lambda: app)
    assert background._server_command(4321)[0] == str(app.server())


def test_in_an_appimage_the_server_gets_a_mount_of_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The command's own mount ends with the command; the server's must not."""
    app = _fake_app(tmp_path, appimage=Path("/home/a/Axcess.AppImage"))
    monkeypatch.setattr(installed_app, "find", lambda: app)
    command = background._server_command(4321)
    assert command[:3] == ["/bin/sh", "-c", installed_app.APPIMAGE_RUN_SCRIPT]
    assert command[4:6] == [
        "/home/a/Axcess.AppImage",
        f"resources/backend-dist/axcess-server/{Path(app.server()).name}",
    ]
    assert "--appimage-mount" in installed_app.APPIMAGE_RUN_SCRIPT
    assert "'" not in installed_app.APPIMAGE_RUN_SCRIPT, "it is put inside single quotes"


def test_the_server_gets_the_commands_own_data_folder(tmp_path: Path, settings: Settings) -> None:
    given = background._same_data_folder(settings)
    assert given["AUDIT_DATA_DIR"] == str(tmp_path.resolve())
    assert Path(given["AUDIT_DB_PATH"]).is_absolute()


# --- The installed app's data folder (step 12) ---------------------------------


def test_from_source_there_is_no_installed_app(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert installed_app.find() is None
    assert installed_app.use_app_data_folder() is None


def test_installed_the_app_is_found_around_the_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _fake_app(tmp_path)
    app.programs.mkdir(parents=True)
    program = tmp_path / ("Axcess.exe" if sys.platform == "win32" else "Axcess")
    if sys.platform == "darwin":
        program = tmp_path / "MacOS" / "Axcess"
        program.parent.mkdir()
    program.write_text("")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(app.programs / "axcess"))
    monkeypatch.setenv("APPIMAGE", "/home/a/Axcess.AppImage")
    found = installed_app.find()
    assert found is not None
    assert (found.resources, found.program) == (app.resources.resolve(), program.resolve())
    assert (found.appimage is not None) == sys.platform.startswith("linux")


def test_the_command_takes_only_the_apps_data_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A folder the person set on purpose stays; nothing but the data folder
    settings comes from the app (not, say, an empty access token)."""
    monkeypatch.setattr(installed_app, "find", lambda: _fake_app(tmp_path))
    app_folder = tmp_path / "config" / "Axcess" / "data"
    monkeypatch.setattr(
        installed_app,
        "server_environment",
        lambda _app: {
            "AUDIT_DATA_DIR": str(app_folder),
            "AUDIT_DB_PATH": str(app_folder / "audit.db"),
            "AUDIT_BLOB_DIR": str(app_folder / "blobs"),
            "AUDIT_LOG_DIR": str(app_folder / "logs"),
            "AUDIT_ACCESS_TOKEN": "",
        },
    )
    for name in installed_app.DATA_SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AUDIT_ACCESS_TOKEN", "hosted")
    monkeypatch.setenv("AUDIT_LOG_DIR", str(tmp_path / "my-logs"))
    installed_app.use_app_data_folder()
    chosen = get_settings()
    assert chosen.data_dir == app_folder
    assert chosen.db_path == app_folder / "audit.db"
    assert chosen.log_dir == tmp_path / "my-logs"
    assert chosen.access_token == "hosted"  # noqa: S105 - a stand-in token


def test_an_app_that_cannot_answer_is_named(tmp_path: Path) -> None:
    app = _fake_app(tmp_path)
    installed_app.server_environment.cache_clear()
    with pytest.raises(installed_app.InstalledAppError, match="Install Axcess again"):
        installed_app.server_environment(app)


# --- The terminal command (step 12) ------------------------------------------


@pytest.fixture
def linux_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(terminal_command.sys, "platform", "linux")
    monkeypatch.setattr(terminal_command.Path, "home", staticmethod(lambda: home))
    monkeypatch.setenv("PATH", str(home / ".local" / "bin"))
    return home


def test_the_command_is_added_and_taken_out_on_linux(
    linux_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if sys.platform == "win32":
        pytest.skip("the script and its mode are for Linux and macOS")
    app = _fake_app(tmp_path)
    monkeypatch.setattr(installed_app, "find", lambda: app)
    script = linux_home / ".local" / "bin" / "axcess"
    assert terminal_command.status().added is False
    added = terminal_command.change(True)
    assert added.added is True
    assert added.note == "Open a new terminal window and type: axcess --help"
    text = script.read_text()
    assert text.startswith("#!/bin/sh\n" + terminal_command.MARK)
    assert str(app.command()) in text
    assert script.stat().st_mode & 0o111
    assert terminal_command.change(False).added is False
    assert not script.exists()


def test_a_folder_the_terminal_does_not_search_is_named(
    linux_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(installed_app, "find", lambda: _fake_app(tmp_path))
    monkeypatch.setenv("PATH", "/usr/bin")
    note = terminal_command.change(True).note or ""
    assert "does not look in" in note


def test_an_appimage_script_opens_the_appimage(
    linux_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _fake_app(tmp_path, appimage=Path("/home/a/My Apps/Axcess.AppImage"))
    monkeypatch.setattr(installed_app, "find", lambda: app)
    terminal_command.change(True)
    text = (linux_home / ".local" / "bin" / "axcess").read_text()
    assert "appimage='/home/a/My Apps/Axcess.AppImage'" in text
    assert installed_app.APPIMAGE_RUN_SCRIPT in text
    assert "Keep the AppImage where it is" in (terminal_command.status().does or "")


def test_another_programs_axcess_is_never_replaced(
    linux_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(installed_app, "find", lambda: _fake_app(tmp_path))
    script = linux_home / ".local" / "bin" / "axcess"
    script.parent.mkdir(parents=True)
    script.write_text("#!/bin/sh\necho someone else's\n")
    assert "Axcess did not make it" in (terminal_command.status().note or "")
    for added in (True, False):
        with pytest.raises(terminal_command.TerminalCommandError, match="did not make it"):
            terminal_command.change(added)
    assert "someone else's" in script.read_text()


def test_another_copys_command_is_shown_and_replaced(
    linux_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(installed_app, "find", lambda: _fake_app(tmp_path / "old"))
    terminal_command.change(True)
    monkeypatch.setattr(installed_app, "find", lambda: _fake_app(tmp_path / "new"))
    assert "another copy of Axcess" in (terminal_command.status().note or "")
    assert terminal_command.change(True).added is True


def test_from_source_there_is_nothing_to_add(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(installed_app, "find", lambda: None)
    assert terminal_command.status() == terminal_command.TerminalCommand(
        available=False, added=False
    )
    with pytest.raises(terminal_command.TerminalCommandError):
        terminal_command.change(True)


@pytest.mark.parametrize(
    ("entry", "is_axcess"),
    [
        (r"C:\Users\a\AppData\Local\Programs\Axcess\resources\backend-dist\axcess-server", True),
        (r"D:\Axcess\resources\backend-dist\axcess-server\\", True),
        (r"C:\Windows\System32", False),
        (r"C:\tools\axcess-server", False),
    ],
)
def test_a_windows_path_entry_of_any_copy_is_known(entry: str, is_axcess: bool) -> None:
    assert terminal_command._is_axcess_folder(entry.replace("\\", "/")) is is_axcess


# --- The server without a window (step 10) ------------------------------------


class _App:
    class state:  # noqa: N801 - stands in for FastAPI's app.state
        busy = True

        @classmethod
        def work_in_progress(cls) -> bool:
            return cls.busy


def _server(monkeypatch: pytest.MonkeyPatch) -> desktop_server.DesktopServer:
    server = desktop_server.DesktopServer(uvicorn.Config(lambda *_: None))
    monkeypatch.setattr(server, "start_deadline", lambda: None)
    return server


def test_an_idle_server_stops_only_when_nothing_is_in_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _server(monkeypatch)
    server.last_request = time.monotonic() - 60
    _App.state.busy = True
    watcher = server.stop_when_idle(_App, 1.0, check_every_s=0.01)
    time.sleep(0.1)
    assert not server.should_exit, "stopped during a scan"
    _App.state.busy = False
    watcher.join(timeout=2)
    assert server.should_exit


def test_a_request_keeps_the_server_running(monkeypatch: pytest.MonkeyPatch) -> None:
    server = _server(monkeypatch)
    _App.state.busy = False
    stop = threading.Event()

    def asking() -> None:
        while not stop.is_set():
            server.last_request = time.monotonic()
            time.sleep(0.005)

    asker = threading.Thread(target=asking, daemon=True)
    asker.start()
    watcher = server.stop_when_idle(_App, 0.5, check_every_s=0.01)
    try:
        time.sleep(0.2)
        assert not server.should_exit
    finally:
        stop.set()
        asker.join()
        # End the watcher before this test's stand-in ``start_deadline`` is
        # undone. Left running, it found the server idle 0.5 s later, started
        # the real 25 s deadline, and ``os._exit(1)`` ended the whole pytest
        # run partway through a later test, with no summary (2026-12-10).
        server.should_exit = True
        watcher.join(timeout=2)


def test_a_second_server_on_the_same_reports_ends_with_its_own_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The desktop shell reads 75 as "use the one that runs" (main.cjs)."""
    monkeypatch.setenv("AUDIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AUDIT_DB_PATH", str(tmp_path / "audit.db"))
    monkeypatch.setenv("AUDIT_ACCESS_TOKEN", "")
    monkeypatch.delenv(KEY_ENV, raising=False)
    monkeypatch.setattr(desktop_server, "exit_cleanly_on_terminate", lambda: None)
    served: list[Any] = []
    monkeypatch.setattr(desktop_server, "_serve", served.append)
    # Two ports the computer says are free, not one and the number after it.
    with socket.socket() as first, socket.socket() as second:
        first.bind(("127.0.0.1", 0))
        second.bind(("127.0.0.1", 0))
        port, other_port = int(first.getsockname()[1]), int(second.getsockname()[1])
    with (
        launched(get_settings(), host="127.0.0.1", port=other_port),
        pytest.raises(SystemExit) as ended,
    ):
        desktop_server.main(["--port", str(port)])
    assert ended.value.code == ServerAlreadyRunningError.EXIT_CODE == 75
    assert served == []
    assert not (tmp_path / "audit.db").exists(), "the refused server touched the reports"
