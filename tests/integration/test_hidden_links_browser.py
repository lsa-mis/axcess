"""The hidden-link check in a real browser: the inspector's rule, offline.

A link counts as hidden when it has no box and it or an element around it is
``display: none``, after a closed ``<details>`` around it is opened, as the
page inspector opens it. A link the saved CSS only makes invisible
(``visibility: hidden``) has a box, and the inspector draws one, so it is not
hidden.
"""

from __future__ import annotations

from audit.linked_files import hidden_links

FILE = "https://a.test/files/map.pdf"

BODY = (
    b"<html><head><title>Hidden links</title></head><body>"
    b"<a href='/files/map.pdf'>Shown</a>"
    b"<div class='panel'><a href='/files/map.pdf'>In a closed panel</a></div>"
    b"<details><summary>More</summary><a href='/files/map.pdf'>In details</a></details>"
    b"<ul class='mega'><li><a href='/files/map.pdf'>In a mega menu</a></li></ul>"
    b"<a href='/files/map.pdf' style='display:none'>Itself hidden</a>"
    b"<script>document.querySelector('.panel').style.display='block'</script>"
    b"</body></html>"
)
CSS = ".panel{display:none}.mega{visibility:hidden;opacity:0}"


async def test_counts_the_links_the_inspector_shows_without_a_box() -> None:
    html, links = hidden_links.prepare(BODY, "https://a.test/", FILE, CSS)
    assert links == 5
    job = hidden_links._Job(key=(1, "t", 1, 7), page_id=7, html=html, links=links)

    counts = await hidden_links._draw([job])

    # The closed panel and the link hidden itself; the details section is
    # opened, the mega menu link keeps a box, and the page's script (which
    # would show the panel) never runs.
    assert counts == {7: 2}
