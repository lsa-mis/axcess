"""The clicks that show an occurrence, in the order to click them.

Click-Through opens a menu, then what is in it, and checks what each click
shows. An occurrence found there keeps the last control's name
(``page_a11y_findings.revealed_by``) and the page state it was in
(``revealed_state_key``). That state was saved with every control clicked to
reach it (``page_dom_states.path_labels``).

After two clicks or more, the last control is not on the page when it loads.
Its name alone cannot be followed, so whatever tells a person how to see an
occurrence names every click. All of them are read here.

**Not every page state is saved**: none in a frame, none past a page's limits
(:mod:`audit.analyzer.interaction.probe`), and none in a report from before
migration 0028. Then only the last control is known, and :func:`known` gives
that.

The names are the scanned page's text. Each export quotes, cuts and escapes
them as it does the rest of that text.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Sequence

from audit.db.schema import has_column


def saved_sql(conn: sqlite3.Connection) -> str:
    """The SQL for an occurrence's saved clicks, where ``page_a11y_findings`` is ``a``.

    For the query that reads the occurrences, so that a long list needs no
    query of its own for them. It gives what :func:`read` reads, or NULL when
    the page state was not saved.

    New code can run for a while against a database whose migrations are still
    to be applied, so a missing column means "not saved" too.
    """
    if not has_column(conn, "page_a11y_findings", "revealed_state_key"):
        return "NULL"
    return (
        "(SELECT d.path_labels FROM page_dom_states d "
        "WHERE d.page_id = a.page_id AND d.state_key = a.revealed_state_key)"
    )


def read(saved: str | None) -> tuple[str, ...] | None:
    """The names saved with a page state, in order. None when they are not known."""
    try:
        names = json.loads(saved or "[]")
    except ValueError:
        return None
    if not isinstance(names, list):
        return None
    return tuple(str(name) for name in names if name) or None


def known(path: Sequence[str] | None, last: str | None) -> tuple[str, ...]:
    """Every click the scan recorded: the whole path, or the last control alone.

    Empty for an occurrence that shows when the page loads.
    """
    return tuple(path or ()) or ((last,) if last else ())


def short_name(name: str, limit: int | None = 40) -> str:
    """A control's name on one line, cut at a word near ``limit``, as the inspector cuts it."""
    text = " ".join(name.split())
    if limit is None or len(text) <= limit:
        return text
    cut = text[:limit]
    space = cut.rfind(" ")
    return (cut[:space] if space > limit / 2 else cut).rstrip(" ·,.;:\u2013-") + "…"


def chain(names: Iterable[str], *, limit: int | None = 40) -> str:
    """The clicks in a few words: “Menu” → “Help”. ``limit=None`` cuts no name."""
    return " → ".join(f"“{short_name(name, limit)}”" for name in names)


def in_a_sentence(names: Iterable[str]) -> str:
    """The clicks after a verb: activate "Menu", then "Help"."""
    return ", then ".join(f'"{name}"' for name in names)
