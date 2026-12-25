"""The address of an image: the one its own page has for it.

``images`` keeps a file once for every report, by its content. So
``images.src_url_canonical`` is the address the first scan that saw the file
found it at, which can be another page's or another site's. What every screen
and export shows is ``page_images.src_url`` (migration 0054), the address the
page itself has for the image. They read it with :func:`address_sql`.

Who saves it:

* A scan, with the image (:mod:`audit.extractor.pipeline`).
* :func:`fill_report`, for a report from before the migration, from the code
  the scan kept of each page. The scan found the page's images with the same
  walk over the same code
  (:func:`audit.extractor.html_images.extract_image_refs`), so an image's place
  in the code is the place saved with it. The server does this for every report
  once it has started (:func:`fill_older_reports`). An export does it first for
  its own report, so that a file made from the command line has them too.

Why it is saved, and not worked out each time it is shown (both designs were
compared on 2026-12-23): lists show thousands of images, and to work out their
addresses is to read the code of every page they are on. That took 1.3 seconds
for the largest report tried, whose image list takes 0.05. Saving the addresses
took 6 MB for 77,000 places.

One address for an image with several: 317 of 7,856 images had more than one in
their report. A row that shows one address for an image shows the one at the
place it already names, such as its sample page or the first place it lists, so
that the page and the address agree. A list of places shows each place's own.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterator
from threading import Event

from audit.crawler.start_sign_in import strip_userinfo
from audit.db.schema import has_column, write_batch
from audit.extractor.html_images import extract_image_refs
from audit.html_tree import as_utf_8
from audit.logging import get_logger
from audit.protected.redaction import redact_url

log = get_logger(__name__)

# How many pages are read between two writes. A write holds the database's one
# write lock, which a running scan needs too, so each is kept short.
_PAGES_PER_WRITE = 25

#: How the marker of a drawing in a page's code starts.
_DRAWING = "inline-svg://"


def address_sql(conn: sqlite3.Connection) -> str:
    """The SQL for the address to show, where ``page_images`` is ``pi`` and ``images`` is ``i``.

    It gives the page's own address, an empty string when the page's saved code
    does not have the image there, and the address in ``images`` when the page's
    own is not known: a report from before migration 0054 whose pages were saved
    without their code.

    New code can run for a while against a database whose migrations are still
    to be applied, so a missing column means "not known" too.
    """
    if not _has_column(conn):
        return "i.src_url_canonical"
    return "COALESCE(pi.src_url, i.src_url_canonical)"


def first_address_sql(conn: sqlite3.Connection) -> str:
    """The SQL for the address at the first place a report has a finding's image.

    For a query of one finding, where ``findings`` is ``f`` and ``images`` is
    ``i``. Lists of findings load their places anyway, and take it from there.
    """
    return f"""COALESCE((
        SELECT {address_sql(conn)}
          FROM page_images pi
          JOIN pages p ON p.id = pi.page_id
         WHERE pi.image_id = i.id AND p.scan_id = f.scan_id
         ORDER BY pi.position, pi.id
         LIMIT 1
    ), i.src_url_canonical)"""  # noqa: S608, a fixed string


def _has_column(conn: sqlite3.Connection) -> bool:
    """Whether migration 0054 has been applied to the database."""
    return has_column(conn, "page_images", "src_url")


def file_address(url: str) -> str:
    """An image file's address as it is saved and looked up: without a ``user:password@``.

    A page opened at ``https://user:password@host/`` gives that sign-in to every
    address relative to it.
    """
    return strip_userinfo(url)


def drawing_address(page_url: str, number: int) -> str:
    """What stands for the address of a drawing in the page's code, which has none.

    ``number`` counts the page's drawings that have text in them, from 0.
    """
    return f"{_DRAWING}{strip_userinfo(page_url)}#{number}"


def redacted(address: str) -> str:
    """An image's address without a secret in it, such as a token in its query.

    For the AI model and for agents: what they are given can leave this
    computer. The saved address does not change. A drawing's marker keeps its
    form, with the page's address in it redacted.
    """
    if not address.startswith(_DRAWING):
        return redact_url(address)
    page, _, number = address.removeprefix(_DRAWING).rpartition("#")
    return f"{_DRAWING}{redact_url(page)}#{number}"


def fill_report(conn: sqlite3.Connection, scan_id: int, *, stop: Event | None = None) -> int:
    """Save each image's own address in a report that was scanned before they were saved.

    Returns how many were saved. Costs one short query when there is nothing to
    do. A place on a page whose code was not kept, or is damaged, is left as it is.

    A database that cannot be written now is left as it is too: the report is
    still readable, with the addresses it had.
    """
    if not _has_column(conn):
        return 0
    pages = conn.execute(
        """
        SELECT DISTINCT p.id
          FROM pages p
          JOIN page_images pi ON pi.page_id = p.id
          JOIN images i ON i.id = pi.image_id
         WHERE p.scan_id = ? AND pi.src_url IS NULL
           AND (p.rendered_html IS NOT NULL OR i.has_svg_text = 1)
         ORDER BY p.id
        """,
        (scan_id,),
    ).fetchall()
    saved = 0
    for start in range(0, len(pages), _PAGES_PER_WRITE):
        if stop is not None and stop.is_set():
            break
        found = [
            place
            for (page_id,) in pages[start : start + _PAGES_PER_WRITE]
            for place in _own_addresses(conn, int(page_id))
        ]
        try:
            with write_batch(conn):
                written = conn.executemany(
                    "UPDATE page_images SET src_url = ? WHERE id = ? AND src_url IS NULL", found
                ).rowcount
        except sqlite3.OperationalError as exc:
            log.warning("image_addresses.not_saved", scan_id=scan_id, error=str(exc))
            break
        saved += written
    return saved


def _own_addresses(conn: sqlite3.Connection, page_id: int) -> Iterator[tuple[str, int]]:
    """``(address, page_images.id)`` for each image on a page whose address can be known.

    Nothing is matched on a guess. The address is empty where the code has no
    image, or one with other alt text than the scan saved. It is empty too where
    the scan saved two files for one place. It read the page twice then, and the
    page had changed: which of the two the saved code has there is not known.
    """
    # ``evaluation`` imports the queries that import this module.
    from audit.evaluation import saved_copy

    places = conn.execute(
        """
        SELECT pi.id, pi.position, pi.alt_text, i.has_svg_text, p.render_mode, p.html_hash,
               COALESCE(NULLIF(p.final_url, ''), p.url_normalized) AS read_at
          FROM page_images pi
          JOIN images i ON i.id = pi.image_id
          JOIN pages p ON p.id = pi.page_id
         WHERE pi.page_id = ?
         ORDER BY pi.position
        """,
        (page_id,),
    ).fetchall()
    copy = saved_copy(conn, page_id)
    if copy is not None and places[0]["render_mode"] == "static":
        code, read_at = copy
        # Scans without a browser used to keep a page as its server sent it, and
        # its hash still tells which copy is one. The scan read it in the encoding
        # that it names, where a letter can also pass for another one in UTF-8.
        if hashlib.sha256(code).hexdigest() == places[0]["html_hash"]:
            copy = as_utf_8(code), read_at
    in_code = {ref.position: ref for ref in extract_image_refs(*copy)} if copy else {}
    files_at = Counter(int(p["position"]) for p in places if not p["has_svg_text"])
    # A scan saves the page's drawings after its image files, in their order.
    first_drawing = min((int(p["position"]) for p in places if p["has_svg_text"]), default=0)
    for place in places:
        position = int(place["position"])
        if place["has_svg_text"]:
            address = drawing_address(str(place["read_at"]), position - first_drawing)
        elif copy is None:
            continue
        else:
            ref = in_code.get(position)
            sure = files_at[position] == 1 and ref is not None and ref.alt == place["alt_text"]
            address = file_address(ref.url) if ref is not None and sure else ""
        yield address, int(place["id"])


def fill_older_reports(connect: Callable[[], sqlite3.Connection], stop: Event) -> None:
    """:func:`fill_report` for every report, the newest first, until ``stop``.

    For a thread of its own while the server runs, so it opens its own
    connection. A report that fails is logged and left as it is.
    """
    saved = 0
    conn = connect()
    try:
        if not _has_column(conn):
            return
        for (scan_id,) in conn.execute("SELECT id FROM scans ORDER BY id DESC").fetchall():
            if stop.is_set():
                break
            try:
                saved += fill_report(conn, int(scan_id), stop=stop)
            except Exception as exc:
                log.warning("image_addresses.failed", scan_id=int(scan_id), error=repr(exc))
    finally:
        conn.close()
    if saved:
        log.info("image_addresses.saved", places=saved)
