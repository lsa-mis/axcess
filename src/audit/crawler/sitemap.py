"""Sitemap discovery and XML parsing.

Handles both ``urlset`` and ``sitemapindex`` documents. ``discover_sitemaps``
lists the sitemaps robots.txt names, then every name in ``SITEMAP_NAMES`` in
the scan's folder, each folder above it and the host root, nearest first.
Parsing uses ``defusedxml`` to block XXE and billion-laughs attacks.

``read_site_sitemaps`` is what a crawl calls: it reads only sitemaps on the
scanned host (a robots.txt may name one anywhere, and the crawler must not
fetch arbitrary addresses on a site's say-so), and it stops at a fixed number
of files, addresses and bytes so a huge or looping sitemap cannot stall a
scan. The address cap is shared across an index's children: once it is
reached, no further sitemap file is requested. No file is requested twice in
one crawl, a redirect's target included: on WordPress ``/sitemap.xml`` and
``/wp-sitemap.xml`` often redirect to the ``/sitemap_index.xml`` that is
also tried by name, and reading it three times would spend the file cap.
Gzipped sitemap files (``.xml.gz``) are not read.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit
from xml.etree.ElementTree import Element

import httpx
from defusedxml import ElementTree as defused_et  # noqa: N813

from audit.logging import get_logger

log = get_logger(__name__)

SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
_MAX_DEPTH = 3
# Bounds for one crawl. 50,000 is the sitemap protocol's own per-file limit,
# far above the default page limit, so no real site is cut short by it.
MAX_SITEMAP_URLS = 50_000
MAX_SITEMAP_FILES = 50
# The protocol's per-file limit too (50 MB uncompressed). A larger response
# is not a sitemap; it is dropped rather than read into memory.
MAX_SITEMAP_BYTES = 50 * 1024 * 1024
# Redirects followed for one sitemap file, each checked against the host.
_MAX_REDIRECTS = 5

#: The names a site publishes a sitemap under, tried in every folder
#: ``discover_sitemaps`` lists. ``sitemap.xml`` is the protocol's own name;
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


def _no_throttle(_url: str) -> AbstractAsyncContextManager[None]:
    return contextlib.nullcontext()


@dataclass
class _Budget:
    """What one crawl's sitemap reading may still use, shared by recursion.

    Checked before each file is requested, so an index of large children
    stops requesting them once the addresses run out, rather than reading
    every child and cutting the list afterwards. ``files`` is every address
    requested, a redirect's target included: what ``MAX_SITEMAP_FILES``
    counts, and the files not to request again.
    """

    urls_left: int
    files: list[str] = field(default_factory=list)

    def spent(self) -> bool:
        return self.urls_left <= 0 or len(self.files) >= MAX_SITEMAP_FILES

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
    (``budget.files`` records each redirect's target), so a sitemap that
    several names lead to is read once.
    """
    for _ in range(_MAX_REDIRECTS + 1):
        async with throttle(url), client.stream("GET", url, follow_redirects=False) as resp:
            if not resp.is_redirect:
                if resp.status_code != 200:
                    return None
                return await _read_capped(resp, url)
            location = resp.headers.get("location", "")
        target = urljoin(url, location)
        if same_host_only and not _same_host(target, url):
            log.info("sitemap.redirect_other_host", url=url, to=target)
            return None
        if target in budget.files:
            log.info("sitemap.already_read", url=url, to=target)
            return None
        budget.files.append(target)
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
    in the crawl's rate limit.
    """
    budget = _budget if _budget is not None else _Budget(urls_left=max_urls)
    if depth > _MAX_DEPTH or budget.spent() or sitemap_url in budget.files:
        return []
    budget.files.append(sitemap_url)
    try:
        content = await _get_sitemap(
            client, sitemap_url, same_host_only=same_host_only, throttle=throttle, budget=budget
        )
    except httpx.HTTPError as exc:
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
    a, b = urlsplit(url), urlsplit(other)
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


def discover_sitemaps(
    seed_url: str, robots_declared: list[str], *, path_prefix: str = "/"
) -> list[str]:
    """Every sitemap address a crawl tries, in order, without repeats.

    The sitemaps robots.txt names come first: they are the site's own word.
    Then every name in ``SITEMAP_NAMES`` in each folder ``sitemap_folders``
    gives, nearest first, so the sitemap of the folder being scanned is read
    before a whole-site one fills the address cap with pages outside it.
    Every name is tried, not only the first one that answers: a folder may
    publish two different sitemaps (``sitemap.xml`` and ``sitemaps.xml``).
    """
    candidates = list(robots_declared)
    for folder in sitemap_folders(seed_url, path_prefix):
        candidates.extend(urljoin(folder, name) for name in SITEMAP_NAMES)
    return list(dict.fromkeys(candidates))


async def read_site_sitemaps(
    client: httpx.AsyncClient,
    seed_url: str,
    robots_declared: list[str],
    *,
    path_prefix: str = "/",
    max_urls: int = MAX_SITEMAP_URLS,
    throttle: Throttle = _no_throttle,
) -> list[str]:
    """Every address the site's sitemaps list, in the order they list them.

    Reads the sitemaps ``discover_sitemaps`` lists on the seed's host only,
    deduplicated, and stops after ``max_urls`` addresses: the budget is
    shared by every file read, so no file is requested once it is spent.
    ``throttle`` wraps each request in the crawl's rate limit. The caller
    scopes, normalizes and filters what comes back.
    """
    budget = _Budget(urls_left=max_urls)
    seen: set[str] = set()
    out: list[str] = []
    for sitemap_url in discover_sitemaps(seed_url, robots_declared, path_prefix=path_prefix):
        if not _same_host(sitemap_url, seed_url):
            log.info("sitemap.other_host_skipped", url=sitemap_url)
            continue
        if budget.spent():
            break
        for url in await urls_from_sitemap(
            client, sitemap_url, same_host_only=True, throttle=throttle, _budget=budget
        ):
            if url in seen:
                continue
            seen.add(url)
            out.append(url)
            if len(out) >= max_urls:
                log.warning("sitemap.url_cap_reached", cap=max_urls)
                return out
    return out
