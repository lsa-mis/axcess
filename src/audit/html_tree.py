"""Axcess's HTML parser: the one place that names the library and its engine.

Import :class:`HTMLParser` and :class:`Node` from here, never from selectolax.
The engine is Lexbor, which builds the tree a browser builds from the same
code. selectolax's older engine, Modest, is gone from its version 1.0. This
keeps the three things Axcess relied on that Lexbor leaves to its caller:

* a page is read in the encoding it is written in (Lexbor reads only UTF-8);
* what a ``<template>`` holds is searched like the rest of the page;
* matches can be listed selector by selector (:func:`css_in_turn`), the order
  that the numbers in stored reports count in.
"""

from __future__ import annotations

import codecs
import re

from selectolax.lexbor import LexborHTMLParser
from selectolax.lexbor import LexborNode as Node

__all__ = ["HTMLParser", "Node", "css_in_turn", "find_by_id"]


class HTMLParser(LexborHTMLParser):
    """One page's code, as a tree to search."""

    def __init__(self, page: bytes | str) -> None:
        text = _text_of(page) if isinstance(page, bytes) else page
        if text.lower().count("<template") > _MOST_TEMPLATES:
            text = _TEMPLATE_TAG.sub(r"<\1x-template", text)
        super().__init__(text)
        _open_templates(self)


def css_in_turn(root: HTMLParser | Node, *selectors: str) -> list[Node]:
    """Every match of the first selector, then every match of the next, and so on.

    ``css("h1, h2")`` lists its matches in page order. Reports number elements
    in this order instead (``page_images.position``, and ``[ord=N]`` in an AI
    review finding), and an old report is read again by those numbers. So a
    walk that gives or follows a number uses this, with the same selectors.
    An element that matches two of them is listed twice.
    """
    return [node for selector in selectors for node in root.css(selector)]


def find_by_id(root: HTMLParser | Node, element_id: str) -> Node | None:
    """The first element whose id is exactly ``element_id``.

    Not ``#id``: Lexbor ignores case there, and cannot read an id such as
    React's ``:r1:`` or one with an accented letter.
    """
    quoted = element_id.replace("\\", "\\\\").replace('"', '\\"')
    return root.css_first(f'[id="{quoted}"]')


# --------------------------------------------------------------------
# Templates.
# --------------------------------------------------------------------

# Templates a page may hold. The parser writes out one inside another by
# calling itself, so a page of about 8,000 nested ones would end the whole
# program. With more than this, a page's templates become plain elements.
_MOST_TEMPLATES = 4000
_TEMPLATE_TAG = re.compile("<(/?)template", re.IGNORECASE)

# How many templates inside one another are opened. Each level doubles what
# an element's code repeats (see below), so a page cannot ask for many.
_TEMPLATE_DEPTH = 3


def _open_templates(tree: LexborHTMLParser) -> None:
    """Put what each ``<template>`` holds inside it, where a search finds it.

    The parser keeps it apart, as a browser does. Axcess reads it: a script
    can show it later, a browser shows it at once with ``shadowrootmode``, and
    the numbers in stored reports count the elements in it. The parser also
    keeps the part it had, so a template's own code then holds it twice.
    """
    for _ in range(_TEMPLATE_DEPTH):
        closed = [node for node in tree.css("template") if node.first_child is None]
        if not closed:
            return
        for node in closed:
            code = node.html or ""
            node.inner_html = code[code.index(">") + 1 : code.rindex("</")]


# --------------------------------------------------------------------
# Encodings.
# --------------------------------------------------------------------

_MARKS = {
    codecs.BOM_UTF8: "utf-8-sig",
    codecs.BOM_UTF16_LE: "utf-16",
    codecs.BOM_UTF16_BE: "utf-16",
}

# The encoding a page names in a <meta> tag.
_DECLARED = re.compile(rb"<meta[^<>]+charset\s*=\s*[\"']?\s*([\w.:-]{1,40})", re.IGNORECASE)

# Names Python does not know, and older encodings that browsers read as the
# larger one that grew out of them.
_READ_AS = {
    "iso-8859-8-i": "iso8859-8",
    "windows-874": "cp874",
    "windows-949": "cp949",
    "ascii": "cp1252",
    "iso8859-1": "cp1252",
    "iso8859-9": "cp1254",
    "iso8859-11": "cp874",
    "tis-620": "cp874",
    "big5": "big5hkscs",
    "euc_kr": "cp949",
    "gb2312": "gb18030",
    "gbk": "gb18030",
    "shift_jis": "cp932",
}

# Python's names for the encodings browsers read. A page cannot pick another
# of Python's codecs: some are not for text, and some are very slow.
_BROWSER_CODECS = re.compile(
    r"cp(?:866|874|932|949|125\d)|iso8859-\d+|koi8-[ru]|mac-(?:roman|cyrillic)"
    r"|big5hkscs|euc_jp|gb18030|iso2022_jp"
)


def _text_of(page: bytes) -> str:
    """``page`` as text, read as a browser reads it.

    UTF-8 is tried before the encoding the page names: a page the scan drew in
    a browser is saved as UTF-8, whatever its ``<meta>`` tag still says. A byte
    that cannot be read becomes "\N{REPLACEMENT CHARACTER}", as in a browser.
    """
    for mark, codec in _MARKS.items():
        if page.startswith(mark):
            return page.decode(codec, "replace")
    try:
        text = page.decode()
    except UnicodeDecodeError:
        return page.decode(_declared_codec(page) or "utf-8", "replace")
    # This one writes Japanese in plain ASCII, so it passes as UTF-8.
    if "\x1b" in text and _declared_codec(page) == "iso2022_jp":
        return page.decode("iso2022_jp", "replace")
    return text


def _declared_codec(page: bytes) -> str | None:
    """Python's name for the encoding ``page`` names, or None if browsers do not read it."""
    declared = _DECLARED.search(page)
    if declared is None:
        return None
    label = declared[1].decode().lower().removeprefix("x-")
    try:
        name = codecs.lookup(_READ_AS.get(label, label)).name
    except LookupError:
        return None
    name = _READ_AS.get(name, name)
    return name if _BROWSER_CODECS.fullmatch(name) else None
