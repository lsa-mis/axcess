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
import base64
import re
import time
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urlsplit
from weakref import WeakSet

from audit.crawler.url_policy import DEFAULT_BLOCKED_URL_PATTERNS, is_blocked, signs_out
from audit.logging import get_logger

if TYPE_CHECKING:
    from playwright.async_api import Dialog, Frame, Page, Request, Response, Route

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
    #: read from another address), ``read`` (any read, ``strict`` only),
    #: ``sign_out`` (it would sign the person out) or ``browser_dialog`` (an
    #: alert, confirm or prompt box, dismissed).
    kind: str
    #: The request's method, or the browser dialog's type ("confirm").
    method: str
    #: The request's address; "" for a browser dialog.
    url: str


# At most this many refusals kept per guard: enough to see what each click
# tried, bounded so a page that polls another site cannot grow it for good.
_MAX_REFUSED = 500

_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# How long a press's requests, and then the page they load, may take.
_SEND_TIMEOUT_S = 10.0
# Requests to one address after one press before they count as the page asking
# again and again by itself, which no press started and nothing waits for.
_MAX_ASKED = 3
# New tabs opened to learn their address, per page (``address_of_new_tab``).
_MAX_NEW_TABS = 30


@dataclass
class Sends:
    """What pressed controls may send, when the person starting the scan lets them.

    A course site opens a homework only after its "Continue" button has sent
    two POST requests, the second one loading the homework in the tab; with
    both refused, the scan never learned the homework's address (seen on a
    real class, 2026-12-22). The crawl opens that address later, by itself. On
    that site only the last homework started still opens then.

    No request of the page itself is blocked, whatever its method (PUT and
    DELETE too) or site: the same homework asks for its question with a PUT
    (the developer's decision, 2026-12-23). The one exception is signing the
    person out (``request_signs_out``; decided 2026-12-31). What still does not
    load here is a page the crawl opens itself: a link's page, a new tab,
    another site's page.
    A new tab opened by sending a form has no address the crawl could open, so
    what it sent is kept (``new_tabs``) and Click-Through finds the address out.
    """

    #: Whether an address is on a site the scan covers.
    to: Callable[[str], bool]
    #: Whether the last press loaded a new page in the tab.
    loaded_page: bool = False
    #: Whether the last press tried to send the site something still refused.
    refused_write: bool = False
    #: New tabs refused, that a form was sent to: its address and what it held.
    new_tabs: list[tuple[str, bytes]] = field(default_factory=list, repr=False)
    #: Every tab a press opened. All they ask for is refused.
    tabs: set[Page] = field(default_factory=set, repr=False)
    #: How many forms were kept on this page (``_MAX_NEW_TABS``).
    _tabs_kept: int = field(default=0, repr=False)
    #: Addresses the tab has shown since the last press, in order.
    _shown: list[str] = field(default_factory=list, repr=False)
    #: Requested since the last press, reads too, and not answered yet.
    _waiting: set[Request] = field(default_factory=set, repr=False)
    #: How often each address was asked since the last press.
    _asked: dict[str, int] = field(default_factory=dict, repr=False)
    #: Addresses that once did not answer in time. Waited for once a page:
    #: a page that holds a request open cost every press the whole wait.
    _silent: set[str] = field(default_factory=set, repr=False)

    def new_press(self) -> None:
        self.loaded_page = False
        self.refused_write = False
        self._shown.clear()
        self._waiting.clear()
        self._asked.clear()

    def keep_new_tab(self, request: Request) -> bool:
        """Keep what a refused new tab was sent; False when it is not a form
        sent to a site the scan covers."""
        kind = request.headers.get("content-type", "")
        if (
            request.method != "POST"
            or not request.is_navigation_request()
            or not kind.startswith("application/x-www-form-urlencoded")
            or not self.to(request.url)
            or request_signs_out(request)
        ):
            return False
        if self._tabs_kept < _MAX_NEW_TABS:
            self._tabs_kept += 1
            self.new_tabs.append((request.url, request.post_data_buffer or b""))
        return True

    def let_through(self, request: Request) -> None:
        if request.is_navigation_request() and request.frame.parent_frame is None:
            self.loaded_page = True
        address = request.url.split("?")[0]
        self._asked[address] = self._asked.get(address, 0) + 1
        if self._asked[address] <= _MAX_ASKED and address not in self._silent:
            self._waiting.add(request)

    def answered(self, request: Request) -> None:
        self._waiting.discard(request)

    def shown(self, address: str) -> None:
        self._shown.append(address)

    async def finished(self, page: Frame) -> None:
        """Wait for what the last press sent, and for a page it loaded.

        An app often sends one request, and loads the page once that is
        answered. A press that sent nothing costs no time here.
        """
        ends = time.monotonic() + _SEND_TIMEOUT_S
        while self._waiting and time.monotonic() < ends:
            await page.wait_for_timeout(200)
            if not self._waiting:
                # Time for the app to act on the answer.
                await page.wait_for_timeout(500)
        self._silent.update(request.url.split("?")[0] for request in self._waiting)
        if self.loaded_page:
            with suppress(Exception):
                await page.wait_for_load_state("networkidle", timeout=_SEND_TIMEOUT_S * 1000)

    def opened_at(self, address: str) -> str:
        """The address the page now at ``address`` was opened with.

        An app can shorten its address once it has read it. That homework
        opened at ``#/lang/en-US/eaid/...`` and changed it to ``#/activity``,
        which opens nothing on its own.
        """
        if not self.loaded_page:
            return address
        document = address.split("#")[0]
        return next((one for one in self._shown if one.split("#")[0] == document), address)


# Pages whose guard closes the tabs they open (``guard_closes_tabs_of``).
_CLOSES_ITS_TABS: set[Page] = set()


def guard_closes_tabs_of(page: Page) -> bool:
    """Whether the tabs ``page`` opens are refused everything, and closed, by
    its guard. A site can open an empty tab and send a form in it a moment
    later: closed at once, as a sign-in scan does, nobody sees the form."""
    return page in _CLOSES_ITS_TABS


# Sends an empty form; what the site's own form held replaces its body
# (``address_of_new_tab``).
_SEND_FORM_JS = """action => {
  const form = document.createElement("form");
  form.method = "post";
  form.action = action;
  document.body.append(form);
  form.submit();
}"""


async def address_of_new_tab(
    page: Page, action: str, sent: bytes, covered: Callable[[str], bool]
) -> tuple[str, str]:
    """Where a new tab ends up that ``page`` opens by sending a form.

    A course site opens its eBook this way (a real class, 2026-12-24): the
    form's answer sends the tab on twice, to an address the crawl can open.
    Returns that address, or "" and why there is none.

    Opened in a tab of our own, so the page being checked stays as it is, and
    a sign-in scan can go on closing every tab a site opens. The same class
    page opens another company's tool through an address of its own site, and
    Playwright does not show a route where an answer sends the browser on. So
    each step is held in Chromium itself, and one that leaves the sites the
    scan covers, or that would sign the person out, is not taken.
    """

    def allowed(address: str) -> bool:
        return covered(address) and not is_blocked(address, DEFAULT_BLOCKED_URL_PATTERNS)

    tab = await page.context.new_page()
    # A press is behind all this tab asks for. Unmarked, a sign-in scan took it
    # for a page asking by itself, and let a form's address hold a token.
    mark_operated(tab)
    try:
        # The form comes from the page's own address, without loading it again.
        await tab.route(
            lambda _url: True,
            lambda route: route.fulfill(content_type="text/html", body="<!doctype html>"),
            times=1,
        )
        await tab.goto(page.url)
        opened = Sends(covered, loaded_page=True)
        left = asyncio.Event()
        steps: set[asyncio.Task[None]] = set()
        steps_taken: list[str] = []
        chromium = await page.context.new_cdp_session(tab)
        top = (await chromium.send("Page.getFrameTree"))["frameTree"]["frame"]["id"]

        async def step(event: dict[str, Any]) -> None:
            held = {"requestId": event["requestId"]}
            if event["frameId"] == top and event["request"]["method"] == "POST" and not steps_taken:
                # Byte for byte: a course signs what it sends.
                held["postData"] = base64.b64encode(sent).decode()
            steps_taken.append(event["requestId"])
            with suppress(Exception):
                address = event["request"]["url"]
                if allowed(address) or (event["frameId"] != top and not signs_out(address)):
                    await chromium.send("Fetch.continueRequest", held)
                    return
                left.set()
                await chromium.send("Fetch.fulfillRequest", {**held, "responseCode": 204})

        def hold(event: dict[str, Any]) -> None:
            task = asyncio.ensure_future(step(event))
            steps.add(task)
            task.add_done_callback(steps.discard)

        chromium.on("Fetch.requestPaused", hold)
        await chromium.send("Fetch.enable", {"patterns": [{"resourceType": "Document"}]})
        tab.on(
            "framenavigated",
            lambda frame: opened.shown(frame.url) if frame == tab.main_frame else None,
        )
        await tab.evaluate(_SEND_FORM_JS, action)
        ends = time.monotonic() + _SEND_TIMEOUT_S
        while not opened._shown and not left.is_set() and time.monotonic() < ends:
            await tab.wait_for_timeout(100)
        if opened._shown:
            with suppress(Exception):
                await tab.wait_for_load_state("networkidle", timeout=_SEND_TIMEOUT_S * 1000)
        if left.is_set():
            return "", "left_the_scan"
        if not opened._shown or not covered(tab.url):
            # Nothing came, or Chromium's own error page.
            return "", "nothing_opened"
        address = opened.opened_at(tab.url)
        if address.split("?")[0] == action.split("?")[0]:
            # The page is the form's own answer: its address opens something else.
            return "", "no_address"
        return address, ""
    finally:
        with suppress(Exception):
            await tab.close()


def _refusal_kind(
    request: Request, *, popup: bool, is_navigation: bool, permitted: bool, same_origin: bool
) -> str:
    """Which rule refused ``request``, in the order the guard tests them."""
    if popup:
        return "new_tab"
    if is_navigation:
        return "page_load"
    if request.method not in _READ_METHODS:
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


# A request that signs out is short. Longer ones are uploads and saved work.
_MAX_SIGN_OUT_BODY = 20_000


def request_signs_out(request: Request) -> bool:
    """Whether this request would sign the person out (``url_policy.signs_out``)."""
    sent = b"" if request.method in _READ_METHODS else request.post_data_buffer or b""
    body = sent.decode("utf-8", "replace") if len(sent) <= _MAX_SIGN_OUT_BODY else ""
    return signs_out(request.url, request.method, body)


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
    sends: Sends | None = None,
) -> AsyncIterator[None]:
    """Block writes, new windows and document navigation before dispatch.

    A context route catches the first popup request, which page routes miss.
    Filter by owning page so concurrent crawl workers retain their guards.
    Allowed requests fall through to existing scope/egress policy.

    ``strict`` blocks every request of the page and its popups, reads too
    (see the module docstring). ``submission`` lets one form submission
    through, then the reads of the page the site sends back. ``refused``,
    when given, receives what was stopped, in order (:class:`RefusedRequest`).
    ``sends``, when given, blocks none of the page's own requests
    (:class:`Sends`). One that signs the person out is always blocked.
    """
    blocked = 0
    popups: set[Page] = sends.tabs if sends is not None else set()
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

    async def refuse(route: Route, kind: str) -> None:
        nonlocal blocked
        note(kind, route.request.method, route.request.url)
        blocked += 1
        if route.request.is_navigation_request():
            # Aborting top-level navigation can replace the current DOM
            # with Chromium's error page. A 204 keeps it available for
            # the remaining sibling controls without contacting the site.
            await route.fulfill(status=204, body="")
        else:
            await route.abort("blockedbyclient")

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
            if sends is not None:
                sends.keep_new_tab(request)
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
        if request_signs_out(request):
            await refuse(route, "sign_out")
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
            sends is not None
            and not popup
            and (
                not is_navigation
                or request.frame != page.main_frame
                or (request.method not in _READ_METHODS and sends.to(request.url))
            )
        ):
            sends.let_through(request)
            await route.fallback()
            return
        if (
            sends is not None
            and is_navigation
            and request.method == "GET"
            and request.frame == page.main_frame
            and request.url.split("#")[0] == pinned.geturl().split("#")[0]
        ):
            # Click-Through on its way back from a page a press loaded.
            await route.fallback()
            return
        if (
            (strict and not sent)
            or popup
            or is_navigation
            or request.method not in _READ_METHODS
            or not permitted
            or not same_origin
        ):
            remember(request)
            if (
                sends is not None
                and request.method not in _READ_METHODS
                and sends.to(request.url)
                and not (popup and sends.keep_new_tab(request))
            ):
                sends.refused_write = True
            await refuse(
                route,
                _refusal_kind(
                    request,
                    popup=popup,
                    is_navigation=is_navigation,
                    permitted=permitted,
                    same_origin=same_origin,
                ),
            )
            return
        await route.fallback()

    async def dismiss(dialog: Dialog) -> None:
        nonlocal blocked
        blocked += 1
        note("browser_dialog", dialog.type, "")
        with suppress(Exception):
            if dialog.type == "beforeunload":
                # "Leave this page?" Dismissing it means staying: a homework
                # that asks kept Click-Through on it for the rest of the page.
                await dialog.accept()
            else:
                await dialog.dismiss()

    def remember_popup(popup: Page) -> None:
        # Do not close before its first request is attributed: closing can
        # discard opener information before the route callback runs.
        popups.add(popup)

    if page.context.service_workers:
        # Their requests bypass routing; do not pretend the write guard holds.
        raise RuntimeError("Interaction exploration requires blocked service workers")

    def note_address(frame: Frame) -> None:
        if sends is not None and frame == page.main_frame:
            sends.shown(frame.url)

    async def lift() -> None:
        _REFUSED_POPUP_SINKS.pop(page, None)
        _CLOSES_ITS_TABS.discard(page)
        for popup in popups:
            with suppress(Exception):
                await popup.close()
        with suppress(Exception):
            await page.context.unroute("**/*", guard)
        page.remove_listener("dialog", dismiss)
        page.remove_listener("popup", remember_popup)
        if sends is not None:
            page.remove_listener("framenavigated", note_address)
            page.remove_listener("requestfinished", sends.answered)
            page.remove_listener("requestfailed", sends.answered)

    page.on("dialog", dismiss)
    page.on("popup", remember_popup)
    if sends is not None:
        page.on("framenavigated", note_address)
        page.on("requestfinished", sends.answered)
        page.on("requestfailed", sends.answered)
    try:
        # Inside the try: Playwright records the route before the browser
        # confirms it, so a caller's time limit landing here left the route
        # in place with no cleanup, refusing every later request in the
        # context (seen with the form error check on a real page).
        await page.context.route("**/*", guard)
        _REFUSED_POPUP_SINKS[page] = remember_url
        mark_operated(page)
        if sends is not None:
            _CLOSES_ITS_TABS.add(page)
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
