"""Which flagged elements and images say what somebody typed.

The title of a problem leaves out what somebody typed
(:func:`audit.element_words.element_title`). The code of a flagged editor says
that it is one. The code of a heading in an editor does not: a check keeps the
element's own code, and Alfa no more than the words of a piece of text. The saved
copy of the page has the editor.

So its words are looked for there: in the editors first, then in the rest of the
page. Not the element itself: its locator can be cut off, and it has class names
from the scanned page, which could be made to keep a parser busy for good.

An image has a number instead of a locator, its place among the images of the
page. So it is looked up itself, and its words are not: the text in a picture is
in no page's code.

Few pages have an editor (2 in 100 of 11,500 saved copies, 2026-12-24), and a copy is
read as a page only when it has the words that make one.
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator
from typing import Any

# The other parser (``selectolax.parser``) takes seconds to cut thousands of
# editors out of a page, and an editable table has as many.
from selectolax.lexbor import LexborHTMLParser, LexborNode

from audit.element_words import element_title, is_typed_in
from audit.extractor.places import in_editor
from audit.logging import get_logger

log = get_logger(__name__)

#: One of these is in the code of every editor (:func:`is_typed_in`). A text area
#: needs none of them: no element can be in it.
_EDITORS = (b"contenteditable", b"textbox", b"searchbox")
#: Where a title takes an element's words from, apart from its text.
_LABELS = ("aria-label", "alt", "title", "placeholder")
_LABELLED = "[aria-label], [alt], [title], [placeholder], input[value]"


def typed_findings(conn: sqlite3.Connection, finding_ids: Collection[int]) -> set[int]:
    """Those of these rule-check occurrences whose words somebody typed, or may have.

    On a page with an editor that is also one whose words the saved copy does not
    have at all: they may have been typed after the copy was saved.

    Without a saved copy nobody can tell, and the words stay. Nearly all of them
    are the page's own, a problem needs a name, and the element's code in the same
    report has them anyway.
    """
    typed: set[int] = set()
    query = (
        "SELECT id, page_id, revealed_state_key AS state_key, target_selector, html_snippet "
        "FROM page_a11y_findings WHERE id IN (SELECT value FROM json_each(?))"
    )
    for (code, _address), rows in _with_an_editor(conn, query, finding_ids):
        in_editors, elsewhere = _said(code)
        for row in rows:
            title = element_title(str(row["target_selector"] or ""), str(row["html_snippet"] or ""))
            words = _without_spaces([title.removesuffix("…")])
            if words in in_editors or words not in elsewhere:
                typed.add(int(row["id"]))
    return typed


def typed_images(conn: sqlite3.Connection, page_image_ids: Collection[int]) -> set[int]:
    """Those of these images on a page that are in an editor, or may be.

    May be: the page has an editor, and the saved copy has another image, or none,
    at this one's place. Without a saved copy nobody can tell, as above.
    """
    # ``evaluation`` imports the modules that import this one.
    from audit.evaluation import images_on_copy

    query = (
        "SELECT id, page_id, NULL AS state_key, position, alt_text, context_snippet "
        "FROM page_images WHERE id IN (SELECT value FROM json_each(?))"
    )
    return {
        int(row["id"])
        for copy, rows in _with_an_editor(conn, query, page_image_ids)
        for row, element in zip(rows, images_on_copy(*copy, rows), strict=True)
        if element is None or element.in_editor
    }


def _with_an_editor(
    conn: sqlite3.Connection, query: str, ids: Collection[int]
) -> Iterator[tuple[tuple[bytes, str], list[dict[str, Any]]]]:
    """Each saved copy that can have an editor, and those of these rows that are on it.

    A database from before the copies (migrations not yet applied) has none.
    """
    from audit.evaluation import saved_copy

    on_copy: dict[tuple[int, str], list[dict[str, Any]]] = defaultdict(list)
    try:
        for row in conn.execute(query, (json.dumps(list(ids)),)):
            on_copy[int(row["page_id"]), str(row["state_key"] or "")].append(dict(row))
        for (page_id, state_key), rows in on_copy.items():
            copy = saved_copy(conn, page_id, state_key)
            if copy is not None and _can_have_an_editor(copy[0]):
                yield copy, rows
    except sqlite3.OperationalError as exc:
        log.warning("typed_text.unreadable", error=str(exc))


def _can_have_an_editor(code: bytes) -> bool:
    in_small_letters = code.lower()
    return any(word in in_small_letters for word in _EDITORS)


def _said(code: bytes) -> tuple[str, str]:
    """What the editors on a page hold, and what the rest of the page says."""
    page = LexborHTMLParser(code.decode(errors="replace"))
    page.strip_tags(["script", "style", "template"])  # Their code is in no title.
    in_editors: list[str] = []
    elsewhere: list[str] = []
    for selector in ("[contenteditable]", "[role]", "textarea"):
        # The last one first, because an editor can hold another one.
        for element in reversed(page.css(selector)):
            attributes = {name: value or "" for name, value in element.attributes.items()}
            if not is_typed_in(element.tag or "", attributes):
                continue
            in_editors.append(element.text())
            for labelled in element.css(_LABELLED):
                # The editor is one of them. Its own label is the page's, unless
                # it is in another editor.
                own = labelled == element and not in_editor(element)
                (elsewhere if own else in_editors).extend(_labels(labelled))
            if element.tag != "html":  # The page itself, which cannot be cut out.
                element.decompose()
    elsewhere.append(page.root.text() if page.root else "")
    for element in page.css(_LABELLED):
        elsewhere += _labels(element)
    return _without_spaces(in_editors), _without_spaces(elsewhere)


def _labels(element: LexborNode) -> list[str]:
    """What an element is called in its own code."""
    attributes = element.attributes
    # A button can have its words as its value. In a text field that is typed.
    button = (attributes.get("type") or "").lower() in {"button", "submit", "reset"}
    names = (*_LABELS, "value") if button else _LABELS
    return [attributes.get(name) or "" for name in names]


def _without_spaces(texts: Iterable[str]) -> str:
    """These texts, a line for each. A title has a space where only a style keeps
    two words apart, and the page's text has none there."""
    return "\n".join("".join(text.split()) for text in texts)
