"""Run a catalogue action on the running Axcess server.

Finds the server and proves the right to use it (plan, "Finding the server"):

* ``server.json`` names the server on this computer and holds the key it made
  at this launch (``audit.web.launch``);
* an address given with ``--server`` or ``AXCESS_SERVER`` wins. The launch key
  goes with it only when ``server.json`` names that same address: a key must
  not reach another program because an address was given. Any other address
  gets ``AUDIT_ACCESS_TOKEN``, the token of a hosted server, when it is set.

Every request says which client sent it (``X-Axcess-Client``), for the security
event log (step 7b). That mark grants nothing; the key does. A request with the
key in a header gets reports made with a sign-in only if the person allows it
(``audit.web.program_access``).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path
from typing import Any, BinaryIO, Literal, NotRequired, TypedDict
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from audit.actions.catalogue import Action, ActionInput, NotThereError, RefusedError
from audit.actions.plain import hidden_reports
from audit.config import Settings
from audit.web.access import CLIENT_HEADER, HIDDEN_REPORTS_HEADER, is_loopback_host
from audit.web.launch import RunningServer, read_running_server, server_is_running

ClientName = Literal["command-line", "mcp"]

#: Where ``audit serve`` listens unless told otherwise.
DEFAULT_ADDRESS = "http://127.0.0.1:8765"
#: A large report's issue list takes many seconds to build the first time.
_TIMEOUT = httpx.Timeout(120.0, connect=5.0)
#: A ZIP with thousands of images is finished before its first byte is sent, and
#: an AI model is loaded before the answer.
_SLOW_TIMEOUT = httpx.Timeout(900.0, connect=5.0)
_FILENAME = re.compile(r'filename="(\w[\w.-]{0,150})"', re.ASCII)

NOT_RUNNING_MESSAGE = (
    "Axcess is not running, or this command cannot find it. Open the Axcess app, or run "
    "“make run” in the Axcess folder. To use a server somewhere else, add --server "
    "and its address."
)

WRONG_KEY_MESSAGE = (
    "Axcess did not accept this command's key. If you gave an address with "
    "--server, set AUDIT_ACCESS_TOKEN to that server's access token."
)


class Problem(IntEnum):
    """Why an action was not done. The number is the command's exit code."""

    OTHER = 1
    WRONG_INPUT = 2
    NOT_RUNNING = 3
    NOT_FOUND = 4
    REFUSED = 5


class ActionError(Exception):
    """An action that was not done, with a message for the person."""

    def __init__(self, problem: Problem, message: str) -> None:
        super().__init__(message)
        self.problem = problem
        self.message = message


class SignInNeededError(ActionError):
    """The server needs the site's user name and password again. Only a person
    at a terminal can give them here (the developer, 2026-12-08): an agent's
    conversation is no place for a password."""


class SavedFile(TypedDict):
    """The result of an action that saves a file."""

    #: Its whole path on this computer.
    file: str
    size_bytes: int
    #: It is marked DRAFT: the expert review of the report is not complete.
    draft: bool
    #: Likely private details were replaced, as best effort.
    redacted: bool
    #: What a picture shows. Only there for one.
    shows: NotRequired[str]


@dataclass(frozen=True)
class Picture:
    """The result of an action with a picture, for an agent to see."""

    data: bytes
    media_type: str
    shows: str


@dataclass(frozen=True)
class Server:
    address: str
    key: str = field(repr=False)
    #: How to call the desktop app whose server this is; empty for any other.
    app: tuple[str, ...] = ()


def find_server(
    settings: Settings,
    address: str | None = None,
    *,
    start: Callable[[Settings], RunningServer] | None = None,
) -> Server:
    """The server to use, and the key or token it needs.

    ``start`` starts a server when none is running and no address or hosted
    token was given (``audit.actions.background``, plan step 10). Without it,
    no server running is :attr:`Problem.NOT_RUNNING`. With it, a
    ``server.json`` that a crashed server left is known by its free lock and
    replaced.
    """
    token = settings.access_token.strip()
    running = read_running_server(settings)
    if running is not None and start is not None and not server_is_running(settings):
        running = None
    wanted = (address or "").strip().rstrip("/")
    if wanted:
        if not _is_web_address(wanted):
            raise ActionError(
                Problem.WRONG_INPUT,
                f"“{wanted}” is not a server address. Use one such as {DEFAULT_ADDRESS}.",
            )
        if running is not None and running.address == wanted:
            return Server(wanted, running.key, running.app)
        return Server(wanted, token)
    if running is not None:
        return Server(running.address, running.key, running.app)
    if token:
        # A hosted server writes no server.json.
        return Server(DEFAULT_ADDRESS, token)
    if start is None:
        raise ActionError(Problem.NOT_RUNNING, NOT_RUNNING_MESSAGE)
    try:
        started = start(settings)
    except (RuntimeError, OSError) as exc:
        raise ActionError(Problem.NOT_RUNNING, str(exc)) from exc
    return Server(started.address, started.key, started.app)


def read_input(action: Action[Any], given: dict[str, Any]) -> ActionInput:
    """``given``, checked. Raises :class:`ActionError` naming what is wrong."""
    try:
        read: ActionInput = action.input(**given)
    except ValidationError as exc:
        problems = []
        for error in exc.errors():
            message = error["msg"].removeprefix("Value error, ")
            name = str(error["loc"][0]).replace("_", "-") if error["loc"] else ""
            problems.append(f"{name}: {message}" if name else message)
        raise ActionError(Problem.WRONG_INPUT, "\n".join(problems)) from exc
    return read


def run_action(
    action: Action[Any],
    given: ActionInput,
    server: Server,
    *,
    client: ClientName,
    new_file: Callable[[str], BinaryIO] | None = None,
    sign_in: dict[str, str] | None = None,
    file: Path | None = None,
    transport: httpx.BaseTransport | None = None,
) -> Any:
    """Do ``action`` and return its result. Raises :class:`ActionError`.

    ``new_file`` makes the file for an action that saves one, given its name
    (``audit.actions.files``). A picture without it is a :class:`Picture`.
    ``file`` is what an action with ``sends_file`` sends. ``sign_in`` is the
    ``user_name`` and ``password`` a person gave after :class:`SignInNeededError`.

    When the server left reports out of a list it gave, the result says how
    many (``hidden_reports``), so nobody reads "no reports" as "none exist".
    """
    hidden = 0

    def note_hidden(response: httpx.Response) -> None:
        nonlocal hidden
        hidden = max(hidden, int(response.headers.get(HIDDEN_REPORTS_HEADER, 0)))

    host = urlsplit(server.address).hostname or ""
    with httpx.Client(
        base_url=server.address,
        headers={"X-Access-Token": server.key, CLIENT_HEADER: client},
        timeout=_SLOW_TIMEOUT if action.slow else _TIMEOUT,
        # Never through a proxy on this computer: the key must not leave it.
        trust_env=not is_loopback_host(host),
        transport=transport,
        event_hooks={"response": [note_hidden]},
    ) as http:
        first = action.fill_path(given)
        if action.fill is not None and first is not None:
            missing = action.missing.format(**given.model_dump())
            try:
                given = action.fill[1](given, _send(http, "GET", first, {}, missing=missing))
            except RefusedError as exc:
                said = f"{exc} {hidden_reports(hidden)}" if hidden else str(exc)
                raise ActionError(_why(exc), said) from exc
            except ActionError as exc:
                if not action.fill_may_be_missing or exc.problem is not Problem.NOT_FOUND:
                    raise
        path, rest = action.request(given)
        missing = action.missing.format(**given.model_dump())
        if action.saves_file:
            if new_file is None:
                raise TypeError(f"{action.name} needs a place for its file")
            answer: Any = _save(http, path, rest, missing=missing, new_file=new_file)
        elif action.picture is not None:
            named, shows = action.picture(given)
            if new_file is None:
                answer = _see(http, path, rest, missing=missing, shows=shows)
            else:
                saved = _save(http, path, rest, missing=missing, new_file=new_file, named=named)
                answer = {**saved, "shows": shows}
        elif action.sends_file:
            if file is None:
                raise TypeError(f"{action.name} needs the file to send")
            answer = _send_file(http, action.method, path, rest, file, missing=missing)
        else:
            answer = _send(http, action.method, path, rest | (sign_in or {}), missing=missing)
    try:
        result = action.result(given, answer)
    except RefusedError as exc:
        raise ActionError(_why(exc), str(exc)) from exc
    if not hidden:
        return result
    return {**result, "hidden_reports": hidden, "hidden_reports_note": hidden_reports(hidden)}


def _why(refused: RefusedError) -> Problem:
    return Problem.NOT_FOUND if isinstance(refused, NotThereError) else Problem.REFUSED


@contextmanager
def _reaching(http: httpx.Client) -> Iterator[None]:
    """Say in words what went wrong between this computer and the server."""
    try:
        yield
    except httpx.TimeoutException as exc:
        if isinstance(exc, httpx.ConnectTimeout):
            raise ActionError(Problem.NOT_RUNNING, NOT_RUNNING_MESSAGE) from exc
        raise ActionError(
            Problem.OTHER,
            "Axcess took too long to answer. It may still be working on this: look in the "
            "app before you try again.",
        ) from exc
    except httpx.ConnectError as exc:
        raise ActionError(Problem.NOT_RUNNING, NOT_RUNNING_MESSAGE) from exc
    except httpx.HTTPError as exc:
        raise ActionError(Problem.OTHER, "The connection to Axcess was cut off.") from exc


def _send(http: httpx.Client, method: str, path: str, rest: dict[str, Any], *, missing: str) -> Any:
    with _reaching(http):
        if method == "GET":
            # Empty params would take away the query that a path can have (``Action.fill``).
            response = http.request(method, path, params=rest or None)
        else:
            response = http.request(method, path, json=rest or None)
    if response.status_code == 204:
        # Done, and there is nothing to say about it.
        return None
    if response.is_success:
        return _read_json(http, response)
    raise _refusal(http, response, missing=missing)


def _send_file(
    http: httpx.Client, method: str, path: str, rest: dict[str, Any], file: Path, *, missing: str
) -> Any:
    try:
        with file.open("rb") as opened, _reaching(http):
            response = http.request(
                method, path, params={**rest, "name": file.name}, content=opened
            )
    except OSError as exc:
        raise ActionError(
            Problem.WRONG_INPUT, f"“{file}” could not be read: {exc.strerror or exc}."
        ) from exc
    if response.is_success:
        return _read_json(http, response)
    raise _refusal(http, response, missing=missing)


def _see(
    http: httpx.Client, path: str, rest: dict[str, Any], *, missing: str, shows: str
) -> Picture:
    with _reaching(http):
        response = http.get(path, params=rest)
    if not response.is_success:
        raise _refusal(http, response, missing=missing)
    return Picture(response.content, response.headers.get("Content-Type", ""), shows)


#: The ending of a picture's file. One of another type gets none.
_PICTURE_ENDING = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/avif": ".avif",
    "image/bmp": ".bmp",
    "image/svg+xml": ".svg",
}


def _save(
    http: httpx.Client,
    path: str,
    rest: dict[str, Any],
    *,
    missing: str,
    new_file: Callable[[str], BinaryIO],
    named: str | None = None,
) -> SavedFile:
    """Save the answer, under the server's name for it or as ``named``, a picture."""
    with _reaching(http), http.stream("GET", path, params=rest, timeout=_SLOW_TIMEOUT) as response:
        if not response.is_success:
            response.read()
            raise _refusal(http, response, missing=missing)
        # Only a plain name is taken from the answer, never a path.
        if named is not None:
            name = named + _PICTURE_ENDING.get(response.headers.get("Content-Type", ""), "")
        elif given := _FILENAME.search(response.headers.get("Content-Disposition", "")):
            name = given[1]
        else:
            raise _not_axcess(http, response)
        try:
            with new_file(name) as file:
                place = Path(file.name)
                try:
                    for part in response.iter_bytes():
                        file.write(part)
                except BaseException:
                    # Half a file looks like a whole one.
                    file.close()
                    place.unlink(missing_ok=True)
                    raise
        except OSError as exc:
            raise ActionError(
                Problem.OTHER, f"The file could not be saved: {exc.strerror or exc}."
            ) from exc
    return SavedFile(
        file=str(place),
        size_bytes=place.stat().st_size,
        draft=response.headers.get("X-Axcess-Export-State") == "draft",
        redacted="X-Axcess-Export-Redaction" in response.headers,
    )


def _read_json(http: httpx.Client, response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError as exc:
        raise _not_axcess(http, response) from exc


def _not_axcess(http: httpx.Client, response: httpx.Response) -> ActionError:
    return ActionError(
        Problem.OTHER,
        f"The program at {http.base_url} did not answer as Axcess does "
        f"(status {response.status_code}).",
    )


def _refusal(http: httpx.Client, response: httpx.Response, *, missing: str) -> ActionError:
    answer = _read_json(http, response)
    if response.status_code == 401:
        return ActionError(Problem.OTHER, WRONG_KEY_MESSAGE)
    if response.status_code == 404:
        return ActionError(Problem.NOT_FOUND, missing)
    problem = {
        400: Problem.WRONG_INPUT,
        403: Problem.REFUSED,
        409: Problem.REFUSED,
        422: Problem.WRONG_INPUT,
        429: Problem.REFUSED,
        507: Problem.REFUSED,
    }.get(response.status_code, Problem.OTHER)
    message = _message(answer, response.status_code)
    if isinstance(answer, dict) and "password" in (answer.get("fields") or ()):
        return SignInNeededError(problem, message)
    return ActionError(problem, message)


def _message(answer: Any, status_code: int) -> str:
    """The server's own words: ``error``, ``detail``, a validation list, or a
    message with what stands in the way (``blockers``)."""
    if isinstance(answer, dict):
        running = answer.get("running_scan_id")
        said = answer.get("error") or answer.get("detail")
        if isinstance(said, list):
            said = " ".join(str(item.get("msg", "")) for item in said if isinstance(item, dict))
        elif isinstance(said, dict):
            said = "\n".join([str(said.get("message", "")), *map(str, said.get("blockers", ()))])
        if isinstance(said, str) and said:
            return f"{said} It is report #{running}: /scans/{running}" if running else said
    return f"Axcess could not do this (status {status_code})."


def _is_web_address(value: str) -> bool:
    try:
        parts = urlsplit(value)
        return parts.scheme in {"http", "https"} and bool(parts.hostname) and not parts.path
    except ValueError:
        return False
