"""Axcess's HTML parser: the one place that names the library and its engine.

Import :class:`HTMLParser` and :class:`Node` from here, never from selectolax.
The engine is Lexbor, which builds the tree a browser builds from the same
code. This keeps the four things Axcess relies on that it leaves to its caller:

* a page is read in the encoding it is written in (:func:`as_utf_8`);
* what a ``<template>`` holds is searched like the rest of the page;
* matches can be listed selector by selector (:func:`css_in_turn`), the order
  that the numbers in stored reports count in;
* a link in an SVG drawing is read like any other (:func:`link_attribute`).
"""

from __future__ import annotations

import codecs
import re

from selectolax.lexbor import LexborHTMLParser
from selectolax.lexbor import LexborNode as Node

__all__ = ["HTMLParser", "Node", "as_utf_8", "css_in_turn", "find_by_id", "link_attribute"]


class HTMLParser(LexborHTMLParser):
    """One page's code, as a tree to search."""

    def __init__(self, page: bytes | str) -> None:
        super().__init__(_text_of(page) if isinstance(page, bytes) else page)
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


def link_attribute(link: Node, name: str) -> str | None:
    """A link's ``href`` or ``title``, which an SVG drawing may write as ``xlink:href``.

    On an ordinary link a browser ignores that name, and ``[href]`` does not
    match it there.
    """
    attributes = link.attributes
    drawn = f"xlink:{name}"
    if name not in attributes and drawn in attributes and link.css_first(f"[{name}]") == link:
        return attributes[drawn]
    return attributes.get(name)


def _open_templates(tree: LexborHTMLParser) -> None:
    """Put what each ``<template>`` holds inside it, where a search finds it.

    The parser keeps it apart, as a browser does. Axcess reads it: a script
    can show it later, a browser shows it at once with ``shadowrootmode``, and
    the numbers in stored reports count the elements in it.

    Open every one. The parser writes out a closed template inside another by
    calling itself, and thousands of them would end the whole program.
    """
    contents = tree.template_fragments()
    for content in contents:  # The list grows: a template can hold another.
        contents += content.template_fragments()
        if (template := content.parent) is not None:
            for child in content.iter(include_text=True):
                template.insert_child(child, move=True)


# --------------------------------------------------------------------
# Encodings.
# --------------------------------------------------------------------

# Every name a page can give its encoding, by Python's name for it, from
# https://encoding.spec.whatwg.org/#names-and-labels. Python's own
# ``codecs.lookup`` does not know 65 of them, reads 39 as a smaller encoding
# than browsers do, and knows some that no browser reads and that are very
# slow. Not here: UTF-16, read only when a page starts with its mark, and the
# ones browsers refuse.
_NAMES = {
    "utf-8": "unicode-1-1-utf-8 unicode11utf8 unicode20utf8 utf-8 utf8 x-unicode20utf8",
    "cp866": "866 cp866 csibm866 ibm866",
    "iso8859-2": "csisolatin2 iso-8859-2 iso-ir-101 iso8859-2 iso88592 iso_8859-2"
    " iso_8859-2:1987 l2 latin2",
    "iso8859-3": "csisolatin3 iso-8859-3 iso-ir-109 iso8859-3 iso88593 iso_8859-3"
    " iso_8859-3:1988 l3 latin3",
    "iso8859-4": "csisolatin4 iso-8859-4 iso-ir-110 iso8859-4 iso88594 iso_8859-4"
    " iso_8859-4:1988 l4 latin4",
    "iso8859-5": "csisolatincyrillic cyrillic iso-8859-5 iso-ir-144 iso8859-5 iso88595"
    " iso_8859-5 iso_8859-5:1988",
    "iso8859-6": "arabic asmo-708 csiso88596e csiso88596i csisolatinarabic ecma-114 iso-8859-6"
    " iso-8859-6-e iso-8859-6-i iso-ir-127 iso8859-6 iso88596 iso_8859-6 iso_8859-6:1987",
    "iso8859-7": "csisolatingreek ecma-118 elot_928 greek greek8 iso-8859-7 iso-ir-126 iso8859-7"
    " iso88597 iso_8859-7 iso_8859-7:1987 sun_eu_greek",
    "iso8859-8": "csiso88598e csiso88598i csisolatinhebrew hebrew iso-8859-8 iso-8859-8-e"
    " iso-8859-8-i iso-ir-138 iso8859-8 iso88598 iso_8859-8 iso_8859-8:1988 logical visual",
    "iso8859-10": "csisolatin6 iso-8859-10 iso-ir-157 iso8859-10 iso885910 l6 latin6",
    "iso8859-13": "iso-8859-13 iso8859-13 iso885913",
    "iso8859-14": "iso-8859-14 iso8859-14 iso885914",
    "iso8859-15": "csisolatin9 iso-8859-15 iso8859-15 iso885915 iso_8859-15 l9",
    "iso8859-16": "iso-8859-16",
    "koi8-r": "cskoi8r koi koi8 koi8-r koi8_r",
    "koi8-u": "koi8-ru koi8-u",
    "mac-roman": "csmacintosh mac macintosh x-mac-roman",
    "mac-cyrillic": "x-mac-cyrillic x-mac-ukrainian",
    "cp874": "dos-874 iso-8859-11 iso8859-11 iso885911 tis-620 windows-874",
    "cp1250": "cp1250 windows-1250 x-cp1250",
    "cp1251": "cp1251 windows-1251 x-cp1251",
    "cp1252": "ansi_x3.4-1968 ascii cp1252 cp819 csisolatin1 ibm819 iso-8859-1 iso-ir-100"
    " iso8859-1 iso88591 iso_8859-1 iso_8859-1:1987 l1 latin1 us-ascii windows-1252 x-cp1252"
    " x-user-defined",
    "cp1253": "cp1253 windows-1253 x-cp1253",
    "cp1254": "cp1254 csisolatin5 iso-8859-9 iso-ir-148 iso8859-9 iso88599 iso_8859-9"
    " iso_8859-9:1989 l5 latin5 windows-1254 x-cp1254",
    "cp1255": "cp1255 windows-1255 x-cp1255",
    "cp1256": "cp1256 windows-1256 x-cp1256",
    "cp1257": "cp1257 windows-1257 x-cp1257",
    "cp1258": "cp1258 windows-1258 x-cp1258",
    "gb18030": "chinese csgb2312 csiso58gb231280 gb18030 gb2312 gb_2312 gb_2312-80 gbk"
    " iso-ir-58 x-gbk",
    "big5hkscs": "big5 big5-hkscs cn-big5 csbig5 x-x-big5",
    "euc_jp": "cseucpkdfmtjapanese euc-jp x-euc-jp",
    "iso2022_jp": "csiso2022jp iso-2022-jp",
    "cp932": "csshiftjis ms932 ms_kanji shift-jis shift_jis sjis windows-31j x-sjis",
    "cp949": "cseuckr csksc56011987 euc-kr iso-ir-149 korean ks_c_5601-1987 ks_c_5601-1989"
    " ksc5601 ksc_5601 windows-949",
}
_CODECS = {name: codec for codec, names in _NAMES.items() for name in names.split()}

# In a server's ``Content-Type``, and in the older ``<meta>`` tag that repeats it.
_CHARSET = re.compile(r"charset\s*=\s*[\"']?([^\s;\"']+)", re.IGNORECASE)


def as_utf_8(page: bytes, content_type: str = "") -> bytes:
    """A page as its server sent it, in UTF-8, as a browser would save it.

    For once, when the page arrives. Later, nothing says what encoding the
    server named, or that a browser did not write these bytes.

    The encoding is the one a browser goes by: the mark a page starts with,
    then the server's ``content_type``, then the page's ``<meta>`` tag. A letter
    that cannot be read becomes "\N{REPLACEMENT CHARACTER}". A page that names
    no encoding comes back as it is.
    """
    if page.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        codec: str | None = "utf-16"
    elif page.startswith(codecs.BOM_UTF8):
        codec = "utf-8"
    else:
        codec = _codec_in(content_type) or _codec_in_tags(page)
    return page.decode(codec, "replace").encode("utf-8", "replace") if codec else page


def _text_of(page: bytes) -> str:
    """A saved page as text.

    It is in UTF-8, whatever its ``<meta>`` tag still says. Two kinds can be in
    another encoding: a page that names none, and one that an older report
    holds as its server sent it.
    """
    try:
        text = page.decode("utf-8-sig")
    except UnicodeDecodeError:
        return as_utf_8(page).decode("utf-8-sig", "replace")
    # This one writes Japanese in plain ASCII, so it passes as UTF-8.
    if "\x1b" in text and _codec_in_tags(page) == "iso2022_jp":
        return page.decode("iso2022_jp", "replace")
    return text


def _codec_in(content_type: str) -> str | None:
    named = _CHARSET.search(content_type)
    return _CODECS.get(named[1].lower()) if named else None


def _codec_in_tags(page: bytes) -> str | None:
    """The encoding a page's ``<meta>`` tags name, the first that a browser knows.

    The parser finds them, so one in a comment or a script does not count. A
    tag has the same bytes in each of these encodings, so any of them will do.
    """
    for meta in LexborHTMLParser(page.decode("latin-1")).css("meta"):
        says = meta.attributes
        codec = _CODECS.get((says.get("charset") or "").strip().lower())
        if codec is None and (says.get("http-equiv") or "").strip().lower() == "content-type":
            codec = _codec_in(says.get("content") or "")
        if codec is not None:
            return codec
    return None
