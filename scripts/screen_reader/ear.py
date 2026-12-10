"""Step 8 of the screen reader plan: a task done by ear alone.

    uv run python scripts/screen_reader/ear.py key Tab x3 / key Return / wait 2

Plays steps on the hidden desktop that ``listen.py start`` already runs, on
the page it is on, and prints only what Orca said for each step: no
screenshot, no focus, no control names, no page code. Steps are separated
by " / ". Only what a person does is allowed: ``key`` (an ``xdotool`` key
name, such as Tab, shift+Tab, Return, space, Down, h, Insert+a, KP_Add,
with " xN" to repeat), ``type TEXT``, and ``wait SECONDS``.

Every call is also written to ``build/screen_reader/ear.log``, so the
person who reads the helper's answer can see each key it pressed and what
it heard. Why: docs/internal/screen-reader-pass-plan.md, "Last check".
"""

from __future__ import annotations

import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOG = ROOT / "build" / "screen_reader" / "ear.log"
ALLOWED = ("key", "type", "wait")
_FOCUS = re.compile(r"\s+\[focus: .*\]$")


def main() -> None:
    steps = [step.strip() for step in " ".join(sys.argv[1:]).split(" / ") if step.strip()]
    if not steps:
        raise SystemExit(__doc__)
    for step in steps:
        word = step.split(" ", 1)[0]
        if word not in ALLOWED:
            raise SystemExit(f"Not allowed: {step!r}. Only key, type and wait.")
        if word == "wait" and not re.fullmatch(r"wait \d+(\.\d+)?", step):
            raise SystemExit(f"Not allowed: {step!r}. wait takes a number of seconds.")
    name = f"ear-{time.strftime('%H%M%S')}"
    run = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "screen_reader" / "listen.py"), "play", name],
        input="\n".join(steps) + "\n",
        capture_output=True,
        text=True,
        check=False,
    )
    lines = []
    for line in run.stdout.splitlines():
        if line.startswith("  - "):
            continue
        lines.append(_FOCUS.sub("", line))
    if run.returncode:
        lines.append("(The player failed. Tell the person who runs this.)")
    out = "\n".join(lines)
    with LOG.open("a") as log:
        log.write(f"\n# {name}\n{out}\n")
    print(out)


if __name__ == "__main__":
    main()
