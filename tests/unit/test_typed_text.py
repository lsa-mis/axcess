"""Which flagged elements and images say what somebody typed.

Their own code does not tell. The saved copy of the page does, or that of a frame on
it, and a page state has a copy of its own. The title is then what the element is,
never its words (``test_element_words.py``).
"""

from __future__ import annotations

import gzip
import json
import sqlite3
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
from support.rich_scan import dom_finding

from audit import evaluation
from audit.analyzer.interaction.base import StateCapture
from audit.crawler.frame_snapshot import SavedFrame
from audit.db import repo
from audit.extractor.html_images import extract_image_refs
from audit.extractor.svg_text import find_inline_svg_text
from audit.image_addresses import drawing_address, file_address
from audit.repeat_groups import load_facts
from audit.typed_text import typed_findings, typed_images

MIGRATIONS = Path(__file__).parents[2] / "src/audit/db/migrations"
ADDRESS = "https://a.test/"
SAYS = "My loan was declined"
HEADING = f"<h2>{SAYS}</h2>"
OTHER_WORDS = "<h2>Write to us</h2>"
EDITOR = f'<div contenteditable="true">{HEADING}</div>'
WHAT_IT_IS = "Heading level 2"
IMAGE = f'<img src="/a.png" alt="{SAYS}">'
TWO = '<img src="/a.png" alt="Our logo"><img src="/b.png" alt="Our logo">'
ALFA = json.dumps({"type": "text", "data": SAYS, "path": "/html[1]/body[1]/div[1]/h2[1]/text()[1]"})
DAMAGED = b"\x1f\x8b damaged"


def _page(conn: sqlite3.Connection, copy: str | bytes | None) -> tuple[int, int]:
    """A report with one page, read once, and this saved copy of it."""
    scan_id = int(
        conn.execute(
            "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'completed', '{}')",
            (ADDRESS,),
        ).lastrowid
        or 0
    )
    return scan_id, _read(conn, scan_id, copy)


def _read(conn: sqlite3.Connection, scan_id: int, copy: str | bytes | None) -> int:
    """Read the report's page, for the first time or again. Gives its number."""
    return repo.upsert_page(
        conn,
        scan_id=scan_id,
        url_normalized=ADDRESS,
        status_code=200,
        title="Write",
        render_mode="js",
        html_hash="1",
        rendered_html=gzip.compress(copy.encode()) if isinstance(copy, str) else copy,
    )


def _flag(conn: sqlite3.Connection, scan_id: int, page_id: int, code: str, target: str) -> int:
    """Flag an element with this code and locator. Gives its occurrence's number."""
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
    return int(conn.execute("SELECT MAX(id) FROM page_a11y_findings").fetchone()[0])


def _title(
    conn: sqlite3.Connection,
    copy: str | bytes | None,
    code: str = HEADING,
    *,
    target: str = "h2",
    in_state: str | None = None,
    state_copy: str | None = None,
    frames: Sequence[str | bytes] = (),
    read_again: bool = False,
) -> str:
    """What an element with this code is named by, on a page with this saved copy.

    With ``in_state``, it was flagged in that page state. The page has one state
    with a copy, "open", if ``state_copy`` is given. ``frames``: the code of each frame
    on it. With ``read_again``, the scan read the page once more since then, and the
    copy is of that time.
    """
    scan_id, page_id = _page(conn, copy)
    saved = [
        SavedFrame(
            n, 0, n - 1, ADDRESS, gzip.compress(one.encode()) if isinstance(one, str) else one
        )
        for n, one in enumerate(frames, start=1)
    ]
    repo.replace_page_frames(conn, scan_id=scan_id, page_id=page_id, frames=saved)
    if state_copy is not None:
        opened = StateCapture(
            state_key="open",
            revealed_by="Write",
            path_labels=("Write",),
            html=gzip.compress(state_copy.encode()),
        )
        repo.replace_page_dom_states(conn, scan_id=scan_id, page_id=page_id, states=[opened])
    number = _flag(conn, scan_id, page_id, code, target)
    conn.execute(
        "UPDATE page_a11y_findings SET revealed_state_key = ? WHERE id = ?", (in_state, number)
    )
    if read_again:
        _read(conn, scan_id, copy)
    facts, _images = load_facts(conn, scan_id, finding_ids=[number])
    return facts[number].words


def _image_titles(
    conn: sqlite3.Connection, code: str, copy: str | None, *, read: str = "", then: str = ""
) -> list[str]:
    """What the images on a page with this code are named by, on this saved copy of it.

    In the order and at the places that a scan stores. ``read``: the text it read
    in each picture. ``then``: a change to the database after the scan.
    """
    scan_id, page_id = _page(conn, copy)
    refs = extract_image_refs(code.encode(), ADDRESS)
    drawings = find_inline_svg_text(code.encode())
    found = [(ref.position, file_address(ref.url), ref.alt, None) for ref in refs] + [
        (len(refs) + n, drawing_address(ADDRESS, n), one.alt_context, one.visible_text)
        for n, one in enumerate(drawings)
    ]
    for position, address, alt_text, drawn in found:
        image_id = repo.upsert_image(
            conn,
            content_hash=drawn or address,
            src_url=address,
            mime="image/png",
            bytes_len=None,
            width=None,
            height=None,
            blob_path=None,
            has_svg_text=drawn is not None,
            scan_id=scan_id,
        )
        repo.upsert_page_image(
            conn,
            page_id=page_id,
            image_id=image_id,
            alt_text=alt_text,
            role=None,
            context_snippet=drawn,
            position=position,
            src_url=address,
        )
        if read:
            repo.upsert_analysis(
                conn,
                image_id=image_id,
                ocr_text=read,
                ocr_confidence=99,
                vlm_classification="essential",
                vlm_rationale="Text",
                has_text=True,
                model_versions={"test": "1"},
            )
    numbers = [
        int(number)
        for [number] in conn.execute(
            "SELECT id FROM page_images WHERE page_id = ? ORDER BY position", (page_id,)
        )
    ]
    conn.execute(then)
    _findings, images = load_facts(conn, scan_id, page_image_ids=numbers)
    return [images[number].words for number in numbers]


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


@pytest.mark.parametrize("role", ["text&#98;ox", "search&#x62;ox", "note &#0084EXTBOX"])
def test_a_role_in_the_pages_own_source_can_have_the_number_of_a_letter(
    tmp_db: sqlite3.Connection, role: str
) -> None:
    """A browser writes it in plain letters. A page that none read is saved as the site
    sent it, and the AI checks run on that too (2026-12-24)."""
    assert _title(tmp_db, f'<div role="{role}">{HEADING}</div>') == WHAT_IT_IS
    # Nor is an image named, whose address the scan did not save.
    copy = f'<div role="{role}">{IMAGE}</div>'
    then = "UPDATE page_images SET src_url = NULL"
    assert _image_titles(tmp_db, copy, copy, then=then) == ["Image"]


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le"], ids=["with a mark", "without"])
def test_the_pages_own_source_can_have_two_bytes_for_each_letter(
    tmp_db: sqlite3.Connection, encoding: str
) -> None:
    """The AI checks read such a page, and the editor on it was not seen (2026-12-24)."""
    other = '<div contenteditable="" aria-label="Тест">Привет</div>'
    for copy, title in ((EDITOR, WHAT_IT_IS), (HEADING + other, SAYS), (OTHER_WORDS, SAYS)):
        assert _title(tmp_db, gzip.compress(copy.encode(encoding))) == title


def test_an_older_report_has_a_page_in_the_encoding_its_server_sent(
    tmp_db: sqlite3.Connection,
) -> None:
    """Read as UTF-8, no word with an accent was found on it. So the page's own words
    counted as typed, and named no problem."""
    own, typed = "<h2>Pr\u00eat refus\u00e9</h2>", "<h2>Je suis d\u00e9\u00e7u</h2>"
    copy = f'<meta charset="iso-8859-1">{own}<div contenteditable="true">{typed}</div>'
    saved = gzip.compress(copy.encode("cp1252"))
    assert _title(tmp_db, saved, own) == "Pr\u00eat refus\u00e9"
    assert _title(tmp_db, saved, typed) == WHAT_IT_IS


@pytest.mark.parametrize(
    ("code", "title"),
    [
        (f"<h2>{SAYS}, and I do not know why. What can I do now?</h2>", WHAT_IT_IS),
        (f'<a href="/x" aria-label="{SAYS}"></a>', "Link"),
        (f'<a href="/x"><img alt="{SAYS}"></a>', "Link"),
        (f'<p title="{SAYS}"></p>', "Paragraph"),
        (f'<textarea placeholder="{SAYS}"></textarea>', "Text field"),
        (f'<input type="submit" value="{SAYS}">', "Button"),
        (f'<p contenteditable="true" aria-label="{SAYS}">Hello</p>', "Text field"),
        ("<h2></h2>", WHAT_IT_IS),
    ],
    ids=[
        "cut off in the title",
        "a label",
        "alt text",
        "tooltip",
        "hint",
        "a button",
        "an editor's label",
        "nothing",
    ],
)
def test_typed_words_are_known_when_cut_off_or_in_a_label(
    tmp_db: sqlite3.Connection, code: str, title: str
) -> None:
    """Also when the page says them too. A label in an editor then counted as the
    page's own words (2026-12-24)."""
    for beside in ("Write to us", SAYS):
        copy = f'<h2>{beside}</h2><div contenteditable="">{code}</div>'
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
        OTHER_WORDS,
        '<a role="&#98;utton">It&#8217;s for you</a>',
        # Nobody can tell. The element's code in the same report has the words.
        None,
        DAMAGED,
    ],
    ids=["not an editor", "no editor", "another role", "no copy", "damaged copy"],
)
def test_words_stay_where_nothing_says_that_they_were_typed(
    tmp_db: sqlite3.Connection, copy: str | bytes | None
) -> None:
    for frames in ([], [DAMAGED]):
        assert _title(tmp_db, copy, frames=frames) == SAYS
        assert _title(tmp_db, copy, "", target=ALFA, frames=frames) == SAYS


@pytest.mark.parametrize("in_state", [None, "open"], ids=["the page", "a page state"])
@pytest.mark.parametrize(
    "copy",
    [
        OTHER_WORDS,
        # The page says it now. That does not tell whether it did when this was found.
        HEADING,
        # The first copy showed the editor. This reading kept none.
        None,
    ],
    ids=["other words", "the same words", "no copy"],
)
def test_words_from_before_the_page_was_read_again_may_have_been_typed(
    tmp_db: sqlite3.Connection, copy: str | None, in_state: str | None
) -> None:
    """The editor can be gone. The scan keeps what it found before, and only the last
    copy (2026-12-24)."""
    state_copy = HEADING if in_state else None
    for read_again, title, text in ((True, WHAT_IT_IS, "Text"), (False, SAYS, SAYS)):
        for code, target, expected in ((HEADING, "h2", title), ("", ALFA, text)):
            assert expected == _title(
                *(tmp_db, copy, code),
                target=target,
                in_state=in_state,
                state_copy=state_copy,
                read_again=read_again,
            )


@pytest.mark.parametrize("found", ["+0 seconds", "+1 hour"], ids=["same second", "clock set back"])
def test_a_second_reading_in_the_same_second_is_a_later_one(
    tmp_db: sqlite3.Connection, found: str
) -> None:
    """Times are whole seconds, and a page that failed half-way is read again at once.
    Only what the first reading found is from before then, and that was taken for new
    (2026-12-24)."""
    assert _title(tmp_db, HEADING) == SAYS
    tmp_db.execute("UPDATE page_a11y_findings SET created_at = datetime('now', ?)", (found,))
    page_id = _read(tmp_db, 1, HEADING)
    before, now = 1, _flag(tmp_db, 1, page_id, HEADING, "main > h2")
    assert typed_findings(tmp_db, [before, now]) == {before}


@pytest.mark.parametrize(
    ("store", "also"),
    [
        (repo.upsert_axe_violation, {"rule_id": "x", "wcag_sc": None, "impact": None}),
        (
            repo.upsert_check_finding,
            {
                "pipeline": "focus",
                "rule_id": "x",
                "wcag_sc": None,
                "impact": None,
                "criterion_sc": None,
            },
        ),
        (repo.upsert_semantic_finding, {"criterion_sc": "1.3.1", "impact": None}),
        (
            repo.upsert_alfa_finding,
            {
                "rule_id": "x",
                "wcag_sc": None,
                "engine_outcome": "failed",
                "engine_evidence_json": "{}",
            },
        ),
    ],
    ids=["axe", "browser", "semantic", "alfa"],
)
def test_an_element_found_again_is_of_the_second_reading(
    tmp_db: sqlite3.Connection, store: Callable[..., int], also: dict[str, Any]
) -> None:
    """Its code is from then too. It kept the date of the first one, so its title lost
    the page's own words (2026-12-24)."""
    scan_id, page_id = _page(tmp_db, HEADING)

    def find() -> int:
        return store(
            tmp_db,
            page_id=page_id,
            scan_id=scan_id,
            wcag_scs=None,
            wcag_level=None,
            help="Headings",
            help_url="",
            target_selector="h2",
            failure_summary="",
            html_snippet=HEADING,
            target_hash="1",
            **also,
        )

    number = find()
    tmp_db.execute("UPDATE page_a11y_findings SET created_at = datetime('now', '-1 hour')")
    _read(tmp_db, scan_id, HEADING)
    assert typed_findings(tmp_db, [number]) == {number}
    assert find() == number
    assert typed_findings(tmp_db, [number]) == set()


@pytest.mark.parametrize("in_state", [None, "open"], ids=["the page", "a page state"])
@pytest.mark.parametrize(
    ("copy", "frames", "title"),
    [
        (OTHER_WORDS, [f'<body contenteditable="true">{HEADING}</body>'], WHAT_IT_IS),
        (None, [OTHER_WORDS, EDITOR], WHAT_IT_IS),
        # The page says it too, but this one can be the editor's.
        (HEADING, [EDITOR], WHAT_IT_IS),
        # Not in the editor any more, or not yet.
        (OTHER_WORDS, ['<body contenteditable="">Hello</body>'], WHAT_IT_IS),
        # The frame's own words, beside an editor on the page or in the frame.
        ('<div contenteditable="">Hello</div>', [HEADING], SAYS),
        (OTHER_WORDS, [f'{HEADING}<div contenteditable="">Hello</div>'], SAYS),
    ],
    ids=[
        "an editor",
        "in the second one",
        "outside too",
        "nowhere",
        "an editor on the page",
        "beside an editor",
    ],
)
def test_an_editor_can_be_in_a_frame(
    tmp_db: sqlite3.Connection,
    copy: str | None,
    frames: list[str],
    title: str,
    in_state: str | None,
) -> None:
    """Some are a page of their own in one, and checks look into frames. The page's own
    copy does not have what is in them (2026-12-24)."""
    assert _title(tmp_db, copy, frames=frames, in_state=in_state) == title
    text = "Text" if title == WHAT_IT_IS else title
    assert _title(tmp_db, copy, "", target=ALFA, frames=frames, in_state=in_state) == text


@pytest.mark.parametrize("read", ["", "Loan 4711"], ids=["no text in it", "text in it"])
@pytest.mark.parametrize(
    ("code", "titles"),
    [
        (f'<div contenteditable=""><p>Hello</p>{IMAGE}</div>', ["Image"]),
        (
            f'<div role="textbox"><picture><source srcset="/b.png">{IMAGE}</picture></div>',
            ["Image", "Image"],
        ),
        (
            f'<div contenteditable=""><svg aria-label="{SAYS}"><text>In May</text></svg></div>',
            ["Image"],
        ),
        # One file twice. The first is on the page, and the page says the words of both.
        (
            f'{HEADING}<img src="/a.png" alt="Our logo"><div contenteditable="">{IMAGE}</div>',
            ["Our logo", "Image"],
        ),
        (
            f'{EDITOR}<img src="/a.png" alt="Our logo"><svg aria-label="Map"><text>N</text></svg>',
            ["Our logo", "Map"],
        ),
    ],
    ids=["an image", "a picture with files", "a drawing", "one file twice", "beside an editor"],
)
def test_an_image_that_somebody_put_in_an_editor_has_no_name(
    tmp_db: sqlite3.Connection, code: str, titles: list[str], read: str
) -> None:
    """Its alt text named the problem, or the text that the scan read in it (2026-12-24)."""
    assert _image_titles(tmp_db, code, code, read=read) == titles


def test_an_image_that_is_not_at_its_place_can_be_in_an_editor(
    tmp_db: sqlite3.Connection,
) -> None:
    """The page has changed since, and can have had one before."""
    for copy in (EDITOR, f'{EDITOR}<img src="/a.png" alt="Our logo">', HEADING):
        assert _image_titles(tmp_db, IMAGE, copy) == ["Image"]


@pytest.mark.parametrize(
    ("before", "now"),
    [
        ('<img src="/a.png">', '<img src="/b.png">'),
        (IMAGE, f'<img src="/b.png" alt="{SAYS}">'),
        (f'<svg aria-label="{SAYS}"><text>N</text></svg>', "<svg><text>N</text></svg>"),
    ],
    ids=["no alt text", "the same alt text", "a drawing"],
)
def test_another_image_can_be_at_the_place_of_one_from_an_editor(
    tmp_db: sqlite3.Connection, before: str, now: str
) -> None:
    """A scan can read a page twice, and keeps the images of both times. The new one
    outside the editor then gave the old one its name back (2026-12-24)."""
    code = f'<div contenteditable="">{before}</div>'
    for editor in ('<div contenteditable=""></div>', ""):
        assert _image_titles(tmp_db, code, now + editor, read="Loan 4711") == ["Image"]


def test_the_image_that_the_saved_copy_has_at_a_place_keeps_its_name(
    tmp_db: sqlite3.Connection,
) -> None:
    """The scan has one from each time. The address says which of them is there now."""
    copy = '<img src="/b.png" alt="Our logo">'
    then = "UPDATE page_images SET position = 0"
    for editor in (EDITOR, ""):
        assert _image_titles(tmp_db, TWO, copy + editor, then=then) == ["Image", "Our logo"]


@pytest.mark.parametrize(
    ("then", "editor", "title"),
    [
        ("UPDATE page_images SET src_url = NULL", EDITOR, "Image"),
        ("UPDATE page_images SET src_url = NULL", "", "Our logo"),
        ("ALTER TABLE page_images DROP COLUMN src_url", EDITOR, "Image"),
        ("ALTER TABLE page_images DROP COLUMN src_url", "", "Our logo"),
        ("UPDATE page_images SET src_url = ''", "", "Image"),
        (
            "UPDATE page_images SET position = 0, src_url = (SELECT MIN(src_url) FROM page_images)",
            "",
            "Image",
        ),
    ],
    ids=[
        "not saved yet, an editor",
        "not saved yet, no editor",
        "an older database, an editor",
        "an older database, no editor",
        "not in the code",
        "two files with one address",
    ],
)
def test_an_image_whose_own_address_does_not_tell(
    tmp_db: sqlite3.Connection, then: str, editor: str, title: str
) -> None:
    """One that is not known yet costs a name only on a page with an editor. Else no
    image in an older report had a name until the server has filled them in."""
    assert _image_titles(tmp_db, TWO, TWO + editor) == ["Our logo", "Our logo"]
    assert _image_titles(tmp_db, TWO, TWO + editor, then=then) == [title, title]


def test_an_image_keeps_its_name_where_nothing_says_that_somebody_put_it_there(
    tmp_db: sqlite3.Connection,
) -> None:
    in_editor = f'<div contenteditable="">{IMAGE}</div>'
    for code, copy in ((IMAGE, IMAGE), (in_editor, None)):
        assert _image_titles(tmp_db, code, copy) == [SAYS]
    sign = '<img src="/a.png">'
    assert _image_titles(tmp_db, sign, sign, read="OPEN  9 TO 5") == ["OPEN 9 TO 5"]
    # Nothing reads a drawing. The scan saved its text.
    drawing = "<svg><text>In May</text></svg>"
    assert _image_titles(tmp_db, drawing, drawing) == ["In May"]


def test_a_page_state_has_a_copy_of_its_own(tmp_db: sqlite3.Connection) -> None:
    """An editor often opens with a button, so the page has none as it loads."""
    assert _title(tmp_db, HEADING, in_state="open", state_copy=EDITOR) == WHAT_IT_IS
    assert _title(tmp_db, HEADING, state_copy=EDITOR) == SAYS
    assert _title(tmp_db, EDITOR, in_state="open", state_copy=HEADING) == SAYS
    # Nothing was saved of this one, and another state's copy says nothing about it.
    assert _title(tmp_db, HEADING, in_state="other", state_copy=HEADING) == WHAT_IT_IS


@pytest.mark.parametrize(
    "state_copy", ['<iframe src="/editor"></iframe>', None], ids=["in a frame", "no copy"]
)
@pytest.mark.parametrize("copy", [OTHER_WORDS, HEADING, None, DAMAGED])
def test_a_click_can_open_an_editor_that_was_not_saved(
    tmp_db: sqlite3.Connection, copy: str | bytes | None, state_copy: str | None
) -> None:
    """The scan saves the frames of a page as it loads, and not the copy of every page
    state. The page had no editor then, so the words in it named the problem (2026-12-24)."""

    def title(code: str = HEADING, target: str = "h2", frames: Sequence[str] = ()) -> str:
        return _title(
            *(tmp_db, copy, code),
            target=target,
            frames=frames,
            in_state="open",
            state_copy=state_copy,
        )

    assert title() == title(frames=[OTHER_WORDS]) == WHAT_IT_IS
    assert title("", ALFA) == "Text"
    # A frame that the page had as it loaded, with these words outside an editor.
    assert title(frames=[HEADING]) == SAYS


def test_a_page_with_very_many_editors_is_still_read(tmp_db: sqlite3.Connection) -> None:
    """A table that a person can edit has one in each cell. The parser before this one
    took seconds for these, and an inspector that waits for them looks broken."""
    cells = "".join(f'<td contenteditable="" role="textbox">{n}</td>' for n in range(20_000))
    copy = f"<h2>Loans</h2><table><tr>{cells}</tr></table>"
    assert _title(tmp_db, copy, "<h2>Loans</h2>") == "Loans"
    assert _title(tmp_db, copy, "<td>19999</td>") == "Table cell"


def test_a_database_from_before_the_saved_copies_has_none(tmp_db: sqlite3.Connection) -> None:
    assert _title(tmp_db, EDITOR) == WHAT_IT_IS
    in_editor = f'<div contenteditable="">{IMAGE}</div>'
    assert _image_titles(tmp_db, in_editor, in_editor) == ["Image"]
    for without, findings, images in (
        ("0031_saved_frames", {1}, {1}),
        ("0028_page_dom_states", set(), {1}),
        ("0027_persist_rendered_html", set(), set()),
    ):
        tmp_db.executescript((MIGRATIONS / f"{without}.rollback.sql").read_text())
        assert (typed_findings(tmp_db, [1]), typed_images(tmp_db, [1])) == (findings, images)


def test_a_saved_copy_that_cannot_be_read_now_is_an_error(
    tmp_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It was taken for one that an older database does not have. What somebody typed
    then named the problem (2026-12-24)."""
    in_editor = f'<div contenteditable="">{IMAGE}</div>'
    assert _title(tmp_db, EDITOR) == WHAT_IT_IS
    assert _image_titles(tmp_db, in_editor, in_editor) == ["Image"]

    def locked(*_page: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(evaluation, "saved_copy", locked)
    for typed in (typed_findings, typed_images):
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            typed(tmp_db, [1])
