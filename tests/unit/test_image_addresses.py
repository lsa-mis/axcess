"""The address of an image: the one its own page has for it (:mod:`audit.image_addresses`).

``images`` keeps a file once for every report, with the address the first scan
that saw it found it at. These tests pin that a scan saves each page's own
address, that an older report gets them from the page code its scan kept, that
nothing is matched on a guess, what is shown when a page's own address is not
known, and migration 0054. ``tests/ui/test_image_addresses.py`` checks that
every screen and export shows them.
"""

from __future__ import annotations

import gzip
import hashlib
import sqlite3
from pathlib import Path
from threading import Event

import pytest
from yoyo import get_backend, read_migrations

from audit import image_addresses
from audit.db import repo
from audit.db.schema import connect
from audit.extractor.downloader import DownloadedImage
from audit.extractor.pipeline import process_page

MIGRATIONS = Path(__file__).parents[2] / "src/audit/db/migrations"
MIGRATION = "0054_page_image_addresses"

_DRAWING = '<svg role="img" aria-label="Open today"><text>Open today</text></svg>'
_ONE = {"https://one.example/": f'<img src="/logo.png" alt="Logo">{_DRAWING}'}
_TWO = {"https://two.example/shop/": f'<img src="img/mark.png?v=2" alt="Logo">{_DRAWING}'}
#: A saved page damaged after its first bytes, so that it fails while it is unpacked.
_DAMAGED = gzip.compress(b"<p>Our shop</p>")[:10] + b"\xff" * 20


class _OneFile:
    """Every address gives the same file, as two sites that share a logo do.

    Except one that ends with ``other``, which gives another file.
    """

    def __init__(self, other: str | None = None) -> None:
        self._other = other

    async def download(self, url: str) -> DownloadedImage:
        content = "b" if self._other and url.endswith(self._other) else "a"
        return DownloadedImage(
            url=url,
            content_hash=content * 64,
            blob_path=f"{content * 2}/{content * 64}.png",
            mime="image/png",
            bytes_len=10,
            width=10,
            height=10,
        )


async def _visit(
    conn: sqlite3.Connection,
    scan_id: int,
    url: str,
    code: str,
    *,
    keep_code: bool = True,
    other_file: str | None = None,
) -> None:
    page_id = repo.upsert_page(
        conn,
        scan_id=scan_id,
        url_normalized=url,
        status_code=200,
        title="A page",
        render_mode="static",
        html_hash="0" * 64,
        rendered_html=gzip.compress(code.encode()) if keep_code else None,
    )
    await process_page(
        conn,
        page_id=page_id,
        scan_id=scan_id,
        page_url=url,
        body=code.encode(),
        downloader=_OneFile(other_file),
    )


async def _scan(conn: sqlite3.Connection, pages: dict[str, str], *, keep_code: bool = True) -> int:
    """A finished scan of ``pages``: the code of each, by address."""
    cur = conn.execute(
        "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'completed', '{}')",
        (next(iter(pages)),),
    )
    scan_id = int(cur.lastrowid or 0)
    for url, code in pages.items():
        await _visit(conn, scan_id, url, code, keep_code=keep_code)
    return scan_id


def _forget(conn: sqlite3.Connection, scan_id: int) -> None:
    """Make a report one from before migration 0054: no page's own address is saved."""
    conn.execute(
        "UPDATE page_images SET src_url = NULL "
        "WHERE page_id IN (SELECT id FROM pages WHERE scan_id = ?)",
        (scan_id,),
    )


def _at_each_place(conn: sqlite3.Connection, scan_id: int, column: str) -> list[str | None]:
    """``column`` for each place a report has an image, in the order of its pages."""
    rows = conn.execute(
        f"SELECT {column} FROM page_images pi "  # noqa: S608, a fixed string
        "JOIN pages p ON p.id = pi.page_id JOIN images i ON i.id = pi.image_id "
        "WHERE p.scan_id = ? ORDER BY p.id, pi.position, pi.id",
        (scan_id,),
    )
    return [row[0] for row in rows]


def _saved(conn: sqlite3.Connection, scan_id: int) -> list[str | None]:
    return _at_each_place(conn, scan_id, "pi.src_url")


def _shown(conn: sqlite3.Connection, scan_id: int) -> list[str | None]:
    return _at_each_place(conn, scan_id, image_addresses.address_sql(conn))


# --- A new scan --------------------------------------------------------------


async def test_a_scan_saves_the_address_each_page_has(tmp_db: sqlite3.Connection) -> None:
    one = await _scan(tmp_db, _ONE)
    two = await _scan(
        tmp_db, {**_TWO, "https://two.example/about": '<img src="//cdn.example/m.png" alt="Logo">'}
    )
    # The file and the drawing are each stored once, with the first scan's.
    stored = [row[0] for row in tmp_db.execute("SELECT src_url_canonical FROM images ORDER BY id")]
    assert stored == ["https://one.example/logo.png", "inline-svg://https://one.example/#0"]
    assert _saved(tmp_db, one) == stored
    own = [
        "https://two.example/shop/img/mark.png?v=2",
        "inline-svg://https://two.example/shop/#0",
        "https://cdn.example/m.png",
    ]
    assert _saved(tmp_db, two) == own
    assert _shown(tmp_db, two) == own


async def test_reading_a_page_again_updates_its_address(tmp_db: sqlite3.Connection) -> None:
    scan_id = await _scan(tmp_db, {"https://one.example/": '<img src="logo.png?v=1" alt="Logo">'})
    await _visit(tmp_db, scan_id, "https://one.example/", '<img src="logo.png?v=2" alt="Logo">')
    assert _saved(tmp_db, scan_id) == ["https://one.example/logo.png?v=2"]


async def test_a_sign_in_in_a_pages_address_is_not_saved_with_it(
    tmp_db: sqlite3.Connection,
) -> None:
    """A page opened at user:password@host gives both to every address relative to it."""
    page = "https://user:password@one.example/"
    scan_id = await _scan(tmp_db, {page: f'<img src="/logo.png" alt="Logo">{_DRAWING}'})
    own = ["https://one.example/logo.png", "inline-svg://https://one.example/#0"]
    assert _saved(tmp_db, scan_id) == own
    # Nor when it is worked out later.
    _forget(tmp_db, scan_id)
    assert image_addresses.fill_report(tmp_db, scan_id) == 2
    assert _saved(tmp_db, scan_id) == own


# --- A report from before the addresses were saved ---------------------------


async def test_an_older_report_gets_what_a_scan_saves(tmp_db: sqlite3.Connection) -> None:
    """The scan's walk over the code finds every image again, at the same place."""
    code = (
        '<img src="a.png" srcset="a.png 1x, /big/a.png 2x" alt="A">'
        '<picture><source srcset="/wide.webp 1x"><img src="/narrow.jpg" alt=""></picture>'
        "<img alt='No address'>"
        f'{_DRAWING}<noscript><img src="a.png" alt="A"></noscript>'
        f'<img src="../up.png">{_DRAWING.replace("today", "late")}'
    )
    scan_id = await _scan(tmp_db, {"https://one.example/shop/": code})
    own = [
        "https://one.example/shop/a.png",
        "https://one.example/shop/a.png",
        "https://one.example/big/a.png",
        "https://one.example/narrow.jpg",
        "https://one.example/shop/a.png",
        "https://one.example/up.png",
        # The walk reads a picture's other sources after every img, then the
        # scan adds the drawings.
        "https://one.example/wide.webp",
        "inline-svg://https://one.example/shop/#0",
        "inline-svg://https://one.example/shop/#1",
    ]
    assert _saved(tmp_db, scan_id) == own
    _forget(tmp_db, scan_id)
    assert image_addresses.fill_report(tmp_db, scan_id) == len(own)
    assert _saved(tmp_db, scan_id) == own
    # A second time there is nothing left to do.
    assert image_addresses.fill_report(tmp_db, scan_id) == 0


# In Big5, the address is one Chinese letter. The same two bytes are "\xa9" in UTF-8.
_BIG5 = b'<meta charset="big5"><img src="/\xc2\xa9.png" alt="Logo">'


@pytest.mark.parametrize(
    ("render_mode", "kept", "address"),
    [
        # Without a browser, a scan kept a page as its server sent it.
        ("static", _BIG5, "https://one.example/\u7a62.png"),
        # Now it keeps it in UTF-8, though the page still says Big5.
        ("static", _BIG5.decode("big5").encode(), "https://one.example/\u7a62.png"),
        # A browser always gave it in UTF-8. This is another page.
        ("js", _BIG5, "https://one.example/\xa9.png"),
    ],
)
async def test_an_older_page_is_read_in_the_encoding_its_scan_read_it_in(
    tmp_db: sqlite3.Connection, render_mode: str, kept: bytes, address: str
) -> None:
    """PR #167 review: the wrong address was saved, and would have stayed."""
    scan_id = await _scan(tmp_db, {"https://one.example/": '<img src="/logo.png" alt="Logo">'})
    _forget(tmp_db, scan_id)
    tmp_db.execute(
        "UPDATE pages SET render_mode = ?, rendered_html = ?, html_hash = ?",
        (render_mode, gzip.compress(kept), hashlib.sha256(_BIG5).hexdigest()),
    )
    assert image_addresses.fill_report(tmp_db, scan_id) == 1
    assert _saved(tmp_db, scan_id) == [address]


async def test_a_page_that_sent_the_scan_elsewhere_has_the_address_it_was_read_at(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id = await _scan(tmp_db, {"https://one.example/old/": '<img src="logo.png" alt="Logo">'})
    _forget(tmp_db, scan_id)
    tmp_db.execute("UPDATE pages SET final_url = 'https://one.example/new/'")
    image_addresses.fill_report(tmp_db, scan_id)
    assert _saved(tmp_db, scan_id) == ["https://one.example/new/logo.png"]


async def test_an_image_is_never_matched_on_a_guess(tmp_db: sqlite3.Connection) -> None:
    """The code kept is not what the scan read: another alt text, and one image fewer."""
    await _scan(tmp_db, _ONE)
    code = "".join(f'<img src="{name}.png" alt="{name}">' for name in "abc")
    scan_id = await _scan(tmp_db, {"https://two.example/": code})
    _forget(tmp_db, scan_id)
    kept = gzip.compress(b'<img src="a.png" alt="a"><img src="b.png" alt="New">')
    tmp_db.execute("UPDATE pages SET rendered_html = ? WHERE scan_id = ?", (kept, scan_id))
    assert image_addresses.fill_report(tmp_db, scan_id) == 3
    assert _saved(tmp_db, scan_id) == ["https://two.example/a.png", "", ""]
    # No address, rather than the first scan's: that one is another site's.
    assert _shown(tmp_db, scan_id) == ["https://two.example/a.png", "", ""]
    assert image_addresses.fill_report(tmp_db, scan_id) == 0


async def test_two_files_at_one_place_have_no_address(tmp_db: sqlite3.Connection) -> None:
    """The scan read the page twice, and its banner had changed. The second code is kept."""
    page, logo = "https://one.example/", '<img src="logo.png" alt="Logo">'
    scan_id = await _scan(tmp_db, {page: f'<img src="old.png" alt="Banner">{logo}'})
    again = f'<img src="new.png" alt="Banner">{logo}'
    await _visit(tmp_db, scan_id, page, again, other_file="new.png")
    own = [f"{page}old.png", f"{page}new.png", f"{page}logo.png"]
    assert _saved(tmp_db, scan_id) == own
    # An older report has the second code only, which says nothing about the first file.
    _forget(tmp_db, scan_id)
    assert image_addresses.fill_report(tmp_db, scan_id) == 3
    assert _saved(tmp_db, scan_id) == ["", "", f"{page}logo.png"]


@pytest.mark.parametrize(
    "kept",
    [None, b"not a saved page", _DAMAGED],
    ids=["not kept", "not a saved page", "damaged"],
)
async def test_a_page_with_no_code_to_read_shows_the_stored_address(
    tmp_db: sqlite3.Connection, kept: bytes | None
) -> None:
    await _scan(tmp_db, _ONE)
    scan_id = await _scan(tmp_db, _TWO, keep_code=False)
    _forget(tmp_db, scan_id)
    tmp_db.execute("UPDATE pages SET rendered_html = ? WHERE scan_id = ?", (kept, scan_id))
    # A drawing needs no code: its marker is the page's address and a number.
    drawing = "inline-svg://https://two.example/shop/#0"
    assert image_addresses.fill_report(tmp_db, scan_id) == 1
    assert _saved(tmp_db, scan_id) == [None, drawing]
    assert _shown(tmp_db, scan_id) == ["https://one.example/logo.png", drawing]
    assert image_addresses.fill_report(tmp_db, scan_id) == 0


class _StopsAfterOneBatch(Event):
    """Axcess is quit while the first pages are being written."""

    asked = 0

    def is_set(self) -> bool:
        self.asked += 1
        return self.asked > 1


async def test_a_large_report_is_done_a_few_pages_at_a_time(
    tmp_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Quitting Axcess stops it between two writes, and the next start does the rest."""
    monkeypatch.setattr(image_addresses, "_PAGES_PER_WRITE", 2)
    code = '<img src="logo.png" alt="Logo">'
    scan_id = await _scan(tmp_db, {f"https://one.example/{n}/": code for n in range(5)})
    own = _saved(tmp_db, scan_id)
    _forget(tmp_db, scan_id)
    assert image_addresses.fill_report(tmp_db, scan_id, stop=_StopsAfterOneBatch()) == 2
    assert _saved(tmp_db, scan_id) == [*own[:2], None, None, None]
    assert image_addresses.fill_report(tmp_db, scan_id, stop=Event()) == 3
    assert _saved(tmp_db, scan_id) == own


async def test_a_database_that_cannot_be_written_stays_readable(
    tmp_db: sqlite3.Connection,
) -> None:
    await _scan(tmp_db, _ONE)
    scan_id = await _scan(tmp_db, {"https://two.example/": '<img src="mark.png" alt="Logo">'})
    _forget(tmp_db, scan_id)
    tmp_db.execute("PRAGMA query_only = ON")
    assert image_addresses.fill_report(tmp_db, scan_id) == 0
    assert _shown(tmp_db, scan_id) == ["https://one.example/logo.png"]


async def test_every_report_is_done_newest_first_whatever_one_does(
    tmp_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The server runs this beside its own work, on a connection of its own."""
    code = '<img src="logo.png" alt="Logo">'
    reports = [
        await _scan(tmp_db, {f"https://{name}.example/": code}) for name in ("one", "two", "three")
    ]
    for report in reports:
        _forget(tmp_db, report)
    tried: list[int] = []
    fill = image_addresses.fill_report

    def broken_for_two(conn: sqlite3.Connection, scan_id: int, *, stop: Event | None = None) -> int:
        tried.append(scan_id)
        if scan_id == reports[1]:
            raise ValueError("This report cannot be read.")
        return fill(conn, scan_id, stop=stop)

    monkeypatch.setattr(image_addresses, "fill_report", broken_for_two)
    path = Path(str(tmp_db.execute("PRAGMA database_list").fetchone()[2]))
    stop = Event()
    image_addresses.fill_older_reports(lambda: connect(path), stop)
    assert tried == reports[::-1]
    assert [_saved(tmp_db, report) for report in reports] == [
        ["https://one.example/logo.png"],
        [None],
        ["https://three.example/logo.png"],
    ]
    tried.clear()
    stop.set()
    image_addresses.fill_older_reports(lambda: connect(path), stop)
    assert tried == []


# --- What a model or an agent is given ---------------------------------------


@pytest.mark.parametrize(
    ("address", "given"),
    [
        ("https://one.example/logo.png?v=2", "https://one.example/logo.png?v=2"),
        (
            "https://one.example/my logo.png?token=abc123&w=20#key=abc123",
            "https://one.example/my logo.png?token=%3Credacted%3E&w=20",
        ),
        (
            "inline-svg://https://one.example/?session=abc123#2",
            "inline-svg://https://one.example/?session=%3Credacted%3E#2",
        ),
        ("", ""),
    ],
    ids=["nothing to hide", "a token", "a drawing", "no address"],
)
def test_an_address_is_given_without_the_secrets_in_it(address: str, given: str) -> None:
    assert image_addresses.redacted(address) == given


# --- The database ------------------------------------------------------------


async def test_a_database_without_the_column_shows_the_stored_address(
    tmp_db: sqlite3.Connection,
) -> None:
    """New code can run before its migrations do (tests/ui/test_migration_compatibility.py)."""
    await _scan(tmp_db, _ONE)
    scan_id = await _scan(tmp_db, _TWO)
    tmp_db.executescript((MIGRATIONS / f"{MIGRATION}.rollback.sql").read_text(encoding="utf-8"))
    assert image_addresses.fill_report(tmp_db, scan_id) == 0
    assert _shown(tmp_db, scan_id) == [
        "https://one.example/logo.png",
        "inline-svg://https://one.example/#0",
    ]


async def test_a_scan_that_runs_before_the_migration_saves_its_images(
    tmp_db: sqlite3.Connection,
) -> None:
    """``make run`` starts the server without applying migrations."""
    tmp_db.executescript((MIGRATIONS / f"{MIGRATION}.rollback.sql").read_text(encoding="utf-8"))
    await _scan(tmp_db, _ONE)
    scan_id = await _scan(tmp_db, _TWO)
    assert _shown(tmp_db, scan_id) == [
        "https://one.example/logo.png",
        "inline-svg://https://one.example/#0",
    ]
    # Its own addresses come once the migration has run.
    tmp_db.executescript((MIGRATIONS / f"{MIGRATION}.sql").read_text(encoding="utf-8"))
    assert image_addresses.fill_report(tmp_db, scan_id) == 2
    assert _saved(tmp_db, scan_id) == [
        "https://two.example/shop/img/mark.png?v=2",
        "inline-svg://https://two.example/shop/#0",
    ]


def test_migration_forward_and_rollback(tmp_path: Path) -> None:
    """A place saved before the migration has no address of its own yet: NULL, not empty."""
    db = tmp_path / "audit.db"
    backend = get_backend(f"sqlite:///{db}")
    migrations = read_migrations(str(MIGRATIONS))
    before = migrations.filter(lambda m: m.id < MIGRATION)
    this = migrations.filter(lambda m: m.id == MIGRATION)
    with backend.lock():
        backend.apply_migrations(backend.to_apply(before))
    with sqlite3.connect(db) as conn:
        conn.executescript(
            """
            INSERT INTO scans (id, seed_url, status, config_json)
                VALUES (1, 'https://one.example/', 'completed', '{}');
            INSERT INTO pages (id, scan_id, url_normalized, render_mode)
                VALUES (1, 1, 'https://one.example/', 'static');
            INSERT INTO images (id, content_hash, src_url_canonical)
                VALUES (1, 'a', 'https://one.example/logo.png');
            INSERT INTO page_images (page_id, image_id, position) VALUES (1, 1, 0);
            """
        )
    with backend.lock():
        backend.apply_migrations(backend.to_apply(this))
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT src_url FROM page_images").fetchall() == [(None,)]
        assert _shown(conn, 1) == ["https://one.example/logo.png"]
    with backend.lock():
        backend.rollback_migrations(backend.to_rollback(this))
    with sqlite3.connect(db) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(page_images)")}
        assert "src_url" not in columns
        assert conn.execute("SELECT COUNT(*) FROM page_images").fetchone() == (1,)
