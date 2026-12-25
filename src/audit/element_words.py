"""A flagged element in words, from what the scan recorded about it.

Three uses, one reading of the element's code:

* :func:`describe_element`: what it is and what it says, for the exports
  ("link containing “Partners” with class “nav”").
* :func:`element_title`: only what it says, for a confirmed problem's title
  while no person has given it one ("Partners"). The page inspector's
  "a repeat of" drop-down and the LSA audit report show the same words,
  because both ask here.
* :func:`tag_and_classes`: what it is made of, for telling whether two
  elements are the same kind (:mod:`audit.repeat_groups`).

The code can stop anywhere, even inside a tag: some checks keep only the first
240 to 600 characters of an element. A tag, a value or a script that was cut
off ends where the code does, so no code is ever read as words. A ">" inside a
value does not end its tag. Browsers write that one as "&gt;", and so does the
parser that the AI checks use, but older reports have the sign itself.

Page text comes out of here. It is untrusted, like the code it came from.
"""

from __future__ import annotations

import html
import json
import re
from typing import Any

#: The longest title a person can give a problem, and so the longest made here.
MAX_TITLE_LENGTH = 60

#: What a tag holds after its name: values in quotation marks, and the rest.
_IN_TAG = r"""(?:[^>"']|"[^"]*(?:"|\Z)|'[^']*(?:'|\Z))*"""
_OPENING = re.compile(rf"<\s*([a-zA-Z][\w:-]*)\b({_IN_TAG})(>|\Z)")
_TAG_NAME = re.compile(r"<(/?)\s*([a-zA-Z][\w:-]*)")
_ATTRIBUTE = re.compile(r"([\w:-]+)\s*=\s*(['\"])(.*?)(\2|\Z)", re.DOTALL)
_TAG = re.compile(rf"<!--.*?(?:-->|\Z)|<{_IN_TAG}(?:>|\Z)", re.DOTALL)
#: A tag that can stand inside a word.
_INLINE = re.compile(
    r"</?(?:a|abbr|b|bdi|bdo|big|code|del|em|font|i|ins|kbd|mark|q|s|samp|small|span|strike"
    r"|strong|tt|u|var|wbr)\b",
    re.IGNORECASE,
)
#: What never parts two words: a comment, and the tags in "1<sup>st</sup>".
_NO_GAP = re.compile(r"<!--|</?su[bp]\b", re.IGNORECASE)
#: Code a browser never shows as text. The first group is its opening tag,
#: which can have words of its own.
_NOT_ITS_WORDS = re.compile(
    rf"(<(script|style|template)\b{_IN_TAG}(?:>|\Z)).*?(?:</\2\s*>|\Z)",
    re.IGNORECASE | re.DOTALL,
)
#: What is left of a letter's code where the code was cut off: "&am" of "&amp;".
_CUT_LETTER = re.compile(r" ?&#?\w*\Z")
#: Tags with nothing inside them, and so with no end to look for.
_NO_END = re.compile("area|base|br|col|embed|hr|img|input|link|meta|source|track|wbr")
#: How Alfa's JSON starts. A CSS selector can start with a bracket too: [href="/"].
_RECORDED = re.compile(r"\s*\[?\s*\{")

#: What an element with no words is called, by its tag.
_NAMELESS = {
    "a": "Link",
    "button": "Button",
    "canvas": "Drawing",
    "form": "Form",
    "iframe": "Frame",
    "img": "Image",
    "label": "Label",
    "li": "List item",
    "main": "Main content",
    "nav": "Navigation",
    "ol": "List",
    "p": "Paragraph",
    "select": "List box",
    "svg": "Drawing",
    "table": "Table",
    "td": "Table cell",
    "th": "Table header",
    "ul": "List",
    "video": "Video",
}
_NAMELESS_INPUT = {
    "button": "Button",
    "checkbox": "Checkbox",
    "image": "Button",
    "radio": "Radio button",
    "reset": "Button",
    "submit": "Button",
}
_TYPED_IN = "Text field"
_WHOLE_PAGE = "The whole page"


def shorten(text: str, limit: int) -> str:
    if not text:
        return ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def opening_tag(snippet: str) -> tuple[str, dict[str, str]]:
    """The tag that starts ``snippet``, in lower case, and its attributes."""
    found = _OPENING.search(snippet)
    if found is None:
        return "", {}
    return found[1].lower(), {
        name.lower(): html.unescape(value.strip())
        for name, _quote, value, _end in _ATTRIBUTE.findall(found[2])
    }


def _classes_in(snippet: str) -> str | None:
    """The classes in the tag that starts ``snippet``, or None when it stops before they end."""
    found = _OPENING.search(snippet)
    if found is None:
        return None
    for name, _quote, value, end in _ATTRIBUTE.findall(found[2]):
        if name.lower() == "class":
            return html.unescape(value) if end else None
    return "" if found[3] else None


def recorded_target(selector: str) -> dict[str, Any] | None:
    """The element as the rule check (Alfa) records it, or None for a CSS selector.

    Alfa names an element with JSON (its tag, its attributes, its path), not
    with a selector. ``{}`` stands for JSON that cannot be read.
    """
    if _RECORDED.match(selector) is None:
        return None
    try:
        target = json.loads(selector)
    except (TypeError, ValueError):
        return {}
    if isinstance(target, list) and target:
        target = target[0]
    return target if isinstance(target, dict) else {}


def recorded_attributes(target: dict[str, Any]) -> dict[str, str]:
    """The attributes in what :func:`recorded_target` gives."""
    listed = target.get("attributes")
    return {
        str(item.get("name") or "").lower(): str(item.get("value") or "")
        for item in (listed if isinstance(listed, list) else [])
        if isinstance(item, dict) and item.get("name")
    }


#: How many of an element's attributes Alfa's record keeps. It ends a value that
#: it cut in "…" (``alfa_runner/evidence.mjs``).
_ATTRIBUTES_RECORDED = 2


def _classes_recorded(target: dict[str, Any]) -> str | None:
    """The classes in what :func:`recorded_target` gives, or None when some can be missing."""
    attributes = recorded_attributes(target)
    classes = attributes.get("class")
    if classes is None:
        return "" if len(attributes) < _ATTRIBUTES_RECORDED else None
    return None if classes.endswith("…") else classes


def tag_and_classes(selector: str, html_snippet: str) -> list[str] | None:
    """An element's tag, then its classes in order: what two of one kind share.

    None when the scan did not keep all of that. What was left out can be the
    difference between a menu and a footer, so nobody can say what it is like.
    """
    target = recorded_target(selector)
    if target is None:
        tag, classes = opening_tag(html_snippet)[0], _classes_in(html_snippet)
    else:
        # A piece of text and the whole page have a type, and no tag.
        tag = str(target.get("name") or target.get("type") or "").lower()
        classes = _classes_recorded(target)
    return [tag, *sorted(classes.split())] if tag and classes is not None else None


def _recorded_text(target: dict[str, Any]) -> str:
    """The text right inside a recorded element, on one line. Alfa's record of an
    element has had its text only in older reports (``alfa_runner/evidence.mjs``)."""
    if target.get("text"):
        return " ".join(str(target["text"]).split())
    children = target.get("children")
    parts = [
        str(child.get("data") or "")
        for child in (children if isinstance(children, list) else [])
        if isinstance(child, dict) and child.get("type") == "text"
    ]
    return " ".join(" ".join(parts).split())


def _gap(tag: re.Match[str]) -> str:
    """What this tag leaves between the text before it and the text after it.

    A space, or nothing inside a word: "P<span>art</span>ners". The code does
    not say which it is, but the letter after an inline tag does: a small one
    goes on with the word. A browser puts no space at any inline tag. Here most
    leave one, because pages keep "<span>Partners</span><span>Nov 3</span>"
    apart with their style, which is not in the recorded code. Counted on saved
    pages of real sites (2026-12-24): a small letter after one inline tag went
    on with the word 33 times in 42, a capital 2 in 51, and the next inline
    element 7 in 201.
    """
    if _NO_GAP.match(tag[0]):
        return ""
    code, (start, end) = tag.string, tag.span()
    in_a_word = code[start - 1 : start].isalnum() and code[end : end + 1].islower()
    return "" if in_a_word and _INLINE.match(tag[0]) else " "


def _visible_text(snippet: str) -> str:
    return " ".join(html.unescape(_TAG.sub(_gap, snippet)).split())


def _alt_text(tag: str, attrs: dict[str, str]) -> str:
    """The alt text of an image. On any other element, nobody hears or sees it."""
    image = tag in {"img", "area"} or (tag == "input" and attrs.get("type", "").lower() == "image")
    return attrs.get("alt", "") if image else ""


def _alt_text_inside(snippet: str) -> str:
    """The alt text of the first image in this code whose alt text says something."""
    tags = (tag[0] for tag in _TAG.finditer(snippet) if _TAG_NAME.match(tag[0]))
    return next((said for tag in tags if (said := _alt_text(*opening_tag(tag)))), "")


def _cut_at_word(text: str, limit: int) -> str:
    """``text`` on one line, cut after a whole word where there is one to cut at."""
    flat = " ".join(text.split())
    if len(flat) <= limit:
        return flat
    cut = flat[: limit - 1]
    space = cut.rfind(" ")
    return (cut[:space] if space > limit // 2 else cut).rstrip(" ·,.;:\u2013-") + "…"


def title_from(*words: str | None) -> str:
    """The first of these that says anything, short enough for a title, or ""."""
    said = next((text for text in words if text and text.strip()), "")
    return _cut_at_word(said, MAX_TITLE_LENGTH)


def image_title(alt_text: str | None, text_in_image: str | None, *, typed: bool = False) -> str:
    """An image's alt text, or the text in it, or "Image".

    ``typed``: it is in a field, or may be, so somebody put it there and typed its
    alt text. It then counts as saying nothing, as in :func:`element_title`.
    """
    says = () if typed else (alt_text, text_in_image)
    return title_from(*says) or _NAMELESS["img"]


def is_typed_in(tag: str, attrs: dict[str, str]) -> bool:
    """A text area, or an editor. Recorded code gives every attribute a value, so
    one that is only there, as ``contenteditable`` can be, has an empty one.

    A role can be a list, for browsers that do not know the first one in it. One
    of these in any place is enough.
    """
    return (
        tag == "textarea"
        or not {"textbox", "searchbox"}.isdisjoint(attrs.get("role", "").lower().split())
        or attrs.get("contenteditable", "false").lower() != "false"
    )


def _without_typed_text(code: str) -> str:
    """``code`` without what is typed in the text areas and editors in it.

    Their own tags stay, which can have words of their own. An editor can hold
    tags like its own, so its end is found by counting them. One that was cut
    off has none, and then nothing after it can be told from what is typed.
    """
    kept: list[str] = []
    start = depth = 0
    editor = ""
    for tag in _TAG.finditer(code):
        named = _TAG_NAME.match(tag[0])
        if named is None:
            continue  # A comment.
        closes, name = bool(named[1]), named[2].lower()
        if editor:
            if name == editor:
                depth += -1 if closes else 1
            if depth == 0:
                start, editor = tag.start(), ""
        elif not (closes or _NO_END.fullmatch(name)) and is_typed_in(*opening_tag(tag[0])):
            kept.append(code[start : tag.end()])
            editor, depth = name, 1
    return "".join(kept) + ("" if editor else code[start:])


def element_title(selector: str, html_snippet: str, *, typed: bool = False) -> str:
    """What the element says, or what it is when it says nothing. Never empty.

    In the order a browser would name it by, as far as the recorded code
    tells: its label, its text, the alt text of an image inside it, its
    tooltip, then its kind ("Link"). Not its class, ID or address: those are
    code, not words. Not what is typed in it, or in a field inside it: that is
    a person's own, and says nothing about the element. Words that were cut
    off end in "…".

    ``typed``: it is in a field itself, or may be, so somebody may have typed what
    it says. It then counts as saying nothing. Its own code does not tell
    (:mod:`audit.typed_text`).
    """
    target = recorded_target(selector)
    if target is not None:
        kind = str(target.get("type") or "")
        if kind == "document":
            return _WHOLE_PAGE
        if kind == "text":
            # Alfa names what is typed in a text area on its own. Its path says so.
            if "/textarea[" in str(target.get("path") or ""):
                return _TYPED_IN
            return title_from("" if typed else str(target.get("data") or "")) or "Text"
        tag, attrs = str(target.get("name") or "").lower(), recorded_attributes(target)
        text = _recorded_text(target)
    else:
        code = " ".join(html_snippet.split())
        if code and not code.endswith((">", "…")):
            code = _CUT_LETTER.sub("", code) + "…"
        snippet = _without_typed_text(_NOT_ITS_WORDS.sub(r"\1", code))
        tag, attrs = opening_tag(snippet)
        text = _visible_text(snippet) or _alt_text_inside(snippet)
    if tag in {"html", "body"}:
        return _WHOLE_PAGE
    label = attrs.get("aria-label") or _alt_text(tag, attrs)
    if tag == "input":
        kind = attrs.get("type", "text").lower()
        words = attrs.get("value", "") if kind in {"button", "submit", "reset"} else ""
        nameless = _NAMELESS_INPUT.get(kind, _TYPED_IN)
    elif is_typed_in(tag, attrs):
        words, nameless = "", _TYPED_IN
    else:
        heading = re.fullmatch(r"h([1-6])", tag)
        words = text
        nameless = f"Heading level {heading[1]}" if heading else _NAMELESS.get(tag, "")
    says = () if typed else (label, words, attrs.get("title"), attrs.get("placeholder"))
    return title_from(*says) or nameless or "Part of the page"


def describe_element(selector: str, html_snippet: str) -> str:
    """Describe an observed DOM target without guessing visual coordinates.

    For an element named by a CSS selector. One that Alfa recorded has words of
    its own (:func:`audit.analyzer.alfa_evidence.humanize_target`).
    """
    snippet = " ".join(html_snippet.split())
    tag, attrs = opening_tag(snippet)

    kind = {
        "a": "link",
        "button": "button",
        "img": "image",
        "input": f"{attrs.get('type', 'text')} input",
        "select": "selection control",
        "textarea": "text area",
        "label": "form label",
        "h1": "level 1 heading",
        "h2": "level 2 heading",
        "h3": "level 3 heading",
        "h4": "level 4 heading",
        "nav": "navigation region",
        "main": "main content region",
        "aside": "complementary region",
        "table": "table",
        "li": "list item",
        "p": "paragraph",
        "span": "text element",
        "div": "content container",
    }.get(tag, f"{tag} element" if tag else "affected element")

    accessible_label = attrs.get("aria-label") or attrs.get("alt") or attrs.get("title")
    visible_text = shorten(_visible_text(snippet), 60)
    if accessible_label:
        description = f"{kind} labeled “{shorten(accessible_label, 60)}”"
    elif visible_text and tag not in {"input", "img"}:
        description = f"{kind} containing “{visible_text}”"
    elif attrs.get("name"):
        description = f"{kind} named “{shorten(attrs['name'], 60)}”"
    elif attrs.get("placeholder"):
        description = f"{kind} with placeholder “{shorten(attrs['placeholder'], 60)}”"
    else:
        description = kind.capitalize()

    if attrs.get("id"):
        description += f" with ID “{shorten(attrs['id'], 50)}”"
    elif attrs.get("class"):
        classes = " ".join(attrs["class"].split()[:3])
        description += f" with class “{shorten(classes, 60)}”"
    elif selector:
        description += " identified by the recorded page selector"
    return description
