"""Where a file that Axcess makes is saved on this computer, and which is sent to it.

Not a catalogue input. An export holds text from scanned pages. An agent that
such text steers, and that could choose any path, could write the text into a
shell's start-up file. So (the developer, 2026-12-08):

* a person at a terminal chooses with ``--to`` (:func:`chosen`), or gets it in
  the folder they are in;
* an agent's file goes to the person's Downloads folder under Axcess's own name
  (:func:`downloads`), as a browser's download does.

**No file is ever replaced.** It is made with ``x``, which also refuses a link
that is there already. A name Axcess chose gets a number, "report (2).csv"; a
name the person typed is refused.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

from audit.actions.client import ActionError, Problem

#: Makes the file, given the server's name for it.
NewFile = Callable[[str], BinaryIO]

_MOST_COPIES = 1000


def chosen(to: str | None) -> NewFile:
    """What ``--to`` names: a folder, or the new file itself."""
    place = Path(to or ".").expanduser()
    if place.is_dir():
        return _in_folder(place)
    if to and to.endswith(("/", os.sep)):
        raise ActionError(Problem.WRONG_INPUT, f"There is no folder “{to}”.")
    if not place.parent.is_dir():
        raise ActionError(Problem.WRONG_INPUT, f"There is no folder “{place.parent}”.")
    # Asked before the server makes the file, which can take a while.
    if os.path.lexists(place):
        raise _exists(place)

    def make(_name: str) -> BinaryIO:
        try:
            return place.absolute().open("xb")
        except FileExistsError as exc:
            raise _exists(place) from exc

    return make


def downloads() -> NewFile:
    folder = downloads_folder()

    def make(name: str) -> BinaryIO:
        folder.mkdir(parents=True, exist_ok=True)
        return _in_folder(folder)(name)

    return make


def downloads_folder() -> Path:
    """The person's Downloads folder, also when their Linux desktop names it
    in another language or keeps it elsewhere."""
    home = Path.home()
    if sys.platform.startswith("linux"):
        config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
        try:
            listed = (config / "user-dirs.dirs").read_text(encoding="utf-8")
        except (OSError, ValueError):
            listed = ""
        named = re.search(r'^XDG_DOWNLOAD_DIR="(\$HOME/|/)(.*)"$', listed, re.MULTILINE)
        if named:
            return (home if named[1] == "$HOME/" else Path("/")) / named[2]
    return home / "Downloads"


def _in_folder(folder: Path) -> NewFile:
    def make(name: str) -> BinaryIO:
        first, dot, kind = name.partition(".")
        for number in range(1, _MOST_COPIES):
            numbered = name if number == 1 else f"{first} ({number}){dot}{kind}"
            try:
                return (folder.absolute() / numbered).open("xb")
            except FileExistsError:
                continue
        raise ActionError(Problem.REFUSED, f"There are too many copies of {name} in {folder}.")

    return make


def _exists(place: Path) -> ActionError:
    return ActionError(
        Problem.REFUSED, f"“{place}” exists already, and Axcess does not replace files."
    )


def to_send(path: str) -> Path:
    """The file a person at a terminal named, to send to Axcess."""
    file = Path(path).expanduser()
    if not file.is_file():
        raise ActionError(Problem.WRONG_INPUT, f"There is no file “{path}”.")
    return file
