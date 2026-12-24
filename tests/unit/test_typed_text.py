"""Which flagged elements say what somebody typed.

Their own code does not tell. The saved copy of the page does, and a page state
has a copy of its own. The title is then what the element is, never its words
(``test_element_words.py``).
"""

from __future__ import annotations

import gzip
import json
import sqlite3

import pytest
from support.rich_scan import dom_finding

from audit.analyzer.interaction.base import StateCapture
from audit.db import repo
from audit.repeat_groups import load_facts

SAYS = "My loan was declined"
HEADING = f"<h2>{SAYS}</h2>"
EDITOR = f'<div contenteditable="true">{HEADING}</div>'
WHAT_IT_IS = "Heading level 2"
ALFA = json.dumps({"type": "text", "data": SAYS, "path": "/html[1]/body[1]/div[1]/h2[1]/text()[1]"})


def _title(
    conn: sqlite3.Connection,
    copy: str | bytes | None,
    code: str = HEADING,
    *,
    target: str = "h2",
    in_state: str | None = None,
    state_copy: str | None = None,
) -> str:
    """What an element with this code is named by, on a page with this saved copy.

    With ``in_state``, it was flagged in that page state. The page has one state
    with a copy, "open", if ``state_copy`` is given.
    """
    scan_id = int(
        conn.execute(
            "INSERT INTO scans (seed_url, status, config_json) "
            "VALUES ('https://a.test/', 'completed', '{}')"
        ).lastrowid
        or 0
    )
    page_id = repo.upsert_page(
        conn,
        scan_id=scan_id,
        url_normalized="https://a.test/",
        status_code=200,
        title="Write",
        render_mode="js",
        html_hash="1",
        rendered_html=gzip.compress(copy.encode()) if isinstance(copy, str) else copy,
    )
    if state_copy is not None:
        opened = StateCapture(
            state_key="open",
            revealed_by="Write",
            path_labels=("Write",),
            html=gzip.compress(state_copy.encode()),
        )
        repo.replace_page_dom_states(conn, scan_id=scan_id, page_id=page_id, states=[opened])
    dom_finding(
        conn,
        scan_id=scan_id,
        page_id=page_id,
        rule_id="color-contrast",
        help_text="Text must be easy to read",
        target=target,
        impact="serious",
        html_snippet=code,
    )
    [number] = conn.execute("SELECT MAX(id) FROM page_a11y_findings").fetchone()
    conn.execute(
        "UPDATE page_a11y_findings SET revealed_state_key = ? WHERE id = ?", (in_state, number)
    )
    facts, _images = load_facts(conn, scan_id, finding_ids=[number])
    return facts[number].words


@pytest.mark.parametrize(
    "copy",
    [
        EDITOR,
        f"<DIV contentEditable><section>{HEADING}</section></DIV>",
        f'<div role="group TextBox">{HEADING}</div>',
        f'<div role="textbox"><p>Hello</p><div contenteditable="">{HEADING}</div>Bye</div>',
        f"<html contenteditable><body>{HEADING}</body></html>",
        # As the page has it now: in two pieces, with other spaces.
        '<div contenteditable=""><h2>My <b>loan</b>\n was&nbsp;declined</h2></div>',
        # The page says it too, but this one can be the editor's.
        HEADING + EDITOR,
        # Not on the page any more, or not yet. It may have been in the editor.
        '<h2>Write to us</h2><div contenteditable=""></div>',
    ],
    ids=[
        "an editor",
        "capitals",
        "a list of roles",
        "an editor in an editor",
        "the whole page",
        "other spaces",
        "outside too",
        "nowhere",
    ],
)
def test_what_somebody_typed_names_no_problem(tmp_db: sqlite3.Connection, copy: str) -> None:
    """It did: the code of a heading does not say what is around it (2026-12-24)."""
    assert _title(tmp_db, copy) == WHAT_IT_IS
    assert _title(tmp_db, copy, "", target=ALFA) == "Text"


@pytest.mark.parametrize(
    ("code", "title"),
    [
        (f"<h2>{SAYS}, and I do not know why. What can I do now?</h2>", WHAT_IT_IS),
        (f'<a href="/x"><img alt="{SAYS}"></a>', "Link"),
        (f'<p title="{SAYS}"></p>', "Paragraph"),
        ("<h2></h2>", WHAT_IT_IS),
    ],
    ids=["cut off in the title", "alt text", "tooltip", "nothing"],
)
def test_typed_words_are_known_when_cut_off_or_in_a_label(
    tmp_db: sqlite3.Connection, code: str, title: str
) -> None:
    copy = f'<h2>Write to us</h2><div contenteditable="">{code}</div>'
    assert _title(tmp_db, copy, code) == title


@pytest.mark.parametrize(
    ("code", "title"),
    [
        ("<h2>Write to <b>us</b></h2>", "Write to us"),
        ("<a><span>Partners</span><span>Nov 3</span></a>", "Partners Nov 3"),
        ("<p>Tell us why<script>var a = 1;</script> you write</p>", "Tell us why you write"),
        (f"<form>To the bank {EDITOR} Send</form>", "To the bank Send"),
        (f'<div role="textbox" aria-label="Your letter">{SAYS}</div>', "Your letter"),
        ('<textarea placeholder="Tell us more">My loan</textarea>', "Tell us more"),
        ('<img alt="Our office">', "Our office"),
        ('<input type="Submit" value="Send it">', "Send it"),
        # The code can stop anywhere (``element_words``).
        ("<h2>All about our loans and grants", "All about our loans and grants…"),
    ],
    ids=[
        "its words",
        "two pieces",
        "a script",
        "around an editor",
        "an editor's label",
        "a text area's hint",
        "an image",
        "a button",
        "cut off",
    ],
)
def test_the_pages_own_words_name_a_problem_beside_an_editor(
    tmp_db: sqlite3.Connection, code: str, title: str
) -> None:
    whole = code if code.endswith(">") else f"{code} for students</h2>"
    assert _title(tmp_db, f"<main>{whole}</main>{EDITOR}", code) == title


@pytest.mark.parametrize(
    "copy",
    [
        f'<div contenteditable="false">{HEADING}</div><div contenteditable="">Hello</div>',
        # With no editor on the page, nothing on it was typed.
        "<h2>Write to us</h2>",
        # Nobody can tell. The element's code in the same report has the words.
        None,
        b"\x1f\x8b damaged",
    ],
    ids=["not an editor", "no editor", "no copy", "damaged copy"],
)
def test_words_stay_where_nothing_says_that_they_were_typed(
    tmp_db: sqlite3.Connection, copy: str | bytes | None
) -> None:
    assert _title(tmp_db, copy) == SAYS
    assert _title(tmp_db, copy, "", target=ALFA) == SAYS


def test_a_page_state_has_a_copy_of_its_own(tmp_db: sqlite3.Connection) -> None:
    """An editor often opens with a button, so the page has none as it loads."""
    assert _title(tmp_db, HEADING, in_state="open", state_copy=EDITOR) == WHAT_IT_IS
    assert _title(tmp_db, HEADING, state_copy=EDITOR) == SAYS
    assert _title(tmp_db, EDITOR, in_state="open", state_copy=HEADING) == SAYS
    # The copy of this one was not kept, and the page's is not of it.
    assert _title(tmp_db, EDITOR, in_state="other", state_copy=HEADING) == SAYS


def test_a_page_with_very_many_editors_is_still_read(tmp_db: sqlite3.Connection) -> None:
    """A table that a person can edit has one in each cell. The other parser took
    seconds for these, and an inspector that waits for them looks broken."""
    cells = "".join(f'<td contenteditable="" role="textbox">{n}</td>' for n in range(20_000))
    copy = f"<h2>Loans</h2><table><tr>{cells}</tr></table>"
    assert _title(tmp_db, copy, "<h2>Loans</h2>") == "Loans"
    assert _title(tmp_db, copy, "<td>19999</td>") == "Table cell"


def test_a_database_from_before_the_page_states_has_the_copy_of_the_page(
    tmp_db: sqlite3.Connection,
) -> None:
    """An export can read one before its migrations are applied."""
    tmp_db.execute("DROP TABLE page_dom_states")
    assert _title(tmp_db, EDITOR) == WHAT_IT_IS
    assert _title(tmp_db, EDITOR, in_state="open") == SAYS
