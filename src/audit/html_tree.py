"""Axcess's HTML parser: the one place that names the library and its engine.

Import :class:`HTMLParser` and :class:`Node` from here, never from selectolax.
The engine is Lexbor, which builds the tree a browser builds from the same
code. This keeps the four things Axcess relies on that it leaves to its caller:

* a page is read in the encoding it is written in (:func:`as_utf_8` for a page
  as its server sent it, :func:`as_text` once it is saved);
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

__all__ = [
    "HTMLParser",
    "Node",
    "as_text",
    "as_utf_8",
    "css_in_turn",
    "find_by_id",
    "link_attribute",
]


class HTMLParser(LexborHTMLParser):
    """One page's code, as a tree to search."""

    def __init__(self, page: bytes | str) -> None:
        super().__init__(as_text(page) if isinstance(page, bytes) else page)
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

    Not ``#id``: on a page without a doctype that ignores case, and an id such as
    React's ``:r1:`` is an error there.
    """
    quoted = re.sub(r'[\\"\n\r\f]', lambda sign: f"\\{ord(sign[0]):x} ", element_id)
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
    contents = [(1, content) for content in tree.template_fragments()]
    for depth, content in contents:  # The list grows: a template can hold another.
        contents += [(depth + 1, inner) for inner in content.template_fragments()]
    # A move steps through all that is around the template and all that it moves. So
    # those inside each other are joined by twos, then by fours, and so on. In turn,
    # 1 MB of them would hold up the whole app for most of a minute.
    for _, content in sorted(contents, key=lambda one: one[0] & -one[0]):
        if (template := content.parent) is not None:
            for child in content.iter(include_text=True):
                template.insert_child(child, move=True)


# --------------------------------------------------------------------
# Encodings.
# --------------------------------------------------------------------

# Every name a page or its server can give an encoding, by Python's name for
# it, from https://encoding.spec.whatwg.org/#names-and-labels. Python's own
# ``codecs.lookup`` does not know a third of them, reads others as a smaller
# encoding than browsers do, and knows some that no browser reads and that are
# very slow. Not here: the ones browsers refuse.
_NAMES = {
    "utf-8": "unicode-1-1-utf-8 unicode11utf8 unicode20utf8 utf-8 utf8 x-unicode20utf8",
    "utf-16-le": "csunicode iso-10646-ucs-2 ucs-2 unicode unicodefeff utf-16 utf-16le",
    "utf-16-be": "unicodefffe utf-16be",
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
    "iso2022_jp_ext": "csiso2022jp iso-2022-jp",
    "cp932": "csshiftjis ms932 ms_kanji shift-jis shift_jis sjis windows-31j x-sjis",
    "cp949": "cseuckr csksc56011987 euc-kr iso-ir-149 korean ks_c_5601-1987 ks_c_5601-1989"
    " ksc5601 ksc_5601 windows-949",
}
_CODECS = {name: codec for codec, names in _NAMES.items() for name in names.split()}

# What Python reads as one letter and browsers as another: Python's, then theirs.
_JAPANESE_SIGNS = ("\u301c\u2016\u2212\xa2\xa3\xac", "\uff5e\u2225\uff0d\uffe0\uffe1\uffe2")
_SWAPS = {
    "euc_jp": _JAPANESE_SIGNS,
    "iso2022_jp_ext": _JAPANESE_SIGNS,
    # The bytes A0, FD, FE and FF on their own, which browsers cannot read.
    "cp932": ("\uf8f0\uf8f1\uf8f2\uf8f3", "\N{REPLACEMENT CHARACTER}" * 4),
    "gb18030": ("\ue5e5\ue7c7", "\u3000\u1e3f"),
    "koi8-u": ("\u255d\u256c", "\u045e\u040e"),
}

# The two bytes of a Japanese letter.
_JAPANESE_PAIR = {
    "euc_jp": re.compile(rb"[\xa1-\xfe]{2}"),
    "iso2022_jp_ext": re.compile(rb"[\x21-\x7e]{2}"),
}

# All the bytes that browsers step over when they do not know a letter.
_TWO_BYTES = re.compile(rb"[\x81-\xfe][\x80-\xff]")
_LETTER = {
    "euc_jp": re.compile(rb"\x8f[\xa1-\xfe][\x80-\xff]|[\x8e\x8f\xa1-\xfe][\x80-\xff]"),
    # Also four bytes, or as many of them as there are before the page ends.
    "gb18030": re.compile(rb"[\x81-\xfe](?:[\x80-\xff]|[0-9](?:\Z|[\x81-\xfe](?:\Z|[0-9])))"),
    "iso2022_jp_ext": re.compile(rb"[\x21-\x7e][^\x1b]"),
}

# In ISO-2022-JP, what no browser knows. After such an escape, Python would read
# the Japanese that follows as plain text.
_STRAY_ESCAPE = re.compile(rb"\x1b(?!\([BIJ]|\$[@B])|[\x0e\x0f]")
# The escapes that browsers know have three bytes. Right after another one, and for a
# line break or a tab inside Japanese, browsers show "\ufffd". Python says nothing.
_ESCAPE_BEFORE_ESCAPE = re.compile(rb"\x1b..(?=\x1b)")
_JAPANESE_PART = re.compile(rb"\x1b(?:\$.|\(I)[^\x1b]+")
_NO_CONTROLS = bytes(0xFF if byte < 0x20 and byte != 0x1B else byte for byte in range(256))

# Japanese in ISO-2022-JP: what stands between the escape it starts with and the next.
_JAPANESE = re.compile(rb"\x1b(?:\([IJ]|\$[@B])([\x21-\x7e]++)(?=\x1b)")

# A server's ``Content-Type``: the type, then the rest. If the server sends two, they
# arrive as one, with a ``,`` between them. And one parameter in the rest. A value in
# quotes can hold a ``,`` or a ``;``.
_IN_QUOTES = r'"(?:\\.|[^"\\])*"?'
_HEADER = re.compile(rf'(?:^|,)\s*+([^\s;,"/]*+/[^\s;,"]*+)((?:{_IN_QUOTES}|[^",])*+)')
_PARAMETER = re.compile(rf";\s*+([^;=]*+)=\s*({_IN_QUOTES}|[^;]*)")

# A ``<meta>`` tag wherever it stands, as in a comment or a script.
_ANY_TAG = re.compile(rb"<meta\s[^<>]*>", re.IGNORECASE)

# What a page shows when it is read in a wrong encoding: a lost letter, a control sign, a
# drawn line, or a word of another script that touches a plain letter, as in "caf\u0439".
# Such a word counts once, however long: Japanese has many, as in "Web\u30b5\u30a4\u30c8".
_OTHER = "[\u0370-\u1fff\u2c00-\ufffc]"
_ODD = re.compile(
    f"[\ufffd\x80-\x9f\u2500-\u259f]|[A-Za-z]{_OTHER}++|(?<!{_OTHER}){_OTHER}++(?=[A-Za-z])"
)

# In the older ``<meta>`` tag, which browsers read less strictly than a header.
_CHARSET = re.compile(r"charset\s*=\s*[\"']?([^\s;\"']+)", re.IGNORECASE)

# At the very start of a page, XHTML above all: ``<?xml version="1.0" encoding="..."?>``.
_XML_DECLARATION = re.compile(r"<\?xml\s[^>]*?encoding\s*=\s*[\"']([^\s\"']+)")

# Plain letters in UTF-16: one of the two bytes of each is empty.
_UTF_16 = {
    "utf-16-le": re.compile(rb"(?:[^\0]\0){2}"),
    "utf-16-be": re.compile(rb"(?:\0[^\0]){2}"),
}

# Three or more small Russian letters together, in each encoding its pages were
# written in. One can hold parts of another's words, so the order counts.
_RUSSIAN_WORDS = {
    "cp1251": re.compile(rb"[\xe0-\xff]{3,}"),
    "iso8859-5": re.compile(rb"[\xd0-\xef]{3,}"),
    "koi8-u": re.compile(rb"[\xc0-\xdf]{3,}"),
    "cp866": re.compile(rb"[\xa0-\xaf\xe0-\xef]{3,}"),
}


def as_utf_8(page: bytes, content_type: str = "") -> bytes:
    """A page as its server sent it, in UTF-8, as a browser would save it.

    For once, before anything reads the page. Then it is in UTF-8, though it can
    still name the encoding it had, and nothing says which one the server named.

    The encoding is the one a browser goes by: what the first bytes show, then
    the server's ``content_type``, then what the page's code says, then a guess.
    A letter that cannot be read becomes "\N{REPLACEMENT CHARACTER}".
    """
    codec = (
        _codec_at_start(page)
        or _codec_in_header(content_type)
        or _codec_in_page(page, xhtml="application/xhtml+xml" in content_type.lower())
        or _guess(page, content_type)
    )
    return _read(page, codec).encode("utf-8", "replace")


def as_text(page: bytes) -> str:
    """A saved page as text, for the parser and for any other reader of one.

    It is in UTF-8, whatever its ``<meta>`` tag still says. Only an older report
    can hold one as its server sent it.
    """
    try:
        text = page.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = None
    if text is None or _only_looks_like_utf_8(page):
        return as_utf_8(page).decode("utf-8-sig")
    return text


def _only_looks_like_utf_8(page: bytes) -> bool:
    """Whether a page is in UTF-16 or ISO-2022-JP, though all its bytes can be UTF-8.

    Their code is plain ASCII, and the few other letters of a page can pass as well.
    """
    if _codec_at_start(page) in _UTF_16:
        return True
    # A page in UTF-8 can still have the name of the encoding it had, and can show such
    # an escape. So the letters decide: in ISO-2022-JP most stand between two of them.
    japanese = sum(map(len, _JAPANESE.findall(page)))
    if not japanese:
        return False
    others = len(page) - len(page.decode("ascii", "ignore"))
    return japanese > others and _codec_in_page(page) == "iso2022_jp_ext"


def _read(page: bytes, codec: str) -> str:
    """A page's text in one encoding, letter for letter as a browser reads it."""
    if codec.startswith("utf"):
        return page.decode(codec, "replace")
    if codec == "iso2022_jp_ext":
        # "\xff" is a byte that nobody can read, in place of what Python would let pass.
        page = _STRAY_ESCAPE.sub(b"\xff", page)
        page = _ESCAPE_BEFORE_ESCAPE.sub(lambda escape: escape[0] + b"\xff", page)
        page = _JAPANESE_PART.sub(lambda part: part[0].translate(_NO_CONTROLS), page)
    text = page.decode(codec, _READ_ON)
    for ours, theirs in zip(*_SWAPS.get(codec, ("", "")), strict=True):
        text = text.replace(ours, theirs)
    return text


def _read_on(error: UnicodeError) -> tuple[str, int]:
    """What browsers read where Python's codec knows no letter, and where they go on.

    They know the signs that Windows added to an encoding, such as "\u2460" and
    "\u20ac". A letter they do not know either, they step over whole. Python steps
    over its first byte only, and can read the rest of the sentence wrong.
    """
    if not isinstance(error, UnicodeDecodeError):
        raise error
    codec, at = error.encoding, error.start
    # The bytes it stopped at. In ISO-2022-JP Python says how many: it has read the
    # escapes. In the others it names one, and the patterns above need up to four.
    sent = error.object[at : error.end if codec == "iso2022_jp_ext" else at + 4]
    lead, pair = sent[0], sent[:2]
    if codec == "charmap":  # One byte for each letter. Browsers keep the unused ones.
        return chr(lead) if lead < 0xA0 else "\N{REPLACEMENT CHARACTER}", at + 1
    if codec == "gb18030" and lead == 0x80:
        return "\N{EURO SIGN}", at + 1
    if codec == "big5hkscs" and pair == b"\xa3\xe1":
        return "\N{EURO SIGN}", at + 2
    if codec in _JAPANESE_PAIR and _JAPANESE_PAIR[codec].fullmatch(pair):
        # The same place in Shift_JIS, for which Python does know what Windows added.
        row, cell = (byte % 0x80 - 0x21 for byte in pair)
        lead, trail = divmod(row * 94 + cell, 188)
        pair = bytes((lead + (0x81 if lead < 31 else 0xC1), trail + (0x40 if trail < 63 else 0x41)))
        return pair.decode("cp932", "replace")[0], at + 2
    letter = _LETTER.get(codec, _TWO_BYTES).match(sent)
    return "\N{REPLACEMENT CHARACTER}", at + (letter.end() if letter else 1)


_READ_ON = "audit.html_tree.read_on"
codecs.register_error(_READ_ON, _read_on)


def _codec_at_start(page: bytes) -> str | None:
    """The encoding a page's first bytes show: by its mark, or by letters in UTF-16.

    Without a mark, browsers know UTF-16 only if the server names it or the page
    starts with ``<?xml``. The engine before this one knew it from other code too.
    """
    if page.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16"
    if page.startswith(codecs.BOM_UTF8):
        return "utf-8"
    return next((codec for codec, letters in _UTF_16.items() if letters.match(page)), None)


def _codec_in_header(content_type: str) -> str | None:
    """The encoding a server names, as a browser reads it: the first ``charset``.

    Of two headers the last one counts. If it names no encoding, the one before it
    does, if both are of one type. No browser reads ``charset = x``: see :func:`_guess`.
    """
    last = named = ""
    for kind, rest in _HEADER.findall(content_type.lower()):
        said = [value for name, value in _PARAMETER.findall(rest) if name == "charset"]
        named = next(filter(None, said), named if kind == last else "")
        last = kind
    return _CODECS.get(named.strip('" \t' if named.startswith('"') else " \t"))


def _codec_in_page(page: bytes, xhtml: bool = False) -> str | None:
    """The encoding a page's own code names, the first that a browser knows.

    In its ``<meta>`` tags, then in its XML declaration. In XHTML, browsers go
    by the declaration alone.

    The parser finds the tags, so one in a comment or a script does not count. One in
    a ``<template>`` or a ``<frameset>`` does: browsers look for it before they build
    the page, and read it as one piece after the other. So does this.
    They have the same bytes in all of these but UTF-16, so any of them will do.
    """
    code = page.decode("latin-1")
    names = []
    if not xhtml:
        tree = LexborHTMLParser(code, is_fragment=True)
        _open_templates(tree)
        for meta in tree.css("meta"):
            says = meta.attributes
            names.append(says.get("charset") or "")
            older = (says.get("http-equiv") or "").strip().lower() == "content-type"
            if older and (named := _CHARSET.search(says.get("content") or "")):
                names.append(named[1])
    if declared := _XML_DECLARATION.match(code):
        names.append(declared[1])
    for name in names:
        if codec := _CODECS.get(name.strip().lower()):
            # In UTF-16 this could not have been read, so browsers take UTF-8.
            return "utf-8" if codec.startswith("utf-16") else codec
    return None


def _guess(page: bytes, content_type: str) -> str:
    """The encoding of a page that names none where browsers look.

    UTF-8, if most letters can be read in it: a page can hold a stray byte, or
    be cut in the middle of a letter.

    If not, what a tag names that browsers do not count, such as one in a comment.
    They guess more languages than this can. Most letters have to fit it: a page
    with "caf\xe9" is not Russian.

    Then Russian, if most letters stand together in its words: browsers guess that
    too, and so did the engine before this one.

    Then what the server names in a way that no browser reads, as in "charset = x". It
    can be wrong and nobody notices, so all the others come before it. If not,
    windows-1252, which browsers fall back to: the letters of Western Europe, which
    stand alone between plain ones.
    """
    text = page.decode("utf-8", "replace")
    # A page can also hold that sign itself: "\N{REPLACEMENT CHARACTER}".
    lost = text.count("\N{REPLACEMENT CHARACTER}") - page.count(b"\xef\xbf\xbd")
    letters = len(text) - len(text.encode("ascii", "ignore"))
    if 2 * lost <= letters:
        return "utf-8"
    hidden = _codec_in_page(b"".join(_ANY_TAG.findall(page)))
    if hidden and _fits(page, hidden):
        return hidden
    for codec, pattern in _RUSSIAN_WORDS.items():
        words = pattern.findall(page)
        # The letters of cp866 are signs in a Western page, and "\xa0" a fixed space.
        # Those stand together as well, as in "\xab \xe0 \xbb", but not three kinds.
        if codec == "cp866" and all(len(set(word) - {0xA0}) < 3 for word in words):
            continue
        if 2 * sum(map(len, words)) > lost:
            return codec
    # The first name only: a server can send thousands, and each try reads the whole page.
    names = map(_CODECS.get, re.findall(r"[\w.-]+", content_type.lower()))
    named = next(filter(None, names), None)
    return named if named and _fits(page, named) else "cp1252"


def _fits(page: bytes, codec: str) -> bool:
    """Whether most letters of a page that is not in UTF-8 look right in this encoding."""
    if codec.startswith("utf"):
        return False
    text = _read(page, codec)
    return 2 * len(_ODD.findall(text)) <= len(text) - len(text.encode("ascii", "ignore"))
