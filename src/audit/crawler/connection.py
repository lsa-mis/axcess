"""Hold a scan while its site cannot be reached, and go on when it can.

When the computer loses its internet connection mid-scan, every page the
scan tries next fails at once. Before this module the crawl recorded each
of them as a page that could not be loaded and went on to the next: report
25 (bus.umich.edu, 2026-12-10) lost its Wi-Fi at 21:00:42 UTC and failed
508 pages in 7 minutes, about 70 a minute, then ended "completed" with 524
errors. The Wi-Fi came back 9 minutes after the scan had ended.

Now a page that fails to load is not recorded until the scan has checked
that its site can still be reached (``check_after_failure``). If it cannot,
the page goes back to the queue without using up a try, every worker stops
taking pages (``wait_until_back``), and one of them checks the site again
every ``CHECK_EVERY_SECONDS`` until it answers. Then the scan goes on from
where it was, the pages put back included. The scan waits as long as it
takes; Stop scan ends it as usual, and Continue scan carries it on later.

**What "can be reached" means.** A TCP connection to the scan's start
address (its host and port) opens within ``PROBE_TIMEOUT_SECONDS``. No HTTP
request is sent, so no cookie, sign-in or page address leaves the computer,
and no outside service is contacted: the check asks only the site the scan
is already visiting. Rejected: asking a well-known outside address (a
captive-portal check URL, a public DNS server) whether the internet is up.
That would contact a service the person did not choose, which this repo
does not do without the administrator's say (AGENTS.md, "Context
construction and privacy"), and it would still not say whether the site
itself answers. Also rejected: telling a lost connection from the error
text (``ERR_INTERNET_DISCONNECTED``, ``dns_resolution_failed``): every
fetcher words it differently, and a dead link on another host fails with
the same words while the internet is fine.

**When it applies.** Only to a public site, and only once a page of the
scan has loaded (in this run or an earlier one of the same scan):

- A local site (``192.168.*``, ``10.*``, ``localhost``, a ``.local`` name,
  a name that resolves only to private addresses) keeps the old behaviour:
  its failed pages are recorded at once. Losing the internet does not cut
  the computer off from a site on its own network, so a failure there is
  the site's, not the connection's (the developer's rule, 2026-12-11).
- A scan whose first page never loaded is not held either. A mistyped or
  dead address must fail at once, not wait forever for a site that never
  answered. Starting a scan with no connection therefore still fails as
  it did, and says so on the first page.

Pages are not the only downloads a scan makes. An image or a linked
document (PDF, Word file) that a page was still downloading when the
connection dropped is downloaded again once it is back, by the same rule
(``wait_if_lost``): the image downloader is wrapped in
``RetryingImageDownloader``, and the document check asks before it records
a broken link or a timeout. Only a failure that got no answer at all is
checked against the site; an HTTP error such as 404 is the file's own and
is recorded at once.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import socket
import time
from collections.abc import Callable, Sequence
from urllib.parse import urlsplit

from audit.crawler import live_progress
from audit.logging import get_logger

log = get_logger(__name__)

#: How often a waiting scan checks whether its site answers again. Shown in
#: the progress page's words ("checks every 10 seconds"), which read it from
#: the API, so the text cannot drift from the code.
CHECK_EVERY_SECONDS = 10.0

#: How long one check waits for the connection to open.
PROBE_TIMEOUT_SECONDS = 10.0

#: Names that never leave the computer or its own network. ``.local`` is
#: multicast DNS (RFC 6762); ``.localhost`` and ``localhost`` are loopback
#: (RFC 6761); ``.home.arpa`` is a home network (RFC 8375); ``.internal``,
#: ``.lan`` and ``.intranet`` are common private names.
_LOCAL_SUFFIXES = (".local", ".localhost", ".home.arpa", ".internal", ".lan", ".intranet")


class ConnectionLostError(Exception):
    """A page failed to load because its site cannot be reached at all.

    Not the page's fault: the worker puts the page back without using a try
    and waits for the connection (``orchestrator._worker``).
    """


def is_local_site(host: str | None, addresses: Sequence[str] = ()) -> bool:
    """True for a site on this computer or its own network.

    ``addresses`` are what the host resolved to, when known. A host whose
    addresses are all private is local, as an intranet name pointing at
    ``10.0.0.5`` is; one with any public address is not.
    """
    if not host:
        return True
    name = host.strip("[]").rstrip(".").lower()
    try:
        literal = ipaddress.ip_address(name)
    except ValueError:
        literal = None
    if literal is not None:
        return not literal.is_global
    if name == "localhost" or "." not in name or name.endswith(_LOCAL_SUFFIXES):
        return True
    parsed = []
    for raw in addresses:
        with contextlib.suppress(ValueError):
            parsed.append(ipaddress.ip_address(raw))
    return bool(parsed) and not any(address.is_global for address in parsed)


async def can_reach(host: str, port: int, *, timeout: float = PROBE_TIMEOUT_SECONDS) -> bool:
    """True when a TCP connection to ``host:port`` opens within ``timeout``.

    The connection is closed at once, without sending anything.
    """
    try:
        _reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, TimeoutError):
        return False
    writer.close()
    with contextlib.suppress(Exception):
        await writer.wait_closed()
    return True


async def _resolve(host: str, port: int) -> list[str]:
    """The addresses ``host`` resolves to, or none when the lookup fails."""
    loop = asyncio.get_running_loop()
    try:
        answers = await asyncio.wait_for(
            loop.getaddrinfo(host, port, type=socket.SOCK_STREAM), PROBE_TIMEOUT_SECONDS
        )
    except (OSError, TimeoutError):
        return []
    return [str(answer[4][0]) for answer in answers]


class ConnectionWatch:
    """One scan's view of whether its site can be reached.

    Shared by the scan's workers; all of it runs on the crawl's event loop.
    """

    def __init__(
        self,
        start_url: str = "",
        *,
        scan_id: int = 0,
        reached: bool = False,
        on_back: Sequence[Callable[[], None]] = (),
    ) -> None:
        parts = urlsplit(start_url)
        self.host = parts.hostname
        try:
            explicit_port = parts.port
        except ValueError:
            explicit_port = None
        self.port = explicit_port or (443 if parts.scheme == "https" else 80)
        self._scan_id = scan_id
        # A page of this scan has loaded, so the site answered at least once.
        self._reached = reached
        # True: local, so never held. None: not known yet; found out when
        # the first page loads, while the site can be resolved.
        self._local: bool | None = True if is_local_site(self.host) else None
        self._on_back = list(on_back)
        self._back = asyncio.Event()
        self._back.set()
        self._lock = asyncio.Lock()
        self._lost_at = 0.0
        # When the site was last checked, so waiters share one check per
        # interval (wait_until_back).
        self._last_check = 0.0

    @property
    def applies(self) -> bool:
        """Whether a failed page here may mean the connection is lost."""
        return self.host is not None and self._reached and self._local is not True

    @property
    def waiting(self) -> bool:
        """True while the scan is held, waiting for its site to answer."""
        return not self._back.is_set()

    async def page_loaded(self) -> None:
        """A page loaded, so the site answered. The first time, see if it is local."""
        self._reached = True
        if self._local is None and self.host is not None:
            self._local = is_local_site(self.host, await _resolve(self.host, self.port))

    async def check_after_failure(self) -> None:
        """Raise ``ConnectionLostError`` when a page failed because the site is unreachable.

        Called after a page fails to load and before it is recorded. Only
        one worker checks at a time; the others, failing in the same moment,
        see the result rather than check again.
        """
        if not self.applies:
            return
        if self.waiting:
            raise ConnectionLostError
        async with self._lock:
            if self.waiting:
                raise ConnectionLostError
            if await self._reachable():
                return
            self._lose()
        raise ConnectionLostError

    async def wait_until_back(self) -> None:
        """Return at once when the site answers; otherwise wait until it does.

        The site is checked once every ``CHECK_EVERY_SECONDS``, by whichever
        waiter's turn comes first; the others see that check's answer. Any
        waiter can make the check, so none depends on another: with one
        waiter doing every check (the first version), a page's PDF download
        stopped while it held that role would have left every other waiter
        waiting with no one checking. Stop scan cancels the wait like any
        other.
        """
        while self.waiting:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._back.wait(), timeout=CHECK_EVERY_SECONDS)
            async with self._lock:
                # Back while this waiter waited for the lock.
                if self._back.is_set():
                    return
                # Another waiter checked a moment ago: wait for the next turn.
                if time.monotonic() - self._last_check < CHECK_EVERY_SECONDS * 0.9:
                    continue
                if await self._reachable():
                    self._restore()
                    return

    async def wait_if_lost(self) -> bool:
        """After a download failed: True, once the site answers again, if it
        failed because the connection was lost; False if the failure is the
        download's own.

        For the image and document downloads a page starts
        (``extractor.downloader.RetryingImageDownloader``,
        ``linked_files.tracker``): on True the caller downloads again,
        instead of recording the file as not downloaded.
        """
        try:
            await self.check_after_failure()
        except ConnectionLostError:
            await self.wait_until_back()
            return True
        return False

    async def _reachable(self) -> bool:
        self._last_check = time.monotonic()
        return self.host is not None and await can_reach(self.host, self.port)

    def _lose(self) -> None:
        self._back.clear()
        self._lost_at = time.monotonic()
        # No host or address in the line: a sign-in scan's log carries no
        # page detail (``orchestrator._page_fields``).
        log.warning("crawl.connection_lost", scan_id=self._scan_id)
        live_progress.connection_lost(
            self._scan_id, host=self.host or "", check_every_seconds=CHECK_EVERY_SECONDS
        )

    def _restore(self) -> None:
        waited = round(time.monotonic() - self._lost_at)
        log.info("crawl.connection_back", scan_id=self._scan_id, waited_seconds=waited)
        live_progress.connection_back(self._scan_id)
        for callback in self._on_back:
            with contextlib.suppress(Exception):
                callback()
        self._back.set()
