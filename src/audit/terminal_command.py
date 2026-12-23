"""Add the ``axcess`` command to the person's terminal (plan step 12).

The installed app holds the command (``audit.installed_app``), deep inside its
own folder, where no terminal looks. Settings, "Command and AI agents", has
one choice that adds it, the same on every system, rather than an installer
page on Windows and a menu item elsewhere: one way to do one thing, and it
works for the AppImage and the Windows zip, which have no installer (the
developer's plan named those; this replaces them, 2026-12-10).

* **Linux**: a small script, ``~/.local/bin/axcess``, which runs the command
  inside the app. For an AppImage it opens the AppImage first
  (``installed_app.APPIMAGE_RUN_SCRIPT``), since its files exist only while it
  is open.
* **macOS**: the same script in ``/usr/local/bin``, where every terminal
  looks. macOS asks for the person's password when that folder needs it.
* **Windows**: the command's folder is added to the person's own ``Path``
  (not the computer's, which would need an administrator).

The script says it was made by Axcess. A file of that name that Axcess did
not make is never replaced or removed.

Only the app window can make this change (``PUT /api/terminal-command``): a
program cannot add itself to the person's terminal.
"""

from __future__ import annotations

import contextlib
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

from pydantic import BaseModel

from audit import installed_app
from audit.installed_app import InstalledApp

#: The first lines of a script Axcess made.
MARK = "# Made by Axcess: the axcess command inside the Axcess app."
_WINDOWS_FOLDER_END = ("resources", "backend-dist", "axcess-server")


class TerminalCommand(BaseModel):
    """Whether the command is in the person's terminal."""

    #: Only the installed app has the command to add.
    available: bool
    added: bool
    #: Where it is, or would be: a file, or on Windows a folder.
    where: str | None = None
    #: What the person needs to know, in plain words, or nothing.
    note: str | None = None
    #: What turning it on does here, in one sentence, for the Settings row.
    does: str | None = None


class TerminalCommandChange(BaseModel):
    """The person's choice in Settings."""

    added: bool


ONLY_IN_APP_MESSAGE = "Only the Axcess app can add the axcess command to your terminal."


class TerminalCommandError(RuntimeError):
    """The change was not made. The message says why, for the person."""


def status() -> TerminalCommand:
    app = installed_app.find()
    if app is None:
        return TerminalCommand(available=False, added=False)
    found = _windows_status(app) if sys.platform == "win32" else _script_status(app)
    return found.model_copy(update={"does": _does(app)})


def _does(app: InstalledApp) -> str:
    if sys.platform == "win32":
        return (
            "Turning it on adds this folder to the folders your terminal looks in (your PATH): "
            f"{app.programs}"
        )
    where = _script_path()
    if sys.platform == "darwin":
        return (
            f"Turning it on adds a small file, {where}, that runs the command inside Axcess. "
            "macOS asks for your password if that folder needs it."
        )
    if app.appimage is not None:
        return (
            f"Turning it on adds a small file, {where}, that runs the command inside this "
            f"AppImage, {app.appimage}. Keep the AppImage where it is."
        )
    return f"Turning it on adds a small file, {where}, that runs the command inside Axcess."


def _script_status(app: InstalledApp) -> TerminalCommand:
    target = _script_path()
    found = _read(target)
    if found is None:
        return TerminalCommand(available=True, added=False, where=str(target))
    if MARK not in found:
        return TerminalCommand(
            available=True,
            added=False,
            where=str(target),
            note=f"There is already a program called axcess at {target}. Axcess did not make "
            "it, and does not change it.",
        )
    if found != _script(app):
        return TerminalCommand(
            available=True,
            added=False,
            where=str(target),
            note=f"The axcess command at {target} opens another copy of Axcess. Turn it on to "
            "use this copy.",
        )
    return TerminalCommand(
        available=True, added=True, where=str(target), note=_path_note(target.parent)
    )


def change(added: bool) -> TerminalCommand:
    """Add or remove the command. Raises :class:`TerminalCommandError`."""
    app = installed_app.find()
    if app is None:
        raise TerminalCommandError("Only the installed Axcess app has a command to add.")
    if sys.platform == "win32":
        _windows_change(app, added)
        return status()
    target = _script_path()
    found = _read(target)
    if found is not None and MARK not in found:
        raise TerminalCommandError(
            f"There is already a program called axcess at {target}. Axcess did not make it, "
            "so nothing was changed."
        )
    if added:
        if sys.platform == "darwin" and _moved_by_macos(app):
            raise TerminalCommandError(
                "Move Axcess to your Applications folder, open it from there, and try again. "
                "macOS runs it from a temporary place until then."
            )
        _write_script(target, _script(app))
    elif found is not None:
        _remove_script(target)
    return status()


# Linux and macOS -------------------------------------------------------------


def _script_path() -> Path:
    if sys.platform == "darwin":
        return Path("/usr/local/bin/axcess")
    return Path.home() / ".local" / "bin" / "axcess"


def _script(app: InstalledApp) -> str:
    if app.appimage is not None:
        run = (
            f"exec /bin/sh -c '{installed_app.APPIMAGE_RUN_SCRIPT}' axcess "
            f'"$appimage" {shlex.quote(app.inside_appimage(app.command()))} "$@"'
        )
        return "\n".join(
            [
                "#!/bin/sh",
                MARK,
                "# It opens this AppImage, which must stay where it is:",
                f"appimage={shlex.quote(str(app.appimage))}",
                'if [ ! -x "$appimage" ]; then',
                '  echo "Axcess is no longer at $appimage. Open Axcess, then turn this command '
                'off and on again in Settings." >&2',
                "  exit 3",
                "fi",
                run,
                "",
            ]
        )
    command = app.command()
    return "\n".join(
        [
            "#!/bin/sh",
            MARK,
            f"command={shlex.quote(str(command))}",
            'if [ ! -x "$command" ]; then',
            '  echo "Axcess is no longer at $command. Open Axcess, then turn this command off '
            'and on again in Settings." >&2',
            "  exit 3",
            "fi",
            'exec "$command" "$@"',
            "",
        ]
    )


def _read(target: Path) -> str | None:
    try:
        return target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError):
        # Not a text file Axcess made.
        return ""


def _write_script(target: Path, text: str) -> None:
    with contextlib.suppress(OSError):
        target.parent.mkdir(parents=True, exist_ok=True)
    if os.access(target.parent, os.W_OK):
        draft = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        draft.write_text(text, encoding="utf-8")
        draft.chmod(0o755)
        draft.replace(target)
        return
    if sys.platform == "darwin":
        with tempfile.NamedTemporaryFile("w", suffix=".axcess", delete=False) as draft_file:
            draft_file.write(text)
        try:
            _as_administrator(
                f"mkdir -p {shlex.quote(str(target.parent))} && "
                f"cp {shlex.quote(draft_file.name)} {shlex.quote(str(target))} && "
                f"chmod 755 {shlex.quote(str(target))}"
            )
        finally:
            Path(draft_file.name).unlink(missing_ok=True)
    else:
        raise TerminalCommandError(f"Axcess cannot write to {target.parent}.")


def _remove_script(target: Path) -> None:
    if os.access(target.parent, os.W_OK):
        target.unlink(missing_ok=True)
        return
    if sys.platform == "darwin":
        _as_administrator(f"rm -f {shlex.quote(str(target))}")
    else:
        raise TerminalCommandError(f"Axcess cannot change {target.parent}.")


def _as_administrator(shell_command: str) -> None:
    """Run ``shell_command`` after macOS asks for the person's password."""
    script = shell_command.replace("\\", "\\\\").replace('"', '\\"')
    done = subprocess.run(  # noqa: S603 - fixed program, our own command
        ["/usr/bin/osascript", "-e", f'do shell script "{script}" with administrator privileges'],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    if done.returncode == 0:
        return
    if "-128" in done.stderr:
        raise TerminalCommandError("Nothing was changed: the password was not given.")
    raise TerminalCommandError(f"macOS did not allow the change: {done.stderr.strip()}")


def _moved_by_macos(app: InstalledApp) -> bool:
    """Whether macOS runs the app from a temporary copy (App Translocation) or
    from its disk image, places a script cannot rely on."""
    where = str(app.resources)
    return "/AppTranslocation/" in where or where.startswith("/Volumes/")


def _path_note(folder: Path) -> str:
    searched = os.environ.get("PATH", "").split(os.pathsep)
    if str(folder) in searched:
        return "Open a new terminal window and type: axcess --help"
    return (
        f"Your terminal does not look in {folder} yet. Add it to your PATH, for example by "
        f'adding export PATH="{folder}:$PATH" to your shell\'s start file, then open a new '
        "terminal window."
    )


# Windows -----------------------------------------------------------------


def _windows_status(app: InstalledApp) -> TerminalCommand:
    folder = str(app.programs)
    entries = _windows_path_entries()
    if any(_same_folder(entry, folder) for entry in entries):
        return TerminalCommand(
            available=True,
            added=True,
            where=folder,
            note="Open a new terminal window and type: axcess --help. Windows that were open "
            "before do not see the change.",
        )
    other = next((entry for entry in entries if _is_axcess_folder(entry)), None)
    if other is not None:
        return TerminalCommand(
            available=True,
            added=False,
            where=folder,
            note=f"Your terminal uses the axcess command of another copy of Axcess, at {other}. "
            "Turn it on to use this copy.",
        )
    return TerminalCommand(available=True, added=False, where=folder)


def _windows_change(app: InstalledApp, added: bool) -> None:
    folder = str(app.programs)
    # Any copy's folder goes, so only one copy's command is found.
    entries = [entry for entry in _windows_path_entries() if not _is_axcess_folder(entry)]
    if added:
        entries.append(folder)
    _set_windows_path(entries)


def _is_axcess_folder(entry: str) -> bool:
    parts = [part.lower() for part in Path(entry.rstrip("\\/")).parts]
    return tuple(parts[-3:]) == _WINDOWS_FOLDER_END


def _same_folder(first: str, second: str) -> bool:
    def normal(entry: str) -> str:
        return os.path.normcase(os.path.normpath(os.path.expandvars(entry.rstrip("\\/"))))

    return normal(first) == normal(second)


def _windows_path_entries() -> list[str]:
    if sys.platform == "win32":
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            try:
                value, _kind = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                return []
        return [entry for entry in str(value).split(";") if entry]
    return []


def _set_windows_path(entries: list[str]) -> None:
    if sys.platform == "win32":
        import ctypes
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, ";".join(entries))
        # Tell Explorer, so terminals opened from now on see the change.
        hwnd_broadcast, wm_settingchange, smto_abortifhung = 0xFFFF, 0x001A, 0x0002
        result = ctypes.c_ulong()
        ctypes.windll.user32.SendMessageTimeoutW(
            hwnd_broadcast,
            wm_settingchange,
            0,
            "Environment",
            smto_abortifhung,
            5000,
            ctypes.byref(result),
        )
    else:
        raise TerminalCommandError("Only Windows keeps a PATH of its own for each person.")
