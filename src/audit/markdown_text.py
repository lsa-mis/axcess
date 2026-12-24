"""Finished Markdown that a viewer shows as it was written."""

from __future__ import annotations

import re

#: A "<" that can open a tag, or what can hold one without harm: a code span, a
#: character with a backslash before it, and an address in angle brackets.
_TAG = re.compile(
    r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)|\\.|\]\(<[^<>]*>\)|<https?://[^<>\s]*>"
    r"|(?P<tag><)(?=[A-Za-z/!?])"
)


def tags_as_text(markdown: str) -> str:
    """``markdown`` with each HTML tag outside code shown as text.

    No export writes a tag of its own. One in the text comes from a page ("Using
    <iframe>") or a rule ("a non-empty <title> element"), and a viewer that
    passes HTML through acts on it: a bare ``<title>`` hides all that follows.
    This runs once over the finished file, so no line of it can be forgotten.
    """
    lines = markdown.split("\n")
    fence = ""
    for number, line in enumerate(lines):
        start = line.lstrip()[:3]
        if start in ("```", "~~~") and fence in ("", start):
            fence = "" if fence else start
        elif not fence and "<" in line:
            lines[number] = _TAG.sub(lambda found: "\\<" if found["tag"] else found[0], line)
    return "\n".join(lines)
