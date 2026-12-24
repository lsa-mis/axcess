"""Finished Markdown that a viewer shows as it was written."""

from __future__ import annotations

import re

#: A "<" that can open a tag, or what may hold one and stays as it is: a code
#: span, a character with a backslash before it, and an address in angle
#: brackets.
_TAG = re.compile(
    r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)|\\.|<https?://[^<>\s]*>|(?P<tag><)(?=[A-Za-z/!?])"
)
#: Where a cell of a table ends. A viewer looks for code in each cell by itself.
_CELL_END = re.compile(r"(?<!\\)\|")


def tags_as_text(markdown: str) -> str:
    """``markdown`` with each HTML tag outside code shown as text.

    No export writes a tag of its own. One in the text comes from a page ("Using
    <iframe>") or a rule ("a non-empty <title> element"), and a viewer that
    passes HTML through acts on it: a bare ``<title>`` hides all that follows.
    This runs once over the finished file, so no line of it can be forgotten.

    The exports write no block of code either, so a line of a page's text that
    looks like the start of one ends nothing here.
    """
    return "\n".join(
        "|".join(map(_line_as_text, _CELL_END.split(line)))
        if line.startswith("|")
        else _line_as_text(line)
        for line in markdown.split("\n")
    )


def _line_as_text(line: str) -> str:
    return _TAG.sub(lambda found: "\\<" if found["tag"] else found[0], line)
