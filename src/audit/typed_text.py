"""Which flagged elements say what somebody typed.

The title of a problem leaves out what somebody typed
(:func:`audit.element_words.element_title`). The code of a flagged editor says
that it is one. The code of a heading in an editor does not: a check keeps the
element's own code, and Alfa no more than the words of a piece of text. The saved
copy of the page has the editor.

So its words are looked for there: in the editors first, then in the rest of the
page. Not the element itself: its locator can be cut off, and it has class names
from the scanned page, which could be made to keep a parser busy for good.

Few pages have an editor (2 in 100 of 11,500 saved copies, 2026-12-24), and a copy is
read as a page only when it has the words that make one.
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from collections.abc import Collection, Iterable

# The other parser (``selectolax.parser``) takes seconds to cut thousands of
# editors out of a page, and an editable table has as many.
from selectolax.lexbor import LexborHTMLParser, LexborNode

from audit.element_words import element_title, is_typed_in
from audit.logging import get_logger

log = get_logger(__name__)

#: One of these is in the code of every editor (:func:`is_typed_in`). A text area
#: needs none of them: no element can be in it.
_EDITORS = (b"contenteditable", b"textbox", b"searchbox")
#: Where a title takes an element's words from, apart from its text.
_LABELS = ("aria-label", "alt", "title", "placeholder")


def typed_findings(conn: sqlite3.Connection, finding_ids: Collection[int]) -> set[int]:
    """Those of these rule-check occurrences whose words somebody typed, or may have.

    On a page with an editor that is also one whose words the saved copy does not
    have at all: they may have been typed after the copy was saved.

    Without a saved copy nobody can tell, and the words stay. Nearly all of them
    are the page's own, a problem needs a name, and the element's code in the same
    report has them anyway. A database from before the copies (migrations not yet
    applied) is such a report.
    """
    # ``evaluation`` imports the modules that import this one.
    from audit.evaluation import saved_copy

    typed: set[int] = set()
    on_copy: dict[tuple[int, str], list[sqlite3.Row]] = defaultdict(list)
    try:
        for row in conn.execute(
            "SELECT id, page_id, revealed_state_key, target_selector, html_snippet "
            "FROM page_a11y_findings WHERE id IN (SELECT value FROM json_each(?))",
            (json.dumps(list(finding_ids)),),
        ):
            on_copy[int(row["page_id"]), str(row["revealed_state_key"] or "")].append(row)
        for (page_id, state_key), rows in on_copy.items():
            copy = saved_copy(conn, page_id, state_key)
            code = copy[0] if copy else b""
            in_small_letters = code.lower()
            if not any(word in in_small_letters for word in _EDITORS):
                continue
            in_editors, elsewhere = _said(code)
            for row in rows:
                title = element_title(
                    str(row["target_selector"] or ""), str(row["html_snippet"] or "")
                )
                words = _without_spaces([title.removesuffix("…")])
                if words in in_editors or words not in elsewhere:
                    typed.add(int(row["id"]))
    except sqlite3.OperationalError as exc:
        log.warning("typed_text.unreadable", error=str(exc))
    return typed


def _said(code: bytes) -> tuple[str, str]:
    """What the editors on a page hold, and what the rest of the page says."""
    page = LexborHTMLParser(code.decode(errors="replace"))
    page.strip_tags(["script", "style", "template"])  # Their code is in no title.
    in_editors, elsewhere = [], []
    for selector in ("[contenteditable]", "[role]", "textarea"):
        # The last one first, because an editor can hold another one.
        for element in reversed(page.css(selector)):
            attributes = {name: value or "" for name, value in element.attributes.items()}
            if not is_typed_in(element.tag or "", attributes):
                continue
            in_editors.append(element.text())
            elsewhere += _labels(element)
            if element.tag != "html":  # The page itself, which cannot be cut out.
                element.decompose()
    elsewhere.append(page.root.text() if page.root else "")
    for element in page.css("[aria-label], [alt], [title], [placeholder], input[value]"):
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
