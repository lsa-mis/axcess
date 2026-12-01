"""The hidden-link check in a real browser: the inspector's rule, offline.

A link counts as hidden when it has no box and it or an element around it is
``display: none``, after a closed ``<details>`` around it is opened, as the
page inspector opens it. A link the saved CSS only makes invisible
(``visibility: hidden``) has a box, and the inspector draws one, so it is not
hidden. One drawing answers every file the page links to.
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
    b"<ul class='mega'><li><a href='/files/map.pdf'>In a mega menu</a></li></ul>"
    b"<a href='/files/map.pdf' style='display:none'>Itself hidden</a>"
    b"<a href='/files/other.pdf'>Other, shown</a>"
    b"<script>document.querySelector('.panel').style.display='block'</script>"
    b"</body></html>"
)
CSS = ".panel{display:none}.mega{visibility:hidden;opacity:0}"


async def test_counts_the_links_the_inspector_shows_without_a_box() -> None:
    html, links = hidden_links.prepare(BODY, "https://a.test/", {FILE: 7, OTHER: 8}, CSS)
    assert links == {7: 5, 8: 2}
    job = hidden_links._PageJob(page_id=3, html=html, links=links)

    counts = await hidden_links._draw([job], 2)

    # For the map: the closed panel and the link hidden itself; the details
    # section is opened, the mega menu link keeps a box, and the page's
    # script (which would show the panel) never runs. For the other file:
    # the one in the panel.
    assert counts == {3: {7: 2, 8: 1}}
