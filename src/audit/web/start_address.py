"""Where a scan starts, when its address names several sites with wildcards.

New scan's address may be a pattern (``url_policy.AddressPattern``, decided
by the developer on 2026-12-10): ``*.bus.umich.edu``, ``bus*.umich.edu``,
``*.bus.umich.*``. A scan still starts at one real page, so this module
turns the address, and the "Start at" field, into:

* the start address (the report's ``seed_url``), and
* the host pattern the crawl's scope adds (``CrawlConfig.host_pattern``).

One reader for every way a scan begins: a public scan
(``POST /api/scans``), a sign-in scan (``POST /api/local-login-scans``),
the axcess command and an agent's tools (both send to those routes), and
the address check under New scan's field (``/api/scope-preview``). The
rules themselves are in ``url_policy``, beside the scope they decide.

Start at:

* ``*.bus.umich.edu`` names its start: ``bus.umich.edu``, or
  ``www.bus.umich.edu`` when the first has no address in the name system
  (DNS). The developer's choice (2026-12-10): many organizations serve
  only the www. name. A name lookup, not a page request, so a sign-in scan
  still makes no request outside its signed-in browser.
* Any other pattern needs "Start at", a site the pattern matches, such as
  ``business.umich.edu`` for ``bus*.umich.edu``. Trying names one by one
  would contact sites the person never named.
"""

from __future__ import annotations

import asyncio
import re
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Literal
from urllib.parse import urlsplit

from audit.crawler import url_policy
from audit.crawler.orchestrator import CrawlConfig

#: How long one name lookup may take before the name counts as unknown.
LOOKUP_TIMEOUT_S = 5.0

Resolver = Callable[[str], Awaitable[bool]]


class StartAddressError(ValueError):
    """An address or Start at that cannot begin a scan; names the field."""

    def __init__(self, message: str, field: Literal["url", "start_at"] = "url") -> None:
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class StartChoice:
    """Where a wildcard scan starts, and what its scope adds."""

    seed_url: str
    host_pattern: str
    subdomains: bool
    """The address began with ``*.``: "Follow links to subdomains" is on."""
    fallback_seed_url: str | None = None
    """``www.`` + the named start, tried when the start has no DNS address."""


def read_start_address(url: str, start_at: str | None) -> StartChoice | None:
    """The start of a scan whose address is a pattern; None for a plain one.

    No network: the www. fallback is :func:`settle_start`'s.
    """
    try:
        pattern = url_policy.parse_address_pattern(url)
    except url_policy.AddressPatternError as exc:
        raise StartAddressError(str(exc)) from exc
    start_at = (start_at or "").strip()
    if pattern is None:
        if start_at:
            raise StartAddressError(
                "A site to start at is only for an address with a wildcard (*). Leave it empty, "
                "or use * in the address.",
                field="start_at",
            )
        return None
    if not start_at:
        named = pattern.start_host
        if named is None:
            raise StartAddressError(
                f"Enter a site to start at that matches {pattern.host_pattern}, such as "
                f"{_example(pattern)}. The pattern does not name one site.",
                field="start_at",
            )
        fallback = None if named.startswith("www.") else pattern.url_at(f"www.{named}")
        return StartChoice(
            seed_url=pattern.url_at(named),
            host_pattern=pattern.host_pattern,
            subdomains=pattern.subdomains,
            fallback_seed_url=fallback,
        )
    host = _start_host(start_at, pattern)
    return StartChoice(
        seed_url=pattern.url_at(host),
        host_pattern=pattern.host_pattern,
        subdomains=pattern.subdomains,
    )


_EXAMPLE_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789"


def _example(pattern: url_policy.AddressPattern) -> str:
    """A site name the pattern matches, for a hint or a message.

    ``*`` becomes "web", ``?`` a "1", and a set the first letter or digit it
    takes (``[!1]`` gives "0"). Checked against the pattern: when the result
    does not match, the pattern itself, with ``*.`` dropped, is the example.
    """
    host = pattern.host_pattern.removeprefix("*.")
    if host.endswith(url_policy.ANY_ENDING):
        host = host[: -len(url_policy.ANY_ENDING)] + ".edu"

    def one_char(match: re.Match[str]) -> str:
        part = match.group(0)
        if part == "*":
            return "web"
        if part == "?":
            return "1"
        return next((c for c in _EXAMPLE_CHARS if url_policy.host_matches(c, part)), "a")

    example = re.sub(r"\[[^\]]*\]|[*?]", one_char, host)
    if url_policy.host_matches(example, pattern.host_pattern):
        return example
    return host


def _start_host(start_at: str, pattern: url_policy.AddressPattern) -> str:
    """The host "Start at" names, checked against the pattern."""
    text = start_at if "://" in start_at else f"{pattern.scheme}://{start_at}"
    try:
        parts = urlsplit(text)
        host = (parts.hostname or "").lower()
    except ValueError:
        host, parts = "", None
    if parts is None or not host or any(char in url_policy.GLOB_CHARS for char in start_at):
        raise StartAddressError(
            f"Enter one site to start at, such as {_example(pattern)}, without *.",
            field="start_at",
        )
    if (
        parts.username
        or parts.password
        or parts.query
        or parts.fragment
        or parts.path
        not in (
            "",
            "/",
        )
    ):
        raise StartAddressError(
            f"Enter only the site name here, such as {_example(pattern)}. Put any path in the "
            "address above.",
            field="start_at",
        )
    if not url_policy.host_matches(host, pattern.host_pattern):
        raise StartAddressError(
            f"{host} does not match {pattern.host_pattern}. Start at a site the pattern matches.",
            field="start_at",
        )
    return host


async def has_address(host: str) -> bool:
    """True when the name system (DNS) has an address for ``host``."""
    loop = asyncio.get_running_loop()
    try:
        await asyncio.wait_for(
            loop.getaddrinfo(host, None, type=socket.SOCK_STREAM), timeout=LOOKUP_TIMEOUT_S
        )
    except (OSError, TimeoutError):
        return False
    return True


async def settle_start(choice: StartChoice, *, resolve: Resolver = has_address) -> StartChoice:
    """``choice`` with its start moved to ``www.`` when only that one has a DNS address."""
    if choice.fallback_seed_url is None:
        return choice
    first = urlsplit(choice.seed_url).hostname or ""
    if await resolve(first):
        return choice
    second = urlsplit(choice.fallback_seed_url).hostname or ""
    if await resolve(second):
        return StartChoice(
            seed_url=choice.fallback_seed_url,
            host_pattern=choice.host_pattern,
            subdomains=choice.subdomains,
        )
    raise StartAddressError(
        f"Neither {first} nor {second} has a website address (DNS). Check the spelling, or "
        "enter a site to start at."
    )


def with_start(config: CrawlConfig, start: StartChoice | None) -> CrawlConfig:
    """``config`` for a scan whose address was a pattern: its start, its
    pattern, and "Follow links to subdomains" on for a leading ``*.``.

    A leading ``*.`` wins over the switch: New scan keeps the two in step
    (the switch turns on with it, and turning the switch off removes it), so
    only a program can send both, and the address is the more exact.
    """
    if start is None:
        return config
    return replace(
        config,
        seed_url=start.seed_url,
        host_pattern=start.host_pattern,
        allow_subdomains=config.allow_subdomains or start.subdomains,
    )


def scope_preview(
    url: str, *, whole_host: bool, start_at: str, validate: Callable[[str], str | None]
) -> dict[str, object]:
    """``GET /api/scope-preview``: what an address will scan, before Start.

    ``validate`` is the server's check of a plain start address. No network:
    a ``*.bus.umich.edu`` scan says it starts at ``bus.umich.edu`` (or its
    www.), and the lookup that decides which waits for Start.
    """
    url = (url or "").strip()
    answer: dict[str, object] = {
        "normalized_url": url,
        "host": "",
        "path_prefix": "",
        "auto_slash_added": False,
        "whole_host": whole_host,
        "error": None,
        # An address with wildcards (all null or false for a plain one).
        "pattern": None,
        "subdomains": False,
        "any_ending": False,
        "start_host": None,
        "needs_start_at": False,
        "start_at_error": None,
        "start_example": None,
    }
    if not url:
        return {**answer, "whole_host": False}
    try:
        pattern = url_policy.parse_address_pattern(url)
    except url_policy.AddressPatternError as exc:
        return {**answer, "error": str(exc)}
    if pattern is None:
        error = validate(url)
        if error is not None:
            return {**answer, "error": error}
        normalized = url_policy.normalize_seed_url(url)
        scope = url_policy.build_scope(normalized, whole_host=whole_host)
        return {
            **answer,
            "normalized_url": normalized,
            "host": scope.seed_host,
            "path_prefix": scope.path_prefix,
            "auto_slash_added": normalized != url,
        }
    start_at_error = None
    if pattern.start_host is None and start_at.strip():
        try:
            read_start_address(url, start_at)
        except StartAddressError as exc:
            start_at_error = str(exc)
    typed_path = url.split("://", 1)[-1]
    return {
        **answer,
        "normalized_url": pattern.address,
        "host": pattern.host_pattern,
        "path_prefix": "/" if whole_host else pattern.path,
        "auto_slash_added": pattern.path != "/" and not typed_path.endswith("/"),
        "pattern": pattern.host_pattern,
        "subdomains": pattern.subdomains,
        "any_ending": pattern.any_ending,
        "start_host": pattern.start_host,
        "needs_start_at": pattern.start_host is None,
        "start_at_error": start_at_error,
        "start_example": _example(pattern) if pattern.start_host is None else None,
    }


def stored_address(seed_url: str, host_pattern: str | None) -> tuple[str, str]:
    """The address and Start at to show for a report, as they were typed.

    ``*.bus.umich.edu`` named its own start, so Start at is empty even when
    the scan began at ``www.bus.umich.edu``.
    """
    if not host_pattern:
        return seed_url, ""
    parts = urlsplit(seed_url)
    port = f":{parts.port}" if parts.port else ""
    pattern = url_policy.AddressPattern(
        scheme=parts.scheme, host_pattern=host_pattern, port=port, path=parts.path or "/"
    )
    return pattern.address, "" if pattern.start_host else f"{parts.scheme}://{parts.netloc}/"
