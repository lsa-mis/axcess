"""A start address's ``user:password@``, kept in memory only (review M5).

A site behind a server password (HTTP Basic, a staging site, an intranet) is
scanned by typing the address as ``https://user:password@host/``. Until step
3a of ``docs/internal/command-line-and-agents-plan.md`` (2026-12-04) the
password stayed in that address, and the address is stored everywhere: the
report's start address, every queued and saved page address
(``url_policy.normalize`` kept it), the log. Anyone who could read the data
folder or a log could read the site's password.

Now the sign-in is taken out of the address once, when a scan's settings are
made (``CrawlConfig.__post_init__``), and travels beside it as
:class:`StartSignIn`, which is never written anywhere:

* not in ``scans.config_json``: the report records only that its start
  address had a sign-in (``start_address_sign_in``), so Continue scan knows
  to ask for it again;
* not in any address: ``url_policy.normalize`` drops userinfo;
* not in a log line: its ``repr`` hides the password.

Where it is sent. Only to the start address's own origin (scheme, host and
port), as the browser itself would: the crawl's HTTP client sends it with
:class:`OriginBasicAuth`, and each browser context gets Playwright's
``http_credentials`` limited to that ``origin``. A page on another host (a
CDN, a linked PDF elsewhere, the local AI service the crawl's client also
reaches) never receives it.

Who made this choice: the developer, 2026-12-04 (plan, "Decisions, third
round", item 4, and "Step 3a in detail").
"""

from __future__ import annotations

import base64
import re
from collections.abc import Generator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

import httpx

# Scheme plus everything in the authority up to its last "@".
_TEXTUAL_USERINFO = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*://)[^/?#]*@")

_DEFAULT_PORTS = {"http": 80, "https": 443}


def strip_userinfo(url: str) -> str:
    """``url`` without any ``user:password@`` in its authority."""
    try:
        parts = urlsplit(url)
    except ValueError:
        # Too malformed to parse (a stray "[" or "]" in the host) can still
        # carry credentials, so strip them as text instead of returning the
        # address unchanged.
        return _TEXTUAL_USERINFO.sub(r"\1", url)
    if "@" not in parts.netloc:
        return url
    return urlunsplit(parts._replace(netloc=parts.netloc.rsplit("@", 1)[1]))


def origin_of(url: str) -> str:
    """``scheme://host[:port]`` of ``url``, lowercased, default port left out.

    The same shape Playwright's ``http_credentials.origin`` compares against.
    """
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    port = parts.port
    if port is None or _DEFAULT_PORTS.get(scheme) == port:
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


@dataclass(frozen=True)
class StartSignIn:
    """The sign-in typed into a start address, for its own origin only."""

    username: str
    password: str = field(repr=False)
    origin: str

    def __repr__(self) -> str:
        # Belt and braces with ``repr=False``: a config printed in a log or a
        # traceback shows that there is a sign-in and where it goes, never
        # what it is.
        return f"StartSignIn(origin={self.origin!r}, username=<hidden>, password=<hidden>)"

    def applies_to(self, url: str | httpx.URL) -> bool:
        try:
            return origin_of(str(url)) == self.origin
        except ValueError:
            return False

    def playwright_credentials(self) -> dict[str, Any]:
        """Playwright ``http_credentials``: answered only when the start
        address's origin asks (a 401 challenge), as a browser would."""
        return {"username": self.username, "password": self.password, "origin": self.origin}

    def httpx_auth(self) -> OriginBasicAuth:
        return OriginBasicAuth(self)


def split_start_address(url: str) -> tuple[str, StartSignIn | None]:
    """``url`` without its ``user:password@``, and that sign-in, if any.

    The user name and password are percent-decoded, as a browser decodes
    them before sending (``p%40ss`` is the password ``p@ss``). An address
    with an ``@`` but no user name and no password carries no sign-in.
    """
    stripped = strip_userinfo(url)
    if stripped == url:
        return url, None
    try:
        parts = urlsplit(url)
    except ValueError:
        return stripped, None
    username = unquote(parts.username or "")
    password = unquote(parts.password or "")
    if not username and not password:
        return stripped, None
    return stripped, StartSignIn(username=username, password=password, origin=origin_of(stripped))


def sign_in_for(url: str, *, username: str, password: str) -> StartSignIn:
    """The sign-in given again (Continue scan) for the start address ``url``."""
    return StartSignIn(username=username, password=password, origin=origin_of(url))


class OriginBasicAuth(httpx.Auth):
    """HTTP Basic auth sent to one origin only.

    Sent with the first request, as httpx sent the password when it was in
    the address. httpx itself drops the header when a redirect leaves the
    origin; a request to any other origin never gets it.
    """

    def __init__(self, sign_in: StartSignIn) -> None:
        self._sign_in = sign_in
        token = f"{sign_in.username}:{sign_in.password}".encode()
        self._header = "Basic " + base64.b64encode(token).decode("ascii")

    def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
        if self._sign_in.applies_to(request.url):
            request.headers["Authorization"] = self._header
        yield request
