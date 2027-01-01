"""The browser that loads scanned pages, kept off the private network (H3).

One launch (:func:`launch_scan_browser`) and one page guard
(:func:`guard_page`) for every browser that loads a scanned page over the
network: the crawl's (``js_fetcher``) and the inspector's live load
(``web.page_inspector``). A sign-in scan's browser has its own policy
(``protected.session``). The browsers that draw saved copies are offline, and
the Google Drive download button (``linked_files.google``) opens only Google's
own page, at an address Axcess builds, so neither uses this.

Two parts do the work (docs/internal/command-line-and-agents-plan.md, "Step 3g
in detail", tested 2026-12-07 on Chromium 145):

* What a page loads (images, scripts, ``fetch()``, frames, WebSockets) is left
  to Chromium's own Local Network Access, which refuses a private address to a
  public page. It looks at the address Chromium really connects to, and the
  HTTP cache keeps working.
* Where a page goes (a redirect, ``location = ...``) Chromium does not check,
  so the guard applies :class:`~audit.protected.egress.ScanAddressRule` to
  document requests. It uses the browser's DevTools protocol, not Playwright's
  ``route``: a Playwright route turns the HTTP cache off, and every page would
  download the site's styles and scripts again.

Known gaps:

* From a private start address, Chromium lets a page load link-local
  addresses (169.254.0.0/16); only documents are checked against them.
* A window a page opens by itself (``window.open`` while it loads) has no
  guard and can request a private address. Axcess never reads that window, so
  the answer does not reach the report. While Click-Through works, its own
  guard blocks such windows.
* A prefetch the page asks for with speculation rules is checked by neither
  part, and its answer is not read either.
"""

from __future__ import annotations

import contextlib
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
from weakref import WeakKeyDictionary

from audit.crawler.start_sign_in import origin_of
from audit.logging import get_logger

if TYPE_CHECKING:
    from playwright.async_api import Browser, CDPSession, Frame, Page, Playwright

    from audit.protected.egress import AddressRule

log = get_logger(__name__)

#: Which Chromium every browser that loads a website runs, with a window or
#: without (2026-12-14, the developer's request): Playwright's full Chromium.
#: Without it, a windowless launch runs ``chrome-headless-shell``, a separate
#: stripped-down build that a site can tell apart. Measured on Chromium 145:
#: a page in the shell sees no plugins and no ``window.chrome``; in the full
#: Chromium without a window it sees 5 plugins and ``window.chrome``, as in a
#: visible window. The full one costs more memory and starts more slowly.
#: ``playwright install chromium`` installs both, so nothing more is
#: downloaded. A site can still tell that any of them is automated
#: (``navigator.webdriver``), and windowless, the browser names itself
#: HeadlessChrome unless the scan sends another name (it does by default).
FULL_CHROMIUM = "chromium"

#: Lets a page start sound by itself. Without it Chromium holds such sound until
#: the page gets a key press or a click, so the motion check, which measures what
#: really plays, never found any (WCAG 2.2 SC 1.4.2 Audio Control, Level A). A
#: person's own browser does play it on sites they use often. Without a window
#: nobody hears it: Playwright mutes that browser. In a window it is heard, and
#: New scan says so. It is not muted there, because a person may need the sound
#: version of a bot check or a sign-in. A sign-in scan's browser has it too
#: (``protected.session``).
SOUND_STARTS_BY_ITSELF = "--autoplay-policy=no-user-gesture-required"

SCAN_BROWSER_ARGS = (
    SOUND_STARTS_BY_ITSELF,
    # In a visible window Chromium asks the person whether a public page may
    # reach the private network, and the page waits for the answer until its
    # load times out. Answer no, as the windowless browser already does.
    "--deny-permission-prompts",
    # Chromium 145 does not check WebSockets unless told to; 161 does. The last
    # --enable-features wins, so the others repeat what Playwright sets: 1.58
    # the first, 1.66 also the second, which keeps the browser from asking
    # Google which accounts are signed in when it starts (Chromium 145 does not
    # know it, and ignores it). A unit test compares them with Playwright's.
    "--enable-features=CDPScreenshotNewSurface,SkipListAccountsWithoutGaiaCookies,"
    "LocalNetworkAccessChecksWebSockets",
)


async def launch_scan_browser(playwright: Playwright, *, headless: bool = True) -> Browser:
    """Start the Chromium that loads scanned pages: the full one (``FULL_CHROMIUM``)."""
    return await playwright.chromium.launch(
        headless=headless, channel=FULL_CHROMIUM, args=list(SCAN_BROWSER_ARGS)
    )


class PageGuard:
    """What :func:`guard_page` refused on one page."""

    def __init__(self) -> None:
        #: Why the page itself (not a frame in it) was last refused an address.
        self.refused: str | None = None


async def guard_page(
    page: Page, rule: AddressRule, *, credentials: Mapping[str, Any] | None = None
) -> PageGuard:
    """Apply ``rule`` to every request of ``page`` that it holds (``rule.held``),
    and each redirect. Call before ``goto``.

    A refused request is answered with an empty 204, which makes a browser
    stay where it is. So a page that tries to move itself to a private address
    is checked as it was, instead of Chromium's error page being checked in its
    place, and a ``goto`` that leads to one fails. A page that moves itself
    while its code is still being read never finishes loading in Playwright's
    eyes, so its ``goto`` fails too, after the usual time limit.

    ``credentials`` is the context's ``http_credentials``, if it has any. While
    this guard holds a document request, Playwright is not told that the site
    asked for a password, so the guard answers, as Playwright would: for that
    origin only, and once per request.
    """
    guard = PageGuard()
    cdp = await page.context.new_cdp_session(page)
    tree = await cdp.send("Page.getFrameTree")
    main_frame = tree["frameTree"]["frame"]["id"]

    async def decide(cdp: CDPSession, event: dict[str, Any]) -> None:
        url = event["request"]["url"]
        reason = await rule.refusal(url)
        if reason is not None:
            if event.get("frameId") == main_frame and event.get("resourceType") == "Document":
                guard.refused = reason
            log.info("scan_browser.address_refused", host=urlsplit(url).hostname, reason=reason)
        # The page may have closed while its address was looked up.
        with contextlib.suppress(Exception):
            if reason is None:
                await cdp.send("Fetch.continueRequest", {"requestId": event["requestId"]})
            else:
                await cdp.send(
                    "Fetch.fulfillRequest",
                    {"requestId": event["requestId"], "responseCode": 204},
                )

    answered: set[str] = set()

    async def sign_in(cdp: CDPSession, event: dict[str, Any]) -> None:
        request_id = event["requestId"]
        answer: dict[str, Any] = {"response": "Default"}
        if (
            credentials is not None
            and event["authChallenge"].get("source") != "Proxy"
            and origin_of(event["request"]["url"]) == credentials["origin"]
        ):
            if request_id in answered:
                answer = {"response": "CancelAuth"}  # the site refused them
            else:
                answered.add(request_id)
                answer = {
                    "response": "ProvideCredentials",
                    "username": credentials["username"],
                    "password": credentials["password"],
                }
        with contextlib.suppress(Exception):
            await cdp.send(
                "Fetch.continueWithAuth",
                {"requestId": request_id, "authChallengeResponse": answer},
            )

    async def hold(cdp: CDPSession) -> None:
        cdp.on("Fetch.requestPaused", lambda event: decide(cdp, event))
        cdp.on("Fetch.authRequired", lambda event: sign_in(cdp, event))
        await cdp.send(
            "Fetch.enable",
            {
                "patterns": [{"urlPattern": "*", **rule.held}],
                "handleAuthRequests": credentials is not None,
            },
        )

    frames_held: WeakKeyDictionary[Frame, CDPSession] = WeakKeyDictionary()

    async def hold_frame(frame: Frame) -> None:
        if frame == page.main_frame:
            return
        # Another company's page in a frame has a process of its own, and what
        # it asks for shows only there. For any other frame this raises: the
        # page's own session shows it. So it does for a frame that is gone.
        # shortcut: what such a page asks for in its first moment is not held;
        # hold it once Playwright can stop a new process before its page runs.
        with contextlib.suppress(Exception):
            session = await page.context.new_cdp_session(frame)
            await hold(session)
            # Its next page can have a new process, or not: one guard is enough.
            before = frames_held.pop(frame, None)
            frames_held[frame] = session
            if before is not None:
                await before.detach()

    await hold(cdp)
    if rule.holds_frames_apart:
        page.on("framenavigated", hold_frame)
    return guard
