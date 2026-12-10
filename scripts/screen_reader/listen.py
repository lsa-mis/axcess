"""Run the Orca screen reader on Axcess in a hidden desktop, and write down what it says.

Why and how it is used: docs/internal/screen-reader-pass-plan.md.

    uv run python scripts/screen_reader/listen.py start      # stays running; stop with Ctrl+C
    uv run python scripts/screen_reader/listen.py start electron:reports   # the desktop window
    uv run python scripts/screen_reader/listen.py play NAME < steps.txt
    uv run python scripts/screen_reader/listen.py stop

``start`` opens a display nobody sees (Xvfb) on a message bus of its own, with
a home folder of its own, and runs Orca, a silent speech engine, Chromium and
Axcess on made-up data (``made_up_app.py``) inside it. It never touches the
person's own desktop, Orca or ``data/audit.db``.

``start electron:SET`` opens the desktop app's own window (Electron, run from
``desktop/``) in place of Chromium. It is given a copy of the made-up SET as
its data folder, with the AI choice already made (AI off), and starts its own
server, from this project's Python, not through ``uv``, which could download.
Links it would open in the person's browser go to a stub that does nothing.
``data`` cannot change its set: start it again instead.

``play`` sends steps, one a line, and writes ``build/screen_reader/NAME/``:
``record.md`` (each key, Orca's words, what has focus, the screenshot) and the
screenshots. The steps:

    data NAME          restart Axcess on another made-up data set
    open /app/scans    go to an address (file:///… for a plain page to compare with)
    key Tab [x5]       press a key (``xdotool`` names: shift+Tab, KP_Add, alt+shift+Down)
    tab-to TEXT        press Tab until the focused control's name starts with TEXT
    back-to TEXT       the same with Shift+Tab
    type TEXT          type text
    look               screenshots of the whole page, one screen at a time
    tour               read the page, then by heading, landmark, form field, and Tab
    table [N]          the Nth table: across the header, first and last row, down a column
    controls           list every control from Chromium's accessibility tree
    wait SECONDS       record what is said while nothing is pressed
    watch SECONDS      the same, and list what on the page changed meanwhile
    size 320x800       resize the window
    api METHOD /path [JSON]          change the made-up data through the server
    answer GLOB STATUS [JSON]        answer matching requests here (``hang``: never)
    change GLOB 'PATH=JSON' …        let the server answer, with these fields changed
                                     (progress.stage="preparing_report", 0.can_continue=true)
    answers-off        stop answering here
    hush               print no words from here on (they are still recorded), for looking first

Only ``key``, ``tab-to``, ``back-to``, ``type``, ``tour`` and ``table`` are
what a person does, and all of them are real key presses.

``look`` and ``tour`` print no words and no control names: the person, or
agent, who compares must write down what the screenshots show first.
"""

from __future__ import annotations

import contextlib
import functools
import html
import json
import operator
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "build" / "screen_reader"
DESKTOP = OUT / "desktop"
SOCKET_NOTE = OUT / "desktop.json"
#: Every process of the hidden desktop carries this, so stopping it can end
#: exactly those and never the person's own Orca or message bus.
MARK = "AXCESS_HIDDEN_DESKTOP"
WINDOW = (1280, 900)

#: What Orca sent to the speech engine. Its ``SPEECH OUTPUT`` lines leave out
#: the phrases of "read everything".
_SPOKEN = re.compile(
    r"SPEECH DISPATCHER: Speaking '(?:<speak>(.*?)</speak>'|([^\n]*)' as (?:char|key)\n)", re.S
)
_CONTROL_ROLES = {
    "button", "checkbox", "combobox", "DisclosureTriangle", "link", "listbox", "menuitem",
    "menuitemcheckbox", "menuitemradio", "option", "radio", "searchbox", "slider", "spinbutton",
    "switch", "tab", "textbox", "treeitem",
}  # fmt: skip
_STATES = (
    "checked", "pressed", "expanded", "selected", "disabled", "invalid", "required", "hasPopup",
    "readonly", "level", "modal",
)  # fmt: skip


# --- The hidden desktop ----------------------------------------------------


def start(data: str) -> None:
    """Replace this process with the desktop, on a message bus of its own."""
    if SOCKET_NOTE.exists():
        raise SystemExit("A hidden desktop is already running. Stop it first.")
    shutil.rmtree(DESKTOP, ignore_errors=True)
    config = DESKTOP / "config"
    (config / "speech-dispatcher").mkdir(parents=True)
    (DESKTOP / "home").mkdir()
    engine = DESKTOP / "silent-engine"
    engine.write_text(f"#!/bin/sh\nexec {sys.executable} {Path(__file__).resolve()} _engine\n")
    engine.chmod(0o755)
    (config / "speech-dispatcher" / "speechd.conf").write_text(
        f'LogLevel 1\nAddModule "silent" "{engine}" ""\nDefaultModule silent\n'
    )
    # Short: the path of a Unix socket may be at most about 100 characters.
    runtime = tempfile.mkdtemp(prefix="axsr")
    browsers = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or str(
        Path.home() / ".cache" / "ms-playwright"
    )
    keep = ("PATH", "LANG", "LC_ALL", "TERM", "VIRTUAL_ENV", "USER", "LOGNAME")
    env = {name: os.environ[name] for name in keep if name in os.environ} | {
        MARK: runtime,
        "HOME": str(DESKTOP / "home"),
        "XDG_CONFIG_HOME": str(config),
        "XDG_CACHE_HOME": str(DESKTOP / "cache"),
        "XDG_DATA_HOME": str(DESKTOP / "share"),
        "XDG_RUNTIME_DIR": runtime,
        "XDG_SESSION_TYPE": "x11",
        "XDG_CURRENT_DESKTOP": "openbox",
        "GDK_BACKEND": "x11",
        "GSETTINGS_BACKEND": "keyfile",
        "PLAYWRIGHT_BROWSERS_PATH": browsers,
        "PYTHONUNBUFFERED": "1",
    }
    inside = [sys.executable, str(Path(__file__).resolve()), "_inside", data]
    os.execvpe("dbus-run-session", ["dbus-run-session", "--", *inside], env)  # noqa: S606


def silent_engine() -> None:
    """A Speech Dispatcher module that says nothing and is done at once.

    Orca's "read everything" goes on only when the engine reports each phrase
    as finished. The stock modules do not do: ``sd_dummy`` plays a recording,
    and ``sd_generic`` with an empty command reports no end.
    """

    def say(*lines: str) -> None:
        print(*lines, sep="\n", flush=True)

    def take() -> None:
        while (line := sys.stdin.readline()) and line.strip() != ".":
            pass

    for line in sys.stdin:
        match line.split() or [""]:
            case ["INIT"]:
                say("299-Silent", "299 OK LOADED SUCCESSFULLY")
            case ["AUDIO" | "LOGLEVEL" | "SET" as what]:
                say("207 OK RECEIVING SETTINGS" if what != "SET" else "203 OK RECEIVING SETTINGS")
                take()
                done = {"AUDIO": "AUDIO INITIALIZED", "LOGLEVEL": "LOGLEVEL SET"}
                say(f"203 OK {done.get(what, 'SETTINGS RECEIVED')}")
            case ["LIST", "VOICES"]:
                say("200-Silent\ten\tnone", "200 OK VOICE LIST SENT")
            case ["SPEAK" | "CHAR" | "KEY" | "SOUND_ICON"]:
                say("202 OK RECEIVING MESSAGE")
                take()
                say("200 OK SPEAKING", "701 BEGIN", "702 END")
            case ["QUIT"]:
                say("210 OK QUIT")
                return
            case ["STOP" | "PAUSE"]:
                pass
            case _:
                say("300 ERR UNKNOWN COMMAND")


def _end_desktop() -> None:
    """End every process that carries this desktop's mark, and nothing else."""
    mine = f"{MARK}={os.environ[MARK]}".encode()
    for wanted in (signal.SIGTERM, signal.SIGKILL):
        for process in Path("/proc").glob("[0-9]*"):
            with contextlib.suppress(OSError):
                if int(process.name) != os.getpid() and mine in (
                    process / "environ"
                ).read_bytes().split(b"\0"):
                    os.kill(int(process.name), wanted)
        time.sleep(1)
    shutil.rmtree(os.environ[MARK], ignore_errors=True)
    SOCKET_NOTE.unlink(missing_ok=True)


def _program(name: str, *command: str, **options: Any) -> subprocess.Popen[bytes]:
    log = (DESKTOP / f"{name}.log").open("ab")
    return subprocess.Popen([*command], stdout=log, stderr=log, **options)


def inside(data: str) -> None:
    """Run the desktop's programs, then answer ``play`` until stopped."""
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        read_end, write_end = os.pipe()
        size = f"{WINDOW[0]}x{WINDOW[1]}x24"
        _program(
            "xvfb", "Xvfb", "-displayfd", str(write_end), "-screen", "0", size,
            "-nolisten", "tcp", pass_fds=(write_end,),
        )  # fmt: skip
        os.environ["DISPLAY"] = ":" + os.read(read_end, 16).decode().strip()
        _program("openbox", "openbox")
        for schema, key, value in (
            ("org.gnome.desktop.interface", "toolkit-accessibility", "true"),
            # Orca's own settings stay as they come, except that it does not
            # name each key pressed: the record already has the key.
            (
                "org.gnome.Orca.TypingEcho:/org/gnome/orca/default/typing-echo/",
                "key-echo",
                "false",
            ),
        ):
            subprocess.run(["gsettings", "set", schema, key, value], check=True)
        # Never --replace: that ends every other Orca of this user, and so the
        # person's own. Theirs may end this one; play() then says so.
        orca = _program("orca", "orca", "--debug", f"--debug-file={DESKTOP / 'orca-debug.log'}")
        Desktop(data, orca).serve()
    finally:
        _end_desktop()


# --- Playing steps ---------------------------------------------------------


class Desktop:
    def __init__(self, data: str, orca: subprocess.Popen[bytes]) -> None:
        self.electron = data.startswith("electron:")
        data = data.removeprefix("electron:")
        self.orca = orca
        self.app: subprocess.Popen[bytes] | None = None
        self.address = ""
        self.heard_to = 0
        self.reading = True
        self.folder = OUT
        self.lines: list[str] = []
        self.shots = 0
        self.start_app(data)

    # The app under test.

    def start_app(self, data: str) -> None:
        if self.app:
            self.app.terminate()
            self.app.wait(20)
        ready = DESKTOP / "app.json"
        ready.unlink(missing_ok=True)
        script = Path(__file__).with_name("made_up_app.py")
        self.app = _program("app", sys.executable, str(script), data, str(DESKTOP / "data"))
        until = time.monotonic() + 600
        while not ready.exists():
            if self.app.poll() is not None or time.monotonic() > until:
                raise RuntimeError(f"Axcess did not start; see {DESKTOP / 'app.log'}")
            time.sleep(0.2)
        self.link = json.loads(ready.read_text())["link"]
        self.address = self.link.split("/open")[0]

    def serve(self) -> None:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            if self.electron:
                self.page, context = self.open_electron(playwright)
                self._served(context)
                return
            context = playwright.chromium.launch_persistent_context(
                str(DESKTOP / "chromium"),
                headless=False,
                no_viewport=True,
                ignore_default_args=["--enable-automation"],
                args=[
                    f"--app={self.link}",
                    f"--window-size={WINDOW[0]},{WINDOW[1]}",
                    "--window-position=0,0",
                    "--force-renderer-accessibility",
                    # A key pressed on a link to the web must not reach it.
                    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1",
                ],
            )
            self.page = context.pages[0]
            self._served(context)

    def _served(self, context: Any) -> None:
        """Listen to the page in the window, and answer ``play`` until stopped."""
        self.page.wait_for_load_state()
        self.cdp = context.new_cdp_session(self.page)
        self.cdp.send("Accessibility.enable")
        # A browser's own question ("Delete this report?") stays open until
        # a key answers it. Playwright closes it at once unless listened to.
        self.asking = False
        self.page.on("dialog", lambda _dialog: None)
        self.cdp.send("Page.enable")
        self.cdp.on("Page.javascriptDialogOpening", lambda _event: self._asked(True))
        self.cdp.on("Page.javascriptDialogClosed", lambda _event: self._asked(False))
        self.settle(1.5, 15)
        listener = socket.socket(socket.AF_UNIX)
        address = f"{os.environ[MARK]}/play"
        listener.bind(address)
        listener.listen()
        SOCKET_NOTE.write_text(json.dumps({"socket": address, "pid": os.getpid()}))
        print("Ready.", flush=True)
        while True:
            connection, _ = listener.accept()
            with connection, connection.makefile("rw") as stream:
                request = json.loads(stream.readline())
                with contextlib.suppress(BrokenPipeError):
                    self.play(request["name"], request["steps"], stream)

    def open_electron(self, playwright: Any) -> tuple[Any, Any]:
        """The desktop app's window, on a copy of the made-up data, joined over CDP."""
        if self.app:
            # Its own server starts on the same data; this one is not needed.
            self.app.terminate()
            self.app.wait(20)
        # Electron's place for the app's data, from package.json's productName.
        data = Path(os.environ["XDG_CONFIG_HOME"]) / "Axcess" / "data"
        shutil.rmtree(data, ignore_errors=True)
        shutil.copytree(
            DESKTOP / "data", data, ignore=shutil.ignore_patterns("server.json", "logs")
        )
        # The made-up app runs each migration's SQL itself, so the copy has
        # every table but no record of the migrations (yoyo's own tables).
        # The desktop backend applies migrations as it starts and stopped at
        # "table scans already exists". Record them as applied in the copy.
        from yoyo import get_backend, read_migrations

        backend = get_backend(f"sqlite:///{(data / 'audit.db').as_posix()}")
        with backend.lock():
            backend.mark_migrations(
                backend.to_apply(read_migrations(str(ROOT / "src" / "audit" / "db" / "migrations")))
            )
        backend.connection.close()
        (data / "ai").mkdir(exist_ok=True)
        (data / "ai" / "preferences.json").write_text(
            '{"enabled": false, "choice_recorded": true, "gpu_only": false}'
        )
        stubs = DESKTOP / "stubs"
        stubs.mkdir(exist_ok=True)
        # main.cjs runs "$AXCESS_UV_EXECUTABLE run python -m audit.desktop_server …".
        python = stubs / "uv"
        python.write_text(f'#!/bin/sh\nshift 2\nexec {sys.executable} "$@"\n')
        for name in ("xdg-open", "gio", "gvfs-open"):
            (stubs / name).write_text("#!/bin/sh\nexit 0\n")
        for stub in stubs.iterdir():
            stub.chmod(0o755)
        port = 9333
        electron = ROOT / "desktop" / "node_modules" / "electron" / "dist" / "electron"
        self.app = _program(
            "electron",
            str(electron),
            str(ROOT / "desktop"),
            f"--remote-debugging-port={port}",
            "--force-renderer-accessibility",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1",
            env={
                **os.environ,
                "PATH": f"{stubs}:{os.environ['PATH']}",
                "AXCESS_UV_EXECUTABLE": str(python),
                "AXCESS_DISABLE_UPDATE_CHECK": "1",
                "UV_OFFLINE": "1",
            },
        )
        until = time.monotonic() + 300
        while True:
            if self.app.poll() is not None or time.monotonic() > until:
                raise RuntimeError(f"The desktop app did not start; see {DESKTOP / 'electron.log'}")
            with contextlib.suppress(Exception):
                browser = playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
                for context in browser.contexts:
                    for page in context.pages:
                        if page.url.startswith("http://127.0.0.1") and "/app/" in page.url:
                            page.wait_for_load_state()
                            self.address = page.url.split("/app/")[0]
                            self.link = page.url
                            return page, context
                browser.close()
            time.sleep(1)

    def play(self, name: str, steps: list[str], stream: Any) -> None:
        self.folder = OUT / name
        shutil.rmtree(self.folder, ignore_errors=True)
        self.folder.mkdir(parents=True)
        self.lines, self.shots = [f"# {name}\n"], 0
        self.heard()
        try:
            hushed = False
            for step in steps:
                word, _, rest = step.partition(" ")
                if word == "hush":
                    hushed = True
                    continue
                self.lines.append(f"\n## {step}\n")
                print(f"> {step}", file=stream, flush=True)
                shown = getattr(self, "do_" + word.replace("-", "_"))(rest.strip())
                # Without this, its silence is written down as ours.
                if self.orca.poll() is not None:
                    raise RuntimeError(
                        "Orca has ended, so this step may not have been heard. It ends, or does "
                        "not start, when the person's own Orca is switched on"
                    )
                if shown and not (hushed and word not in ("look", "tour", "table", "controls")):
                    print(shown, file=stream, flush=True)
        except Exception as error:
            self.lines.append(f"Stopped: {error}")
            print(f"Stopped: {type(error).__name__}: {error}", file=stream, flush=True)
        (self.folder / "record.md").write_text("\n".join(self.lines) + "\n")

    def _asked(self, open_now: bool) -> None:
        self.asking = open_now

    # What Orca said, what has focus, and what the screen shows.

    def heard(self) -> list[str]:
        """Orca's words since the last call, as it sent them to the speech engine."""
        log = DESKTOP / "orca-debug.log"
        if not log.exists():
            return []
        with log.open("rb") as file:
            file.seek(self.heard_to)
            new = file.read()
        new = new[: new.rfind(b"\n") + 1]
        self.heard_to += len(new)
        said = [
            " ".join(html.unescape(re.sub(r"<[^>]+>", "", phrase or single)).split())
            for phrase, single in _SPOKEN.findall(new.decode("utf-8", "replace"))
        ]
        for phrase in said:
            if phrase in ("Browse mode", "Focus mode"):
                self.reading = phrase == "Browse mode"
        return said

    def settle(self, quiet: float = 0.35, longest: float = 8) -> None:
        """Wait until Orca has done nothing for ``quiet`` seconds."""
        log, at, since = DESKTOP / "orca-debug.log", self.heard_to, time.monotonic()
        until = since + longest
        while time.monotonic() < until and time.monotonic() - since < quiet:
            if log.exists():
                with log.open("rb") as file:
                    file.seek(at)
                    new = file.read()
                at += len(new)
                # Orca clears its caches every two seconds, whatever happens.
                if any(b"AXCacheManager" not in line for line in new.splitlines()):
                    since = time.monotonic()
            self.page.wait_for_timeout(40)

    def focus(self) -> dict[str, Any]:
        """The focused element, as Chromium tells a screen reader about it."""
        if self.asking:
            return {"id": "question", "name": "", "text": "the browser's own question window"}
        found = self.cdp.send(
            "Runtime.evaluate",
            {"expression": _FOCUSED, "objectGroup": "focus"},
        )["result"]
        if "objectId" not in found:
            return {"id": None, "text": "nothing"}
        node = {"objectId": found["objectId"]}
        tree = self.cdp.send("Accessibility.getPartialAXTree", {**node, "fetchRelatives": False})[
            "nodes"
        ]
        here = self.cdp.send("DOM.describeNode", node)["node"]["backendNodeId"]
        if not tree or found.get("className") == "HTMLBodyElement":
            return {"id": here, "name": "", "text": "the page itself (nothing focused)"}
        return {"id": here, **_described(tree[0])}

    def shot(self) -> str:
        self.shots += 1
        name = f"{self.shots:03}.png"
        if self.asking:
            # The page cannot answer while the question is open: take the screen.
            subprocess.run(["import", "-window", "root", str(self.folder / name)], check=True)
            return name
        self.page.screenshot(path=self.folder / name)
        return name

    def note(self, did: str, picture: bool = True) -> tuple[list[str], dict[str, Any]]:
        said, focus = self.heard(), self.focus()
        words = " | ".join(said) if said else "(nothing)"
        shot = f" `{self.shot()}`" if picture else ""
        self.lines.append(f"- **{did}**: {words}\n  - focus: {focus['text']}{shot}")
        return said, focus

    def press(self, key: str, picture: bool = True, quiet: float = 0.35) -> Any:
        subprocess.run(["xdotool", "key", "--clearmodifiers", key], check=True)
        self.settle(quiet)
        return self.note(key, picture)

    def to_top(self) -> None:
        """The top of the page, with Orca's reading keys working.

        On a menu, a text box or a button that opens something, Orca goes to
        "Focus mode", where the page gets every key. Insert+A goes back.
        """
        if not self.reading:
            self.press("Insert+a", picture=False)
        self.press("ctrl+Home", picture=False)

    # Steps. Each returns what ``play`` prints.

    def do_data(self, name: str) -> None:
        if self.electron:
            raise RuntimeError("The desktop window keeps its data: start it again with another set")
        if not self.reading:
            self.press("Insert+a", picture=False)
        self.start_app(name)
        self.page.goto(self.link)
        self.settle(1)
        self.note(f"data {name}")

    def do_open(self, path: str) -> None:
        if not self.reading:
            self.press("Insert+a", picture=False)
        # By way of an empty page, so that Orca starts at the top and not where
        # it was on the page before.
        self.page.goto("about:blank")
        self.settle()
        self.heard()
        self.page.goto(path if "://" in path.split("?")[0] else self.address + path)
        self.settle(1.2, 60)
        self.note(f"open {path}")
        self.lines.append(f"  - window title: {self.page.title()}")
        if self.electron:
            # In the desktop window Orca read the whole page as it opened, while
            # the app was still filling it, and then said nothing for most keys
            # (step 7, d-after-long-issues: 200 of 228 Tabs). A plain page did
            # not (d-plain). Stop that reading before the next key.
            self.settle(3)
            self.press("Control_L", picture=False)
            self.heard()

    def do_key(self, rest: str) -> str:
        key, _, times = rest.partition(" x")
        return "\n".join(
            f"  {key}: {' | '.join(said) or '(nothing)'}   [focus: {focus['text']}]"
            for said, focus in (self.press(key) for _ in range(int(times or 1)))
        )

    def do_focusmode(self, _rest: str) -> str:
        """Orca's focus mode, where arrow keys reach the page. Tab onto a
        radio button leaves Orca in browse mode, where Right and Left move by
        letter ("m", "a") and change nothing (round 4, Settings)."""
        if not self.reading:
            return "  (already in focus mode)"
        said, _focus = self.press("Insert+a", picture=False)
        return "  " + (" | ".join(said) or "(nothing)")

    def _tab_until(self, key: str, text: str) -> str:
        passed: set[Any] = set()
        for count in range(1, 200):
            said, focus = self.press(key, picture=False)
            if focus.get("name", "").strip().startswith(text):
                self.lines.append(f"  - screenshot: `{self.shot()}`")
                return f"  after {count}: {' | '.join(said) or '(nothing)'}   [{focus['text']}]"
            # Round the page once. The next step goes on from here, and the
            # next "open" puts it right: one wrong name must not cost the
            # whole recording.
            if focus["id"] in passed:
                break
            passed.add(focus["id"])
        self.lines.append(f"- NEVER REACHED: {text}")
        return f"  NEVER REACHED with {key}: {text}"

    def do_tab_to(self, text: str) -> str:
        return self._tab_until("Tab", text)

    def do_back_to(self, text: str) -> str:
        return self._tab_until("shift+Tab", text)

    def do_type(self, text: str) -> str:
        subprocess.run(["xdotool", "type", "--delay", "40", text], check=True)
        self.settle(0.8)
        return "  " + (" | ".join(self.note(f"type {text}")[0]) or "(nothing)")

    def do_wait(self, seconds: str) -> str:
        self.page.wait_for_timeout(float(seconds) * 1000)
        return "  " + (" | ".join(self.note(f"wait {seconds}s")[0]) or "(nothing)")

    def do_watch(self, seconds: str) -> str:
        """What changes on the page while nothing is pressed: a change can
        stop Orca's "read everything"."""
        self.page.evaluate(_WATCH)
        self.page.wait_for_timeout(float(seconds) * 1000)
        changed = self.page.evaluate("window.__changes.splice(0)")
        said = self.note(f"watch {seconds}s")[0]
        self.lines += [f"  - changed: {change}" for change in changed[:40]]
        return f"  {' | '.join(said) or '(nothing)'}; {len(changed)} changes"

    def do_size(self, size: str) -> None:
        width, height = size.split("x")
        bounds = {"windowState": "normal", "width": int(width), "height": int(height)}
        try:
            window = self.cdp.send("Browser.getWindowForTarget")["windowId"]
            self.cdp.send("Browser.setWindowBounds", {"windowId": window, "bounds": bounds})
        except Exception:
            # Electron's page session has no Browser domain: size the window
            # itself, in the hidden display, as a person would.
            subprocess.run(
                [
                    "xdotool",
                    "search",
                    "--onlyvisible",
                    "--class",
                    "electron|axcess",
                    "windowsize",
                    "%@",
                    width,
                    height,
                ],
                check=False,
                capture_output=True,
            )
        self.settle(1)
        real = self.page.evaluate("[innerWidth, innerHeight]")
        self.note(f"size {size} (the page is {real[0]} by {real[1]})")

    def do_api(self, rest: str) -> str:
        method, path, *body = rest.split(" ", 2)
        answer = self.page.request.fetch(
            self.address + path,
            method=method,
            headers={"origin": self.address, "content-type": "application/json"},
            data=body[0] if body else None,
        )
        self.lines.append(f"- {answer.status}")
        return f"  {answer.status} {answer.text()[:600]}"

    def do_answer(self, rest: str) -> None:
        # "answer DELETE **/api/scans/6 500": one method only, so the page
        # still loads and only the deletion fails.
        method = None
        if rest.split(" ", 1)[0].isupper():
            method, rest = rest.split(" ", 1)
        glob, status, *body = rest.split(" ", 2)

        def handle(route: Any) -> None:
            if method and route.request.method != method:
                route.fallback()
                return
            if status != "hang":
                route.fulfill(
                    status=int(status),
                    content_type="application/json",
                    body=body[0] if body else '{"detail": "Made-up failure."}',
                )

        self.page.route(glob, handle)

    def do_change(self, rest: str) -> None:
        glob, *changes = shlex.split(rest)

        def handle(route: Any) -> None:
            answer = route.fetch()
            body = answer.json()
            for change in changes:
                path, _, value = change.partition("=")
                *above, last = [int(p) if p.isdigit() else p for p in path.split(".")]
                # A field that is not there (a scan that has ended has no
                # "progress") is left as it is.
                with contextlib.suppress(KeyError, IndexError, TypeError):
                    functools.reduce(operator.getitem, above, body)[last] = json.loads(value)
            route.fulfill(response=answer, json=body)

        self.page.route(glob, handle)

    def do_answers_off(self, _rest: str) -> None:
        self.page.unroute_all(behavior="ignoreErrors")

    def do_look(self, _rest: str) -> str:
        """The whole page, one screen at a time, without moving focus."""
        here = self.page.evaluate("scrollY")
        self.page.evaluate("scrollTo(0, 0)")
        names = []
        while True:
            self.page.wait_for_timeout(250)
            names.append(self.shot())
            before = self.page.evaluate("scrollY")
            self.page.evaluate("scrollBy(0, innerHeight - 120)")
            self.page.wait_for_timeout(50)
            if self.page.evaluate("scrollY") == before:
                break
        self.page.evaluate(f"scrollTo(0, {here})")
        self.settle()
        self.heard()
        self.lines.append("- " + " ".join(f"`{name}`" for name in names))
        return f"  {self.folder}: {' '.join(names)}"

    def do_controls(self, _rest: str) -> str:
        controls = self.controls()
        self.lines += [f"- {control['text']}" for control in controls]
        return f"  {len(controls)} controls"

    def controls(self) -> list[dict[str, Any]]:
        nodes = self.cdp.send("Accessibility.getFullAXTree")["nodes"]
        return [
            {"id": node.get("backendDOMNodeId"), **described}
            for node in nodes
            if not node.get("ignored")
            for described in (_described(node),)
            if described["role"] in _CONTROL_ROLES
            or (described["focusable"] and described["role"] not in ("RootWebArea", "option"))
        ]

    def _by_key(self, key: str, stop: Callable[[list[str]], bool], most: int = 120) -> list[str]:
        self.lines.append(f"\n### By {key}\n")
        self.to_top()
        all_said: list[str] = []
        for _ in range(most):
            said, _focus = self.press(key, picture=False)
            if stop(said):
                break
            all_said += said
        return all_said

    def do_tour(self, _rest: str) -> str:
        """Everything on the page, four ways, and what was shown but never said."""
        controls = self.controls()
        shown = self.page.evaluate(_VISIBLE_TEXT)

        self.lines.append("\n### Read from the top\n")
        self.to_top()
        subprocess.run(["xdotool", "key", "KP_Add"], check=True)
        self.settle(5, 300)
        read = self.heard()
        self.lines += [f"    {phrase}" for phrase in read]

        def wrapped(said: list[str]) -> bool:
            # Orca's own words for "there are none (left)". Not every phrase
            # that starts with "No": a switch's help does ("No page limit.").
            return not said or any(
                re.match(r"Wrapping to top|No more |No (headings|landmarks|form fields)", phrase)
                for phrase in said
            )

        for key in ("h", "m", "f"):
            self._by_key(key, wrapped)

        self.lines.append("\n### By Tab\n")
        self.to_top()
        self.page.evaluate("document.activeElement?.blur()")
        tabbed: dict[Any, list[str]] = {}
        for _ in range(250):
            said, focus = self.press("Tab")
            if focus["id"] in tabbed:
                break
            tabbed[focus["id"]] = said

        spoken = _plain(" ".join(read))
        self.lines.append(
            "\n### Controls\n\n| Control | By Tab | By reading |\n| --- | --- | --- |"
        )
        by_tab = by_reading = 0
        for control in controls:
            at_tab = control["id"] in tabbed
            at_read = bool(control["name"]) and _plain(control["name"]) in spoken
            by_tab, by_reading = by_tab + at_tab, by_reading + at_read
            words = " / ".join(tabbed.get(control["id"], [])) or "(nothing)"
            self.lines.append(
                f"| {control['text']} | {words if at_tab else 'not reached'} "
                f"| {'yes' if at_read else 'NO'} |"
            )
        silent = [text for text in shown if _plain(text) and _plain(text) not in spoken]
        self.lines.append("\n### Shown, and not in the words of the reading\n")
        self.lines += [f"- {text}" for text in silent] or ["- (nothing)"]
        return (
            f"  {len(controls)} controls: {by_tab} reached with Tab, {by_reading} read; "
            f"{len(shown)} pieces of text shown, {len(silent)} not read"
        )

    def do_table(self, rest: str) -> str:
        """Cell by cell: the header row, the first row, the last row, and one column."""
        self.to_top()
        for _ in range(int(rest or 1)):
            self.press("t", picture=False)
        total = 0
        edge = ("End of", "Beginning of", "Bottom of", "Top of", "Not in a table")

        def along(key: str, most: int = 60) -> None:
            nonlocal total
            for _ in range(most):
                said, _focus = self.press(key, picture=False)
                total += 1
                if not said or any(phrase.startswith(edge) for phrase in said):
                    return

        for title, go_first, key in (
            ("Header row", "alt+shift+Home", "alt+shift+Right"),
            ("First row", "alt+shift+Down", "alt+shift+Left"),
            ("Second column, down", "alt+shift+Right", "alt+shift+Down"),
        ):
            self.lines.append(f"\n### {title}\n")
            self.press(go_first, picture=False)
            along(key)
        self.lines.append("\n### Last cell\n")
        self.press("alt+shift+End", picture=False)
        along("alt+shift+Left")
        return f"  {total} cell moves"


def _described(node: dict[str, Any]) -> dict[str, Any]:
    role = node.get("role", {}).get("value", "")
    name = node.get("name", {}).get("value", "") or ""
    properties = {p["name"]: p["value"].get("value") for p in node.get("properties", [])}
    states = [
        f"{state}={properties[state]}"
        for state in _STATES
        if (state in properties and properties[state] not in (False, "false", None))
        or (state in ("expanded", "pressed", "checked") and state in properties)
    ]
    text = f"{role} “{name}”" + (f" ({', '.join(states)})" if states else "")
    if described := node.get("description", {}).get("value"):
        text += f", described as “{described}”"
    if value := node.get("value", {}).get("value"):
        text += f", value “{value}”"
    return {
        "role": role,
        "name": name,
        "text": text,
        "focusable": bool(properties.get("focusable")),
    }


def _plain(text: str) -> str:
    """Letters and digits only: punctuation and spaces differ between the two."""
    return re.sub(r"[\W_]+", "", text).lower()


_VISIBLE_TEXT = """() => {
  const found = [];
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const text = walk.currentNode.textContent.replace(/\\s+/g, " ").trim();
    const parent = walk.currentNode.parentElement;
    if (!text || parent.closest("script, style, noscript")) continue;
    if (!parent.checkVisibility({ visibilityProperty: true, opacityProperty: true })) continue;
    const range = document.createRange();
    range.selectNodeContents(walk.currentNode);
    const box = range.getBoundingClientRect();
    // Screen-reader-only text is a 1 px box.
    const holder = parent.getBoundingClientRect();
    if (box.width < 2 || box.height < 2 || holder.width <= 1 || holder.height <= 1) continue;
    found.push(text);
  }
  return found;
}"""


# The focused element, inside a frame of the app's own (a Compare panel) too.
# "document.activeElement" stops at the frame, so every control inside it was
# "Iframe", one place: a Tab search ended at the frame's second control, and
# the tour counted the controls behind it as not reached (round 4,
# 2026-12-09).
_FOCUSED = """(() => {
  let here = document.activeElement;
  while (here && here.tagName === "IFRAME" && here.contentDocument?.activeElement) {
    here = here.contentDocument.activeElement;
  }
  return here;
})()"""

_WATCH = """() => {
  window.__changes = [];
  const name = (node) => {
    const element = node.nodeType === 1 ? node : node.parentElement;
    if (!element) return "?";
    const id = element.id ? `#${element.id}` : "";
    const text = (element.textContent || "").trim().slice(0, 40);
    const kind = String(element.className).slice(0, 40);
    return `${element.tagName.toLowerCase()}${id}.${kind} “${text}”`;
  };
  new MutationObserver((records) => {
    for (const record of records) {
      const what = record.attributeName ? ` ${record.attributeName}` : "";
      window.__changes.push(`${record.type}${what}: ${name(record.target)}`);
    }
  }).observe(document, { subtree: true, childList: true, attributes: true, characterData: true });
}"""


def _steps() -> Iterator[str]:
    for line in sys.stdin:
        if line.strip() and not line.startswith("#"):
            yield line.strip()


def main() -> None:
    command, *rest = sys.argv[1:] or ["help"]
    if command == "start":
        start(rest[0] if rest else "reports")
    elif command == "_engine":
        silent_engine()
    elif command == "_inside":
        inside(rest[0])
    elif command in ("play", "stop"):
        if not SOCKET_NOTE.exists():
            raise SystemExit("No hidden desktop is running. Start it first.")
        note = json.loads(SOCKET_NOTE.read_text())
        if command == "stop":
            # Wait until it is gone, so that a start right after finds no
            # desktop, and clear the note of one that ended without doing so.
            for _ in range(60):
                try:
                    os.kill(note["pid"], signal.SIGTERM)
                except ProcessLookupError:
                    break
                time.sleep(0.5)
            SOCKET_NOTE.unlink(missing_ok=True)
            return
        with socket.socket(socket.AF_UNIX) as connection:
            connection.connect(note["socket"])
            with connection.makefile("rw") as stream:
                print(json.dumps({"name": rest[0], "steps": list(_steps())}), file=stream)
                stream.flush()
                for line in stream:
                    print(line, end="", flush=True)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
