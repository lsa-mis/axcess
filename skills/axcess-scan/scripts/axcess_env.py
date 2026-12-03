#!/usr/bin/env python3
"""The local Axcess instance the axcess-scan skill drives.

Commands: check, install, start, status, stop. Each prints one JSON object.

Why this file uses only the standard library and old syntax: it runs before
Axcess is installed, on whatever ``python3`` the computer has (Python 3.9 on
a Mac with no other Python). It must be able to say "uv is missing" without
needing uv.

What it will and will not do:

* It installs nothing without ``--agree``, and it never installs a system
  tool (git, uv, Node.js, Tesseract). It names what is missing and where
  that tool's own install page is.
* It starts Axcess through ``audit.desktop_server``, the product's own
  entry point that binds to this computer only, applies database updates
  and never reloads (a reload would wipe a kept sign-in).
* It keeps its own data folder. Nothing stops two Axcess processes from
  sharing a data folder, and each start marks running scans as stopped, so
  this instance never shares one with the desktop app or a checkout.
* It reuses and stops only the server it started itself.

Exit codes: 0 done, 1 failed, 2 bad input, 3 still in progress, 4 Axcess
refused, 5 the instance is not reachable or not this skill's own, 6 the
person must do or agree to something.
"""

from __future__ import annotations

import argparse
import contextlib
import http.client
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

REPO_URL = "https://github.com/lsa-mis/axcess.git"
# The commit of ``main`` this skill was checked against. Release tags are not
# used: the release workflow deletes all but the newest ten.
PINNED_COMMIT = "5aef05ccd9cb75ed10c2f334d81d2ccde505c706"
MIN_NODE = (22, 22)
LOOPBACK = "127.0.0.1"
DEFAULT_PORT = 8765
# The ports start may use. Ports below 1024 belong to the system, and 65535
# is the last: Python refuses any port past it with OverflowError, which is
# not an OSError, so a port outside this range is never tried.
LOWEST_PORT, HIGHEST_PORT = 1024, 65535
PORTS_TRIED = 50
SERVER_MODULE = "audit.desktop_server"
# Axcess reads its settings from AUDIT_ variables, in any letter case, and
# from a .env file in the folder it runs in (``audit/config.py``). Some send
# data off this computer when set: the AI model service
# (AUDIT_OLLAMA_BASE_URL, AUDIT_MODEL_BACKEND, AUDIT_LLAMA_CPP_URL,
# AUDIT_LLAMA_CPP_ROUTES) and the export webhook (AUDIT_WEBHOOK_URL). The
# Axcess this skill starts takes none of them: see _server_environment.
SETTINGS_PREFIX = "AUDIT_"
SETTINGS_FILE = ".env"
# How long ``stop`` waits for the server to end. Axcess's own shutdown may
# take up to SHUTDOWN_DEADLINE_S (25 seconds, ``audit/desktop_server.py``),
# and stopping a running scan is part of it, so the wait is longer.
STOP_WAIT_S = 40
# After STOP_WAIT_S, ``stop --force`` ends the server at once (SIGKILL) and
# waits this long for it to go.
KILL_WAIT_S = 10
# How long the skill waits for Axcess to answer before it says the server is
# not answering. A busy server can take a moment; it is still this skill's.
HEALTH_WAIT_S = 5.0

EXIT_DONE = 0
EXIT_FAILED = 1
EXIT_BAD_INPUT = 2
EXIT_IN_PROGRESS = 3
EXIT_REFUSED = 4
EXIT_UNREACHABLE = 5
EXIT_NEEDS_PERSON = 6

FRONTEND = Path("src") / "audit" / "web" / "frontend"
ALFA_RUNNER = Path("src") / "audit" / "alfa_runner"


class Stop(Exception):  # noqa: N818 - an outcome to report, not only an error
    """End the command with this exit code and JSON payload."""

    def __init__(self, code: int, message: str, **details: object) -> None:
        super().__init__(message)
        self.code = code
        self.payload = {"ok": False, "message": message}
        self.payload.update(details)


class Home:
    """Where this instance lives: the code, its data, and the skill's records."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.app = root / "app"
        self.data = root / "data"
        self.run = root / "run"
        self.install_record = self.run / "install.json"
        self.instance_record = self.run / "instance.json"
        self.lock = self.run / "instance.lock"
        self.server_log = self.run / "server.log"
        self.install_log = self.run / "install.log"
        self.plans = self.run / "plans"
        self.runs = self.run / "runs"
        self.evidence = self.run / "evidence"


# The folders that hold scan evidence: the database, screenshots and saved
# page states in data, and saved fix briefs, plans and logs in run. Evidence
# from a sign-in scan shows pages behind the sign-in, so only the owner of
# these folders may open them.
PRIVATE_MODE = 0o700


def _skill_home(home: Home) -> bool:
    """True for a home this skill installed: it holds the skill's install record."""
    return read_json(home.install_record) is not None


def _tighten(folder: Path) -> None:
    """Make ``folder`` owner-only, when this account owns it and others can open it."""
    with contextlib.suppress(OSError):
        info = folder.stat()
        if info.st_uid == os.getuid() and info.st_mode & 0o077:
            os.chmod(folder, PRIVATE_MODE)


def _private_dir(home: Home, path: Path) -> None:
    """Create ``path`` for its owner only.

    A folder that was already there is tightened only in this skill's own
    home: anywhere else it may serve another Axcess or a service account.
    """
    existed = path.is_dir()
    path.mkdir(parents=True, exist_ok=True, mode=PRIVATE_MODE)
    if not existed or _skill_home(home):
        _tighten(path)


def _keep_private(home: Home) -> None:
    """Keep this home's evidence folders to their owner, on every command.

    Other accounts on this computer could otherwise read them, and folders
    made before this was kept are fixed too. Only a home this skill
    installed changes, and only its data and run folders: never the home
    folder itself, which AXCESS_HOME may point at a shared folder, and
    never another home named with --home, such as a checkout whose data
    folder serves another Axcess.
    """
    if not _skill_home(home):
        return
    for folder in (home.data, home.run):
        if folder.is_dir():
            _tighten(folder)


def home_from(value: str | None) -> Home:
    chosen = value or os.environ.get("AXCESS_HOME") or str(Path.home() / ".axcess")
    home = Home(Path(chosen).expanduser().resolve())
    _keep_private(home)
    return home


# A user name or password written into a web address (user:password@host).
# One that reached chat has left the person's computer, so no script prints
# one, wherever the address came from: the person, Axcess or a scanned page.
# Addresses are read the way a browser reads them (the WHATWG URL Standard,
# https://url.spec.whatwg.org/): tabs and line breaks anywhere are dropped,
# "\" counts as "/", "https:host" and "https:/host" still name a host, and
# the last "@" before the path ends the user name and password, so a
# password may itself hold "@".
_TAB_OR_NEWLINE = re.compile(r"[\t\n\r]")
_SCHEME = re.compile(r"(?i)^[a-z][a-z0-9+.-]*:")
# Schemes a browser reads a host after even with no slashes.
_HOST_WITHOUT_SLASHES = ("http:", "https:", "ws:", "wss:", "ftp:")
_HOST_END = re.compile(r"[/\\?#]")
# An address inside other text, such as a fix brief or a message: a scheme
# and slashes, one of the schemes above, or bare slashes ("//host" keeps the
# page's scheme). Then the host part, up to the path, query or fragment, or
# a space, a double quote or an angle bracket. A password can hold "(", ")"
# and "'" as they are, so those do not end it. Only what comes before the
# last "@" is taken out, so a bracket after the host stays.
_ADDRESS_IN_TEXT = re.compile(
    r"(?i)((?:https?|wss?|ftp):[/\\]*|[a-z][a-z0-9+.-]*:[/\\]+|[/\\]{2,})([^\s/\\?#\"<>]*)"
)


def _address_parts(address: object) -> tuple[str, str, str]:
    """One address as (scheme and slashes, host part, the rest)."""
    text = _TAB_OR_NEWLINE.sub("", str(address or "")).strip()
    start = ""
    scheme = _SCHEME.match(text)
    if scheme and (
        text[scheme.end() : scheme.end() + 1] in ("/", "\\")
        or scheme.group(0).lower() in _HOST_WITHOUT_SLASHES
    ):
        start, text = scheme.group(0), text[scheme.end() :]
    # Otherwise "name:" begins "user:password@host" typed without a scheme,
    # or is a scheme such as "mailto:", which the form refuses anyway.
    slashes = len(text) - len(text.lstrip("/\\"))
    start, text = start + text[:slashes], text[slashes:]
    end = _HOST_END.search(text)
    cut = end.start() if end else len(text)
    return start, text[:cut], text[cut:]


def has_credentials(address: object) -> bool:
    """True when a web address carries a user name or a password (user:password@host)."""
    return "@" in _address_parts(address)[1]


def without_credentials(text: object) -> str:
    """``text`` with any user name and password taken out of the web addresses in it."""
    result = _ADDRESS_IN_TEXT.sub(
        lambda found: found.group(1) + found.group(2).rpartition("@")[2], str(text or "")
    )
    one_word = not any(c.isspace() for c in _TAB_OR_NEWLINE.sub("", result).strip())
    if one_word and has_credentials(result):
        # A single address typed without slashes: "user:password@example.edu".
        start, host, rest = _address_parts(result)
        result = start + host.rpartition("@")[2] + rest
    return result


# The marker Axcess's own downloads use when private details are removed.
REDACTED = "[redacted]"
# A web address in text, then its query and its fragment. These can hold
# "(", ")", "'" and brackets as they are (WHATWG URL Standard), so only a
# space, a double quote or an angle bracket ends one: an address always
# writes those as %20, %22, %3C and %3E.
_ADDRESS_QUERY = re.compile(
    r"(?i)((?:[a-z][a-z0-9+.-]*:)?//[^\s?#\"<>]*)(\?[^\s#\"<>]*)?(#[^\s\"<>]*)?"
)
# One whole address: everything after the first "?" is the query, and
# everything after the first "#" is the fragment.
_ADDRESS_PARTS = re.compile(r"([^?#]*)(\?[^#]*)?(#.*)?\Z", re.DOTALL)
_OPENER = {")": "(", "]": "[", "}": "{"}


def _hidden_value(part: str) -> str:
    name, equals, value = part.partition("=")
    if not equals:
        return REDACTED if name else ""
    return name + equals + (REDACTED if value else "")


def _hidden(query: str, fragment: str) -> str:
    """A query with each value hidden, then a fragment hidden whole."""
    if len(query) > 1:
        query = "?" + "&".join(_hidden_value(part) for part in query[1:].split("&"))
    if len(fragment) > 1:
        fragment = "#" + REDACTED
    return query + fragment


def _sentence_end(part: str) -> int:
    """Where a query or fragment found in text ends, before the sentence's punctuation.

    "(see https://example.edu/?a=1)." keeps ")." outside the address: a
    closing bracket belongs to the address only when the address opened it.
    """
    end = len(part)
    while end > 1:
        last = part[end - 1]
        if last not in ".,;:!'`" and (
            last not in _OPENER or part.count(last, 0, end) <= part.count(_OPENER[last], 0, end)
        ):
            break
        end -= 1
    return end


def without_query_values(text: object) -> str:
    """``text`` with the values in its web addresses' queries and fragments hidden.

    A page address can carry a sign-in token or a session in its query
    (``?token=``) or fragment (``#access_token=``, or a page route such as
    ``#/account?session=``). Query names stay, so the address is still
    recognizable (``?page=[redacted]``). A fragment is hidden whole.
    """

    def hide(found: re.Match) -> str:
        address, query, fragment = found.group(1), found.group(2) or "", found.group(3) or ""
        last = fragment or query
        end = _sentence_end(last)
        if fragment:
            fragment = fragment[:end]
        else:
            query = query[:end]
        return address + _hidden(query, fragment) + last[end:]

    return _ADDRESS_QUERY.sub(hide, str(text or ""))


def address_without_query_values(address: object) -> str:
    """One whole address, such as a report's own, with its query values and fragment hidden.

    Nothing in its query or fragment can end it early, as text around an
    address can (see without_query_values).
    """
    found = _ADDRESS_PARTS.match(str(address or ""))
    head, query, fragment = found.groups() if found else ("", "", "")
    return head + _hidden(query or "", fragment or "")


def _scrubbed(value: object) -> object:
    if isinstance(value, str):
        return without_credentials(value)
    if isinstance(value, dict):
        return {_scrubbed(key): _scrubbed(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrubbed(item) for item in value]
    return value


def emit(payload: dict, code: int = EXIT_DONE) -> int:
    # Every result of both scripts is printed here, so this is where a
    # password in an address is taken out (see without_credentials).
    print(json.dumps(_scrubbed(payload), indent=2, ensure_ascii=False))
    return code


def say(text: str) -> None:
    """Progress for a long step. Standard output stays one JSON object."""
    print("[axcess] " + without_credentials(text), file=sys.stderr, flush=True)


def read_json(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(partial, path)


# The most of a log that a failure report reads. The install and server logs
# gain a part with every install and start and are never cut down, so a
# report reads their end only, never the whole file.
TAIL_BYTES = 32 * 1024
# The line each start writes into the server log before Axcess's own output.
SERVER_LOG_MARK = "=== start "


def tail(path: Path, lines: int = 25, since: str | None = None) -> list[str]:
    """The last ``lines`` lines of a log, for a failure report, which goes to chat.

    Read from the log's last TAIL_BYTES only. With ``since``, only the lines
    after the last line that starts with it: what this start or this install
    step wrote, never an earlier scan's page addresses. Each value after "?"
    or "#" in an address is hidden (without_query_values).
    """
    try:
        with open(path, "rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            start = max(0, size - TAIL_BYTES)
            handle.seek(start)
            chunk = handle.read(size - start)
    except OSError:
        return []
    found = chunk.decode("utf-8", errors="replace").splitlines()
    if start > 0 and len(found) > 1:
        found = found[1:]  # the read began part-way through this line
    if since is not None:
        marks = [at for at, line in enumerate(found) if line.startswith(since)]
        # With no mark in the part read, this run wrote all of it.
        if marks:
            found = found[marks[-1] + 1 :]
    return [without_query_values(line) for line in found[-lines:]]


# --- what this computer has -------------------------------------------------


def _first_line(command: list[str]) -> str | None:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    text = (done.stdout or "").strip() or (done.stderr or "").strip()
    return text.splitlines()[0].strip() if text else None


def _numbers(text: str | None) -> tuple[int, ...]:
    digits: list[int] = []
    current = ""
    started = False
    for char in text or "":
        if char.isdigit():
            current += char
            started = True
        elif char == "." and current:
            digits.append(int(current))
            current = ""
        elif started:
            break
    if current:
        digits.append(int(current))
    return tuple(digits)


def find_tools() -> list[dict]:
    """The tools an install needs, and Tesseract, which one check needs."""
    specs = [
        (
            "git",
            ["git", "--version"],
            True,
            "Downloading the Axcess code.",
            "https://git-scm.com/downloads",
        ),
        (
            "uv",
            ["uv", "--version"],
            True,
            "Installing Axcess's Python packages.",
            "https://docs.astral.sh/uv/getting-started/installation/",
        ),
        (
            "node",
            ["node", "--version"],
            True,
            "Building the web interface and reading the New scan form's settings.",
            "https://nodejs.org/en/download",
        ),
        (
            "npm",
            ["npm", "--version"],
            True,
            "Installing the web interface's packages.",
            "https://nodejs.org/en/download",
        ),
        (
            "tesseract",
            ["tesseract", "--version"],
            False,
            "Reading text inside images. Without it, a scan cannot run the image text check.",
            "https://tesseract-ocr.github.io/tessdoc/Installation.html",
        ),
    ]
    tools = []
    for name, command, required, needed_for, page in specs:
        found = shutil.which(command[0]) is not None
        version = _first_line(command) if found else None
        ok = found
        note = None
        if name == "node" and found:
            numbers = _numbers(version)
            if numbers[:2] < MIN_NODE:
                ok = False
                note = "Axcess needs Node.js %d.%d or newer." % MIN_NODE
        tools.append(
            {
                "name": name,
                "found": found,
                "version": version,
                "ok": ok,
                "required": required,
                "needed_for": needed_for,
                "install_page": page,
                "note": note,
            }
        )
    return tools


def screen() -> dict:
    """Whether a browser window opened here would be in front of the person."""
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        return {
            "available": False,
            "reason": "This session runs on another computer (SSH), so a sign-in window "
            "would open there.",
        }
    if sys.platform == "darwin":
        return {"available": True, "reason": None}
    if sys.platform.startswith("linux"):
        if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
            return {"available": True, "reason": None}
        return {"available": False, "reason": "This session has no screen to open a window on."}
    return {"available": False, "reason": "This skill does not support this system yet."}


def supported_platform() -> bool:
    return sys.platform == "darwin" or sys.platform.startswith("linux")


# --- the code ---------------------------------------------------------------


def venv_python(source: Path) -> Path:
    return source / ".venv" / "bin" / "python"


def source_state(source: Path) -> dict:
    frontend = source / FRONTEND
    return {
        "code": (source / "src" / "audit" / "desktop_server.py").is_file()
        and (frontend / "package.json").is_file(),
        "web_packages": (frontend / "node_modules" / "esbuild" / "package.json").is_file(),
        "web_interface": (frontend / "dist" / "index.html").is_file(),
        "python_environment": venv_python(source).is_file(),
    }


def installed(home: Home) -> dict | None:
    """The install record, when that install finished and its code is still usable.

    An install marks its record unfinished (``state`` "installing") before
    its first change, and finished only after its last step. An install that
    stopped partway, an upgrade included, can hold code, packages and a web
    interface from different versions, so it is never started.
    """
    record = read_json(home.install_record)
    if not record or not record.get("source"):
        return None
    if record.get("state") == "installing":
        return None
    state = source_state(Path(str(record["source"])))
    if not all(state.values()):
        return None
    return record


def _git(app: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(
            ["git", "-C", str(app), *args], capture_output=True, text=True, timeout=120, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def _step(home: Home, name: str, command: list[str], cwd: Path, env: dict | None = None) -> dict:
    say(name + "...")
    started = time.time()
    _private_dir(home, home.run)
    with open(home.install_log, "a", encoding="utf-8") as log:
        log.write("\n=== %s: %s (in %s) ===\n" % (name, " ".join(command), cwd))
        log.flush()
        try:
            done = subprocess.run(
                command,
                cwd=str(cwd),
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=3600,
                check=False,
            )
            code = done.returncode
        except (OSError, subprocess.SubprocessError) as error:
            log.write("%s\n" % error)
            code = -1
    if code != 0:
        raise Stop(
            EXIT_FAILED,
            'The step "%s" did not finish. Nothing later was run. Running install again '
            "continues from this step." % name,
            step=name,
            log=str(home.install_log),
            log_tail=tail(home.install_log, since="=== "),
        )
    return {"step": name, "seconds": round(time.time() - started, 1)}


# A git lock file younger than this may belong to a git command still at
# work, so a resumed install waits rather than remove it.
GIT_LOCK_STALE_S = 120


def _clear_stale_git_lock(app: Path) -> None:
    """Remove the index lock a git command left when a stopped install ended it."""
    lock = app / ".git" / "index.lock"
    try:
        age = time.time() - lock.stat().st_mtime
    except OSError:
        return
    if age < GIT_LOCK_STALE_S:
        raise Stop(
            EXIT_REFUSED,
            "A git command may still be working in %s. Wait two minutes, then run install "
            "again." % app,
        )
    with contextlib.suppress(OSError):
        lock.unlink()


def _fetch_code(home: Home, commit: str, resuming: bool = False) -> list[dict]:
    """Put exactly ``commit`` in the app folder. One commit, not the history.

    ``resuming`` is True when the last install of this home did not finish.
    The folder may then hold what that install left part-way: a repository
    not yet linked to its source, a version switch with some files written,
    or the lock file of a git command that was stopped. Those are put right
    rather than taken for changes made by hand, so running install again
    continues, as its messages say.
    """
    app = home.app
    done: list[dict] = []
    if not (app / ".git").is_dir():
        if app.exists() and any(app.iterdir()):
            raise Stop(
                EXIT_REFUSED,
                "%s exists and is not an Axcess download, so it was left alone." % app,
            )
        app.mkdir(parents=True, exist_ok=True)
        done.append(_step(home, "Create the code folder", ["git", "init", "--quiet"], app))
        done.append(
            _step(home, "Name the source", ["git", "remote", "add", "origin", REPO_URL], app)
        )
    else:
        remote = _git(app, "remote", "get-url", "origin")
        if remote is None and resuming and _git(app, "rev-parse", "--verify", "HEAD") is None:
            # Stopped after the folder was made, before its source was named.
            done.append(
                _step(home, "Name the source", ["git", "remote", "add", "origin", REPO_URL], app)
            )
        elif remote != REPO_URL:
            raise Stop(
                EXIT_REFUSED, "%s is not a download of %s, so it was left alone." % (app, REPO_URL)
            )
        if resuming:
            _clear_stale_git_lock(app)
        elif _git(app, "status", "--porcelain", "--untracked-files=no"):
            raise Stop(
                EXIT_REFUSED, "The code in %s has been changed by hand, so it was left alone." % app
            )
    half_written = resuming and bool(_git(app, "status", "--porcelain", "--untracked-files=no"))
    if _git(app, "rev-parse", "HEAD") == commit and not half_written:
        return done
    if _git(app, "cat-file", "-e", commit + "^{commit}") is None:
        done.append(
            _step(
                home,
                "Download the Axcess code",
                ["git", "fetch", "--quiet", "--depth", "1", "origin", commit],
                app,
            )
        )
    # After a stopped install, --force puts back the files it left half-written.
    force = ["--force"] if resuming else []
    checkout = ["git", "checkout", "--quiet", *force, "--detach", commit]
    done.append(_step(home, "Switch to the pinned version", checkout, app))
    if _git(app, "rev-parse", "HEAD") != commit:
        raise Stop(EXIT_FAILED, "The downloaded code is not the pinned version %s." % commit)
    return done


def _alfa_for(record: dict) -> str | None:
    """The version whose Alfa packages an install record says are in the app folder.

    A record from before ``alfa_commit`` was kept names its install's own commit.
    """
    value = record.get("alfa_commit") or (record.get("commit") if record.get("alfa") else None)
    return str(value) if value else None


def install_plan(home: Home, commit: str, with_alfa: bool) -> list[str]:
    plan = [
        "Create the folder %s for Axcess's code, its data and this skill's records." % home.root,
        "Download the Axcess code from %s (version %s)." % (REPO_URL, commit[:8]),
        "Download the web interface's JavaScript packages (npm ci) and build it.",
        "Download Axcess's Python packages (uv sync). uv also downloads Python 3.11 or newer "
        "if this computer has none.",
        "Download the Chromium browser that Axcess drives (Playwright), unless it is already "
        "on this computer.",
    ]
    if with_alfa:
        plan.append("Download the second rule check tool's packages (Siteimprove Alfa, npm ci).")
    elif (home.app / ALFA_RUNNER / "node_modules").is_dir() and _alfa_for(
        read_json(home.install_record) or {}
    ) != commit:
        plan.append(
            "Remove the second rule check tool's packages (Siteimprove Alfa): they are not "
            "for this version. Add --with-alfa to set it up again for this version."
        )
    plan.append("Download sizes are not known until each download starts.")
    plan.append("Nothing is started. Starting the local Axcess service is a separate step.")
    return plan


# --- the running server -----------------------------------------------------


def health(port: int, timeout: float = 2.0) -> dict | None:
    connection = http.client.HTTPConnection(LOOPBACK, port, timeout=timeout)
    try:
        connection.request("GET", "/health")
        response = connection.getresponse()
        body = response.read()
        if response.status != 200:
            return None
        value = json.loads(body)
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        connection.close()
    return value if isinstance(value, dict) and value.get("status") == "ok" else None


def _ps(pid: int, field: str) -> str | None:
    """One field ``ps`` shows for process ``pid``, or None when there is no such process.

    Read in one fixed time zone and language, so a start time reads the same
    on every call, and at full width, so a command is never cut short.
    """
    try:
        done = subprocess.run(
            ["ps", "-ww", "-p", str(pid), "-o", field + "="],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
            env=dict(os.environ, TZ="UTC", LC_ALL="C"),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    value = " ".join((done.stdout or "").split())
    return value if done.returncode == 0 and value else None


def _is_our_server(pid: int, port: int, started: object) -> bool:
    """True only for the server this skill launched: the same process, on the same port.

    A process id passes to a new process once the old one ends, and every
    Axcess runs the same server program. So a process counts only while it
    is still the one launched then (its start time matches the record) and
    was given the recorded port. A record of a server that has ended never
    matches a later process, such as another home's Axcess that happens to
    get the same id.
    """
    if pid <= 0 or not isinstance(started, str) or not started:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    command = (_ps(pid, "command") or "").split()
    if SERVER_MODULE not in command or "--port" not in command:
        return False
    at = command.index("--port")
    if command[at + 1 : at + 2] != [str(port)]:
        return False
    return _ps(pid, "lstart") == started


def _recorded_server(home: Home) -> dict | None:
    """This home's record, while its process is still the server launched then.

    The record must be this home's (it names this home's data folder), and
    its process must be the one launched then (``_is_our_server``). Whether
    that server answers is a separate question (``load_instance``): a busy
    server is still this skill's, so its record is kept.
    """
    record = read_json(home.instance_record)
    if not record:
        return None
    try:
        pid, port = int(record["pid"]), int(record["port"])
    except (KeyError, TypeError, ValueError):
        return None
    if record.get("data") != str(home.data):
        return None
    if not _is_our_server(pid, port, record.get("process_started")):
        return None
    return dict(record, pid=pid, port=port)


def _not_answering(record: dict) -> Stop:
    return Stop(
        EXIT_UNREACHABLE,
        "The Axcess this skill started is running (process %d) but did not answer within "
        "%d seconds. It may still be starting. It was left as it is. Wait a moment and "
        "try again." % (record["pid"], HEALTH_WAIT_S),
        pid=record["pid"],
        port=record["port"],
        not_answering=True,
    )


def _lock_held(home: Home) -> bool:
    """True while a process holds this home's instance lock, as a running server does."""
    import fcntl

    try:
        handle = open(home.lock, "rb")  # noqa: SIM115 - closed below
    except OSError:
        return False
    with handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    return False


def _lsof() -> str | None:
    """lsof, found on PATH or where macOS and Linux keep it, or None."""
    for candidate in (shutil.which("lsof"), "/usr/sbin/lsof", "/usr/bin/lsof"):
        if candidate and os.access(candidate, os.X_OK):
            return candidate
    return None


def _listening_pids_lsof(port: int) -> set | None:
    lsof = _lsof()
    if lsof is None:
        return None
    try:
        done = subprocess.run(
            [lsof, "-nP", "-iTCP:%d" % port, "-sTCP:LISTEN", "-t"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode not in (0, 1):
        return None
    return {int(word) for word in (done.stdout or "").split() if word.isdigit()}


def _listening_pids_proc(port: int) -> set | None:
    """The same, read from /proc on Linux, or None where there is no /proc."""
    inodes: set = set()
    tables = 0
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            rows = Path(table).read_text(encoding="ascii").splitlines()[1:]
        except OSError:
            continue
        tables += 1
        for row in rows:
            fields = row.split()
            # Local address, as hex address:port; state 0A is LISTEN; then the inode.
            if len(fields) > 9 and fields[3] == "0A":
                with contextlib.suppress(ValueError):
                    if int(fields[1].rsplit(":", 1)[1], 16) == port:
                        inodes.add(fields[9])
    if not tables:
        return None
    pids: set = set()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        with contextlib.suppress(OSError):
            for handle in (entry / "fd").iterdir():
                link = os.readlink(handle)
                if link.startswith("socket:[") and link[8:-1] in inodes:
                    pids.add(int(entry.name))
                    break
    return pids


def _listening_pids(port: int) -> set | None:
    """The processes listening on ``port`` here, or None when that cannot be read.

    From lsof, or from /proc on a Linux computer without lsof. Either shows
    only this account's processes, which is enough: the server this skill
    starts runs as this account.
    """
    pids = _listening_pids_lsof(port)
    return pids if pids is not None else _listening_pids_proc(port)


def _answers_on(pid: int, port: int) -> bool:
    """True only when ``pid`` is seen listening on ``port``.

    ``start`` picks a free port, but the server binds it only seconds later,
    after its migrations. A program that takes the port in between, such as
    another installation's Axcess, answers /health in the server's place,
    and its database would get this home's scans. The server runs as this
    account, so its own listener is always visible: when none can be seen,
    or listeners cannot be read at all, the answer is not taken as the
    server's, and no scan is sent to it.
    """
    owners = _listening_pids(port)
    return bool(owners) and pid in owners


def _forget_instance_record(home: Home) -> bool:
    """Remove the instance record, only while no server or start holds the instance lock.

    The server holds the lock while it runs, and start takes it before it
    launches one. Without the lock, the record removed could be a newer
    server's, written by a start that ran meanwhile, and that server would
    run on with nothing that can find it. True when the record was removed.
    """
    import fcntl

    try:
        handle = open(home.lock, "a+b")  # noqa: SIM115 - closed below
    except OSError:
        return False
    with handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        try:
            with contextlib.suppress(OSError):
                home.instance_record.unlink()
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    return True


def load_instance(home: Home) -> dict | None:
    """The running Axcess this skill started from this home, when it answers, or None.

    Only then is the server used. See ``_recorded_server`` for one that is
    running but does not answer.
    """
    record = _recorded_server(home)
    if record is None:
        return None
    pid, port = record["pid"], record["port"]
    answer = health(port, timeout=HEALTH_WAIT_S)
    if answer is None or not _answers_on(pid, port):
        return None
    return {
        "pid": pid,
        "port": port,
        "process_started": record.get("process_started"),
        "source": str(record.get("source") or ""),
        "version": str(answer.get("version") or ""),
        "started_at": record.get("started_at"),
        "app_url": "http://%s:%d/app/" % (LOOPBACK, port),
    }


def require_instance(home: Home) -> dict:
    instance = load_instance(home)
    if instance is None:
        busy = _recorded_server(home)
        if busy is not None:
            raise _not_answering(busy)
        raise Stop(
            EXIT_UNREACHABLE,
            "Axcess is not running. Start it with: axcess_env.py start",
        )
    return instance


def call(
    port: int, method: str, path: str, body: dict | None = None, timeout: float = 30.0
) -> tuple:
    """One request to this computer's Axcess. Returns (status, headers, body).

    The address is fixed to this computer on purpose: these scripts take a
    port, never a host, so they cannot be pointed at another machine. A POST
    carries the app's own Origin, which the sign-in routes require
    (``_require_local_login_request`` in ``audit/web/server.py``).
    """
    connection = http.client.HTTPConnection(LOOPBACK, port, timeout=timeout)
    headers = {"Accept": "application/json"}
    payload = None
    if method != "GET":
        headers["Origin"] = "http://%s:%d" % (LOOPBACK, port)
        headers["Content-Type"] = "application/json"
        payload = json.dumps(body if body is not None else {}).encode("utf-8")
    try:
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        status = response.status
        response_headers = {key.lower(): value for key, value in response.getheaders()}
    except (OSError, http.client.HTTPException) as error:
        raise Stop(EXIT_UNREACHABLE, "Axcess did not answer: %s" % error) from error
    finally:
        connection.close()
    kind = response_headers.get("content-type", "")
    if "json" in kind:
        try:
            return status, response_headers, json.loads(raw)
        except ValueError:
            return status, response_headers, None
    return status, response_headers, raw.decode("utf-8", errors="replace")


def activity(port: int) -> dict:
    """What would be lost if the server stopped now.

    A running scan, a waiting sign-in to the site, and a waiting Google
    sign-in, which the New scan form opens for "Sign in to Google for Google
    files". ``activity_known`` is False when Axcess did not answer each
    question clearly. Nobody can then say that stopping is safe, so ``stop``
    refuses without --force rather than guess.
    """
    known = True
    running: list = []
    status, _, scans = call(port, "GET", "/api/scans")
    try:
        if status != 200 or not isinstance(scans, list):
            raise ValueError(status)
        running = [int(row["id"]) for row in scans if row.get("status") == "running"]
    except (AttributeError, KeyError, TypeError, ValueError):
        known = False
    waiting: dict = {}
    for kind, path in (
        ("site", "/api/local-sign-ins/current"),
        ("google", "/api/google-sign-ins/current"),
    ):
        status, _, current = call(port, "GET", path)
        if status == 200 and isinstance(current, dict) and "sign_in" in current:
            waiting[kind] = current["sign_in"]
        else:
            known = False
    site = waiting.get("site")
    return {
        "running_reports": running,
        "sign_in_waiting": bool(site),
        "sign_in_site": site.get("site") if isinstance(site, dict) else None,
        "google_sign_in_waiting": bool(waiting.get("google")),
        "activity_known": known,
    }


def _free_port(preferred: int) -> int:
    last = min(preferred + PORTS_TRIED - 1, HIGHEST_PORT)
    for port in range(preferred, last + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind((LOOPBACK, port))
            except OSError:
                continue
            return port
    raise Stop(EXIT_FAILED, "No free port was found from %d to %d." % (preferred, last))


def _server_environment(home: Home, source: Path) -> dict:
    """The environment of the Axcess this skill starts.

    No Axcess setting is passed on from the agent's environment, so the
    server runs with Axcess's defaults, which keep its AI model service on
    this computer, and with the five settings below. The rest, such as
    PATH, is passed on: Axcess starts Chromium, Node.js and Tesseract.
    """
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(SETTINGS_PREFIX)
    }
    env.update(
        {
            "AUDIT_DATA_DIR": str(home.data),
            "AUDIT_DB_PATH": str(home.data / "audit.db"),
            "AUDIT_BLOB_DIR": str(home.data / "blobs"),
            "AUDIT_LOG_DIR": str(home.data / "logs"),
            # A local instance on this computer only. The token gate is for
            # hosted use (docs/hosting.md).
            "AUDIT_ACCESS_TOKEN": "",
            "PYTHONPATH": str(source / "src"),
        }
    )
    env.pop("VIRTUAL_ENV", None)
    return env


def _shared_data(home: Home, source: Path) -> str | None:
    """Why the home's data folder may be another Axcess's, or None.

    Two Axcess servers on one data folder share one database, and each one
    marks the other's running scans as stopped when it starts. Axcess does
    not prevent that, so the skill's data folder must be its own: not the
    data folder of the code it runs, which that code uses when it runs by
    itself (``make run``), and not a folder that already holds a database
    this skill did not set up.
    """
    if home.data.resolve() == (source / "data").resolve():
        return (
            "%s is the data folder of the Axcess code in %s, which that code also uses when "
            "it runs by itself." % (home.data, source)
        )
    if (home.data / "audit.db").exists() and read_json(home.install_record) is None:
        return "%s already holds an Axcess database that this skill did not set up." % home.data
    return None


@contextlib.contextmanager
def _holding_the_lock(home: Home):
    """Hold this home's instance lock while an install changes it.

    The server holds the same lock for as long as it runs. Holding it for a
    whole install means a start cannot launch a server on half-installed
    code, and two installs cannot change one home at once.
    """
    import fcntl

    _private_dir(home, home.run)
    with open(home.lock, "a+b") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Stop(
                EXIT_REFUSED,
                "Axcess is running from %s, or another install is under way. Nothing was "
                "changed. Wait for it, or stop Axcess first with: axcess_env.py stop. Then "
                "install again." % home.root,
            ) from None
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _refuse_while_running(home: Home) -> None:
    """An install changes the code and packages a running server uses, so wait for a stop."""
    if _lock_held(home):
        raise Stop(
            EXIT_REFUSED,
            "Axcess is running from %s. Installing now would change what it runs while it "
            "runs. Stop it first with: axcess_env.py stop. Then install again." % home.root,
        )


def _refuse_shared_data(home: Home, source: Path) -> None:
    reason = _shared_data(home, source)
    if reason:
        raise Stop(
            EXIT_REFUSED,
            reason + " Two Axcess servers on one data folder share their reports, and each "
            "start marks the other's running scans as stopped. Choose another home folder "
            "(--home), or leave it out to use %s." % (Path.home() / ".axcess"),
            data=str(home.data),
        )


# --- commands ---------------------------------------------------------------


def cmd_check(args: argparse.Namespace) -> int:
    home = home_from(args.home)
    tools = find_tools()
    missing = [tool["name"] for tool in tools if tool["required"] and not tool["ok"]]
    record = installed(home)
    payload = {
        "ok": supported_platform() and not missing,
        "supported_system": supported_platform(),
        "tools": tools,
        "missing": missing,
        "screen": screen(),
        "home": str(home.root),
        "installed": bool(record),
        "installed_version": (record or {}).get("commit"),
        "pinned_version": PINNED_COMMIT,
        "running": load_instance(home) is not None,
        "install_would": [] if record else install_plan(home, PINNED_COMMIT, False),
    }
    if not supported_platform():
        payload["message"] = (
            "This skill runs on macOS and Linux. It does not support this system yet."
        )
        return emit(payload, EXIT_NEEDS_PERSON)
    if missing:
        payload["message"] = (
            "Install these first, each from its own install page, then run check again: %s."
            % ", ".join(missing)
        )
        return emit(payload, EXIT_NEEDS_PERSON)
    payload["message"] = (
        "Axcess is installed."
        if record
        else "Ready to install. Ask the person before running install --agree."
    )
    return emit(payload)


def cmd_install(args: argparse.Namespace) -> int:
    with contextlib.ExitStack() as stack:
        return _install(args, lambda home: stack.enter_context(_holding_the_lock(home)))


def _install_environment(app: Path) -> dict:
    """The environment for the install steps: they change Axcess's own folder only.

    ``uv sync`` installs into the environment UV_PROJECT_ENVIRONMENT names
    and removes every package the lock does not list. UV_PROJECT and
    UV_WORKING_DIR change which project it finds, and VIRTUAL_ENV names some
    other environment. One of these set for another project would sync, and
    empty, that project's environment, so they are left out and the steps get
    Axcess's own ``.venv``.
    """
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"VIRTUAL_ENV", "UV_PROJECT", "UV_WORKING_DIR"}
    }
    env["UV_PROJECT_ENVIRONMENT"] = str(app / ".venv")
    return env


def _install(args: argparse.Namespace, hold) -> int:
    home = home_from(args.home)
    if not supported_platform():
        raise Stop(
            EXIT_NEEDS_PERSON,
            "This skill runs on macOS and Linux. It does not support this system yet.",
        )
    commit = args.commit or PINNED_COMMIT
    if len(commit) != 40 or any(char not in "0123456789abcdef" for char in commit):
        raise Stop(EXIT_BAD_INPUT, "--commit takes a full 40-character commit id.")

    if args.source:
        source = Path(args.source).expanduser().resolve()
        state = source_state(source)
        if not state["code"]:
            raise Stop(EXIT_BAD_INPUT, "%s is not an Axcess checkout." % source)
        if not all(state.values()):
            # A person's own checkout is never changed from here: a sync
            # without the development tools would remove their test tools.
            raise Stop(
                EXIT_NEEDS_PERSON,
                "That checkout is not built yet. In it, run: make frontend-build, then make "
                "setup. Then run install again.",
                source=str(source),
                state=state,
            )
        _refuse_shared_data(home, source)
        _refuse_while_running(home)
        if not args.agree:
            raise Stop(
                EXIT_NEEDS_PERSON,
                "Ask the person first, then run install again with --agree.",
                install_would=[
                    "Create the folder %s for Axcess's data and this skill's records." % home.root,
                    "Use the Axcess code in %s as it is. Nothing in it is changed or downloaded."
                    % source,
                ],
            )
        hold(home)
        _private_dir(home, home.data)
        write_json(
            home.install_record,
            {
                "source": str(source),
                "commit": _git(source, "rev-parse", "HEAD"),
                "own_download": False,
                "state": "installed",
                "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            },
        )
        return emit(
            {"ok": True, "source": str(source), "own_download": False, "home": str(home.root)}
        )

    tools = find_tools()
    missing = [tool["name"] for tool in tools if tool["required"] and not tool["ok"]]
    if missing:
        raise Stop(
            EXIT_NEEDS_PERSON,
            "Install these first, each from its own install page: %s." % ", ".join(missing),
            tools=[tool for tool in tools if tool["name"] in missing],
        )
    _refuse_shared_data(home, home.app)
    _refuse_while_running(home)
    if not args.agree:
        raise Stop(
            EXIT_NEEDS_PERSON,
            "Ask the person first, then run install again with --agree.",
            install_would=install_plan(home, commit, args.with_alfa),
        )

    hold(home)
    _private_dir(home, home.data)
    app = home.app
    frontend = app / FRONTEND
    env = _install_environment(app)
    previous = read_json(home.install_record) or {}
    # The last install of this home stopped part-way: its download carries on.
    resuming = previous.get("state") == "installing" and previous.get("own_download") is True
    # The version whose Alfa packages are in the app folder, if any.
    alfa_for = _alfa_for(previous)
    # Steps are skipped only for a finished install of this same version.
    same_version = (
        previous.get("commit") == commit
        and previous.get("own_download") is True
        and previous.get("state", "installed") == "installed"
    )
    # Unfinished from here until the last step has run (see ``installed``).
    write_json(
        home.install_record,
        dict(
            previous,
            source=str(app),
            commit=commit,
            own_download=True,
            state="installing",
            alfa_commit=alfa_for,
        ),
    )
    try:
        steps = _fetch_code(home, commit, resuming=resuming)
    except Stop as stop:
        if stop.code == EXIT_REFUSED:
            # Refused before any change, so the previous install stands as it was.
            if previous:
                write_json(home.install_record, previous)
            else:
                with contextlib.suppress(OSError):
                    home.install_record.unlink()
        raise
    state = source_state(app)

    if not (same_version and state["web_packages"]):
        steps.append(
            _step(home, "Download the web interface's packages", ["npm", "ci"], frontend, env)
        )
    if not (same_version and state["web_interface"]):
        steps.append(_step(home, "Build the web interface", ["npm", "run", "build"], frontend, env))
    if not (same_version and state["python_environment"]):
        steps.append(
            _step(
                home,
                "Download Axcess's Python packages",
                ["uv", "sync", "--frozen", "--no-dev"],
                app,
                env,
            )
        )
    steps.append(
        _step(
            home,
            "Make sure the Chromium browser is here",
            [str(venv_python(app)), "-m", "playwright", "install", "chromium"],
            app,
            env,
        )
    )
    # Alfa's packages sit in the app folder outside git, so a version change
    # leaves the previous version's in place, and Axcess offers Alfa whenever
    # they are there (``availability`` in audit/analyzer/alfa.py). They count
    # only for the version they were installed for; any others are removed.
    alfa_packages = app / ALFA_RUNNER / "node_modules"
    alfa = alfa_for == commit and alfa_packages.is_dir()
    alfa_removed = False
    if args.with_alfa and not alfa:
        steps.append(
            _step(
                home, "Download the second rule check tool", ["npm", "ci"], app / ALFA_RUNNER, env
            )
        )
        alfa = True
    elif not alfa and alfa_packages.exists():
        shutil.rmtree(alfa_packages)
        steps.append(
            {
                "step": "Remove the second rule check tool, set up for another version",
                "seconds": 0.0,
            }
        )
        alfa_removed = True

    write_json(
        home.install_record,
        {
            "source": str(app),
            "commit": commit,
            "own_download": True,
            "alfa": alfa,
            "alfa_commit": commit if alfa else None,
            "state": "installed",
            "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        },
    )
    return emit(
        {
            "ok": True,
            "source": str(app),
            "version": commit,
            "home": str(home.root),
            "steps": steps,
            "message": "Axcess is installed. Start it with: axcess_env.py start"
            + (
                " The second rule check tool (Alfa) was set up for another version, so it "
                "was removed. To use it with this version, run install --agree --with-alfa."
                if alfa_removed
                else ""
            ),
        }
    )


def cmd_start(args: argparse.Namespace) -> int:
    import fcntl

    if args.port is not None and not LOWEST_PORT <= args.port <= HIGHEST_PORT:
        raise Stop(
            EXIT_BAD_INPUT,
            "--port takes a port from %d to %d, such as %d. Nothing was started."
            % (LOWEST_PORT, HIGHEST_PORT, DEFAULT_PORT),
        )
    home = home_from(args.home)
    record = installed(home)
    if record is None:
        if (read_json(home.install_record) or {}).get("state") == "installing":
            if _lock_held(home):
                # An install holds the lock while it runs: it has not stopped.
                raise Stop(
                    EXIT_IN_PROGRESS,
                    "Axcess is being installed right now, so it was not started. Wait for the "
                    "install to finish, then start again.",
                )
            raise Stop(
                EXIT_NEEDS_PERSON,
                "The last install did not finish, so Axcess was not started: its code, "
                "packages and interface may not match. Run install --agree again; it redoes "
                "the steps for this version.",
            )
        raise Stop(EXIT_NEEDS_PERSON, "Axcess is not installed yet. Run check, then install.")
    running = load_instance(home)
    if running is not None:
        running.update({"ok": True, "reused": True})
        return emit(running)
    busy = _recorded_server(home)
    if busy is not None:
        raise _not_answering(busy)

    source = Path(str(record["source"]))
    _refuse_shared_data(home, source)
    settings_file = home.data / SETTINGS_FILE
    if settings_file.exists():
        raise Stop(
            EXIT_NEEDS_PERSON,
            "Axcess would read its settings from %s, so this skill did not start it. The "
            "skill runs Axcess with its own settings only. Ask the person to move that file "
            "out of the folder, then start again." % settings_file,
            settings_file=str(settings_file),
        )
    _private_dir(home, home.run)
    _private_dir(home, home.data)
    # The server inherits this lock and holds it for as long as it runs, so
    # two starts can never put two servers on one data folder.
    lock = open(home.lock, "a+b")  # noqa: SIM115 - handed to the server process
    try:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        lock.close()
        raise Stop(
            EXIT_UNREACHABLE,
            "Another process is using %s: an install that is under way, or an Axcess that "
            "does not answer. Wait for it to finish, then run status." % home.data,
        ) from error
    # The install record is read again now that this command holds the lock.
    # An install holds the same lock while it changes the code, so only now
    # can the record be trusted: an install that ran, or stopped part-way,
    # since the first read would otherwise have this server start code and
    # packages from different versions.
    if installed(home) != record:
        lock.close()
        raise Stop(
            EXIT_REFUSED,
            "An install changed Axcess while this start was getting ready, so Axcess was not "
            "started. Run start again.",
        )

    port = _free_port(args.port or DEFAULT_PORT)
    command = [
        str(venv_python(source)),
        "-m",
        SERVER_MODULE,
        "--host",
        LOOPBACK,
        "--port",
        str(port),
    ]
    with open(home.server_log, "ab") as log:
        log.write(
            ("\n%s%s ===\n" % (SERVER_LOG_MARK, time.strftime("%Y-%m-%dT%H:%M:%S%z"))).encode(
                "utf-8"
            )
        )
        log.flush()
        try:
            server = subprocess.Popen(
                command,
                # The data folder, so a stray .env where the agent happens to
                # be working is never read as Axcess settings.
                cwd=str(home.data),
                env=_server_environment(home, source),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                pass_fds=(lock.fileno(),),
            )
        except OSError as error:
            lock.close()
            raise Stop(EXIT_FAILED, "Axcess could not be started: %s" % error) from error

    # The record is written now, before the wait for an answer. The server
    # runs in its own session and holds the lock, so if this command is cut
    # off while it waits (a tool's time limit, Ctrl-C), status, stop and the
    # next start still find the server through its record. Until the record
    # is written nothing could find it, so any failure before then stops it.
    try:
        lock.close()
        # The launch's own mark: ``load_instance`` matches the record only to
        # this very process (``_is_our_server``).
        process_started = _ps(server.pid, "lstart")
        if process_started is None:
            raise Stop(
                EXIT_FAILED,
                "The start time of the new Axcess process could not be read, so this skill "
                "could not recognize it later. It was stopped.",
            )
        write_json(
            home.instance_record,
            {
                "pid": server.pid,
                "process_started": process_started,
                "port": port,
                "source": str(source),
                "data": str(home.data),
                "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            },
        )
    except BaseException:
        with contextlib.suppress(OSError):
            os.kill(server.pid, signal.SIGTERM)
        raise

    deadline = time.time() + 120
    answer = None
    other_answered = False
    while time.time() < deadline:
        if server.poll() is not None:
            _forget_instance_record(home)
            raise Stop(
                EXIT_FAILED,
                "Another program took port %d while Axcess was starting, so Axcess could not "
                "use it. Run start again: it picks a free port." % port
                if other_answered
                else "Axcess stopped while it was starting.",
                log=str(home.server_log),
                log_tail=tail(home.server_log, since=SERVER_LOG_MARK),
            )
        answer = health(port, timeout=1.0)
        if answer is not None and _answers_on(server.pid, port):
            break
        # An answer from another program on this port is not this server's.
        other_answered = other_answered or answer is not None
        answer = None
        time.sleep(0.5)
    if answer is None:
        # Its record stays until it has ended, so status and stop can still
        # find it if it does not end.
        with contextlib.suppress(OSError):
            os.kill(server.pid, signal.SIGTERM)
        raise Stop(
            EXIT_FAILED,
            "Axcess did not answer within two minutes, so it was stopped.",
            log=str(home.server_log),
            log_tail=tail(home.server_log, since=SERVER_LOG_MARK),
        )

    return emit(
        {
            "ok": True,
            "reused": False,
            "pid": server.pid,
            "port": port,
            "version": str(answer.get("version") or ""),
            "app_url": "http://%s:%d/app/" % (LOOPBACK, port),
            "data": str(home.data),
            "message": "Axcess is running on this computer only.",
        }
    )


def cmd_status(args: argparse.Namespace) -> int:
    home = home_from(args.home)
    record = installed(home)
    instance = load_instance(home)
    payload = {
        "ok": True,
        "home": str(home.root),
        "installed": bool(record),
        "installed_version": (record or {}).get("commit"),
        "install_unfinished": (read_json(home.install_record) or {}).get("state") == "installing",
        "running": instance is not None,
    }
    if instance is not None:
        payload.update(instance)
        payload.update(activity(instance["port"]))
    else:
        busy = _recorded_server(home)
        if busy is not None:
            payload.update(
                {
                    "not_answering": True,
                    "pid": busy["pid"],
                    "port": busy["port"],
                    "message": "The Axcess this skill started is running but did not answer "
                    "within %d seconds. It may still be starting. Wait a moment and run status "
                    "again." % HEALTH_WAIT_S,
                }
            )
    return emit(payload)


def _wait_until_ended(pid: int, port: int, started: object, seconds: float) -> bool:
    """True once the launched server has ended, waiting up to ``seconds``."""
    deadline = time.time() + seconds
    while _is_our_server(pid, port, started):
        if time.time() >= deadline:
            return False
        time.sleep(0.3)
    return True


def _end_at_once(pid: int) -> None:
    """End the server and the processes it started, without waiting for it (SIGKILL).

    ``start`` launches the server in a session of its own, so it leads its
    own process group: a browser or Alfa process it started ends with it
    rather than running on. Any other process gets the signal alone.
    """
    with contextlib.suppress(ProcessLookupError, PermissionError):
        if os.getpgid(pid) == pid:
            os.killpg(pid, signal.SIGKILL)
        else:
            os.kill(pid, signal.SIGKILL)


def cmd_stop(args: argparse.Namespace) -> int:
    home = home_from(args.home)
    instance = load_instance(home)
    if instance is None:
        instance = _recorded_server(home)
        if instance is None:
            _forget_instance_record(home)
            return emit({"ok": True, "running": False, "message": "Axcess was not running."})
        # This skill's server, but it does not answer, so nobody can say what
        # stopping it would end. Its record is kept either way.
        if not args.force:
            raise Stop(
                EXIT_REFUSED,
                "The Axcess this skill started is running but did not answer, so this skill "
                "cannot tell whether a scan is running or a sign-in is waiting. It was not "
                "stopped. Wait a moment and run status, or ask the person, then run stop "
                "again with --force.",
                pid=instance["pid"],
                port=instance["port"],
                not_answering=True,
            )
    elif not args.force:
        # Only an ordinary stop asks what would be lost. With --force the
        # person has agreed to end it whatever runs, and a server that answers
        # /health but not these questions (a timeout, a dropped connection)
        # could otherwise never be stopped. A question with no answer counts
        # as not knowing.
        try:
            busy = activity(instance["port"])
        except Stop:
            busy = {"activity_known": False}
        if not busy["activity_known"]:
            raise Stop(
                EXIT_REFUSED,
                "Axcess did not say clearly whether a scan is running or a sign-in is "
                "waiting, so it was not stopped: stopping now could end one. Ask the person, "
                "then run stop again with --force.",
                **busy,
            )
        if busy["running_reports"] or busy["sign_in_waiting"] or busy["google_sign_in_waiting"]:
            raise Stop(
                EXIT_REFUSED,
                "A scan is running or a sign-in is waiting. Stopping Axcess now would end it. "
                "Ask the person, then run stop again with --force.",
                **busy,
            )
    pid, port, started = instance["pid"], instance["port"], instance.get("process_started")
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGTERM)
    ended_at_once = False
    if not _wait_until_ended(pid, port, started, STOP_WAIT_S):
        if not args.force:
            raise Stop(
                EXIT_FAILED,
                "Axcess did not stop within %d seconds. Ask the person, then run stop again "
                "with --force: it ends Axcess at once." % STOP_WAIT_S,
                pid=pid,
            )
        # The person agreed to stop it whatever it is doing. A server that
        # ignores the request to stop is ended at once, with what it started.
        _end_at_once(pid)
        ended_at_once = True
        if not _wait_until_ended(pid, port, started, KILL_WAIT_S):
            raise Stop(EXIT_FAILED, "Axcess did not stop, even when ended at once.", pid=pid)
    _forget_instance_record(home)
    return emit(
        {
            "ok": True,
            "running": False,
            "ended_at_once": ended_at_once,
            "message": (
                "Axcess did not stop within %d seconds, so it was ended at once. " % STOP_WAIT_S
                if ended_at_once
                else ""
            )
            + "Axcess has stopped. Reports stay in %s." % home.data,
        }
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="The local Axcess instance the axcess-scan skill drives."
    )
    parser.add_argument(
        "--home", help="Folder for the instance (default: ~/.axcess, or AXCESS_HOME)."
    )
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser(
        "check", help="Say what this computer has and what an install would do."
    ).set_defaults(run=cmd_check)

    install = commands.add_parser("install", help="Download and build Axcess. Needs --agree.")
    install.add_argument(
        "--agree", action="store_true", help="The person agreed to the listed downloads."
    )
    install.add_argument("--commit", help="A full commit id to install instead of the pinned one.")
    install.add_argument(
        "--source", help="Use this existing Axcess checkout instead of downloading."
    )
    install.add_argument(
        "--with-alfa", action="store_true", help="Also install the second rule check tool."
    )
    install.set_defaults(run=cmd_install)

    start = commands.add_parser("start", help="Start Axcess on this computer only.")
    start.add_argument(
        "--port",
        type=int,
        help="First port to try, from %d to %d (default: %d)."
        % (LOWEST_PORT, HIGHEST_PORT, DEFAULT_PORT),
    )
    start.set_defaults(run=cmd_start)

    commands.add_parser("status", help="Say whether Axcess is installed and running.").set_defaults(
        run=cmd_status
    )

    stop = commands.add_parser("stop", help="Stop the Axcess this skill started.")
    stop.add_argument(
        "--force",
        action="store_true",
        help="Stop even if a scan runs or a sign-in waits. If Axcess does not stop within "
        "%d seconds, end it at once." % STOP_WAIT_S,
    )
    stop.set_defaults(run=cmd_stop)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.run(args))
    except Stop as stop:
        return emit(stop.payload, stop.code)


if __name__ == "__main__":
    sys.exit(main())
