"""Secrets inside links: the one rule for finding and hiding them.

A link can hold a secret in more places than its own query: the password of an
address inside it ("?next=https://me:secret@..."), a session in its path
("/page;jsessionid=..."), or the token of an address that is a value of this one,
encoded once or more often ("?next=%2Freset%3Ftoken%3D..."). It can also be the code
that opens a private file, as in "?sig=...".

Two redactors share this rule. Each has a marker, patterns for private details
such as email addresses, and first steps of its own:

* :mod:`audit.exports.redaction`, for the files a person downloads;
* :mod:`audit.protected.redaction`, for what the AI model is given, for notes
  and reasons when they are saved, and for sign-in scans.

The guard for sign-in scans (:mod:`audit.protected.egress`) uses it too: to decide
which links such a scan may open, and for what its log shows.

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
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from html.entities import html5
from urllib.parse import unquote

# Attributes whose value is a link, and those with a list of links:
# srcset="/small.png 1x, /large.png 2x".
_LINK_ATTRIBUTES = frozenset({"href", "src", "action", "formaction", "poster", "cite", "data"})
_LINK_LISTS = frozenset({"srcset", "imagesrcset"})
# One link of a list. It can have a comma in it, but none at its end.
_LISTED_LINK = re.compile(r"[^\s,\"<>\\]++(?:,++[^\s,\"<>\\]++)*+")

# --- Where a link stands in a text -------------------------------------------

#: A marker of either redactor: "[redacted email]", or "<redacted-email>", which
#: is "%3Credacted-email%3E" inside a link. A link goes on after it, although it
#: can have brackets and spaces.
MARKER = r"(?:\[redacted[A-Za-z ]*\]|(?:<|%3C)redacted[a-z-]*(?:>|%3E))"
# Where a link starts in a text: at "https://", or, for a link of the same site, at
# a "/" or at a word with a "?" or a "#" behind it: "reset?token=...", "#token=...",
# or with a session: "me.html;jsessionid=...". That finds one in quotes, in a sentence
# or in element code that was cut short. A "/" inside a word, as in "and/or", starts
# none, nor does the one in "</a>".
_WORD = r"[\w%./~+-]*+"
_URL_START = re.compile(
    rf"https?://|(?<![\w%./<~@+-])(?:{_WORD}(?:\?|(?<!&)#|;(?=[\w.]{{0,20}}sess\w{{0,20}}=))|\.{{0,2}}/)",
    re.IGNORECASE,
)
# What can end it. An "attribute" is one of an element locator, which can start like a
# link: "//li[@id='menu']/a", "#menu[data-tab='1']".
_URL_STOP = re.compile(
    rf"(?P<marker>{MARKER})|(?P<attribute>\[(?:@|[\w:-]++[~|^$*]?=))|[\s\"'<>()\[\]]"
)
# A text that is a URL and nothing else, such as a cell of a table. The last "+"
# keeps this to one read: a "[" can match both ways.
_ONLY_A_URL = re.compile(rf"(?:https?://|{_WORD}\?)(?:{MARKER}|[^\s\"<>])++", re.IGNORECASE)
_BRACKET = re.compile(r"[()\[\]]")
_OPENS = {")": "(", "]": "["}  # A closing bracket, and the one that opens it.

# --- What a link holds -------------------------------------------------------

# An address in a link, up to its "//". Each sign of it can be encoded, once or
# more often: "https%3A%2F%2F", "https%253A%252F%252F". "deep" is what the first
# encoded slash starts with: "%" or "%25". Most often every sign starts with it.
# A "bare" one has no "https:". It starts a link, or a value of one ("%3D" is "=").
_COLON = "(?::|%(?:25)*3A)"
_AT = "(?:@|%(?:25)*40)"
_ADDRESS = (
    rf"(?P<start>(?:{_COLON}|(?P<bare>(?<![^=?#])|(?<=3D)))"
    rf"(?://|(?=/?(?P<deep>%(?:25)*)2F)(?:/|%(?:25)*2F){{2}}))"
)
_END = "(?:2F|3F|23)"  # "/", "?" and "#", encoded.
# A character of a user name or a password. A "/", "?" or "#" ends them, but not
# one that is encoded more often than the address: that is a character of the
# password ("https%3A%2F%2Fme%3Aa%252Fb%40").
_CHARACTER = (
    rf"{MARKER}|[^\s\"<>/?#&%]|%(?!(?:25)*{_END})"
    rf"|(?(deep)(?P=deep)(?:25)+|%(?:25)*){_END}"
)
_SPACE = r"(?:\+|%(?:25)*(?:20|0[9AD]|C2%(?:25)*A0))"
# An "&" that is encoded less often than the address. It belongs to the link around
# the address, and can start the next value there.
_OUTER_AND = "(?(deep)(?!(?P=deep)(?:25)*26)%(?:25)*26|(?!))"


def _user_pattern(and_sign: str, site_end: str) -> re.Pattern[str]:
    """The user name in an address, with or without a password: "://me:secret@".

    ``site_end`` is what can stand right after an address: a space, or the "&"
    before the next value. After a whole site, such as "example.org",
    "localhost:8080" or "[::1]", it ends the address. After anything else it is a
    character of the password: "https://me:a&b=c@example.org".
    """

    def until(*stops: str) -> str:
        # One character. The group is atomic, "(?>...)", because a marker can also be
        # read as single characters. Without that, many markers take for ever.
        return rf"(?>(?!{'|'.join(stops)})(?:{_CHARACTER}|{and_sign}))"

    dot = r"(?:\.|%(?:25)*2E)"
    host = rf"(?:localhost|{until(dot, _COLON, site_end)}*{dot}{until(_COLON, site_end)}*)"
    # A port, and what can be left of a sentence: "localhost:8080, by @me".
    port = rf"{_COLON}\d*(?!\w){until(site_end)}*"
    bracket = r"(?:\[|%(?:25)*5B)"
    site = rf"(?:{host}(?:{port})?|{bracket}{until(site_end)}*)"
    # "+", because "https://@example.org" has no user name. One can start with an "@". With
    # a space or an "&" in it, only one with a password counts: "https://intranet by @me".
    # So it does in a bare address. An element locator is none, "//svg:a[@id]", nor is
    # what stands in front of a whole address: "//https://".
    with_password = rf"{_AT}?(?={until(_AT, _COLON)}*{_COLON}){until(_AT)}+"
    whole = rf"\w*+{_COLON}(?:/|%(?:25)*2F){{2}}"
    is_bare = rf"(?(bare)(?!{whole}|{until(_AT, bracket)}*{bracket})|)"
    # A marker in the place of the two is still a user name, so that a value goes whole.
    user = rf"(?:(?(bare){MARKER}|{until(site_end)}+)|(?!{site}{site_end}){is_bare}{with_password})"
    return re.compile(rf"{_ADDRESS}{user}(?P<at>{_AT})", re.IGNORECASE)


# In a path, an "&" is a character like any other, and so is a "+" or a "%20" in
# an address that is not encoded.
_USER_IN_PATH = _user_pattern("&", rf"(?(deep)(?:{_SPACE}|{_OUTER_AND})|(?!))")
# In a query, an "&" can start the next value ("?url=https://example.org&via=@me"),
# and always does so after an address that is encoded. The value has a name.
_NEXT_VALUE = "&(?=[^=&@/?#]*+[=&])"
_USER_IN_QUERY = _user_pattern("(?(deep)(?!)|&)", rf"(?:{_NEXT_VALUE}|{_SPACE}|{_OUTER_AND})")
# The path of a link, its query or its fragment, with the sign that starts it.
_PIECE = re.compile(r"[?#]?[^?#]*")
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
# The name of a code that opens a private file for anyone who has the link: "sig"
# (Azure), "X-Amz-Signature" (Amazon), "X-Goog-Signature" (Google storage), "verifier"
# (Canvas), "authkey" (OneDrive), "resourcekey" (Google Drive), "rlkey" (Dropbox).
_FILE_CODE = re.compile(
    r"(?:^|[_-])(?:sig|signature|verifier|authkey|resourcekey|rlkey)(?:$|[_-])", re.IGNORECASE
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
# A character in an attribute's value that is written by its name or its number:
# "&amp;", "&#38;". A name without a ";" is none where a letter, a digit or a "="
# comes next, so "&region=us" stays, although "&reg" is a name. A number can have any
# count of zeros in front. The highest one of a character has seven digits.
_NAMED_CHARACTER = re.compile(
    r"&(?:#(?:0*+(?P<number>\d{1,7})(?!\d)|[xX][\da-fA-F]++);?"
    r"|(?P<name>[A-Za-z][A-Za-z\d]*+(?:;|(?!=))))"
)
# The same attribute written as a locator-shaped label, as Alfa's structured
# target is shown: [value="..."], or [@value="..."] in an XPath. Its value ends at
# the first quote that closes the bracket too, on the same line.
_BRACKET_START = re.compile(
    r"\[\s*+@?(?P<name>[A-Za-z_:][\w:.-]*+)\s*+[~|^$*]?=\s*+(?P<q>\\?[\"'])"
)
_BRACKET_END = {
    quote: re.compile(rf"(?P<close>{re.escape(quote)}\s*[iIsS]?\])|\n|\Z")
    for quote in ('"', "'", '\\"', "\\'")
}
# An attribute inside structured evidence that is still JSON text: one that was
# cut short and no longer parses, or one quoted in a sentence. Its name can also
# come after its value.
_JSON_QUOTE = r"(?=(?P<q>\\?\"))"
_JSON_NAME = r"(?P=q)name(?P=q)\s*:\s*(?P=q)(?P<name>[^\"\\]{1,80})(?P=q)"
_JSON_VALUE = r"(?P=q)value(?P=q)\s*:\s*(?P=q)(?P<val>(?:(?!(?P=q))(?:\\.|.))*+)"
_JSON_ATTRIBUTES = (
    re.compile(rf"{_JSON_QUOTE}{_JSON_NAME}\s*,\s*{_JSON_VALUE}", re.DOTALL),
    re.compile(rf"{_JSON_QUOTE}{_JSON_VALUE}(?P=q)\s*,\s*{_JSON_NAME}", re.DOTALL),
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


def _url_end(text: str, link: re.Match[str], around: Counter[str]) -> int:
    """Where a URL ends in a text. ``link`` is its start.

    Whitespace, a double quote or an angle bracket ends it. So does the mark
    that closes one from before the URL: the ")" of "[text](https://x/?a=1)",
    where ``around`` counts the brackets that are open, or a single quote when
    one stands right before the URL and no letter follows. Any other bracket or
    single quote is a part of it: "?ids[]=1&token=a(b)c", "?q=women's+health".
    """

    start = link.start()
    in_quotes = text[max(start - 1, 0) : start] == "'"
    # No element locator starts with "https://", or with a word and a "?" behind it.
    can_be_locator = not link[0].endswith(("://", "?"))
    inside: Counter[str] = Counter()
    end = len(text)
    for stop in _URL_STOP.finditer(text, start):
        mark = stop[0][0]
        if stop["marker"]:
            continue
        if stop["attribute"] and can_be_locator:
            ends = True
        elif _BRACKET.match(mark):
            ends = not _count_bracket(mark, inside) and around[_OPENS[mark]] > 0
        else:
            ends = mark != "'" or (in_quotes and not text[stop.end() : stop.end() + 1].isalnum())
        if ends:
            end = stop.start()
            break
    # A single quote at the end closes one from earlier in the sentence. After a comma,
    # a sentence or a list of links goes on.
    url = text[start:end]
    words = url.rstrip(".,;:!?")
    return start + len(words.rstrip("'") if words.endswith("'") else url.rstrip(","))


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
        end = _url_end(text, link, around)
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
    #: Whether the code that opens a private file is a secret, too. Not in what a person
    #: wrote, where the link has to open, and not for which links a sign-in scan may open.
    file_codes: bool = True

    def in_url(self, url: str, own_steps: Callable[[str], str]) -> str:
        """A link without the secrets in it. ``own_steps`` are the redactor's, for one link."""

        return self._inside(own_steps(self._without_user(url)))

    def in_text(self, text: str, own_steps: Callable[[str], str]) -> str:
        """A text without the secrets in its links. ``own_steps`` are for a whole text."""

        return _each_link(own_steps(_each_link(text, self._without_user)), self._inside)

    def in_attribute(self, name: str, value: str, own_steps: Callable[[str], str]) -> str | None:
        """An attribute's value without the secrets in its link, or in each of its links.

        ``None`` for an attribute that has no link.
        """

        name = name.strip().lower()
        if name in _LINK_ATTRIBUTES:
            return self.in_url(value, own_steps)
        if name in _LINK_LISTS:
            # The patterns once more, for the whole list: a phone number can have spaces.
            return self.hide_patterns(self.in_list(value, own_steps))
        return None

    def in_list(self, text: str, own_steps: Callable[[str], str]) -> str:
        """A list of links, or a text, without the secrets in each word that is a link."""

        return _LISTED_LINK.sub(lambda link: self.in_url(link[0], own_steps), text)

    def _without_user(self, url: str) -> str:
        """A link with the marker in the place of each user name and password."""

        def in_piece(piece: re.Match[str]) -> str:
            # After "#/" or "#!/" comes a path, on a site that keeps its pages there.
            is_path = piece[0][:1] not in ("?", "#") or piece[0][:2] in ("#/", "#!")
            users = _USER_IN_PATH if is_path else _USER_IN_QUERY
            return users.sub(rf"\g<start>{self.marker}\g<at>", piece[0])

        return _PIECE.sub(in_piece, url)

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
            if self._names_a_secret(named) and not _nothing_left(part[inner.end() :]):
                part = part[: inner.end()] + self.marker
                break
        name, sep, value = part.partition("=")
        # The redactor's own steps have seen a name, or a step of the path, as it
        # is written. Only what it reads as is new.
        if (plain := _decoded(name)) != name and self.hide_patterns(plain) != plain:
            return self.marker
        if sep and (has_user(value) or self._is_private(_decoded(value))):
            return f"{name}={self.marker}"
        return part

    def _names_a_secret(self, name: str) -> bool:
        """Whether a value of this name signs someone in, or opens a file."""

        is_file_code = _FILE_CODE.search(unquote(name)) is not None
        return self.is_secret(name) or (self.file_codes and is_file_code)

    def _is_private(self, value: str) -> bool:
        """Whether a decoded value has a private detail in it."""

        # A "+" is a space in a query, but it can also be a character of a secret.
        return any(self.hide_patterns(text) != text for text in {value, value.replace("+", " ")})


def has_user(value: str) -> bool:
    """Whether a value of a link, as it is written there, has an address with a user name."""

    return _USER_IN_QUERY.search(value) is not None


def has_link(name: str) -> bool:
    """Whether an attribute of this name has a link, or a list of links."""

    return name.strip().lower() in _LINK_ATTRIBUTES | _LINK_LISTS


def each_attribute(
    text: str, hide: Callable[[str, str], str | None], in_plain: Callable[[str], str]
) -> str:
    """A text with ``hide(name, value)`` applied to every attribute in it.

    In element code (``<a href="...">``), in a locator (``[href="..."]``) and in
    structured evidence (``{"name": "href", "value": "..."}``). ``None`` leaves
    the attribute as it is. In element code it is then a text for ``in_plain``.
    """

    if "<" in text and "=" in text:
        # Attributes only inside a tag: "?value=x" in a sentence's link is a
        # query, not an attribute.
        text = _TAG.sub(
            lambda tag: _ATTRIBUTE.sub(lambda one: _in_code(one, hide, in_plain), tag[0]), text
        )
    if "[" in text and "=" in text:
        text = _hide_values(text, _locator_values(text), hide)
    if '"name' in text and '"value' in text:
        for attribute in _JSON_ATTRIBUTES:
            found = ((one["name"], *one.span("val")) for one in attribute.finditer(text))
            text = _hide_values(text, found, hide)
    return text


def _as_read(value: str) -> str:
    """An attribute's value without named characters, as the browser reads it."""

    def read(sign: re.Match[str]) -> str:
        if sign["name"]:
            return html5.get(sign["name"], sign[0])
        # Without the zeros: Python stops at a number with more than 4,300 digits.
        return html.unescape(f"&#{sign['number']};" if sign["number"] else sign[0])

    return _NAMED_CHARACTER.sub(read, value)


def _in_code(
    match: re.Match[str], hide: Callable[[str, str], str | None], in_plain: Callable[[str], str]
) -> str:
    """One attribute of element code."""

    name, eq, quote, cut = match["name"], match["eq"], match["q"], match["oq"]
    raw = match["open"] if cut else match["val"] if quote else match["bare"]
    # Element code writes "&" as "&amp;". Read the value as the browser would,
    # so "?tab=2&amp;session_id=..." is seen as two parts, and write it back
    # escaped. One with nothing to hide keeps its exact characters.
    value = _as_read(raw)
    hidden = hide(name, value) if raw else None
    if hidden is None and value != raw:
        # A text, as it is written first: a "<" would end a link in it, a "&lt;" does not.
        # Then as the browser reads it, where "token&#61;abc" is "token=abc".
        value = _as_read(in_plain(raw))
        hidden = in_plain(value)
    if hidden is None or hidden == value:
        return match[0]
    if value != raw:
        hidden = html.escape(hidden, quote=True)
    if cut:
        return f"{name}{eq}{cut}{hidden}"
    quote = quote or '"'
    return f"{name}{eq}{quote}{hidden}{quote}"


def _locator_values(text: str) -> Iterator[tuple[str, int, int]]:
    """Each value in a locator: its name, and where it starts and ends.

    The end is looked up once for each kind of quote, and not again from every
    "[" before it. So a long text with many brackets that never close is still
    read once.
    """

    position = 0
    ends: dict[str, re.Match[str] | None] = {}
    for start in _BRACKET_START.finditer(text):
        if start.start() < position:
            continue
        end = ends.get(start["q"])
        if end is None or end.start() < start.end():
            end = ends[start["q"]] = _BRACKET_END[start["q"]].search(text, start.end())
        if end is not None and end["close"]:
            yield start["name"], start.end(), end.start()
            position = end.end()


def _hide_values(
    text: str,
    values: Iterable[tuple[str, int, int]],
    hide: Callable[[str, str], str | None],
) -> str:
    """A text with ``hide`` applied to each value in quotes: its name, and where it stands."""

    done: list[str] = []
    position = 0
    for name, start, end in values:
        hidden = hide(name.strip(), text[start:end]) if text[start:end].strip() else None
        if hidden is not None:
            done += [text[position:start], hidden]
            position = end
    return "".join([*done, text[position:]])
