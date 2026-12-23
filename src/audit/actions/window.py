"""``axcess open``: show a screen of the app to the person.

Not a catalogue action: it does something on this computer, not on the server.

* **The desktop app is running** (``server.json`` says how to call it): it is
  called once more with ``--open=…``. A second copy hands the address to the
  one that is running and ends (``desktop/src/main.cjs``).
* **The installed app is closed**: it is started with ``--open=…``. It uses
  a server the command started in the background, if one runs.
* **Any other server** (``make run``, a hosted one): a one-time link
  (``audit.web.open_links``) opens in the person's browser. Run from source
  with no server running, one starts in the background first
  (``audit.actions.background``).

Only Axcess's own screens (``audit.web.screens``), never an outside address,
and there is no ``axcess://`` scheme, which any web page could use.

Known limit: the browser gets the link on its command line, which other
accounts on this computer can list. The link works once, so what they could do
is use it first, in the moment before the browser does.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import webbrowser
from dataclasses import dataclass
from typing import Literal

import httpx

from audit import installed_app
from audit.actions.background import start_in_background
from audit.actions.client import (
    NOT_RUNNING_MESSAGE,
    WRONG_KEY_MESSAGE,
    ActionError,
    ClientName,
    Problem,
    find_server,
)
from audit.config import Settings
from audit.web.launch import ServerNotRunningError, new_link, server_is_running
from audit.web.screens import app_path

#: Where ``make frontend-dev`` serves the app.
DEV_ADDRESS = "http://localhost:5173"
#: A second copy of the app ends as soon as it has handed the address over. One
#: that is still running after this is the app itself: it was not open.
_HAND_OVER_S = 10.0


@dataclass(frozen=True)
class Opened:
    #: The screen, as the command's results show it: ``/scans/12``.
    app_address: str
    #: None: nothing was opened, and ``link`` is for the person to open.
    opened_in: Literal["app", "browser"] | None
    link: str | None = None


def open_screen(
    settings: Settings,
    address: str,
    *,
    server_address: str | None = None,
    link_only: bool = False,
    dev: bool = False,
    client: ClientName = "command-line",
) -> Opened:
    """Open ``address`` in the app or a browser. Raises :class:`ActionError`."""
    path = app_path(address)
    if path is None:
        raise ActionError(
            Problem.WRONG_INPUT,
            f"“{address}” is not a screen of Axcess. Use an address that a result shows, "
            "such as /scans/12.",
        )
    shown = path.removeprefix("/app")
    app = installed_app.find()
    if (
        app is not None
        and not server_address
        and not settings.access_token.strip()
        and not server_is_running(settings)
        and not link_only
    ):
        _call_app(_app_command(app), path)
        return Opened(shown, "app")
    server = find_server(settings, server_address, start=start_in_background)
    if server.app and not link_only and not dev:
        _call_app(server.app, path)
        return Opened(shown, "app")
    try:
        link = new_link(
            server.address,
            server.key,
            next_path=path,
            base=DEV_ADDRESS if dev else None,
            client=client,
        )
    except ServerNotRunningError as exc:
        if isinstance(exc.__cause__, httpx.HTTPStatusError):
            raise ActionError(Problem.OTHER, WRONG_KEY_MESSAGE) from exc
        raise ActionError(Problem.NOT_RUNNING, NOT_RUNNING_MESSAGE) from exc
    if not link_only and _has_screen() and _open_browser(link):
        return Opened(shown, "browser")
    return Opened(shown, None, link)


def _app_command(app: installed_app.InstalledApp) -> tuple[str, ...]:
    """How to start the installed app: what its server.json would say."""
    try:
        given = json.loads(installed_app.server_environment(app).get("AUDIT_APP_COMMAND", ""))
    except (installed_app.InstalledAppError, ValueError) as exc:
        raise ActionError(Problem.OTHER, f"The Axcess app could not be started: {exc}") from exc
    if not isinstance(given, list) or not given:
        return (str(app.appimage or app.program),)
    return tuple(str(part) for part in given)


def _call_app(command: tuple[str, ...], path: str) -> None:
    # Set in terminals inside some Electron editors. With it, the app would
    # start as plain Node and open nothing.
    environment = {k: v for k, v in os.environ.items() if k != "ELECTRON_RUN_AS_NODE"}
    try:
        called = subprocess.Popen(  # noqa: S603, the command the running app gave
            [*command, f"--open={path}"],
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        code = called.wait(timeout=_HAND_OVER_S)
    except subprocess.TimeoutExpired:
        return
    except OSError as exc:
        raise ActionError(Problem.OTHER, f"The Axcess app could not be called: {exc}") from exc
    if code != 0:
        raise ActionError(
            Problem.OTHER, f"The Axcess app did not open the screen (it ended with {code})."
        )


def _open_browser(link: str) -> bool:
    """Open ``link`` with this command's output closed to the browser, whose
    own messages would end up in the middle of a result."""
    sys.stdout.flush()
    sys.stderr.flush()
    kept = os.dup(1), os.dup(2)
    silent = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(silent, 1)
        os.dup2(silent, 2)
        return webbrowser.open(link)
    finally:
        os.dup2(kept[0], 1)
        os.dup2(kept[1], 2)
        for handle in (*kept, silent):
            os.close(handle)


def _has_screen() -> bool:
    """Whether a browser window can open. Without a desktop, Python would start
    a text browser in this terminal and wait for it."""
    if sys.platform in {"win32", "darwin"}:
        return True
    return any(os.environ.get(name) for name in ("DISPLAY", "WAYLAND_DISPLAY", "BROWSER"))
