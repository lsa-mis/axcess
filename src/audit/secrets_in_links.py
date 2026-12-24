"""Secrets inside links: the one rule for finding and hiding them.

A link can hold a secret in more places than its own query: the password of an
address inside it ("?next=https://me:secret@..."), a session in its path
("/page;jsessionid=..."), or the token of an address that is a value of this one,
encoded once or more often ("?next=%2Freset%3Ftoken%3D...").

Two redactors share this rule. Each has a marker, patterns for private details
such as email addresses, and first steps of its own:

* :mod:`audit.exports.redaction`, for the files a person downloads;
* :mod:`audit.protected.redaction`, for what the AI model is given, for notes
  and reasons when they are saved, and for sign-in scans.

The order of :class:`SecretsInLinks` matters. A user name and a password go
first, because a pattern for email addresses would take only the end of a
password, along with the host. Then come the redactor's own steps. What is left
inside a link comes last, so it can only hide more than they did: a version that
did both at once hid less in some links.
"""

from __future__ import annotations

import html
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import unquote

#: Attributes whose value is a link.
LINK_ATTRIBUTES = frozenset({"href", "src", "action", "formaction", "poster", "cite", "data"})

# --- Where a link stands in a text -------------------------------------------

#: A marker of either redactor: "[redacted email]", or "<redacted-email>", which
#: is "%3Credacted-email%3E" inside a link. A link goes on after it, although it
#: can have brackets and spaces.
MARKER = r"(?:\[redacted[A-Za-z ]*\]|(?:<|%3C)redacted[a-z-]*(?:>|%3E))"
_URL_START = re.compile(r"https?://", re.IGNORECASE)
_URL_STOP = re.compile(rf"{MARKER}|[\s\"'<>()\[\]]")
# A text that is a URL and nothing else, such as a cell of a table. The second
# "+" keeps this to one read: a "[" can match both ways.
_ONLY_A_URL = re.compile(rf"https?://(?:{MARKER}|[^\s\"<>])++", re.IGNORECASE)
_BRACKET = re.compile(r"[()\[\]]")
_OPENS = {")": "(", "]": "["}  # A closing bracket, and the one that opens it.

# --- What a link holds -------------------------------------------------------

# A user name in an address, with or without a password: "://me:secret@". In an
# address inside a link, each sign can be encoded, once or more often:
# "https%3A//me%3Asecret%40example.org/".
_COLON = "(?::|%(?:25)*3A)"
_AND = "(?:&|%(?:25)*26)"
_AT = "(?:@|%(?:25)*40)"
_END = "(?:2F|3F|23)"  # "/", "?" and "#", encoded.
# "&via=" starts the next value of a link: "?url=https://example.org&via=@name".
_NEXT = rf"{_AND}(?:[^\s\"<>/?#&=%]|%(?!(?:25)*(?:{_END}|26|3D)))*+(?:=|%(?:25)*3D)"
# A character of a user name or a password. A "/", "?" or "#" ends them, but not
# one that is encoded more often than the address: that is a character of the
# password ("https%3A%2F%2Fme%3Aa%252Fb%40").
_CHARACTER = (
    rf"(?:{MARKER}|[^\s\"<>/?#&%]"
    rf"|(?(deep)(?P=deep)(?:25)+|%(?:25)*){_END}|%(?!(?:25)*(?:{_END}|26)))"
)
# Each step is atomic, "(?>...)", because a marker can also be read as single
# characters. Without that, a text with many markers takes for ever.
_USER_INFO = re.compile(
    rf"(?P<start>{_COLON}(?://|(?P<deep>%(?:25)*)2F(?P=deep)2F))(?!{_AT})"
    # The user name. Then the password, which can have any "&". A number that
    # stands before the next value is a port.
    rf"(?>(?!{_COLON}){_CHARACTER}|(?!{_NEXT}){_AND})*"
    rf"(?:{_COLON}(?!\d+{_NEXT})(?>{_CHARACTER}|{_AND})*)?"
    rf"(?P<at>{_AT})",
    re.IGNORECASE,
)
# A value's name in one part of an address. It stands at the start of the part,
# or after a "?", "#", "&", ";" or "/", because a part can hold a route or an
# address of its own: "next=/me?token=...", "/callback#code=...",
# "page;jsessionid=...". An address inside another one is often encoded, so a
# "?" is "%3F" there, or "%253F" when it was encoded twice. A link copied out
# of element code has "&amp;" between its parts, which leaves "amp;" in front
# of the next name. Each "+" after a repeat keeps this to one read of the text.
_NAME_IN_ADDRESS = re.compile(
    r"(?:^|[?#&;/]|%(?:25)*(?:3F|23|26|3B|2F))"
    r"((?:[^%?#&;/=]++|%(?!(?:25)*(?:3F|23|26|3B|2F|3D)))*+)"
    r"(?:=|%(?:25)*3D)",
    re.IGNORECASE,
)
# The "%" of a text that was encoded more than once.
_NESTED_PERCENT = re.compile(r"%(?:25)+")
# A step of a path, or a value of one: "jsessionid=..." in "/page;jsessionid=...".
_PATH_PART = re.compile(r"[^/;&]+")
_ALL_MARKERS = re.compile(MARKER)

# --- Where a link stands in element code ---------------------------------------

# One attribute with a value. The value may be double-quoted, single-quoted,
# quoted with escaped quotes (HTML inside a JSON string), or bare. The
# closing quote must match the opening one.
_ATTRIBUTE = re.compile(
    r"(?P<name>(?<![\w:-])[A-Za-z_:][\w:.-]*)(?P<eq>\s*=\s*)"
    r"(?:(?P<q>\\?[\"'])(?P<val>.*?)(?P=q)"
    # Element code cut short inside a value: the quote never closes, so the
    # value is everything that is left. The alternative above has already
    # taken every value whose quote does close, so this one may hold the
    # other kind of quote (value="Jane's note) without ending early.
    r"|(?P<oq>\\?[\"'])(?P<open>.*)\Z"
    r"|(?P<bare>[^\s>\"'\\`]+))",
    re.DOTALL,
)
# An opening tag. A ">" inside a quoted value does not end it
# (title="a > b"). Element code in a report is often cut short, so a tag may
# end at the end of the text instead of at ">", and a quote that never closes
# runs to the end of the text too. The "+" after each repeat (possessive)
# means the pattern never gives characters back to try again: each piece is
# one maximal run, so a long text with many "<" is still read once.
_TAG = re.compile(r"<[A-Za-z](?:\"[^\"]*+(?:\"|\Z)|'[^']*+(?:'|\Z)|[^<>\"']++)*+(?:>|\Z)")
# The same attribute written as a locator-shaped label, as Alfa's structured
# target is shown: [value="..."], or [@value="..."] in an XPath.
_BRACKET_ATTRIBUTE = re.compile(
    r"\[(?P<at>@?)(?P<name>[A-Za-z_:][\w:.-]*)(?P<op>[~|^$*]?=)"
    r"(?P<q>\\?[\"'])(?P<val>.*?)(?P=q)(?P<end>\s*[iIsS]?\])"
)
# An attribute inside structured evidence that is still JSON text: one that
# was cut short and no longer parses, or one quoted in a sentence.
_JSON_ATTRIBUTE = re.compile(
    r"(?P<q>\\?\")name(?P=q)\s*:\s*(?P=q)(?P<name>[^\"\\]{1,80})(?P=q)\s*,\s*"
    r"(?P=q)value(?P=q)\s*:\s*(?P=q)(?P<val>(?:(?!(?P=q))\\.|(?!(?P=q)).)*)(?P<end>(?P=q)|\Z)",
    re.DOTALL,
)


def _count_bracket(bracket: str, opened: Counter[str]) -> bool:
    """Count a bracket. False when it closes none of those opened so far."""

    if bracket not in _OPENS:
        opened[bracket] += 1
    elif opened[_OPENS[bracket]]:
        opened[_OPENS[bracket]] -= 1
    else:
        return False
    return True


def _url_end(text: str, start: int, around: Counter[str]) -> int:
    """Where the URL that starts at ``start`` ends in a text.

    Whitespace, a double quote or an angle bracket ends it. So does the mark
    that closes one from before the URL: the ")" of "[text](https://x/?a=1)",
    where ``around`` counts the brackets that are open, or a single quote when
    one stands right before the URL and no letter follows. Any other bracket or
    single quote is a part of it: "?ids[]=1&token=a(b)c", "?q=women's+health".
    """

    in_quotes = text[max(start - 1, 0) : start] == "'"
    inside: Counter[str] = Counter()
    end = len(text)
    for stop in _URL_STOP.finditer(text, start):
        mark = stop[0]
        if len(mark) > 1:
            continue
        if _BRACKET.match(mark):
            ends = not _count_bracket(mark, inside) and around[_OPENS[mark]] > 0
        else:
            ends = mark != "'" or (in_quotes and not text[stop.end() : stop.end() + 1].isalnum())
        if ends:
            end = stop.start()
            break
    # A single quote at the end closes one from earlier in the sentence.
    url = text[start:end].rstrip(".,;:!?")
    return start + len(url.rstrip("'")) if url.endswith("'") else end


def _each_link(text: str, hide: Callable[[str], str]) -> str:
    """A text with ``hide`` applied to every whole link in it."""

    if _ONLY_A_URL.fullmatch(text):
        return hide(text)
    done: list[str] = []
    around: Counter[str] = Counter()
    position = 0
    while (link := _URL_START.search(text, position)) is not None:
        before = text[position : link.start()]
        for bracket in _BRACKET.findall(before):
            _count_bracket(bracket, around)
        end = _url_end(text, link.start(), around)
        done += [before, hide(text[link.start() : end])]
        position = end
    return "".join([*done, text[position:]])


def _decoded(text: str) -> str:
    """A part of a link as it reads, also when it was encoded more than once."""

    return unquote(_NESTED_PERCENT.sub("%", text))


def _nothing_left(value: str) -> bool:
    """Whether a value has no secret any more: only the marker, in brackets or quotes."""

    rest = _ALL_MARKERS.sub("", value)
    return not value or (rest != value and not rest.strip("()[]'"))


@dataclass(frozen=True)
class SecretsInLinks:
    """Hides the secrets inside links, for one redactor."""

    #: What stands where a secret was.
    marker: str
    #: Whether a name, such as "token", stands for a secret.
    is_secret: Callable[[str], bool]
    #: The redactor's patterns for private details in a text.
    hide_patterns: Callable[[str], str]

    def in_url(self, url: str, own_steps: Callable[[str], str]) -> str:
        """A link without the secrets in it. ``own_steps`` are the redactor's, for one link."""

        return self._inside(own_steps(self._without_user(url)))

    def in_text(self, text: str, own_steps: Callable[[str], str]) -> str:
        """A text without the secrets in its links. ``own_steps`` are for a whole text."""

        return _each_link(own_steps(_each_link(text, self._without_user)), self._inside)

    def _without_user(self, url: str) -> str:
        return _USER_INFO.sub(rf"\g<start>{self.marker}\g<at>", url)

    def _inside(self, url: str) -> str:
        """What a path, a value or a fragment holds, without the secrets in it."""

        link, hash_sep, fragment = url.partition("#")
        path, query_sep, query = link.partition("?")
        path = _PATH_PART.sub(lambda part: self._part(part[0]), path)
        query, fragment = ("&".join(map(self._part, text.split("&"))) for text in (query, fragment))
        return f"{path}{query_sep}{query}{hash_sep}{fragment}"

    def _part(self, part: str) -> str:
        """One part of a link, such as "next=/me?token=abc", without the secret in it.

        A secret goes on to the end of the part, because a "?" or a "#" can be a
        character of it.
        """

        for inner in _NAME_IN_ADDRESS.finditer(part):
            named = _NESTED_PERCENT.sub("%", inner[1])
            if self.is_secret(named) and not _nothing_left(part[inner.end() :]):
                part = part[: inner.end()] + self.marker
                break
        name, sep, value = part.partition("=")
        # The redactor's own steps have seen a name, or a step of the path, as it
        # is written. Only what it reads as is new.
        if (plain := _decoded(name)) != name and self.hide_patterns(plain) != plain:
            return self.marker
        if sep and self._is_private(_decoded(value)):
            return f"{name}={self.marker}"
        return part

    def has_user(self, value: str) -> bool:
        """Whether a value is an address with a user name, or has one in it."""

        return bool(_USER_INFO.search(value))

    def _is_private(self, value: str) -> bool:
        """Whether a value is an address with a user name, or has a private detail in it."""

        # A "+" is a space in a query, but it can also be a character of a secret.
        return self.has_user(value) or any(
            self.hide_patterns(text) != text for text in {value, value.replace("+", " ")}
        )


def each_attribute(text: str, hide: Callable[[str, str], str | None]) -> str:
    """A text with ``hide(name, value)`` applied to every attribute in it.

    In element code (``<a href="...">``), in a locator (``[href="..."]``) and in
    structured evidence (``{"name": "href", "value": "..."}``). ``None`` leaves
    the attribute as it is.
    """

    if "<" in text and "=" in text:
        # Attributes only inside a tag: "?value=x" in a sentence's link is a
        # query, not an attribute.
        text = _TAG.sub(lambda tag: _ATTRIBUTE.sub(lambda one: _in_code(one, hide), tag[0]), text)
    if "[" in text and "=" in text:
        text = _BRACKET_ATTRIBUTE.sub(lambda one: _in_quotes(one, hide), text)
    if '"name' in text and '"value' in text:
        text = _JSON_ATTRIBUTE.sub(lambda one: _in_quotes(one, hide), text)
    return text


def _in_code(match: re.Match[str], hide: Callable[[str, str], str | None]) -> str:
    """One attribute of element code."""

    name, eq, quote, cut = match["name"], match["eq"], match["q"], match["oq"]
    raw = match["open"] if cut else match["val"] if quote else match["bare"]
    # Element code writes "&" as "&amp;". Read the value as the browser would,
    # so "?tab=2&amp;session_id=..." is seen as two parts, and write it back
    # escaped. One with nothing to hide keeps its exact characters.
    value = html.unescape(raw)
    hidden = hide(name, value) if raw else None
    if hidden is None or hidden == value:
        return match[0]
    if value != raw:
        hidden = html.escape(hidden, quote=True)
    if cut:
        return f"{name}{eq}{cut}{hidden}"
    quote = quote or '"'
    return f"{name}{eq}{quote}{hidden}{quote}"


def _in_quotes(match: re.Match[str], hide: Callable[[str, str], str | None]) -> str:
    """One attribute of a locator or of structured evidence."""

    value = match["val"]
    hidden = hide(match["name"].strip(), value) if value.strip() else None
    if hidden is None:
        return match[0]
    start, end = match.start(), match.end()
    return match.string[start : match.start("val")] + hidden + match.string[match.end("val") : end]
