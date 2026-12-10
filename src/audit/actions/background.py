"""Starting Axcess without a window, when the app is closed (plan step 10).

When a command or an agent's tool needs the server and none is running, this
starts one in the background and waits until it answers. It is the same
server the app window starts (``audit.desktop_server``), with
``--background``:

* **Installed app**: ``axcess-server`` beside this command, with the
  environment the window would give it (``audit.installed_app``), so it
  finds the same reports, browser and OCR. In an AppImage, the server gets
  its own mount of the AppImage, which ends with it: the command's mount
  ends when the command does.
* **From source**: ``python -m audit.desktop_server`` with this Python, and
  the settings of this folder, as ``make run`` has.

It stops by itself once nobody has used it for ``BACKGROUND_IDLE_MINUTES``
and it is doing nothing a person started (a scan, an AI download). The app
window, opened later, uses it rather than start a second server
(``desktop/src/main.cjs``), and keeps it from stopping while it is open.

One data folder has one server (``audit.web.launch``): two commands that
start one at the same time get the same one.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

from audit import installed_app
from audit.config import Settings
from audit.web.launch import (
    RunningServer,
    ServerAlreadyRunningError,
    read_running_server,
    wait_until_ready,
)

#: How long a server started without a window waits, unused and doing
#: nothing, before it stops. The app window keeps one it uses from stopping.
BACKGROUND_IDLE_MINUTES = 30
#: A new database takes long to build on a slow computer (79 seconds were
#: seen, ``desktop_server.without_network_name_lookups``).
_START_TIMEOUT_S = 180.0
_LOG_FILE = "background-server.log"

STARTING_MESSAGE = (
    "Axcess is not running. Starting it in the background, without a window. The first "
    f"start can take a minute. It stops by itself after {BACKGROUND_IDLE_MINUTES} minutes "
    "unused."
)


class BackgroundStartError(RuntimeError):
    """The server did not start. The message says where its log is."""


def start_in_background(
    settings: Settings, *, say: Callable[[str], None] | None = None
) -> RunningServer:
    """Start a server without a window and return it once it answers."""
    (say or _to_standard_error)(STARTING_MESSAGE)
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    log_path = settings.log_dir / _LOG_FILE
    port = _free_port()
    with open(log_path, "ab") as log:
        started = _start_detached(_server_command(port), _same_data_folder(settings), log)
    deadline = time.monotonic() + _START_TIMEOUT_S
    while time.monotonic() < deadline:
        running = read_running_server(settings)
        if running is not None and (
            running.address.endswith(f":{port}") or started.poll() is not None
        ):
            if wait_until_ready(running, timeout_s=max(deadline - time.monotonic(), 1.0)):
                return running
            break
        code = started.poll()
        if code is not None and code != ServerAlreadyRunningError.EXIT_CODE:
            break
        time.sleep(0.2)
    raise BackgroundStartError(
        f"Axcess could not start in the background. What it said is in {log_path}."
    )


def _server_command(port: int) -> list[str]:
    options = [
        "--background",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--stop-when-idle",
        str(BACKGROUND_IDLE_MINUTES),
    ]
    app = installed_app.find()
    if app is None:
        return [sys.executable, "-m", "audit.desktop_server", *options]
    if app.appimage is not None:
        # The files of this command's mount go when the command ends.
        return [
            "/bin/sh",
            "-c",
            installed_app.APPIMAGE_RUN_SCRIPT,
            "axcess-server",
            str(app.appimage),
            app.inside_appimage(app.server()),
            *options,
        ]
    return [str(app.server()), *options]


def _same_data_folder(settings: Settings) -> dict[str, str]:
    """This command's environment, with its data folder written out in full:
    the server uses the reports the command uses, wherever it starts."""
    return {
        **os.environ,
        "AUDIT_DATA_DIR": str(settings.data_dir.resolve()),
        "AUDIT_DB_PATH": str(settings.db_path.resolve()),
        "AUDIT_BLOB_DIR": str(settings.blob_dir.resolve()),
        "AUDIT_LOG_DIR": str(settings.log_dir.resolve()),
    }


def _start_detached(
    command: list[str], environment: dict[str, str], log: BinaryIO
) -> subprocess.Popen[bytes]:
    """Start the server so it keeps running after this command ends, with no
    window, and its output in ``log``.

    An installed server starts in the home folder, so it holds no folder the
    person is in. One run from source starts here, where its ``.env`` is.
    """
    where = str(Path.home()) if installed_app.find() is not None else os.getcwd()
    if sys.platform == "win32":
        return subprocess.Popen(  # noqa: S603 - this package's own server
            command,
            env=environment,
            cwd=where,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            close_fds=True,
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    return subprocess.Popen(  # noqa: S603 - this package's own server
        command,
        env=environment,
        cwd=where,
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=log,
        close_fds=True,
        start_new_session=True,
    )


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _to_standard_error(message: str) -> None:
    # Standard error, never output: an MCP client reads only messages there.
    print(message, file=sys.stderr, flush=True)
