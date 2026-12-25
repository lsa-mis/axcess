"""Temporary network guard for automatic control exploration.

This is defense in depth, not a transaction sandbox: in its default mode,
sites can mutate state through same-origin GET or pre-existing sockets. Label
filtering and manual review still matter. Configured search journeys have a
separate authorization boundary.

``strict=True`` (the form error check) refuses every request the page makes
while the guard is held, GET included, not only writes and navigation. The
form check needs nothing from the network to see a form react, so it gives
the server nothing at all. Sockets are not requests and are not seen here;
the form check holds them in the page itself (``analyzer.forms.probe``).

``submission`` (the form check, only when the person starting the scan let
it send empty forms) lets exactly one request through: that form's own
submission, a top-level navigation from the page to the form's action on
the same site. From then on the page the site sends back may read from the
site (GET and HEAD on the same origin, its styles and scripts), so it can
be judged as the site shows it; every write, every other navigation, and
every other site stay blocked.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit
from weakref import WeakSet

from audit.logging import get_logger

if TYPE_CHECKING:
    from playwright.async_api import Dialog, Page, Request, Response, Route

log = get_logger(__name__)

# How long a cancelled guard keeps trying to remove itself.
_LIFT_TIMEOUT_S = 10.0


@dataclass
class Submission:
    """The one form submission a guard may let through (see the module docstring)."""

    action: str  # the form's action, as an absolute URL
    method: str  # "GET" or "POST"
    # When it was let through, in milliseconds since the epoch; None until then.
    sent_at: float | None = None

    def matches(self, request: Request) -> bool:
        """Whether ``request`` is this submission: same method, same address
        up to the query (a GET form adds its fields there)."""
        try:
            got, want = urlsplit(request.url), urlsplit(self.action)
        except ValueError:
            return False
        return (
            request.method == self.method
            and request.is_navigation_request()
            and (got.scheme, got.netloc, got.path) == (want.scheme, want.netloc, want.path)
        )


@dataclass(frozen=True)
class RefusedRequest:
    """One thing the guard stopped, kept so a log line can say what a click tried.

    Held in memory only. Whoever logs it decides how much of ``url`` may
    appear: never its query, which can carry a one-time code, and no address
    at all in a sign-in scan (``InteractionProbe.log_addresses``).
    """

    #: ``new_tab``, ``page_load``, ``send`` (a request that is not a read),
    #: ``blocked_word`` (an address with a blocked word), ``other_site`` (a
    #: read from another address), ``read`` (any read, ``strict`` only) or
    #: ``browser_dialog`` (an alert, confirm or prompt box, dismissed).
    kind: str
    #: The request's method, or the browser dialog's type ("confirm").
    method: str
    #: The request's address; "" for a browser dialog.
    url: str


# At most this many refusals kept per guard: enough to see what each click
# tried, bounded so a page that polls another site cannot grow it for good.
_MAX_REFUSED = 500


def _refusal_kind(
    request: Request, *, popup: bool, is_navigation: bool, permitted: bool, same_origin: bool
) -> str:
    """Which rule refused ``request``, in the order the guard tests them."""
    if popup:
        return "new_tab"
    if is_navigation:
        return "page_load"
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        return "send"
    if not permitted:
        return "blocked_word"
    if not same_origin:
        return "other_site"
    return "read"


# Pages being explored right now, and where each one's discovered URLs go.
_REFUSED_POPUP_SINKS: dict[Page, Callable[[str], None]] = {}


def report_refused_popup(page: Page, url: str) -> None:
    """Remember where a popup was headed when it was refused before it existed.

    The guard below learns a new-tab destination from the popup's first
    request. A browser kept minimized must not open tabs at all (a new tab
    raises its window), so it refuses ``window.open`` in the page
    (``crawler.minimized_browser``), and there is no request to learn from.
    Whoever refused it reports the destination here instead, and it is
    remembered exactly as the request would have been. Outside exploration
    there is nothing to feed, as before. Regan Maharjan's, from commit
    21bc0e59.
    """
    sink = _REFUSED_POPUP_SINKS.get(page)
    if sink is not None:
        sink(url)


# Tabs whose page Axcess has used since it opened it (``mark_operated``).
_OPERATED: WeakSet[Page] = WeakSet()


def mark_operated(page: Page) -> None:
    """Note that Axcess is about to use ``page``: press a key, move the focus, scroll or click.

    From then on Axcess can be the cause of whatever the page asks for, also much later,
    and also on another page that a click led to. So only Axcess ends the note, when it
    opens the next page (``open_page``).
    """
    _OPERATED.add(page)


async def open_page(page: Page, address: str, *, timeout_ms: float) -> Response | None:
    """Open ``address`` in a tab, as if the tab were new.

    The page before ends first. So nothing of it is left that could ask for something,
    and the note about it ends too (``mark_operated``). It also makes the new page load
    in full: when only the part after a "#" differs, the browser would keep the old one.
    What the tab has stored for the site stays.
    """
    if page.url != "about:blank":
        await page.goto("about:blank", timeout=timeout_ms)
    _OPERATED.discard(page)
    response = await page.goto(address, wait_until="load", timeout=timeout_ms)
    # A new tab in a person's browser has nothing to go back to. Here an empty page came
    # first, so a "Back" button of the page led Click-Through there, and every check
    # after it looked at nothing.
    with suppress(Exception):
        browser = await page.context.new_cdp_session(page)
        await browser.send("Page.resetNavigationHistory")
        await browser.detach()
    return response


async def asks_by_itself(request: Request) -> bool:
    """Whether a page asks for this with no part of Axcess in it.

    No for a page that Axcess has used, and for a window that a page opened: a scan
    closes those, and the first request of one has no page yet.
    """
    with suppress(Exception):
        page = request.frame.page
        return page not in _OPERATED and await page.opener() is None
    return False


def safe_url(url: str, blocked_labels: Sequence[str]) -> bool:
    """Only queue ordinary web links without credentials or action words."""
    try:
        parts = urlsplit(url)
        if (
            len(url) > 2048
            or parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
        ):
            return False
        text = re.sub(r"[-_+/]+", " ", unquote(parts.path + " " + parts.query)).casefold()
        return not any(
            re.sub(r"[-_+/]+", " ", word).casefold().strip() in text
            for word in blocked_labels
            if word.strip()
        )
    except ValueError:
        return False


@asynccontextmanager
async def exploration_guard(
    page: Page,
    urls: set[str],
    blocked_labels: Sequence[str],
    *,
    strict: bool = False,
    submission: Submission | None = None,
    refused: list[RefusedRequest] | None = None,
) -> AsyncIterator[None]:
    """Block writes, new windows and document navigation before dispatch.

    A context route catches the first popup request, which page routes miss.
    Filter by owning page so concurrent crawl workers retain their guards.
    Allowed requests fall through to existing scope/egress policy.

    ``strict`` blocks every request of the page and its popups, reads too
    (see the module docstring). ``submission`` lets one form submission
    through, then the reads of the page the site sends back. ``refused``,
    when given, receives what was stopped, in order (:class:`RefusedRequest`).
    """
    blocked = 0
    popups: set[Page] = set()
    pinned = urlsplit(page.url)

    def note(kind: str, method: str, url: str) -> None:
        if refused is not None and len(refused) < _MAX_REFUSED:
            refused.append(RefusedRequest(kind=kind, method=method, url=url))

    def remember(request: Request) -> None:
        """Keep a destination the guard is about to refuse, for the frontier.

        Refusing the request and forgetting where it pointed are separate
        decisions. Every check that governs crawling still runs later, at
        enqueue: scope, the blocklist, and whether the URL was already fetched
        or queued for this scan.
        """
        with suppress(Exception):
            if request.is_navigation_request() and request.method == "GET":
                remember_url(request.url)

    def remember_url(url: str) -> None:
        if len(urls) < 1000 and safe_url(url, blocked_labels):
            urls.add(url)

    async def guard(route: Route) -> None:
        nonlocal blocked
        request = route.request
        try:
            owner = request.frame.page
        except Exception:
            # A popup's first request can precede its frame. Never let an
            # unattributable request bypass the guard. Crawl contexts block
            # service workers, so no worker request should need this path.
            #
            # Remember it anyway. This is the path every new-tab control takes,
            # window.open and target="_blank" alike, and it is the only record
            # of those pages: a button that opens a tab leaves no href in the
            # DOM for link extraction to find, so dropping the request dropped
            # the page from the crawl entirely, even inside the scan's scope.
            remember(request)
            note("new_tab", request.method, request.url)
            blocked += 1
            await route.abort("blockedbyclient")
            return
        opener = await owner.opener() if owner != page else None
        popup = owner in popups or opener == page or opener in popups
        if popup:
            popups.add(owner)
        if owner != page and not popup:
            await route.fallback()
            return
        is_navigation = request.is_navigation_request()
        permitted = safe_url(request.url, blocked_labels)
        destination = urlsplit(request.url)
        same_origin = (destination.scheme, destination.netloc) == (pinned.scheme, pinned.netloc)
        if (
            submission is not None
            and submission.sent_at is None
            and not popup
            and same_origin
            and request.frame == page.main_frame
            and submission.matches(request)
        ):
            submission.sent_at = time.time() * 1000
            await route.fallback()
            return
        sent = submission is not None and submission.sent_at is not None
        if (
            (strict and not sent)
            or popup
            or is_navigation
            or request.method not in {"GET", "HEAD", "OPTIONS"}
            or not permitted
            or not same_origin
        ):
            remember(request)
            note(
                _refusal_kind(
                    request,
                    popup=popup,
                    is_navigation=is_navigation,
                    permitted=permitted,
                    same_origin=same_origin,
                ),
                request.method,
                request.url,
            )
            blocked += 1
            if is_navigation:
                # Aborting top-level navigation can replace the current DOM
                # with Chromium's error page. A 204 keeps it available for
                # the remaining sibling controls without contacting the site.
                await route.fulfill(status=204, body="")
            else:
                await route.abort("blockedbyclient")
            return
        await route.fallback()

    async def dismiss(dialog: Dialog) -> None:
        nonlocal blocked
        blocked += 1
        note("browser_dialog", dialog.type, "")
        with suppress(Exception):
            await dialog.dismiss()

    def remember_popup(popup: Page) -> None:
        # Do not close before its first request is attributed: closing can
        # discard opener information before the route callback runs.
        popups.add(popup)

    if page.context.service_workers:
        # Their requests bypass routing; do not pretend the write guard holds.
        raise RuntimeError("Interaction exploration requires blocked service workers")

    async def lift() -> None:
        _REFUSED_POPUP_SINKS.pop(page, None)
        for popup in popups:
            with suppress(Exception):
                await popup.close()
        with suppress(Exception):
            await page.context.unroute("**/*", guard)
        page.remove_listener("dialog", dismiss)
        page.remove_listener("popup", remember_popup)

    page.on("dialog", dismiss)
    page.on("popup", remember_popup)
    try:
        # Inside the try: Playwright records the route before the browser
        # confirms it, so a caller's time limit landing here left the route
        # in place with no cleanup, refusing every later request in the
        # context (seen with the form error check on a real page).
        await page.context.route("**/*", guard)
        _REFUSED_POPUP_SINKS[page] = remember_url
        mark_operated(page)
        yield
    finally:
        # Finish lifting the guard even when a time limit cancels the caller
        # during it, then let the cancellation through. Bounded either way:
        # a time limit cancels only once, so a browser that stopped answering
        # would otherwise hang the caller here for good.
        task = asyncio.ensure_future(lift())
        try:
            await asyncio.wait_for(asyncio.shield(task), _LIFT_TIMEOUT_S)
        except TimeoutError:
            task.cancel()
            log.warning("interaction.guard_not_lifted", timeout_s=_LIFT_TIMEOUT_S)
        except asyncio.CancelledError:
            with suppress(Exception):
                await asyncio.wait_for(task, _LIFT_TIMEOUT_S)
            raise
        if blocked:
            log.info("interaction.guard", blocked_requests_or_dialogs=blocked)
