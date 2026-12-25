"""The commands our guides tell people to run exist.

``audit crawl``, ``audit export`` and ``audit status`` were removed on
2026-12-10, and three guides went on naming them. Only a command written as code
is read (`` `axcess scan start` ``, or a line of a code block), never prose.
"""

from __future__ import annotations

import re
from pathlib import Path

import typer

from audit import cli
from audit.actions import command

ROOT = Path(__file__).resolve().parents[2]

PROGRAMS = {
    "audit": typer.main.get_command(cli.app),
    "axcess": typer.main.get_command(command.app),
}

#: Records and plans, which keep the names they were written with, and the
#: commands each one names that do not exist.
RECORDS = {
    "docs/fix-brief-manual-check/README.md": {"audit crawl"},
    "docs/glossary.md": {"audit export"},
    "docs/internal/axe-core-comparison.md": {"audit crawl"},
    "docs/internal/command-line-and-agents-plan.md": {
        "audit crawl",
        "audit export",
        "audit link",
        "audit status",
    },
    "docs/internal/document-check.md": {"audit crawl"},
    # Says that these are gone.
    "docs/internal/release-notes/0.2.15.md": {
        "audit crawl",
        "audit export",
        "audit status",
        "audit synthesize",
    },
    "docs/internal/system-design-and-coverage-gap.md": {"audit diff", "audit ollama-serve"},
}

_COMMAND = r"(?:\$ )?(?:uv run )?(audit|axcess)((?: [a-z][a-z-]*)+)"
_IN_A_LINE = re.compile("`" + _COMMAND)
_IN_A_BLOCK = re.compile(r"^\s*" + _COMMAND)


def _missing_commands(text: str) -> list[str]:
    """The commands ``text`` writes as code that neither program has."""
    missing = []
    in_a_block = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_a_block = not in_a_block
            continue
        for program, words in (_IN_A_BLOCK if in_a_block else _IN_A_LINE).findall(line):
            at: object = PROGRAMS[program]
            name = program
            for word in words.split():
                commands = getattr(at, "commands", None)
                if commands is None:
                    break  # The rest are the command's own arguments.
                name += f" {word}"
                if word not in commands:
                    missing.append(name)
                    break
                at = commands[word]
    return missing


def test_every_command_in_the_guides_exists() -> None:
    guides = [ROOT / name for name in ("README.md", "AGENTS.md", "CONTRIBUTING.md")]
    guides += [ROOT / "DETECTION_EFFICACY.md", *sorted((ROOT / "docs").rglob("*.md"))]
    missing = {}
    for guide in guides:
        page = guide.relative_to(ROOT).as_posix()
        found = set(_missing_commands(guide.read_text(encoding="utf-8")))
        if left := found - RECORDS.get(page, set()):
            missing[page] = sorted(left)
    assert missing == {}, (
        "name a command that exists (`uv run axcess --help`), or, if the page is a record "
        "or a plan, add it to RECORDS"
    )


def test_a_removed_command_is_found_in_code_and_not_in_prose() -> None:
    page = """An audit crawl is prose, and so is an
audit export. `audit serve --port 8765` and `axcess scan check-address example.edu` exist.

Run `uv run audit crawl https://example.edu/`, or:

   ```bash
   $ uv run axcess scan begin https://example.edu/
   ```
"""
    assert _missing_commands(page) == ["audit crawl", "axcess scan begin"]
