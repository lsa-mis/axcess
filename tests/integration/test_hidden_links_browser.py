"""The hidden-link check in a real browser: the one rule for "hidden", offline.

The server runs ``audit/rules/hidden_at_load.js``, the rule the page
inspector runs too. A link is hidden when a person cannot see it on the page
as it loaded, whatever the cause; screen readers skip it only when the cause
is ``display: none``, ``visibility: hidden`` or a closed ``<details>``. One
drawing answers every file the page links to, and the page's own scripts
never run.
"""

from __future__ import annotations

from typing import Any

from audit.linked_files import hidden_links

FILE = "https://a.test/files/map.pdf"
OTHER = "https://a.test/files/other.pdf"

BODY = (
    b"<html><head><title>Hidden links</title></head><body>"
    b"<a href='/files/map.pdf'>Shown</a>"
    b"<div class='panel'><a href='/files/map.pdf'>In a closed panel</a>"
    b"<a href='/files/other.pdf'>Other, in the panel</a></div>"
    b"<details><summary>More</summary><a href='/files/map.pdf'>In details</a></details>"
    b"<nav style='position:relative;height:40px'>Menu"
    b"<ul class='mega'><li style='padding-top:20px'>"
    b"<a href='/files/map.pdf'>In a closed mega menu</a></li></ul></nav>"
    b"<a href='/files/map.pdf' style='display:none'>Itself hidden</a>"
    b"<div style='height:0;overflow:hidden'><a href='/files/map.pdf'>Clipped</a></div>"
    b"<a href='/files/map.pdf' style='position:absolute;left:-9999px'>Skip-link style</a>"
    b"<a href='/files/other.pdf'>Other, shown</a>"
    b"<script>document.querySelector('.panel').style.display='block'</script>"
    b"</body></html>"
)
# The mega menu as on rossweb.bus.umich.edu: hidden and 1 pixel tall.
CSS = (
    ".panel{display:none}"
    ".mega{position:absolute;top:40px;left:0;width:600px;height:1px;margin:0;"
    "overflow:hidden;visibility:hidden}"
)


async def test_every_way_of_hiding_counts_and_screen_readers_are_told_apart() -> None:
    html, links = hidden_links.prepare(BODY, "https://a.test/", {FILE: 7, OTHER: 8}, CSS)
    assert links == {7: 7, 8: 2}
    job = hidden_links._PageJob(page_id=3, html=html, links=links)

    tallies = await hidden_links._draw([job], 2)

    # The map: all but the first link are hidden. The panel, the closed
    # section, the mega menu and the link hidden itself are skipped by
    # screen readers; the clipped link and the off-screen one are read.
    the_map = hidden_links._answer(job, 7, tallies[3])
    assert (the_map.links, the_map.hidden, the_map.screen_reader) == (7, 6, 2)
    assert the_map.causes == (
        "display-none",
        "closed-details",
        "visibility-hidden",
        "clipped",
        "off-screen",
    )
    # The other file: only the one in the panel, which the page's script
    # would have shown; scripts are off.
    other = hidden_links._answer(job, 8, tallies[3])
    assert (other.links, other.hidden, other.screen_reader, other.causes) == (
        2,
        1,
        0,
        ("display-none",),
    )


# -- Which page states show the links ------------------------------------

LOAD_COPY = (
    b"<html><head></head><body><nav>"
    b"<ul class='menu' id='students'><li><a href='/files/map.pdf'>Building Maps</a></li></ul>"
    b"<ul class='menu' id='faculty'><li><a href='/files/map.pdf'>Building Maps</a></li></ul>"
    b"</nav><div class='closed'><a href='/files/map.pdf'>Building Maps</a></div>"
    b"<a href='/files/map.pdf'>Building Maps (shown)</a></body></html>"
)
# After clicking "Students": that menu is open. The other state changes nothing.
STUDENTS_COPY = LOAD_COPY.replace(b"id='students'", b"id='students' style='display:block'")
STATE_CSS = ".menu{display:none}.closed{display:none}"


async def test_only_states_that_show_a_hidden_link_are_offered(
    tmp_db: Any, tmp_path: Any, monkeypatch: Any
) -> None:
    import gzip
    import json

    from audit.blob_store import BlobStore
    from audit.db import linked_files as store

    monkeypatch.setattr(
        "audit.web.page_inspector.saved_styles_css",
        lambda conn, blob_store, *, scan_id, page_id, state_key="": (STATE_CSS, "etag"),
    )
    scan = int(
        tmp_db.execute(
            "INSERT INTO scans (seed_url, status, config_json) "
            "VALUES ('https://a.test/', 'completed', '{}')"
        ).lastrowid
    )
    page = int(
        tmp_db.execute(
            "INSERT INTO pages (scan_id, url_normalized, render_mode, rendered_html) "
            "VALUES (?, 'https://a.test/', 'js', ?)",
            (scan, gzip.compress(LOAD_COPY)),
        ).lastrowid
    )
    for key, label, body in (
        ("students", "Students", STUDENTS_COPY),
        ("chat", "Start a new chat", LOAD_COPY),
    ):
        tmp_db.execute(
            "INSERT INTO page_dom_states (page_id, scan_id, state_key, revealed_by, path_labels, "
            "encoding, dom) VALUES (?, ?, ?, ?, ?, 'gzip', ?)",
            (page, scan, key, label, json.dumps([label]), gzip.compress(body)),
        )
    file_id = store.upsert_file(
        tmp_db, scan_id=scan, url=FILE, file_type="pdf", found_by="extension", off_site=False
    )
    assert file_id is not None
    store.add_ref(tmp_db, scan_id=scan, file_id=file_id, page_id=page, how="link", link_text="M")

    gathered = hidden_links.gather_states(
        tmp_db, BlobStore(tmp_path / "blobs"), scan, file_id, page
    )
    assert gathered is not None
    answer = await hidden_links.finish_states(gathered)

    # "Students" shows the first menu's link (the 1st of 4 links); "Start a
    # new chat" shows nothing new, so it is not listed. The other menu's
    # link and the one in the closed panel show in no saved state; the link
    # shown at page load is not counted.
    assert answer.checked
    assert [(s.state_key, s.places) for s in answer.states] == [("students", (("a", 0, 4),))]
    assert (answer.never_shown, answer.unchecked_states) == (2, 0)
