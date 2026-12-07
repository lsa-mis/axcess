"""The key each launch of the local server makes, and ``server.json``.

Security review 2026-12-03, H1: anything on this computer that could reach the
port could use the server, another person's account included. Now a server
started for this computer only (``audit serve``, ``make run``, the desktop app)
makes a random key when it starts, and the access gate refuses a request
without it (``audit.web.access``). Plan:
``docs/internal/command-line-and-agents-plan.md``, step 3b.

:func:`launched` is the one launcher step. It gives the key to two places:

* the server process, through an environment variable that ``create_app``
  takes out again (:func:`take_launch_key`), so that the programs a scan
  starts (Chromium, Alfa, the AI service) never inherit it. An environment
  variable, because ``--reload`` runs the server in a new process for each
  code change, and the key must outlive them: signed-in browsers stay signed
  in;
* ``server.json`` in the data folder, for the programs of the person who
  started it: the desktop shell and the ``axcess`` command. Only
  their account can read it (0600). Windows has no such mode: there the file
  has the data folder's own permissions, and the desktop app's folder is
  inside the person's profile.

A hosted server (``AUDIT_ACCESS_TOKEN``) makes no key and writes no file: the
configured token is never written to disk.

A server started any other way (``uvicorn audit.web.server:app``) has no key,
and refuses everything but ``/health``: it fails closed.
"""

from __future__ import annotations

import json
import os
import secrets
import signal
import socket
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx

from audit.config import Settings
from audit.web.access import CLIENT_HEADER

KEY_ENV = "AUDIT_LAUNCH_KEY"
SERVER_FILE = "server.json"


@dataclass(frozen=True)
class RunningServer:
    """What ``server.json`` holds."""

    address: str
    pid: int
    key: str = field(repr=False)
    #: How to call the desktop app whose server this is; empty for any other.
    app: tuple[str, ...] = ()


class PortInUseError(RuntimeError):
    """Another program already listens on the port."""


class ServerNotRunningError(RuntimeError):
    """``server.json`` names no server that answers with its key."""


def take_launch_key() -> str:
    """The key this server was launched with, removed from the environment."""
    return os.environ.pop(KEY_ENV, "")


@contextmanager
def launched(settings: Settings, *, host: str, port: int) -> Iterator[RunningServer | None]:
    """Make this launch's key, for as long as the server runs inside the block.

    Yields ``None`` for a hosted server, which has its configured token.
    """
    if settings.access_token.strip():
        yield None
        return
    # Before the file is written: a second start on a busy port fails, and
    # must not first replace the running server's file with its own.
    _require_free_port(host, port)
    shown_host = f"[{host}]" if ":" in host else host
    server = RunningServer(
        address=f"http://{shown_host}:{port}",
        pid=os.getpid(),
        key=secrets.token_urlsafe(32),
        app=tuple(settings.app_command),
    )
    path = settings.data_dir / SERVER_FILE
    _write_private(path, json.dumps(asdict(server)))
    os.environ[KEY_ENV] = server.key
    try:
        yield server
    finally:
        os.environ.pop(KEY_ENV, None)
        # Only this launch's file: another server may have started since.
        if read_running_server(settings) == server:
            with suppress(OSError):
                path.unlink()


def read_running_server(settings: Settings) -> RunningServer | None:
    """The server ``server.json`` names, or None. It may have died since."""
    try:
        data = json.loads((settings.data_dir / SERVER_FILE).read_text(encoding="utf-8"))
        return RunningServer(
            address=str(data["address"]),
            pid=int(data["pid"]),
            key=data["key"],
            app=tuple(str(part) for part in data.get("app") or ()),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def new_link(
    address: str,
    key: str,
    *,
    next_path: str = "/app/",
    base: str | None = None,
    client: str | None = None,
) -> str:
    """Ask a server for a one-time link (``audit.web.open_links``).

    ``base`` is the address to put in the link when it is not the server's
    own: the frontend development server passes ``/open`` on to this one.
    ``client`` says who asks, for the server's record (``audit.web.security_log``).
    """
    try:
        # Never through a proxy: the key must not leave this computer.
        response = httpx.post(
            f"{address}/api/open-links",
            json={"next": next_path},
            headers={"X-Access-Token": key, **({CLIENT_HEADER: client} if client else {})},
            timeout=10.0,
            trust_env=False,
        )
        response.raise_for_status()
        return (base or address) + str(response.json()["path"])
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise ServerNotRunningError("Axcess is not running.") from exc


def wait_until_ready(server: RunningServer, *, timeout_s: float = 60.0) -> bool:
    """Whether the server answered ``/health`` in time."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        with suppress(httpx.HTTPError):
            if httpx.get(f"{server.address}/health", timeout=2.0, trust_env=False).is_success:
                return True
        time.sleep(0.2)
    return False


def exit_cleanly_on_terminate() -> None:
    """Turn SIGTERM into ``SystemExit``, so clean-up runs when asked to stop.

    Python's default SIGTERM action ends the process without unwinding, which
    skips removing ``server.json`` and the desktop migration lock's clean-up.
    uvicorn installs its own handlers while it is serving, and sends the signal
    on to this one afterwards.
    """

    def _terminate(_signum: int, _frame: object) -> None:
        raise SystemExit(143)

    signal.signal(signal.SIGTERM, _terminate)


def _write_private(path: Path, text: str) -> None:
    """Write ``path`` readable by its owner only, from its first byte."""
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    draft.unlink(missing_ok=True)
    handle = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as file:
        file.write(text)
    draft.replace(path)


def _require_free_port(host: str, port: int) -> None:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        if os.name == "posix":
            # As the server itself binds, so a port it has just left counts as
            # free. On Windows this option would let two programs share one.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((host, port))
        except OSError as exc:
            raise PortInUseError(
                f"Another program is already using port {port}. If it is Axcess, use that "
                "one, or stop it first."
            ) from exc
