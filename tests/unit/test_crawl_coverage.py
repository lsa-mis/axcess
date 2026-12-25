"""The pages a crawl knew about, and what it says about the ones it skipped.

Covers ``audit.db.crawl_coverage`` (migration 0051), the link sources in
``audit.crawler.links``, tracking-parameter normalization, and sitemap
reading restricted to the scanned host.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import httpx
import pytest
import respx

from audit.crawler import sitemap
from audit.crawler.links import discover_links
from audit.crawler.sitemap import (
    FolderQueue,
    SitemapHints,
    SitemapReader,
    folders_below,
    read_site_sitemaps,
    sitemap_folders,
    sitemap_hints,
)
from audit.crawler.url_policy import normalize
from audit.db import crawl_coverage

MIGRATION = Path(__file__).parents[2] / "src/audit/db/migrations/0051_crawl_coverage"
BASE = "https://x.test/docs/"


def _scan(conn: sqlite3.Connection, seed: str = BASE) -> int:
    cur = conn.execute(
        "INSERT INTO scans (seed_url, status, page_count, finding_count, config_json) "
        "VALUES (?, 'running', 0, 0, '{}')",
        (seed,),
    )
    return int(cur.lastrowid or 0)


def _page(conn: sqlite3.Connection, scan_id: int, url: str) -> None:
    conn.execute(
        "INSERT INTO pages (scan_id, url_normalized, status_code, render_mode) "
        "VALUES (?, ?, 200, 'static')",
        (scan_id, url),
    )


# --- known pages and the unvisited counts --------------------------------------


def test_repeat_sightings_widen_what_is_known(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan(tmp_db)
    first = crawl_coverage.note_known(
        tmp_db, scan_id=scan_id, url=BASE + "a.html", depth=1, via="sitemap"
    )
    again = crawl_coverage.note_known(
        tmp_db, scan_id=scan_id, url=BASE + "a.html", depth=4, via="link"
    )
    assert first.new and not again.new
    assert again.min_depth == 1
    row = tmp_db.execute("SELECT linked, in_sitemap FROM crawl_known_urls").fetchone()
    assert (row["linked"], row["in_sitemap"]) == (1, 1)


def test_visited_is_never_replaced(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan(tmp_db)
    url = BASE + "a.html"
    crawl_coverage.set_outcome(tmp_db, scan_id=scan_id, url=url, outcome="visited", depth=0)
    crawl_coverage.set_outcome(tmp_db, scan_id=scan_id, url=url, outcome="blocked", depth=0)
    known = crawl_coverage.get_known(tmp_db, scan_id=scan_id, url=url)
    assert known is not None and known.outcome == "visited"


def test_finalize_counts_each_reason(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan(tmp_db)
    note = crawl_coverage.note_known
    note(tmp_db, scan_id=scan_id, url=BASE, depth=0, via="link")
    crawl_coverage.set_outcome(tmp_db, scan_id=scan_id, url=BASE, outcome="visited", depth=0)
    note(tmp_db, scan_id=scan_id, url=BASE + "waiting.html", depth=2, via="link")
    note(tmp_db, scan_id=scan_id, url=BASE + "deep.html", depth=11, via="link")
    crawl_coverage.set_outcome(
        tmp_db, scan_id=scan_id, url=BASE + "logout", outcome="blocked", depth=1
    )
    crawl_coverage.set_outcome(
        tmp_db, scan_id=scan_id, url=BASE + "dupe.html", outcome="duplicate", depth=1
    )
    # The slash-less spelling of a known folder is the same page, counted once.
    note(tmp_db, scan_id=scan_id, url=BASE + "guides/", depth=1, via="link")
    note(tmp_db, scan_id=scan_id, url=BASE + "guides", depth=1, via="link")

    counts = crawl_coverage.finalize(tmp_db, scan_id=scan_id, max_depth=10, page_limit_reached=True)

    assert (counts.page_limit, counts.depth_limit, counts.blocked, counts.stopped) == (2, 1, 1, 0)
    row = tmp_db.execute(
        "SELECT unvisited_page_limit, unvisited_depth_limit, unvisited_blocked, "
        "unvisited_stopped, pages_found FROM scans WHERE id = ?",
        (scan_id,),
    ).fetchone()
    # Pages found: every page the scan knew of. No page row was saved here,
    # so it is the 2 waiting, 1 too deep and 1 blocked; the duplicate and
    # the folder's slash-less twin are not counted again.
    assert tuple(row) == (2, 1, 1, 0, 4)


def test_finalize_does_not_blame_the_page_limit_when_it_was_not_reached(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id = _scan(tmp_db)
    crawl_coverage.note_known(tmp_db, scan_id=scan_id, url=BASE + "left.html", depth=1, via="link")
    counts = crawl_coverage.finalize(
        tmp_db, scan_id=scan_id, max_depth=10, page_limit_reached=False
    )
    # Not reached because the scan ended first (stopped or failed).
    assert (counts.page_limit, counts.stopped) == (0, 1)


def test_pages_found_counts_pages_visited_and_failed_once(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan(tmp_db)
    for name in ("a.html", "landing.html", "broken.html", "saved-error.html"):
        crawl_coverage.note_known(tmp_db, scan_id=scan_id, url=BASE + name, depth=1, via="link")
    _page(tmp_db, scan_id, BASE + "a.html")
    crawl_coverage.set_outcome(
        tmp_db, scan_id=scan_id, url=BASE + "a.html", outcome="visited", depth=0
    )
    # A redirect's landing address is marked visited but has no page row of
    # its own: it is the page saved under the address that led to it.
    crawl_coverage.set_outcome(
        tmp_db, scan_id=scan_id, url=BASE + "landing.html", outcome="visited", depth=0
    )
    crawl_coverage.set_outcome(
        tmp_db, scan_id=scan_id, url=BASE + "broken.html", outcome="failed", depth=0
    )
    _page(tmp_db, scan_id, BASE + "saved-error.html")
    crawl_coverage.set_outcome(
        tmp_db, scan_id=scan_id, url=BASE + "saved-error.html", outcome="failed", depth=0
    )

    crawl_coverage.finalize(tmp_db, scan_id=scan_id, max_depth=10, page_limit_reached=False)

    found = tmp_db.execute("SELECT pages_found FROM scans WHERE id = ?", (scan_id,)).fetchone()
    # 2 page rows, plus the failed page that left none. The landing address
    # is not a second page.
    assert found["pages_found"] == 3
    assert crawl_coverage.count_found_live(tmp_db, scan_id) == 3


def test_sitemap_not_visited_keeps_the_sitemap_order(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan(tmp_db)
    for name in ("c.html", "a.html", "b.html"):
        crawl_coverage.note_known(tmp_db, scan_id=scan_id, url=BASE + name, depth=1, via="sitemap")
    crawl_coverage.set_outcome(
        tmp_db, scan_id=scan_id, url=BASE + "a.html", outcome="visited", depth=0
    )
    crawl_coverage.note_known(
        tmp_db, scan_id=scan_id, url=BASE + "linked.html", depth=1, via="link"
    )
    assert crawl_coverage.sitemap_not_visited(tmp_db, scan_id=scan_id) == [
        BASE + "c.html",
        BASE + "b.html",
    ]


def test_finalize_marks_pages_only_a_sitemap_led_to(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan(tmp_db)
    for url, via in (
        (BASE + "only-sitemap.html", "sitemap"),
        (BASE + "both.html", "sitemap"),
        (BASE + "both.html", "link"),
        (BASE + "linked.html", "link"),
    ):
        crawl_coverage.note_known(tmp_db, scan_id=scan_id, url=url, depth=1, via=via)  # type: ignore[arg-type]
    for url in ("only-sitemap.html", "both.html", "linked.html"):
        _page(tmp_db, scan_id, BASE + url)

    crawl_coverage.finalize(tmp_db, scan_id=scan_id, max_depth=10, page_limit_reached=False)

    marked = {
        r["url_normalized"]
        for r in tmp_db.execute("SELECT url_normalized FROM pages WHERE found_only_in_sitemap = 1")
    }
    assert marked == {BASE + "only-sitemap.html"}


def test_finalize_clears_the_sitemap_only_mark_once_a_link_is_found(
    tmp_db: sqlite3.Connection,
) -> None:
    # A scan stopped and continued: the first finish knew the page only from
    # the sitemap, the second found a link to it.
    scan_id = _scan(tmp_db)
    url = BASE + "later-linked.html"
    crawl_coverage.note_known(tmp_db, scan_id=scan_id, url=url, depth=1, via="sitemap")
    _page(tmp_db, scan_id, url)
    crawl_coverage.finalize(tmp_db, scan_id=scan_id, max_depth=10, page_limit_reached=False)
    mark = "SELECT found_only_in_sitemap FROM pages WHERE url_normalized = ?"
    assert tmp_db.execute(mark, (url,)).fetchone()[0] == 1

    crawl_coverage.note_known(tmp_db, scan_id=scan_id, url=url, depth=2, via="link")
    crawl_coverage.finalize(tmp_db, scan_id=scan_id, max_depth=10, page_limit_reached=False)
    assert tmp_db.execute(mark, (url,)).fetchone()[0] == 0


def test_live_count_includes_pages_still_waiting(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan(tmp_db)
    crawl_coverage.note_known(tmp_db, scan_id=scan_id, url=BASE + "a.html", depth=1, via="link")
    crawl_coverage.set_outcome(
        tmp_db, scan_id=scan_id, url=BASE + "a.html", outcome="visited", depth=1
    )
    _page(tmp_db, scan_id, BASE + "a.html")
    # Known, no outcome yet, no page row: waiting to be visited.
    crawl_coverage.note_known(tmp_db, scan_id=scan_id, url=BASE + "b.html", depth=2, via="link")
    crawl_coverage.note_known(tmp_db, scan_id=scan_id, url=BASE + "c.html", depth=1, via="sitemap")

    assert crawl_coverage.count_found_live(tmp_db, scan_id) == 3


def test_one_scan_never_counts_another_scans_pages(tmp_db: sqlite3.Connection) -> None:
    scan_a = _scan(tmp_db)
    scan_b = _scan(tmp_db)
    crawl_coverage.note_known(tmp_db, scan_id=scan_b, url=BASE + "b.html", depth=11, via="link")
    _page(tmp_db, scan_b, BASE + "b.html")
    counts = crawl_coverage.finalize(tmp_db, scan_id=scan_a, max_depth=10, page_limit_reached=True)
    assert (counts.page_limit, counts.depth_limit, counts.blocked, counts.stopped) == (0, 0, 0, 0)
    assert (
        crawl_coverage.page_for_address(
            tmp_db, scan_id=scan_a, url=BASE + "b.html", raw=BASE + "b.html"
        )
        is None
    )


def test_directory_twin_only_for_folder_like_paths() -> None:
    assert crawl_coverage.directory_twin("https://x.test/docs/guides") == (
        "https://x.test/docs/guides/"
    )
    assert crawl_coverage.directory_twin("https://x.test/docs/a.html") is None
    assert crawl_coverage.directory_twin("https://x.test/docs/") is None


def test_migration_rolls_back_and_forward_cleanly(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan(tmp_db)
    crawl_coverage.note_known(tmp_db, scan_id=scan_id, url=BASE, depth=0, via="link")

    tmp_db.executescript(MIGRATION.with_suffix(".rollback.sql").read_text())
    tables = {r[0] for r in tmp_db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "crawl_known_urls" not in tables
    scan_columns = {r[1] for r in tmp_db.execute("PRAGMA table_info(scans)")}
    assert "unvisited_page_limit" not in scan_columns

    tmp_db.executescript(MIGRATION.with_suffix(".sql").read_text())
    assert tmp_db.execute("SELECT COUNT(*) FROM crawl_known_urls").fetchone()[0] == 0
    page_columns = {r[1] for r in tmp_db.execute("PRAGMA table_info(pages)")}
    assert "found_only_in_sitemap" in page_columns


# --- where a page leads -------------------------------------------------------


def test_discover_links_reads_areas_buttons_and_button_only_forms() -> None:
    body = b"""
    <a href="a.html">A</a>
    <a href="javascript:void(0)">Script</a>
    <map><area href="north.html" alt="North"></map>
    <button onclick="location.href='calc.html'">Calculator</button>
    <button onclick="window.location = '/x/y.html'">Y</button>
    <span onclick="window.open('popup.html')">Popup</span>
    <form action="results.html">
      <input type="hidden" name="view" value="all"><button>Go</button>
    </form>
    <form action="search.html"><input name="q"><button>Search</button></form>
    <form action="delete.html" method="post"><button>Delete</button></form>
    <form action="pick.html"><select name="s"></select><button>Pick</button></form>
    """
    assert discover_links(BASE, body) == [
        BASE + "a.html",
        BASE + "north.html",
        BASE + "calc.html",
        "https://x.test/x/y.html",
        BASE + "popup.html",
        BASE + "results.html?view=all",
    ]


def test_discover_links_lists_links_before_image_maps_buttons_and_forms() -> None:
    # Pages are visited in this order, so it decides which ones a page limit keeps.
    body = b"""
    <form action="results.html"><button>Results</button></form>
    <button onclick="location.href='calc.html'">Calculator</button>
    <map><area href="north.html" alt="North"></map>
    <a href="a.html">A</a>
    <svg><a xlink:href="drawn.html"><text>Drawn</text></a></svg>
    """
    assert discover_links(BASE, body) == [
        BASE + "a.html",
        BASE + "drawn.html",
        BASE + "north.html",
        BASE + "calc.html",
        BASE + "results.html",
    ]


def test_discover_links_skips_addresses_built_in_code() -> None:
    body = b"""
    <button onclick="location.href='/docs/item/' + itemId">Item</button>
    <button onclick="location.href = 'whole.html'; return false">Whole</button>
    """
    assert discover_links(BASE, body) == [BASE + "whole.html"]


def test_discover_links_skips_a_form_address_that_cannot_be_read() -> None:
    """Until 2026-12-23 one of these lost every link of the page."""
    body = b"""
    <a href="a.html">A</a>
    <form action="http://[site]/search"><button>Search</button></form>
    <form action="b.html">
      <button formaction="//[site]/c">Go to C</button>
      <button formaction="d.html">Go to D</button>
    </form>
    """
    assert discover_links(BASE, body) == [BASE + "a.html", BASE + "d.html"]


def test_discover_links_follows_what_each_submit_button_sends() -> None:
    body = b"""
    <form action="results.html">
      <button name="view" value="all">All results</button>
      <button name="view" value="new">New results</button>
    </form>
    <form action="a.html">
      <button formaction="b.html">Go to B</button>
      <button formmethod="post">Post it</button>
      <input type="image" src="go.png" alt="Go">
    </form>
    <form action="lone.html"><input type="hidden" name="k" value="1"></form>
    """
    assert discover_links(BASE, body) == [
        BASE + "results.html?view=all",
        BASE + "results.html?view=new",
        BASE + "b.html",
        BASE + "lone.html?k=1",
    ]


def test_discover_links_survives_unreadable_markup() -> None:
    assert discover_links(BASE, b"") == []


# --- one page, many addresses -------------------------------------------------


def test_normalize_drops_tracking_parameters_only() -> None:
    assert normalize("https://x.test/a?utm_source=mail&UTM_Medium=e&id=3&fbclid=z") == (
        "https://x.test/a?id=3"
    )
    assert normalize("https://x.test/a?page=2&ref=nav") == "https://x.test/a?page=2&ref=nav"


# --- sitemaps -----------------------------------------------------------------

_URLSET = """<?xml version="1.0"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{}</urlset>"""
_INDEX = """<?xml version="1.0"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{}</sitemapindex>"""


def _urls(*locs: str) -> str:
    return _URLSET.format("".join(f"<url><loc>{loc}</loc></url>" for loc in locs))


def _missing_elsewhere() -> None:
    """Every request no earlier route matches answers 404, as on a real site.

    Added last: respx matches routes in the order they were added.
    """
    respx.route().mock(return_value=httpx.Response(404))


def _requested() -> list[str]:
    return [str(call.request.url) for call in respx.calls]


@pytest.mark.asyncio
@respx.mock
async def test_the_start_tries_every_name_in_the_folder_and_each_one_above() -> None:
    # Nearest folder first, the root last, and the robots.txt sitemaps before
    # them all. The names come from the developer's list of real sitemap
    # addresses on umich.edu sites (2026-12-19).
    _missing_elsewhere()
    async with httpx.AsyncClient() as client:
        await read_site_sitemaps(
            client, "https://x.test/a/b/", ["https://x.test/declared.xml"], path_prefix="/a/b/"
        )
    names = ["sitemap.xml", "sitemap_index.xml", "sitemaps.xml", "wp-sitemap.xml"]
    assert _requested() == [
        "https://x.test/declared.xml",
        *(f"https://x.test/a/b/{name}" for name in names),
        *(f"https://x.test/a/{name}" for name in names),
        *(f"https://x.test/{name}" for name in names),
    ]


def test_folders_below_the_scan_s_folder_shallowest_first() -> None:
    assert folders_below("https://x.test/a/b/page") == ["https://x.test/a/", "https://x.test/a/b/"]
    # An address ending in a slash is a folder itself.
    assert folders_below("https://x.test/a/b/") == ["https://x.test/a/", "https://x.test/a/b/"]
    assert folders_below("https://x.test/page") == []
    # The scan's folder and those above it are the start's.
    assert folders_below("https://x.test/a/b/c", "/a/") == ["https://x.test/a/b/"]


def test_the_folder_queue_gives_a_new_host_first_then_the_shallowest_folder_once() -> None:
    queue = FolderQueue("https://x.test/", "/")
    queue.add_address("https://x.test/2025/10/03/post/")
    queue.add_address("https://x.test/academics/programs/")
    queue.add_address("https://sub.x.test/page")
    queue.add_address("https://x.test/academics/")
    places = []
    while (place := queue.pop()) is not None:
        places.append((place.url, place.kind))
    assert places == [
        ("https://sub.x.test/", "host"),
        ("https://x.test/2025/", "guess"),
        ("https://x.test/academics/", "guess"),
        ("https://x.test/2025/10/", "guess"),
        ("https://x.test/academics/programs/", "guess"),
        ("https://x.test/2025/10/03/", "guess"),
        ("https://x.test/2025/10/03/post/", "guess"),
    ]
    # The start host is not among them: its start set is read at the start.
    # A folder queued once is not queued again.
    queue.add_address("https://x.test/academics/")
    assert queue.pop() is None
    assert len(queue) == 0


def test_where_pages_point_comes_before_any_guess() -> None:
    # The rossweb case (2026-12-19): the home page links to 29 folders, and
    # only the pages inside a folder say whether it is a site of its own.
    queue = FolderQueue("https://x.test/", "/")
    queue.add_address("https://x.test/business-cards/")
    queue.add_address("https://x.test/academics/news/")
    queue.add_hints(
        SitemapHints(
            sitemaps=("https://x.test/footer-sitemap.xml",),
            homes=("https://x.test/academics/news/", "https://x.test/academics/"),
        )
    )
    # Guesses wait while pages are still to be visited.
    assert queue.pop(guesses=False) == sitemap.SitemapPlace(
        "https://x.test/footer-sitemap.xml", "sitemap"
    )
    assert [queue.pop(guesses=False), queue.pop(guesses=False)] == [
        sitemap.SitemapPlace("https://x.test/academics/", "home"),
        sitemap.SitemapPlace("https://x.test/academics/news/", "home"),
    ]
    assert queue.pop(guesses=False) is None
    assert len(queue) == 1
    # A folder a page named as a home is not guessed again; the rest is.
    assert queue.pop() == sitemap.SitemapPlace("https://x.test/business-cards/", "guess")
    assert queue.pop() is None


def test_a_home_outside_the_scan_s_folder_is_left_out() -> None:
    queue = FolderQueue("https://x.test/it/", "/it/")
    queue.add_hints(
        SitemapHints(homes=("https://x.test/", "https://x.test/hr/", "https://x.test/it/help/"))
    )
    assert queue.pop() == sitemap.SitemapPlace("https://x.test/it/help/", "home")
    assert queue.pop() is None


def test_a_closed_kind_is_dropped_but_a_guess_can_still_be_named_a_home() -> None:
    queue = FolderQueue("https://x.test/", "/")
    queue.add_address("https://x.test/a/page")
    queue.close("guess")
    assert len(queue) == 0
    queue.add_address("https://x.test/b/page")
    assert queue.pop() is None
    queue.add_hints(SitemapHints(homes=("https://x.test/a/",)))
    assert queue.pop() == sitemap.SitemapPlace("https://x.test/a/", "home")


def test_sitemap_hints_read_a_wordpress_site_s_home_and_its_sitemap_links() -> None:
    # Cut down from rossweb.bus.umich.edu/academics/ (fetched 2026-12-19):
    # every page names its folder site's home twice.
    page = """<html><head>
    <link rel="https://api.w.org/" href="https://rossweb.bus.umich.edu/academics/wp-json/" />
    <link rel="EditURI" type="application/rsd+xml"
          href="https://rossweb.bus.umich.edu/academics/xmlrpc.php?rsd" />
    <link rel="sitemap" type="application/xml" href="/academics/sitemaps.xml">
    </head><body>
    <a class="brand" href="https://rossweb.bus.umich.edu/academics/" rel="home">Academics</a>
    <a href="/page-sitemap1.xml">Pages</a>
    <a href="https://rossweb.bus.umich.edu/sitemap.xml.gz">Not read</a>
    <a href="https://other.test/sitemap.xml">Another site</a>
    <a href="https://other.test/" rel="home">Another site's home</a>
    <a href="/academics/programs/">Programs</a>
    </body></html>"""
    hints = sitemap_hints("https://rossweb.bus.umich.edu/academics/programs/mba", page)
    assert hints == SitemapHints(
        sitemaps=(
            "https://rossweb.bus.umich.edu/academics/sitemaps.xml",
            "https://rossweb.bus.umich.edu/page-sitemap1.xml",
        ),
        homes=("https://rossweb.bus.umich.edu/academics/",),
    )


def test_sitemap_hints_of_a_page_that_says_nothing() -> None:
    assert sitemap_hints("https://x.test/a/", "<p>No pointers.</p>") == SitemapHints()
    assert sitemap_hints("https://x.test/a/", b"") == SitemapHints()


@pytest.mark.asyncio
@respx.mock
async def test_a_folder_is_tried_once_and_robots_txt_decides_each_name() -> None:
    _missing_elsewhere()

    async def allowed(url: str) -> bool:
        return not url.endswith("/wp-sitemap.xml")

    async with httpx.AsyncClient() as client:
        reader = SitemapReader(client, allowed=allowed)
        await reader.read_folder("https://x.test/a/")
        await reader.read_folder("https://x.test/a/")
    assert _requested() == [
        "https://x.test/a/sitemap.xml",
        "https://x.test/a/sitemap_index.xml",
        "https://x.test/a/sitemaps.xml",
    ]


@pytest.mark.asyncio
@respx.mock
async def test_the_folder_cap_stops_the_names() -> None:
    _missing_elsewhere()
    async with httpx.AsyncClient() as client:
        reader = SitemapReader(client, max_folders=2)
        for folder in ("a", "b", "c"):
            await reader.read_folder(f"https://x.test/{folder}/")
        assert not reader.folders_left()
        # Guesses have a cap of their own.
        assert reader.folders_left(guess=True)
    assert len(_requested()) == 2 * len(sitemap.SITEMAP_NAMES)


@pytest.mark.asyncio
@respx.mock
async def test_guesses_have_a_smaller_cap_of_their_own() -> None:
    _missing_elsewhere()
    async with httpx.AsyncClient() as client:
        reader = SitemapReader(client, max_guesses=1)
        await reader.read_folder("https://x.test/a/", guess=True)
        await reader.read_folder("https://x.test/b/", guess=True)
        assert not reader.folders_left(guess=True)
        # A folder the site points to is still read.
        await reader.read_folder("https://x.test/c/")
    assert _requested() == [
        *(f"https://x.test/a/{name}" for name in sitemap.SITEMAP_NAMES),
        *(f"https://x.test/c/{name}" for name in sitemap.SITEMAP_NAMES),
    ]
    assert sitemap.MAX_SITEMAP_GUESSES < sitemap.MAX_SITEMAP_FOLDERS


@pytest.mark.asyncio
@respx.mock
async def test_a_sitemap_a_page_links_to_follows_robots_txt() -> None:
    respx.get("https://x.test/a/sitemaps.xml").mock(
        return_value=httpx.Response(200, content=_urls("https://x.test/a/page"))
    )
    _missing_elsewhere()

    async def allowed(url: str) -> bool:
        return "/private/" not in url

    async with httpx.AsyncClient() as client:
        reader = SitemapReader(client, allowed=allowed)
        found = await reader.read(
            "https://x.test/a/sitemaps.xml", site="https://x.test/a/sitemaps.xml", ask_robots=True
        )
        refused = await reader.read(
            "https://x.test/private/sitemap.xml",
            site="https://x.test/private/sitemap.xml",
            ask_robots=True,
        )
    assert found == ["https://x.test/a/page"]
    assert refused == []
    assert _requested() == ["https://x.test/a/sitemaps.xml"]


@pytest.mark.asyncio
@respx.mock
async def test_names_that_are_not_sitemaps_do_not_spend_the_file_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sitemap, "MAX_SITEMAP_FILES", 2)
    respx.get("https://x.test/e/sitemaps.xml").mock(
        return_value=httpx.Response(200, content=_urls("https://x.test/e/page"))
    )
    _missing_elsewhere()
    async with httpx.AsyncClient() as client:
        reader = SitemapReader(client)
        for folder in ("a", "b", "c", "d"):
            assert await reader.read_folder(f"https://x.test/{folder}/") == []
        assert await reader.read_folder("https://x.test/e/") == ["https://x.test/e/page"]


def test_sitemap_folders_end_at_the_root() -> None:
    assert sitemap_folders(BASE, "/docs/") == ["https://x.test/docs/", "https://x.test/"]
    assert sitemap_folders(BASE, "/") == ["https://x.test/"]
    assert sitemap_folders(BASE, "") == ["https://x.test/"]


@pytest.mark.asyncio
@respx.mock
async def test_read_site_sitemaps_finds_a_plural_folder_sitemap_and_wordpress_s_own() -> None:
    # rossweb.bus.umich.edu publishes /academics/sitemaps.xml; WordPress 5.5
    # and later publishes /wp-sitemap.xml. Neither name was tried before.
    respx.get("https://x.test/docs/sitemaps.xml").mock(
        return_value=httpx.Response(200, content=_urls("https://x.test/docs/plural.html"))
    )
    respx.get("https://x.test/wp-sitemap.xml").mock(
        return_value=httpx.Response(200, content=_urls("https://x.test/docs/wp.html"))
    )
    _missing_elsewhere()
    async with httpx.AsyncClient() as client:
        urls = await read_site_sitemaps(client, BASE, [], path_prefix="/docs/")
    assert urls == ["https://x.test/docs/plural.html", "https://x.test/docs/wp.html"]


@pytest.mark.asyncio
@respx.mock
async def test_a_sitemap_that_several_names_redirect_to_is_read_once() -> None:
    # WordPress with Yoast: /sitemap.xml and /wp-sitemap.xml both redirect to
    # /sitemap_index.xml, which robots.txt names too.
    to_index = httpx.Response(301, headers={"location": "/sitemap_index.xml"})
    respx.get("https://x.test/sitemap.xml").mock(return_value=to_index)
    respx.get("https://x.test/wp-sitemap.xml").mock(return_value=to_index)
    index = respx.get("https://x.test/sitemap_index.xml").mock(
        return_value=httpx.Response(
            200,
            content=_INDEX.format("<sitemap><loc>https://x.test/page-sitemap.xml</loc></sitemap>"),
        )
    )
    child = respx.get("https://x.test/page-sitemap.xml").mock(
        return_value=httpx.Response(200, content=_urls("https://x.test/docs/p.html"))
    )
    _missing_elsewhere()
    async with httpx.AsyncClient() as client:
        urls = await read_site_sitemaps(client, BASE, ["https://x.test/sitemap_index.xml"])
    assert urls == ["https://x.test/docs/p.html"]
    assert index.call_count == 1
    assert child.call_count == 1


@pytest.mark.asyncio
@respx.mock
async def test_a_child_two_indexes_list_is_read_once() -> None:
    respx.get("https://x.test/sitemap.xml").mock(
        return_value=httpx.Response(
            200, content=_INDEX.format("<sitemap><loc>https://x.test/shared.xml</loc></sitemap>")
        )
    )
    respx.get("https://x.test/sitemaps.xml").mock(
        return_value=httpx.Response(
            200, content=_INDEX.format("<sitemap><loc>https://x.test/shared.xml</loc></sitemap>")
        )
    )
    shared = respx.get("https://x.test/shared.xml").mock(
        return_value=httpx.Response(200, content=_urls("https://x.test/docs/s.html"))
    )
    _missing_elsewhere()
    async with httpx.AsyncClient() as client:
        urls = await read_site_sitemaps(client, BASE, [])
    assert urls == ["https://x.test/docs/s.html"]
    assert shared.call_count == 1


@pytest.mark.asyncio
@respx.mock
async def test_read_site_sitemaps_reads_robots_lines_and_stays_on_the_host() -> None:
    respx.get("https://x.test/declared.xml").mock(
        return_value=httpx.Response(
            200,
            content=_INDEX.format(
                "<sitemap><loc>https://x.test/child.xml</loc></sitemap>"
                "<sitemap><loc>https://other.test/child.xml</loc></sitemap>"
            ),
        )
    )
    respx.get("https://x.test/child.xml").mock(
        return_value=httpx.Response(200, content=_urls("https://x.test/docs/c.html"))
    )
    respx.get("https://x.test/sitemap.xml").mock(
        return_value=httpx.Response(
            200, content=_urls("https://x.test/docs/s.html", "https://x.test/docs/c.html")
        )
    )
    other = respx.get("https://other.test/child.xml").mock(
        return_value=httpx.Response(200, content=_urls("https://other.test/z"))
    )
    elsewhere = respx.get("https://elsewhere.test/robots-said.xml").mock(
        return_value=httpx.Response(200, content=_urls("https://x.test/docs/e.html"))
    )
    _missing_elsewhere()

    async with httpx.AsyncClient() as client:
        urls = await read_site_sitemaps(
            client,
            "https://x.test/",
            ["https://x.test/declared.xml", "https://elsewhere.test/robots-said.xml"],
        )

    assert urls == ["https://x.test/docs/c.html", "https://x.test/docs/s.html"]
    assert not other.called
    assert not elsewhere.called


@pytest.mark.asyncio
@respx.mock
async def test_read_site_sitemaps_stops_at_the_cap() -> None:
    respx.get("https://x.test/sitemap.xml").mock(
        return_value=httpx.Response(200, content=_urls(*(f"https://x.test/{i}" for i in range(9))))
    )
    _missing_elsewhere()
    async with httpx.AsyncClient() as client:
        urls = await read_site_sitemaps(client, "https://x.test/", [], max_urls=3)
    assert len(urls) == 3


@pytest.mark.asyncio
@respx.mock
async def test_read_site_sitemaps_requests_no_file_once_the_cap_is_reached() -> None:
    respx.get("https://x.test/sitemap.xml").mock(
        return_value=httpx.Response(
            200,
            content=(
                b'<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                b"<sitemap><loc>https://x.test/one.xml</loc></sitemap>"
                b"<sitemap><loc>https://x.test/two.xml</loc></sitemap>"
                b"</sitemapindex>"
            ),
        )
    )
    respx.get("https://x.test/one.xml").mock(
        return_value=httpx.Response(200, content=_urls(*(f"https://x.test/{i}" for i in range(5))))
    )
    two = respx.get("https://x.test/two.xml").mock(
        return_value=httpx.Response(200, content=_urls("https://x.test/later"))
    )
    index = respx.get("https://x.test/sitemap_index.xml").mock(return_value=httpx.Response(404))
    _missing_elsewhere()
    async with httpx.AsyncClient() as client:
        urls = await read_site_sitemaps(client, "https://x.test/", [], max_urls=3)
    assert urls == ["https://x.test/0", "https://x.test/1", "https://x.test/2"]
    assert not two.called
    assert not index.called


@pytest.mark.asyncio
@respx.mock
async def test_a_sitemap_over_the_size_cap_is_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    from audit.crawler import sitemap

    monkeypatch.setattr(sitemap, "MAX_SITEMAP_BYTES", 100)
    respx.get("https://x.test/sitemap.xml").mock(
        return_value=httpx.Response(200, content=_urls(*(f"https://x.test/{i}" for i in range(20))))
    )
    _missing_elsewhere()
    async with httpx.AsyncClient() as client:
        assert await read_site_sitemaps(client, "https://x.test/", []) == []
