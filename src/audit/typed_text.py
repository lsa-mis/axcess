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

A scan can read a page twice. It keeps what it found both times, but only the last
copy. So what this copy does not have may have been in an editor that is gone. When
the last reading kept no copy, that is everything it found before.

Few pages have an editor (2 in 100 of 11,500 saved copies, 2026-12-24). A copy is read
as a page when it has the words that make one, or when a row asks for a ``look``.
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping
from typing import Any

# The other parser (``selectolax.parser``) takes seconds to cut thousands of
# editors out of a page, and an editable table has as many.
from selectolax.lexbor import LexborHTMLParser, LexborNode

from audit.db.schema import has_column
from audit.element_words import element_title, is_typed_in
from audit.extractor.html_images import ImageElement
from audit.extractor.places import in_editor
from audit.extractor.svg_text import SvgElement
from audit.image_addresses import file_address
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

    May have: the saved copy does not have its words at all. That counts on a page
    with an editor, and where the scan read the page again after it found the element.

    Without a saved copy nobody can tell, and the words stay. Nearly all of them
    are the page's own, a problem needs a name, and the element's code in the same
    report has them anyway. But not where the page was read again, and that reading
    kept no copy, or none of the element's page state. The copy from before can have
    shown an editor, and a title without the words got them back (2026-12-24).
    """
    typed: set[int] = set()
    # Not ``<=``: one result in five is from the same second as its page's only reading,
    # and 924 real titles would lose their words (2026-12-24). What ``<`` misses is a page
    # read again in the very second that its results were stored: none of 12,883 real ones.
    query = """
        SELECT f.id, f.page_id, f.revealed_state_key AS state_key, f.target_selector,
               f.html_snippet, f.created_at < p.fetched_at AS look
          FROM page_a11y_findings f JOIN pages p ON p.id = f.page_id
         WHERE f.id IN (SELECT value FROM json_each(?))
        """
    for copy, rows in _copies_to_read(conn, query, finding_ids):
        if copy is None:
            typed.update(int(row["id"]) for row in rows if row["look"])
            continue
        in_editors, elsewhere = _said(copy[0])
        for row in rows:
            title = element_title(str(row["target_selector"] or ""), str(row["html_snippet"] or ""))
            words = _without_spaces([title.removesuffix("…")])
            if words in in_editors or words not in elsewhere:
                typed.add(int(row["id"]))
    return typed


def typed_images(conn: sqlite3.Connection, page_image_ids: Collection[int]) -> set[int]:
    """Those of these images on a page that are in an editor, or may be.

    May be: nothing says that the saved copy has this same image at its place.
    Without a saved copy nobody can tell, not even that the page was read again: a scan
    does not keep when it found an image. Nor can they where the image's own address is
    not known and the page has no editor.
    """
    # ``evaluation`` imports the modules that import this one.
    from audit.evaluation import images_on_copy

    address = "src_url" if has_column(conn, "page_images", "src_url") else "NULL"
    # All images of each page, because two files can have one address at one place.
    # The file changed between two readings, and the copy does not say which it is.
    query = f"""
        SELECT id, page_id, NULL AS state_key, position, alt_text, context_snippet,
               {address} IS NOT NULL AS look,
               CASE COUNT(*) OVER (PARTITION BY page_id, position, {address})
                    WHEN 1 THEN {address} END AS address
          FROM page_images
         WHERE page_id IN (SELECT page_id FROM page_images
                            WHERE id IN (SELECT value FROM json_each(?)))
        """  # noqa: S608, a fixed expression
    typed = {
        int(row["id"])
        for copy, rows in _copies_to_read(conn, query, page_image_ids)
        if copy is not None
        for row, element in zip(rows, images_on_copy(*copy, rows), strict=True)
        if element is None or element.in_editor or not _same_image(row, element)
    }
    return typed.intersection(page_image_ids)


def _same_image(row: Mapping[str, Any], element: ImageElement | SvgElement) -> bool:
    """Whether what the copy has at an image's place is that image, not another like it.

    The page can have changed since the image was found, and many images have the
    same alt text, or none.
    """
    if isinstance(element, SvgElement):  # It has no address.
        return bool(row["alt_text"] == element.alt_context)
    return bool(row["address"] == file_address(element.url))


def _copies_to_read(
    conn: sqlite3.Connection, query: str, ids: Collection[int]
) -> Iterator[tuple[tuple[bytes, str] | None, list[dict[str, Any]]]]:
    """Each saved copy that can have an editor, or has a row that asks for a ``look``,
    with those of these rows that are on it. None for a copy that is not there.

    A database from before the copies (migrations not yet applied) has none.
    """
    from audit.evaluation import saved_copy

    on_copy: dict[tuple[int, str], list[dict[str, Any]]] = defaultdict(list)
    try:
        for row in conn.execute(query, (json.dumps(list(ids)),)):
            on_copy[int(row["page_id"]), str(row["state_key"] or "")].append(dict(row))
        for (page_id, state_key), rows in on_copy.items():
            copy = saved_copy(conn, page_id, state_key)
            asked = any(row["look"] for row in rows)
            if asked or (copy is not None and _can_have_an_editor(copy[0])):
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
