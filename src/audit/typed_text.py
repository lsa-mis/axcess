"""Which flagged elements and images say what somebody typed.

The title of a problem leaves out what somebody typed
(:func:`audit.element_words.element_title`). The code of a flagged editor says
that it is one. The code of a heading in an editor does not: a check keeps the
element's own code, and Alfa no more than the words of a piece of text. What was
saved of the page has the editor: the copy of the page, or that of a frame on it.
Some editors are a page of their own in a frame, and Alfa and Click-Through look
into frames.

So its words are looked for there: in the editors first, then in the rest of the
page and its frames. Not the element itself: its locator can be cut off, does not
say which frame it is in, and has class names from the scanned page, which could be
made to keep a parser busy for good.

An image has a number instead of a locator, its place among the images of the
page. So it is looked up itself, and its words are not: the text in a picture is
in no page's code.

A scan can read a page twice. It keeps what it found both times, but only the last
copy. So what it found before may have been in an editor that is gone.

A database can be from before the saved copies. It is asked for that, and no error is
taken for an answer: one that is locked gives the same kind of error as one without
them, and then what somebody typed showed (2026-12-24).

Few pages have an editor (2 in 100 of 11,500 saved copies, 2026-12-24). A copy is read
as a page only when it has the words that make one, or to look up an image.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Collection, Iterable, Mapping
from itertools import groupby
from operator import itemgetter
from typing import TYPE_CHECKING, Any

# The other parser (``selectolax.parser``) takes seconds to cut thousands of
# editors out of a page, and an editable table has as many.
from selectolax.lexbor import LexborHTMLParser, LexborNode

from audit.db.schema import has_column
from audit.element_words import element_title, is_typed_in
from audit.extractor.html_images import ImageElement
from audit.extractor.places import in_editor
from audit.extractor.svg_text import SvgElement
from audit.image_addresses import file_address

if TYPE_CHECKING:
    from audit.evaluation import SavedPage

#: One of these is in the code of every editor (:func:`is_typed_in`). A text area
#: needs none of them: no element can be in it.
_EDITORS = (b"contenteditable", b"textbox", b"searchbox")
#: A letter as its number, in small letters: "&#98;" or "&#x62;", also without the ";".
_NUMBER = re.compile(rb"&#(?:0*(\d{2,3})(?!\d)|x0*([0-9a-f]{2})(?![0-9a-f]));?")
#: Where a title takes an element's words from, apart from its text.
_LABELS = ("aria-label", "alt", "title", "placeholder")
_LABELLED = "[aria-label], [alt], [title], [placeholder], input[value]"


def typed_findings(
    conn: sqlite3.Connection, finding_ids: Collection[int], page: SavedPage | None = None
) -> set[int]:
    """Those of these rule-check occurrences whose words somebody typed, or may have.

    May have: nothing that was saved has its words, on a page with an editor or in any
    page state. A click often opens an editor, and one that opens in a frame is not
    saved. Nor is every page state: never one in a frame, and only so many of a page. The
    words stayed then, when the page had no editor as it loaded (2026-12-24).

    Or the scan read the page again and has not found the element since. The page can say
    the words itself by now, and that does not tell whether they were in an editor then.

    Without a saved copy of a page nobody can tell, and what was found as it loaded keeps
    its words. Nearly all of them are the page's own, a problem needs a name, and the
    element's code in the same report has them anyway.

    ``page``: the page they are on, for a caller that reads its copy too.
    """
    # ``evaluation`` imports the modules that import this one.
    from audit.evaluation import SavedPage, saved_copy, saved_frames

    if not has_column(conn, "page_a11y_findings", "revealed_state_key"):
        return set()
    # Not ``<=``: one occurrence in five is stored in the same second as its page. What
    # only an earlier reading found is dated before that second (``upsert_page``).
    query = """
        SELECT f.id, f.scan_id, f.page_id, f.target_selector, f.html_snippet,
               f.created_at < p.fetched_at AS read_again,
               COALESCE(f.revealed_state_key, '') AS state_key
          FROM page_a11y_findings f JOIN pages p ON p.id = f.page_id
         WHERE f.id IN (SELECT value FROM json_each(?))
         ORDER BY f.page_id, state_key
        """
    found = conn.execute(query, (json.dumps(list(finding_ids)),)).fetchall()
    typed = {int(row["id"]) for row in found if row["read_again"]}
    for (scan_id, page_id), on_page in groupby(found, itemgetter("scan_id", "page_id")):
        saved = page if page and page.id == page_id else SavedPage(conn, page_id)
        frames = saved_frames(conn, scan_id, page_id)
        in_frames: list[tuple[str, str]] = []
        for state_key, in_state in groupby(on_page, itemgetter("state_key")):
            copy = saved_copy(conn, page_id, state_key) if state_key else saved.copy
            top = [copy[0]] if copy else []
            if not state_key and not any(map(_can_have_an_editor, (*top, *frames))):
                continue
            in_frames = in_frames or [_said(code) for code in frames]
            said = [*map(_said, top), *in_frames]
            typed.update(row["id"] for row in in_state if _is_typed(row, said))
    return typed


def _is_typed(row: Mapping[str, Any], said: Collection[tuple[str, str]]) -> bool:
    """Whether an editor holds the words of this element, or nothing at all has them."""
    title = element_title(str(row["target_selector"] or ""), str(row["html_snippet"] or ""))
    words = _without_spaces([title.removesuffix("…")])
    return any(words in in_editors for in_editors, _ in said) or not any(
        words in elsewhere for _, elsewhere in said
    )


def typed_images(
    conn: sqlite3.Connection, page_image_ids: Collection[int], page: SavedPage | None = None
) -> set[int]:
    """Those of these images on a page that are in an editor, or may be.

    May be: nothing says that the saved copy has this same image at its place.
    Without a saved copy nobody can tell, not even that the page was read again: a scan
    does not keep when it found an image. Nor can they where the image's own address is
    not known and the page has no editor.

    ``page``: as in :func:`typed_findings`.
    """
    from audit.evaluation import SavedPage

    if not has_column(conn, "pages", "rendered_html"):
        return set()
    address = "src_url" if has_column(conn, "page_images", "src_url") else "NULL"
    # All images of each page, because two files can have one address at one place.
    # The file changed between two readings, and the copy does not say which it is.
    query = f"""
        SELECT id, page_id, position, alt_text, context_snippet,
               {address} IS NOT NULL AS has_address,
               CASE COUNT(*) OVER (PARTITION BY page_id, position, {address})
                    WHEN 1 THEN {address} END AS address
          FROM page_images
         WHERE page_id IN (SELECT page_id FROM page_images
                            WHERE id IN (SELECT value FROM json_each(?)))
         ORDER BY page_id
        """  # noqa: S608, a fixed expression
    typed: set[int] = set()
    placed = conn.execute(query, (json.dumps(list(page_image_ids)),)).fetchall()
    for page_id, on_page in groupby(placed, itemgetter("page_id")):
        saved = page if page and page.id == page_id else SavedPage(conn, page_id)
        rows = list(on_page)
        if saved.copy is None:
            continue
        if any(row["has_address"] for row in rows) or _can_have_an_editor(saved.copy[0]):
            typed.update(
                row["id"]
                for row, element in zip(rows, saved.elements_of(rows), strict=True)
                if element is None or element.in_editor or not _same_image(row, element)
            )
    return typed.intersection(page_image_ids)


def _same_image(row: Mapping[str, Any], element: ImageElement | SvgElement) -> bool:
    """Whether what the copy has at an image's place is that image, not another like it.

    The page can have changed since the image was found, and many images have the
    same alt text, or none.
    """
    if isinstance(element, SvgElement):  # It has no address.
        return bool(row["alt_text"] == element.alt_context)
    return bool(row["address"] == file_address(element.url))


def _can_have_an_editor(code: bytes) -> bool:
    """Whether one of the words that make an editor is in this copy.

    A browser writes them in plain letters. Where none read the page, its own source was
    saved, and the AI checks ran on that. There a role can have the number of a letter,
    ``text&#98;ox``, and in UTF-16 each letter has an empty byte beside it. What somebody
    typed then named the problem (2026-12-24).
    """
    in_small_letters = _NUMBER.sub(_letter, code.replace(b"\0", b"").lower())
    return any(word in in_small_letters for word in _EDITORS)


def _letter(number: re.Match[bytes]) -> bytes:
    decimal, hexadecimal = number.groups()
    return chr(int(decimal) if decimal else int(hexadecimal, 16)).lower().encode()


def _said(code: bytes) -> tuple[str, str]:
    """What the editors on a page hold, and what the rest of the page says."""
    encoding = "utf-16" if b"\0" in code[:8] else "utf-8"
    page = LexborHTMLParser(code.decode(encoding, errors="replace"))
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
