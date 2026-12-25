"""The scripts Axcess runs in a page are Python strings, so Python reads them first."""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "audit"

#: What an ordinary Python string makes of ``\0`` to ``\7``, ``\a``, ``\b``,
#: ``\v`` and ``\f``, which a regular expression needs as they are written.
_SLIPS = {chr(code) for code in range(9)} | {"\v", "\f"}


def test_no_script_text_holds_a_control_character() -> None:
    r"""In an ordinary Python string, ``/\b(pause|stop)\b/`` holds a backspace
    character where the word boundary should be, and matches nothing. The motion
    check had that, so it never saw a video's own pause button (2026-12-24).
    Write ``\\b``, or make the string raw.

    Every text is read, not only what looks like a script: no other text needs
    one of these characters. The exception is the lone ``"\0"`` that separates
    two values in a key.
    """
    offenders = [
        f"{path.relative_to(SRC)}:{node.lineno + node.value.count(chr(10), 0, index)}"
        for path in sorted(SRC.rglob("*.py"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value != "\0"
        for index, char in enumerate(node.value)
        if char in _SLIPS
    ]
    assert offenders == []
