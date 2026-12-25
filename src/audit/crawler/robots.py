"""robots.txt fetch, cache, and policy check.

Network errors fail open (allow all) per RFC 9309 §2.3.1.3. 4xx responses also
allow all; 5xx responses disallow all (treat as transient unavailability that
shouldn't surprise-crawl a site). Honors ``--ignore-robots`` at the caller level.
"""

from __future__ import annotations

import time
import urllib.robotparser
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

import httpx

from audit.crawler.fetcher import REQUEST_FAILED, whole_answer_in_time
from audit.logging import get_logger

log = get_logger(__name__)


@dataclass
class RobotsInfo:
    """Parsed robots.txt for a single origin."""

    parser: urllib.robotparser.RobotFileParser
    sitemaps: list[str] = field(default_factory=list)
    fetched_at: float = 0.0
    failed: bool = False


def _origin_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


# Takes the place of a line that cannot be read. It is not a path, so it
# matches no page. The line is not just left out, because a rule also ends the
# list of names a group is for: without it, the next group's names would join.
_NO_RULE = "Disallow: a-line-that-cannot-be-read"


def _can_be_read(line: str) -> bool:
    try:
        urllib.robotparser.RobotFileParser().parse(["User-agent: *", line])
    except ValueError:
        return False
    return True


def _parse_rules(robots_url: str, lines: list[str]) -> urllib.robotparser.RobotFileParser:
    """The rules in a robots.txt, also when some of its lines cannot be read.

    Python's reader raises ValueError for an address it cannot split, such as
    the unfilled template ``Disallow: https://[your-domain]/admin``, and one
    such line ended the whole scan with no pages. A crawler has to follow the
    rules that can be read (RFC 9309, section 2.3.1.1).
    """
    parser = urllib.robotparser.RobotFileParser(robots_url)
    try:
        parser.parse(lines)
    except ValueError:
        skipped = {n for n, line in enumerate(lines) if not _can_be_read(line)}
        log.warning("robots.lines_skipped", url=robots_url, count=len(skipped))
        parser = urllib.robotparser.RobotFileParser(robots_url)
        parser.parse([_NO_RULE if n in skipped else line for n, line in enumerate(lines)])
    return parser


def _extract_sitemaps(robots_text: str) -> list[str]:
    """Pull ``Sitemap:`` directives out of a robots.txt body (case-insensitive)."""
    out: list[str] = []
    for raw_line in robots_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        head, _, value = line.partition(":")
        if head.strip().lower() == "sitemap":
            value = value.strip()
            if value:
                out.append(value)
    return out


class RobotsChecker:
    """Per-origin robots.txt cache + allowed/crawl-delay lookups."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        user_agent: str,
        ttl_seconds: float = 3600.0,
    ) -> None:
        self._client = client
        self._user_agent = user_agent
        self._ttl = ttl_seconds
        self._cache: dict[str, RobotsInfo] = {}

    async def get_info(self, url: str) -> RobotsInfo:
        """Return the cached (or freshly fetched) ``RobotsInfo`` for the url's origin."""
        origin = _origin_of(url)
        info = self._cache.get(origin)
        now = time.monotonic()
        if info is not None and (now - info.fetched_at) < self._ttl:
            return info
        info = await self._fetch(origin)
        self._cache[origin] = info
        return info

    def forget_failed(self) -> None:
        """Drop every origin whose robots.txt could not be read, to read it again.

        Called when a scan's lost connection comes back
        (``audit.crawler.connection``). A robots.txt first asked for while
        the connection was down fails, and a failure allows everything for
        an hour: a subdomain first reached then would have been crawled
        against its rules for the rest of the scan.
        """
        self._cache = {origin: info for origin, info in self._cache.items() if not info.failed}

    async def allowed(self, url: str) -> bool:
        info = await self.get_info(url)
        return bool(info.parser.can_fetch(self._user_agent, url))

    async def crawl_delay(self, url: str) -> float | None:
        info = await self.get_info(url)
        delay = info.parser.crawl_delay(self._user_agent)
        if delay is None:
            return None
        try:
            return float(delay)
        except (TypeError, ValueError):
            return None

    async def _fetch(self, origin: str) -> RobotsInfo:
        robots_url = urljoin(origin + "/", "robots.txt")
        parser = urllib.robotparser.RobotFileParser()
        parser.set_url(robots_url)
        try:
            async with whole_answer_in_time():
                resp = await self._client.get(robots_url, follow_redirects=True)
        except REQUEST_FAILED as exc:
            log.warning("robots.fetch_failed", origin=origin, error=str(exc))
            parser.allow_all = True  # type: ignore[attr-defined]
            parser.parse([])
            return RobotsInfo(parser=parser, fetched_at=time.monotonic(), failed=True)

        if resp.status_code >= 500:
            parser.disallow_all = True  # type: ignore[attr-defined]
            parser.parse([])
            return RobotsInfo(parser=parser, fetched_at=time.monotonic(), failed=True)

        if resp.status_code >= 400:
            parser.allow_all = True  # type: ignore[attr-defined]
            parser.parse([])
            return RobotsInfo(parser=parser, fetched_at=time.monotonic())

        text = resp.text
        return RobotsInfo(
            parser=_parse_rules(robots_url, text.splitlines()),
            sitemaps=_extract_sitemaps(text),
            fetched_at=time.monotonic(),
        )
