"""The installed desktop app around this program, when there is one.

Plan step 12 (``docs/internal/command-line-and-agents-plan.md``). The
installed app holds two programs built from this package, side by side
(``desktop/backend.spec``): ``axcess-server``, which the app window starts,
and ``axcess``, the command. Both live in the app's resources folder::

    <resources>/backend-dist/axcess-server/axcess-server[.exe]
    <resources>/backend-dist/axcess-server/axcess[.exe]

Programs that are not the app window (the command, and the server it starts
while the app is closed) must use the same data folder and environment as
the window's server. Those are decided in one place, the desktop shell's
``serverEnvironment`` (``desktop/src/runtime.cjs``), and this module asks it:
it runs the app's own program as plain Node (``ELECTRON_RUN_AS_NODE``), which
needs no display, with ``command-environment.cjs`` from inside the app.

Run from source (``uv run axcess``) there is no installed app, and nothing
here changes anything.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from functools import cache
from pathlib import Path

#: The app's own program, relative to its resources folder.
_APP_PROGRAM = {
    "darwin": Path("..", "MacOS", "Axcess"),
    "win32": Path("..", "Axcess.exe"),
}
_APP_PROGRAM_OTHER = Path("..", "Axcess")
#: Where the shell's environment script is, inside the app's packed files.
_ENVIRONMENT_SCRIPT = Path("app.asar", "src", "command-environment.cjs")
#: The settings that name the data folder. The command takes only these from
#: the app: everything else the server needs is for the server.
DATA_SETTINGS = ("AUDIT_DATA_DIR", "AUDIT_DB_PATH", "AUDIT_BLOB_DIR", "AUDIT_LOG_DIR")


#: Runs a program inside an AppImage from a mount of its own, and ends the
#: mount after it: ``sh -c SCRIPT NAME APPIMAGE INSIDE [OPTIONS...]``, where
#: INSIDE is the program's path inside the AppImage. The AppImage's own start
#: would run the app window, which needs a display; a mount does not. Used for
#: the server the command starts (``audit.actions.background``), whose files
#: must outlive the command's own mount, and by the terminal command
#: (``audit.terminal_command``). No single quotes in it: it is put inside them.
APPIMAGE_RUN_SCRIPT = r"""
appimage="$1"; inside="$2"; shift 2
told="$(mktemp)" || exit 1
"$appimage" --appimage-mount > "$told" &
mounter=$!
while [ ! -s "$told" ]; do
  if ! kill -0 "$mounter" 2>/dev/null; then
    rm -f "$told"
    echo "Axcess could not open $appimage." >&2
    exit 1
  fi
  sleep 0.1
done
mounted="$(head -n 1 "$told")"
rm -f "$told"
APPIMAGE="$appimage" APPDIR="$mounted" "$mounted/$inside" "$@"
code=$?
kill "$mounter" 2>/dev/null
exit "$code"
"""


class InstalledAppError(RuntimeError):
    """The installed app could not say where its data is."""


@dataclass(frozen=True)
class InstalledApp:
    #: The app's resources folder.
    resources: Path
    #: The app's own program (Electron).
    program: Path
    #: The folder with ``axcess`` and ``axcess-server``.
    programs: Path
    #: The AppImage file, on Linux, when the app is one.
    appimage: Path | None

    def server(self) -> Path:
        return self.programs / _executable("axcess-server")

    def command(self) -> Path:
        return self.programs / _executable("axcess")

    def inside_appimage(self, program: Path) -> str:
        """``program``'s path inside the AppImage: the app's folder is its root."""
        return program.relative_to(self.resources.parent).as_posix()


def _executable(name: str) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


def packaged() -> bool:
    """Whether this program came with the app, even if the app's files are now missing."""
    return bool(getattr(sys, "frozen", False))


def find() -> InstalledApp | None:
    """The installed app this program is part of, or None when run from source."""
    if not packaged():
        return None
    programs = Path(sys.executable).resolve().parent
    resources = programs.parent.parent
    program = (resources / _APP_PROGRAM.get(sys.platform, _APP_PROGRAM_OTHER)).resolve()
    if not program.is_file():
        return None
    appimage = os.environ.get("APPIMAGE") if sys.platform.startswith("linux") else None
    return InstalledApp(
        resources=resources,
        program=program,
        programs=programs,
        appimage=Path(appimage) if appimage else None,
    )


@cache
def server_environment(app: InstalledApp) -> dict[str, str]:
    """The environment the window would give its server (``serverEnvironment``)."""
    environment = {k: v for k, v in os.environ.items() if k != "ELECTRON_RUN_AS_NODE"}
    environment["ELECTRON_RUN_AS_NODE"] = "1"
    try:
        answer = subprocess.run(  # noqa: S603 - the app's own program and file
            [str(app.program), str(app.resources / _ENVIRONMENT_SCRIPT)],
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
            check=True,
        )
        result = json.loads(answer.stdout.decode("utf-8"))["environment"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        raise InstalledAppError(
            f"The Axcess app at {app.program} could not say where its reports are. "
            "Install Axcess again."
        ) from exc
    return {str(key): str(value) for key, value in result.items()}


def use_app_data_folder() -> InstalledApp | None:
    """Make this program use the installed app's data folder.

    Only the data folder settings, and only those not set already: a person
    who sets ``AUDIT_DATA_DIR`` chooses another folder on purpose. Returns the
    installed app, or None when run from source.
    """
    app = find()
    if app is None or all(os.environ.get(name) for name in DATA_SETTINGS):
        return app
    given = server_environment(app)
    for name in DATA_SETTINGS:
        if not os.environ.get(name) and given.get(name):
            os.environ[name] = given[name]
    return app


def use_app_environment() -> InstalledApp | None:
    """Give this server the whole environment the window would give it.

    For ``axcess-server --background``: the browser, OCR, AI runtime and data
    folder of the app it is part of. The app's values win over inherited ones,
    as in the window's own start (``{...process.env, ...environment}`` in
    main.cjs), except a data folder the person set on purpose.
    """
    app = find()
    if app is None:
        return None
    chosen = {name: os.environ[name] for name in DATA_SETTINGS if os.environ.get(name)}
    os.environ.update(server_environment(app))
    os.environ.update(chosen)
    return app
