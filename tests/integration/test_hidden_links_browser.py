"""The hidden-link check in a real browser: the one rule for "hidden", offline.

The server runs ``audit/rules/hidden_at_load.js``, the rule the page
inspector runs too. A link is hidden when a person cannot see it on the page
as it loaded, whatever the cause; screen readers skip it only when the cause
is ``display: none``, ``visibility: hidden`` or a closed ``<details>``. One
drawing answers every file the page links to, and the page's own scripts
never run.
"""

from __future__ import annotations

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
