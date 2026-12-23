"""Which addresses are screens of the app: the one rule for opening one.

Asked by the server for each one-time link (``audit.web.open_links``) and by
``axcess open`` before it starts anything. The desktop shell's ``--open`` has no
rule of its own: it asks the server for a link like everyone else. Light to
import, because the command must start fast.
"""

from __future__ import annotations

from urllib.parse import unquote

APP_HOME = "/app/"
MAX_ADDRESS_LENGTH = 2000


def app_path(address: str) -> str | None:
    """Where the app has the screen ``address`` names, or None if it names none.

    Takes the addresses results show (``/scans/12``) and the ones a browser
    shows (``/app/scans/12``). Never an outside address, and nothing that a
    browser would turn into one of the server's other routes: it reads
    ``/app/../api`` as ``/api``, also with the dots written ``%2e``, and a
    backslash as a slash.
    """
    if (
        len(address) > MAX_ADDRESS_LENGTH
        or not address.isprintable()
        or "\\" in address
        or not address.startswith("/")
        or address.startswith("//")
    ):
        return None
    path = address.split("?", 1)[0].split("#", 1)[0]
    if any(part in {".", ".."} for part in unquote(path).replace("\\", "/").split("/")):
        return None
    if path == "/app":
        return APP_HOME + address.removeprefix("/app")
    return address if address.startswith(APP_HOME) else f"/app{address}"
