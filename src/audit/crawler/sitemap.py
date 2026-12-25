"""Sitemap discovery and XML parsing.

Handles both ``urlset`` and ``sitemapindex`` documents. Parsing uses
``defusedxml`` to block XXE and billion-laughs attacks.

A sitemap can be in any folder (the developer, 2026-12-19):
rossweb.bus.umich.edu is one WordPress site per folder, each with its own
``/folder/sitemaps.xml``, and its root sitemap lists none of them. So a
crawl keeps one :class:`SitemapReader` and reads, in order:

1. at the start (``SitemapReader.read_site``), the sitemaps robots.txt
   names, then every name in ``SITEMAP_NAMES`` in the scan's folder, each
   folder above it and the root (``sitemap_folders``);
2. while it visits pages, where the pages point (:func:`sitemap_hints`): a
   sitemap file a page names, and every name in a folder a page names as
   its site's home, such as the ``wp-json`` address every WordPress page
   carries; and the start-up set for each other host in scope;
3. last, as a guess, every name in the shallowest folders that found
   addresses are in, up to ``MAX_SITEMAP_GUESSES`` of them, and only once
   no page is waiting to be visited (:class:`FolderQueue`).

Guessing came first until 2026-12-19, in up to 50 folders: about 200
requests a crawl, most answered "not found". Every rossweb page names its
own site's home (``<link rel="https://api.w.org/"
href=".../academics/wp-json/">``), so the pages say which of the 29
folders its home page links to are sites, and the guesses are kept for a
site whose pages say nothing.

The reader reads only a sitemap on the host it is reading for (a robots.txt
may name one anywhere, and the crawler must not fetch arbitrary addresses on
a site's say-so), and stops at fixed numbers of folders, files, addresses
and bytes per crawl, so a huge, looping or deep site cannot stall a scan.
The address cap is shared across an index's children: once it is reached,
no further sitemap file is requested. No file is requested twice in one
crawl, a redirect's target included: on WordPress ``/sitemap.xml`` and
``/wp-sitemap.xml`` often redirect to the ``/sitemap_index.xml`` that is
also tried by name, and reading it three times would spend the file cap.
Gzipped sitemap files (``.xml.gz``) are not read.
"""

from __future__ import annotations

import asyncio
import contextlib
import heapq
import re
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urljoin, urlsplit
from xml.etree.ElementTree import Element

import httpx
from defusedxml import ElementTree as defused_et  # noqa: N813

from audit.crawler.fetcher import REQUEST_FAILED, whole_answer_in_time
from audit.html_tree import HTMLParser, link_attribute
from audit.logging import get_logger

log = get_logger(__name__)

SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
_MAX_DEPTH = 3
# Bounds for one crawl. 50,000 is the sitemap protocol's own per-file limit,
# far above the default page limit, so no real site is cut short by it.
MAX_SITEMAP_URLS = 50_000
# Sitemap files read in one crawl: every one requested, except a name tried
# in a folder that did not answer with a sitemap (MAX_SITEMAP_FOLDERS and
# MAX_SITEMAP_GUESSES bound those). 50 until 2026-12-19, when sitemaps in
# folders were added: rossweb's 22 folder sites have an index and about
# three files each.
MAX_SITEMAP_FILES = 200
# Folders tried by name because the site points there: the scan's folder
# and each folder above it, each other host's start set, and each folder a
# page names as its site's home. Each costs up to one request per name
# (four), taking the site's rate limit like a page.
MAX_SITEMAP_FOLDERS = 50
# Folders tried by name only because a found address is in them, with no
# page pointing there: the last resort, for a site whose pages say nothing
# (2026-12-19). At most 40 requests, the shallowest folders first. It was
# 50 folders, the whole folder allowance, before pages' pointers were read.
MAX_SITEMAP_GUESSES = 10
# The protocol's per-file limit too (50 MB uncompressed). A larger response
# is not a sitemap; it is dropped rather than read into memory.
MAX_SITEMAP_BYTES = 50 * 1024 * 1024
# Redirects followed for one sitemap file, each checked against the host.
_MAX_REDIRECTS = 5

#: The names a site publishes a sitemap under, all tried in every folder
#: (``SitemapReader.read_folder``). ``sitemap.xml`` is the protocol's own name;
#: ``sitemap_index.xml`` is Yoast's index; ``sitemaps.xml`` is the plural
#: some sites use (rossweb.bus.umich.edu has one in its root and in 22
#: section folders); ``wp-sitemap.xml`` is WordPress's own sitemap since
#: version 5.5. Before 2026-12-19 only the first two were tried, in the root,
#: and ``sitemap.xml`` in the scan's folder. The developer's list of 38 real
#: sitemap addresses on umich.edu sites (2026-12-19) had about three in four
#: under other names or folders; a robots.txt may still have named some.
SITEMAP_NAMES = ("sitemap.xml", "sitemap_index.xml", "sitemaps.xml", "wp-sitemap.xml")

#: Wraps each request in the crawl's per-host rate limit (``HostLimiter.throttle``).
Throttle = Callable[[str], AbstractAsyncContextManager[None]]
#: Whether robots.txt lets the crawl request an address (``RobotsChecker.allowed``).
Allowed = Callable[[str], Awaitable[bool]]


def _no_throttle(_url: str) -> AbstractAsyncContextManager[None]:
    return contextlib.nullcontext()


async def _always_allowed(_url: str) -> bool:
    return True


@dataclass
class _Budget:
    """What one crawl's sitemap reading may still use, shared by recursion.

    Checked before each file is requested, so an index of large children
    stops requesting them once the addresses run out, rather than reading
    every child and cutting the list afterwards.
    """

    urls_left: int
    #: Every address requested, a redirect's target included: none is
    #: requested again.
    requested: set[str] = field(default_factory=set)
    #: What ``MAX_SITEMAP_FILES`` counts (see there).
    files: int = 0

    def spent(self) -> bool:
        return self.urls_left <= 0 or self.files >= MAX_SITEMAP_FILES

    def take(self, urls: list[str]) -> list[str]:
        kept = urls[: max(self.urls_left, 0)]
        self.urls_left -= len(kept)
        return kept


async def _get_sitemap(
    client: httpx.AsyncClient,
    url: str,
    *,
    same_host_only: bool,
    throttle: Throttle,
    budget: _Budget,
) -> bytes | None:
    """The body of one sitemap file, following redirects one at a time.

    None for anything but a 200 answer, or a body over ``MAX_SITEMAP_BYTES``.
    Each request takes its own turn of the rate limit, as a page does. With
    ``same_host_only`` a redirect to another host is not followed: the
    crawler reads only the scanned host's sitemaps, and letting the client
    follow redirects itself would fetch wherever the site pointed. A
    redirect to a file this crawl already requested is not followed either
    (``budget.requested`` records each redirect's target), so a sitemap that
    several names lead to is read once.
    """
    for _ in range(_MAX_REDIRECTS + 1):
        async with throttle(url), client.stream("GET", url, follow_redirects=False) as resp:
            if not resp.is_redirect:
                if resp.status_code != 200:
                    return None
                async with whole_answer_in_time():
                    return await _read_capped(resp, url)
            location = resp.headers.get("location", "")
        target = urljoin(url, location)
        if same_host_only and not _same_host(target, url):
            log.info("sitemap.redirect_other_host", url=url, to=target)
            return None
        if target in budget.requested:
            log.info("sitemap.already_read", url=url, to=target)
            return None
        budget.requested.add(target)
        url = target
    log.warning("sitemap.too_many_redirects", url=url)
    return None


async def _read_capped(resp: httpx.Response, url: str) -> bytes | None:
    """The response body, or None once it passes ``MAX_SITEMAP_BYTES``."""
    body = bytearray()
    async for chunk in resp.aiter_bytes():
        body.extend(chunk)
        if len(body) > MAX_SITEMAP_BYTES:
            log.warning("sitemap.too_large", url=url, limit=MAX_SITEMAP_BYTES)
            return None
    return bytes(body)


async def urls_from_sitemap(
    client: httpx.AsyncClient,
    sitemap_url: str,
    *,
    depth: int = 0,
    same_host_only: bool = False,
    throttle: Throttle = _no_throttle,
    max_urls: int = MAX_SITEMAP_URLS,
    guessed: bool = False,
    _budget: _Budget | None = None,
) -> list[str]:
    """Fetch ``sitemap_url`` and return its ``<loc>`` URLs, recursing into indexes.

    Returns an empty list on fetch failure or malformed XML. Recursion stops at
    ``_MAX_DEPTH`` to bound work on pathological sitemap graphs, after
    ``MAX_SITEMAP_FILES`` files, and once ``max_urls`` addresses are read: no
    further file is requested then. A file already requested, by its own
    address or as a redirect's target, is not requested again: two indexes
    may list the same child. With ``same_host_only`` an index's children, or
    a redirect, on another host are skipped. ``throttle`` wraps each request
    in the crawl's rate limit. A ``guessed`` address (a name tried in a
    folder) counts toward ``MAX_SITEMAP_FILES`` only if it is a sitemap.
    """
    budget = _budget if _budget is not None else _Budget(urls_left=max_urls)
    if depth > _MAX_DEPTH or budget.spent() or sitemap_url in budget.requested:
        return []
    budget.requested.add(sitemap_url)
    if not guessed:
        budget.files += 1
    try:
        content = await _get_sitemap(
            client, sitemap_url, same_host_only=same_host_only, throttle=throttle, budget=budget
        )
    except REQUEST_FAILED as exc:
        log.warning("sitemap.fetch_failed", url=sitemap_url, error=str(exc))
        return []
    if not content:
        return []
    try:
        root = defused_et.fromstring(content)
    except (defused_et.ParseError, ValueError) as exc:
        log.warning("sitemap.parse_failed", url=sitemap_url, error=str(exc))
        return []

    tag = _localname(root.tag)
    if guessed and tag in ("sitemapindex", "urlset"):
        budget.files += 1
    if tag == "sitemapindex":
        urls: list[str] = []
        for child in root.findall(f"{SITEMAP_NS}sitemap"):
            loc = _loc_text(child)
            if not loc:
                continue
            if same_host_only and not _same_host(loc, sitemap_url):
                log.info("sitemap.child_other_host", url=loc)
                continue
            urls.extend(
                await urls_from_sitemap(
                    client,
                    loc,
                    depth=depth + 1,
                    same_host_only=same_host_only,
                    throttle=throttle,
                    _budget=budget,
                )
            )
            if budget.spent():
                break
        return urls
    if tag == "urlset":
        return budget.take(
            [loc for child in root.findall(f"{SITEMAP_NS}url") if (loc := _loc_text(child))]
        )
    return []


def _localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _loc_text(elem: Element) -> str | None:
    node = elem.find(f"{SITEMAP_NS}loc")
    if node is None or node.text is None:
        return None
    text = node.text.strip()
    return text or None


def _same_host(url: str, other: str) -> bool:
    try:
        a, b = urlsplit(url), urlsplit(other)
    except ValueError:  # cannot be read, such as "https://[your-domain]/sitemap.xml"
        return False
    return (
        a.scheme in ("http", "https") and (a.hostname or "").lower() == (b.hostname or "").lower()
    )


def sitemap_folders(seed_url: str, path_prefix: str = "/") -> list[str]:
    """The scan's folder and every folder above it, nearest first, ending at the root.

    ``path_prefix`` is the scan's folder (``/a/b/``), so a scan of
    ``https://x.test/a/b/`` gives ``/a/b/``, ``/a/`` and ``/``. A section of a
    large site often publishes its own sitemap, and so may the sections
    above it.
    """
    parts = urlsplit(seed_url)
    base = f"{parts.scheme}://{parts.netloc}/"
    segments = [segment for segment in path_prefix.split("/") if segment]
    return [
        base + "".join(f"{segment}/" for segment in segments[:n])
        for n in range(len(segments), -1, -1)
    ]


def folders_below(url: str, path_prefix: str = "/") -> list[str]:
    """The folders ``url`` is in below the scan's folder, shallowest first.

    ``https://x.test/a/b/page`` in a scan of ``/`` gives ``/a/`` and
    ``/a/b/``; an address ending in ``/`` is a folder itself, so
    ``https://x.test/a/b/`` gives the same two. The scan's folder and those
    above it are not included: the start tries them (``sitemap_folders``).
    """
    parts = urlsplit(url)
    prefix = path_prefix if path_prefix.endswith("/") else path_prefix + "/"
    if not parts.path.startswith(prefix):
        return []
    base = f"{parts.scheme}://{parts.netloc}"
    segments = parts.path[len(prefix) :].split("/")[:-1]
    folders: list[str] = []
    path = prefix
    for segment in segments:
        if not segment:
            break
        path += f"{segment}/"
        folders.append(base + path)
    return folders


class SitemapReader:
    """One crawl's sitemap reading: at the start, and where the crawl leads later.

    One budget for the whole crawl, so its caps hold however many folders
    the crawl finds, and no file is requested twice. ``allowed`` is the
    crawl's robots.txt rule: a name tried in a folder is a guess, and a
    sitemap a page links to is a link, so both are requested only where
    robots.txt allows; a sitemap robots.txt names, or an index lists, is the
    site's own word and is read.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        throttle: Throttle = _no_throttle,
        allowed: Allowed = _always_allowed,
        max_urls: int = MAX_SITEMAP_URLS,
        max_folders: int = MAX_SITEMAP_FOLDERS,
        max_guesses: int = MAX_SITEMAP_GUESSES,
    ) -> None:
        self._client = client
        self._throttle = throttle
        self._allowed = allowed
        self._budget = _Budget(urls_left=max_urls)
        self._max_folders = max_folders
        self._max_guesses = max_guesses
        #: Every folder tried, whether the site pointed there or not: none
        #: is tried twice.
        self._folders: set[str] = set()
        self._pointed = 0
        self._guessed = 0

    def spent(self) -> bool:
        """Whether the files or addresses cap is reached, so nothing more is read."""
        return self._budget.spent()

    def folders_left(self, *, guess: bool = False) -> bool:
        """Whether a folder of this kind may still be tried (``read_folder``)."""
        if self.spent():
            return False
        if guess:
            return self._guessed < self._max_guesses
        return self._pointed < self._max_folders

    async def read(self, sitemap_url: str, *, site: str, ask_robots: bool = False) -> list[str]:
        """The addresses one sitemap lists, an index's children's included.

        Nothing for a sitemap on another host than ``site``'s. With
        ``ask_robots`` (a sitemap a page links to), nothing where robots.txt
        does not allow it.
        """
        if not _same_host(sitemap_url, site):
            log.info("sitemap.other_host_skipped", url=sitemap_url)
            return []
        if ask_robots and not await self._allowed(sitemap_url):
            return []
        return await urls_from_sitemap(
            self._client,
            sitemap_url,
            same_host_only=True,
            throttle=self._throttle,
            _budget=self._budget,
        )

    async def read_folder(self, folder: str, *, guess: bool = False) -> list[str]:
        """The addresses the sitemaps in ``folder`` list, under every name.

        Every name in ``SITEMAP_NAMES`` is tried, not only the first that
        answers: a folder may publish two different sitemaps
        (``sitemap.xml`` and ``sitemaps.xml``). ``guess`` is for a folder no
        page pointed to; it counts toward ``MAX_SITEMAP_GUESSES`` instead
        of ``MAX_SITEMAP_FOLDERS``. Nothing for a folder already tried, or
        once its cap is reached.
        """
        if folder in self._folders or not self.folders_left(guess=guess):
            return []
        self._folders.add(folder)
        if guess:
            self._guessed += 1
        else:
            self._pointed += 1
        urls: list[str] = []
        for name in SITEMAP_NAMES:
            sitemap_url = urljoin(folder, name)
            if not await self._allowed(sitemap_url):
                continue
            urls.extend(
                await urls_from_sitemap(
                    self._client,
                    sitemap_url,
                    same_host_only=True,
                    throttle=self._throttle,
                    guessed=True,
                    _budget=self._budget,
                )
            )
        return urls

    async def read_site(
        self, site_url: str, robots_declared: list[str], *, path_prefix: str = "/"
    ) -> list[str]:
        """What a crawl reads first on a host, in the order the sitemaps list them.

        The sitemaps robots.txt names come first: they are the site's own
        word. Then every name in the scan's folder and each folder above it
        (``sitemap_folders``), nearest first, so the sitemap of the folder
        being scanned is read before a whole-site one fills the address cap
        with pages outside it.
        """
        urls: list[str] = []
        for sitemap_url in robots_declared:
            urls.extend(await self.read(sitemap_url, site=site_url))
        for folder in sitemap_folders(site_url, path_prefix):
            urls.extend(await self.read_folder(folder))
        return urls


async def read_site_sitemaps(
    client: httpx.AsyncClient,
    seed_url: str,
    robots_declared: list[str],
    *,
    path_prefix: str = "/",
    max_urls: int = MAX_SITEMAP_URLS,
    throttle: Throttle = _no_throttle,
) -> list[str]:
    """Every address the start of a crawl reads, deduplicated, in order.

    ``SitemapReader.read_site`` with a reader of its own, for a caller that
    reads one host once. Stops after ``max_urls`` addresses: the budget is
    shared by every file read, so no file is requested once it is spent.
    ``throttle`` wraps each request in the crawl's rate limit. The caller
    scopes, normalizes and filters what comes back.
    """
    reader = SitemapReader(client, throttle=throttle, max_urls=max_urls)
    urls = list(
        dict.fromkeys(await reader.read_site(seed_url, robots_declared, path_prefix=path_prefix))
    )
    if len(urls) >= max_urls:
        log.warning("sitemap.url_cap_reached", cap=max_urls)
    return urls[:max_urls]


#: What a page says about its site's sitemaps, from its HTML (``sitemap_hints``).
#: A sitemap file's name, as a page links to it: ``sitemap.xml``,
#: ``sitemaps.xml``, ``page-sitemap1.xml``, ``wp-sitemap.xml``. Gzipped ones
#: are not read, so not matched.
_SITEMAP_FILE = re.compile(r"sitemap[^/]*\.xml$", re.IGNORECASE)
#: The WordPress REST API's link relation. Every WordPress page carries
#: ``<link rel="https://api.w.org/" href="{home}/wp-json/">`` by default, the
#: home of the site it belongs to, which in a WordPress network in folders is
#: the folder (rossweb.bus.umich.edu/academics/wp-json/, checked 2026-12-19).
_WORDPRESS_API = "https://api.w.org/"
#: Pointers read from one page at most: a page names one or two, and a page
#: of thousands of sitemap links must not fill the queue.
_MAX_HINTS = 20


@dataclass(frozen=True)
class SitemapHints:
    """Where one page points for its site's sitemaps."""

    #: Sitemap files the page names (``<link rel="sitemap">``, a link to
    #: ``sitemap*.xml``).
    sitemaps: tuple[str, ...] = ()
    #: Folders the page names as its site's home.
    homes: tuple[str, ...] = ()


def _folder_of(url: str) -> str:
    """``url`` up to its last ``/``, without query or fragment."""
    parts = urlsplit(url)
    path = parts.path or "/"
    return f"{parts.scheme}://{parts.netloc}{path[: path.rfind('/') + 1]}"


def sitemap_hints(page_url: str, body: bytes | str | str) -> SitemapHints:
    """Where a page says its site's sitemaps are, from its HTML alone.

    Sitemap files: ``<link rel="sitemap" href>``, and any link whose file
    name is ``sitemap*.xml`` (a footer's "Sitemap" link). Site homes: the
    folder of the WordPress REST API link (``rel="https://api.w.org/"``,
    ``{home}/wp-json/``), of the ``EditURI`` link WordPress also adds
    (``{home}/xmlrpc.php?rsd``), and of a ``rel="home"`` link, which
    WordPress themes put on the site's name. Only addresses on the page's
    own host, at most ``_MAX_HINTS`` of each.

    Rejected: reading the home from where a page loads its files
    (``/wp-content/``). A WordPress network in folders loads every site's
    files from the root's ``/wp-content/``, so it would name the root.
    """
    try:
        tree = HTMLParser(body)
    except Exception:  # the parser can raise on exotic inputs
        return SitemapHints()
    sitemaps: dict[str, None] = {}
    homes: dict[str, None] = {}
    for node in tree.css("link[href], a[href], area[href]"):
        href = (link_attribute(node, "href") or "").strip()
        if not href or href.lower().startswith(("javascript:", "mailto:", "#")):
            continue
        try:
            url = urljoin(page_url, href)
        except ValueError:
            continue
        if not _same_host(url, page_url):
            continue
        rels = (node.attributes.get("rel") or "").lower().split()
        path = urlsplit(url).path
        if (node.tag == "link" and "sitemap" in rels) or _SITEMAP_FILE.search(path):
            if len(sitemaps) < _MAX_HINTS:
                sitemaps[url.split("#", 1)[0]] = None
            continue
        if len(homes) >= _MAX_HINTS:
            continue
        if node.tag == "link" and _WORDPRESS_API in rels:
            home = _folder_of(url)
            if home.endswith("/wp-json/"):
                home = home[: -len("wp-json/")]
            homes[home] = None
        elif (node.tag == "link" and "edituri" in rels) or "home" in rels:
            homes[_folder_of(url)] = None
    return SitemapHints(sitemaps=tuple(sitemaps), homes=tuple(homes))


#: What a place is, in the order the crawl looks (``FolderQueue``): a sitemap
#: file a page names, another host's start set, a folder a page names as its
#: site's home, then a folder no page pointed to.
PlaceKind = Literal["sitemap", "host", "home", "guess"]
_ORDER: dict[str, int] = {"sitemap": 0, "host": 1, "home": 2, "guess": 3}


@dataclass(frozen=True)
class SitemapPlace:
    """Where to look for sitemaps next."""

    url: str
    kind: PlaceKind = "guess"


class FolderQueue:
    """The places a crawl still has to look for sitemaps, each once.

    Fed with every address the crawl finds (``add_address``) and with what
    each page it visits points to (``add_hints``). Where the site points
    comes out first: a sitemap file a page names, a new host in scope, then
    a folder a page names as its site's home. A folder no page pointed to
    comes last, and only when the caller allows guessing (``pop``). Within
    each, the shallowest place first: a section's own site is usually one
    folder down (rossweb's ``/academics/``), not a dated post's
    ``/2025/10/03/``. A folder first queued as a guess and then named as a
    home moves up. The start host is known from the start: its start set is
    read before the crawl looks anywhere else. A closed kind (``close``) is
    dropped and not queued again: its cap is reached.
    """

    def __init__(self, seed_url: str, path_prefix: str = "/") -> None:
        self._prefix = path_prefix if path_prefix.endswith("/") else path_prefix + "/"
        self._hosts = {urlsplit(seed_url).netloc.lower()}
        #: Each place still waiting, with its kind; a place leaves when popped.
        self._waiting: dict[str, PlaceKind] = {}
        #: Every place popped, so none is tried twice. A place dropped by
        #: ``close`` is not in it: a guess dropped may still be named a home.
        self._popped: set[str] = set()
        self._closed: set[PlaceKind] = set()
        self._heap: list[tuple[int, int, int, SitemapPlace]] = []
        self._order = 0
        #: Set when a place is queued, for the crawl's sitemap reader.
        self.waiting = asyncio.Event()

    def __len__(self) -> int:
        return len(self._waiting)

    def _push(self, depth: int, place: SitemapPlace) -> None:
        if place.kind in self._closed:
            return
        current = self._waiting.get(place.url)
        if current is not None:
            if _ORDER[place.kind] >= _ORDER[current]:
                return
        elif place.url in self._popped:
            return
        self._waiting[place.url] = place.kind
        heapq.heappush(self._heap, (_ORDER[place.kind], depth, self._order, place))
        self._order += 1
        self.waiting.set()

    def _in_scope(self, folder: str) -> bool:
        return urlsplit(folder).path.startswith(self._prefix)

    def add_address(self, url: str) -> None:
        """Queue the places ``url`` shows: its host if new, and its folders, as guesses."""
        parts = urlsplit(url)
        host = parts.netloc.lower()
        if host and host not in self._hosts:
            self._hosts.add(host)
            self._push(-1, SitemapPlace(f"{parts.scheme}://{parts.netloc}/", "host"))
        for depth, folder in enumerate(folders_below(url, self._prefix)):
            self._push(depth, SitemapPlace(folder))

    def add_hints(self, hints: SitemapHints) -> SitemapHints:
        """Queue where a page points: its sitemap files, and its site's home.

        A home outside the scan's folder is left out: the one above it is
        read at the start (``sitemap_folders``), and one beside it lists
        only pages the scan leaves out. Returns what it took, for the crawl
        to keep (``sitemap_places``).
        """
        homes = tuple(home for home in hints.homes if self._in_scope(home))
        for sitemap_url in hints.sitemaps:
            self._push(0, SitemapPlace(sitemap_url, "sitemap"))
        for home in homes:
            self._push(urlsplit(home).path.count("/"), SitemapPlace(home, "home"))
        return SitemapHints(sitemaps=hints.sitemaps, homes=homes)

    def drop(self, url: str) -> None:
        """Take the place at ``url`` out for good: never queue it again.

        For a place an earlier run of the scan read, or one the crawl reads
        outside the queue (``orchestrator._read_kept_places``). Nor a guess
        of the same folder: a home's address is its folder's.
        """
        self._waiting.pop(url, None)
        self._popped.add(url)

    def close(self, kind: PlaceKind) -> None:
        """Drop the waiting places of ``kind`` and queue no more: its cap is reached."""
        self._closed.add(kind)
        for url in [url for url, waiting in self._waiting.items() if waiting == kind]:
            del self._waiting[url]

    def pop(self, *, guesses: bool = True) -> SitemapPlace | None:
        """The next place to look, or None when nothing may be tried now.

        A guess only with ``guesses``: guesses come last, so without it
        None means only guesses are waiting.
        """
        while self._heap:
            place = self._heap[0][3]
            if self._waiting.get(place.url) != place.kind:
                heapq.heappop(self._heap)  # moved up, popped or closed
                continue
            if place.kind == "guess" and not guesses:
                return None
            heapq.heappop(self._heap)
            del self._waiting[place.url]
            self._popped.add(place.url)
            return place
        return None
