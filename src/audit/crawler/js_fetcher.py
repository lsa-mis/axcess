"""Playwright chromium fetcher for JS-rendered pages.

Reuses a single browser across the whole crawl; each fetch gets a fresh
``BrowserContext`` so cookies and storage don't leak between pages. The result
shape mirrors :class:`audit.crawler.fetcher.FetchResult` so callers can treat
static and JS fetches uniformly.

When constructed with an :class:`audit.analyzer.axe.AxeAnalyzer`, each
fetch *also* runs a full WCAG axe-core pass against the rendered DOM and
attaches the violations to :attr:`FetchResult.axe_violations`. This is
the integration point for the broader WCAG 2.x AA scan, axe needs a
fully-loaded, fully-rendered DOM, and that's exactly what we have here
between ``page.goto`` and ``ctx.close``.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import gzip
import io
import math
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from types import TracebackType
from typing import TYPE_CHECKING, Any, Self, cast
from urllib.parse import urlsplit
from weakref import WeakSet

from PIL import Image, ImageDraw
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as BrowserTimeout

from audit import check_log
from audit.analyzer.alfa import AlfaError
from audit.analyzer.alfa_states import FOCUS_SCREENSHOT_RULES, AlfaPageChecks, alfa_xpath
from audit.analyzer.alfa_worker import AlfaWorker
from audit.analyzer.axe import AxeAnalyzer, AxeError, AxeViolation, Level
from audit.analyzer.browser_check_finding import PICTURE_OPTIONS
from audit.analyzer.focus import FocusProbe, FocusResult
from audit.analyzer.forms import ErrorIdentificationProbe, FormFinding
from audit.analyzer.interaction import (
    InteractionProbe,
    InteractionResult,
    StateCapture,
)
from audit.analyzer.interaction.safety import mark_operated, open_page
from audit.analyzer.keyboard import KeyboardProbe, KeyboardTrap
from audit.analyzer.markup import MarkupFinding, MarkupProbe
from audit.analyzer.responsive import ResponsiveFinding, ResponsiveProbe
from audit.analyzer.revealed import page_has_focusable
from audit.analyzer.state_checks import LIMIT as STATE_CHECKS_LIMIT
from audit.analyzer.state_checks import CleanStates, StateChecks
from audit.analyzer.visual import VisualProbe, VisualResult
from audit.crawler import live_progress
from audit.crawler.bot_check_pause import BotCheckPause
from audit.crawler.fetcher import FetchError, FetchResult, parse_retry_after
from audit.crawler.frame_snapshot import SavedFrame, capture_frames
from audit.crawler.minimized_browser import (
    MinimizedWindows,
    open_cover_tab,
    prepare_minimized_context,
    prepare_scan_tab,
    refuse_print_dialogs,
)
from audit.crawler.render_detect import (
    bot_check_from_headers,
    bot_check_service,
    is_challenge_response,
    looks_like_authentication_page,
)
from audit.crawler.scan_browser import PageGuard, guard_page, launch_scan_browser
from audit.crawler.search import SearchExplorer
from audit.crawler.stuck_page import (
    CLOSE_LIMIT_S,
    PageGivenUpError,
    press_key,
    visit_while_it_answers,
)
from audit.crawler.style_snapshot import SheetCache, StyleSnapshot, capture_styles, concatenate
from audit.crawler.tab_pool import TabPool, opens_pages
from audit.crawler.url_policy import normalize
from audit.logging import get_logger
from audit.wcag_version import LEGACY_WCAG_VERSION, WcagVersion

if TYPE_CHECKING:
    from playwright.async_api import (
        Browser,
        BrowserContext,
        FloatRect,
        HttpCredentials,
        Page,
        Playwright,
        Response,
        Route,
        ViewportSize,
    )

    from audit.protected.egress import ScanAddressRule

log = get_logger(__name__)

#: Waits for the crawl's request limit (``HostLimiter.pace``).
Pace = Callable[[str], Awaitable[None]]


class _AskAnotherTabError(Exception):
    """What this tab showed settles nothing yet (``TabPool.settles``)."""


_DEFAULT_VIEWPORT: ViewportSize = {"width": 1440, "height": 900}
_NAV_TIMEOUT_MS = 30_000
_IDLE_TIMEOUT_MS = 10_000
# After ``networkidle``, wait until no page code (DOM) has been added,
# removed or rewritten for ``_SETTLE_QUIET_MS`` and no framework "cloak"
# attribute is left, for at most ``_SETTLE_MAX_MS``. Network quiet is not
# render quiet: Alpine fills ``x-text``/``x-model`` and removes ``x-cloak``
# when it starts, and Vue and AngularJS do the same with ``v-cloak`` and
# ``ng-cloak``; a timer or a framework's next tick can still be changing the
# page when the network has gone quiet. axe and the saved copy both read the
# page after this, so they see the same settled page. Attribute changes do
# not count: carousels and animations rewrite ``style`` and ``class``
# forever, and waiting for them would cost the cap on every page.
_SETTLE_QUIET_MS = 200
_SETTLE_MAX_MS = 2_000
_SETTLE_JS = """
async ({ quietMs, maxMs }) => {
  const root = document.documentElement;
  if (!root) return "no-document";
  const cloaked = () =>
    document.querySelector("[x-cloak], [v-cloak], [ng-cloak], .ng-cloak") !== null;
  const start = performance.now();
  let last = start;
  const observer = new MutationObserver(() => { last = performance.now(); });
  observer.observe(root, { childList: true, subtree: true, characterData: true });
  try {
    for (;;) {
      const now = performance.now();
      if (now - start >= maxMs) return "timeout";
      if (now - last >= quietMs && !cloaked()) return "settled";
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
  } finally {
    observer.disconnect();
  }
}
"""


async def settle_dom(
    page: Page, *, quiet_ms: int = _SETTLE_QUIET_MS, max_ms: int = _SETTLE_MAX_MS
) -> str:
    """Wait, bounded, for the page code to stop changing. Never raises.

    Returns ``"settled"``, ``"timeout"`` (still changing at ``max_ms``; the
    scan goes on with the page as it is) or ``"error"`` (the page navigated
    or closed while waiting).
    """
    try:
        result = await page.evaluate(_SETTLE_JS, {"quietMs": quiet_ms, "maxMs": max_ms})
    except Exception:
        return "error"
    return str(result)


# Per-page cap on outlined element screenshots. Each capture costs at most a
# scroll + a screenshot (~50-150 ms); capping the count bounds the
# crawl-time and storage cost on pathological findings-dense pages. One
# hundred covers the ordinary "one image per issue instance" case while
# retaining a hard safety bound for generated or broken DOMs.
MAX_SHOTS_PER_PAGE = 100
# How long the screenshot pass waits for Alfa's background checks of this
# page to finish before photographing their occurrences. The page is saved
# only once every one of its Alfa checks is done (``alfa_states.settle``),
# so waiting here costs the scan no time: it only keeps the tab open until
# the results it needs arrive. While eight pages shared one Alfa process
# (until 2026-11-30) a page's checks queued for minutes; the old 30-second
# wait left every
# Alfa occurrence of such a page without a screenshot (a 10-page scan of
# rossweb.bus.umich.edu/ross-it/, 2026-11-24: 50 on one page). This limit
# only guards a stuck queue; each check has its own time limits. A check
# not done by then leaves its occurrences without a screenshot (logged),
# never without a result.
ALFA_SHOT_WAIT_S = 600.0


# Location marker geometry, in image pixels. The outline sits _MARKER_GAP_PX
# outside the element so it never covers the reported text or control: a
# red stroke between two white halos, which keeps it visible on light, dark,
# and red content alike.
_MARKER_GAP_PX = 2
# For a screenshot taken with focus on the element (Focus Visible): far
# enough out that the outline does not cover a focus ring, which sites draw
# from 1 to about 8 px outside the element.
_FOCUS_MARKER_GAP_PX = 10
_MARKER_HALO_PX = 2
_MARKER_STROKE_PX = 3
_MARKER_RED = (190, 0, 30, 255)
_MARKER_WHITE = (255, 255, 255, 255)

# True when the element is the topmost thing at the centre of its box: not
# clipped away by a closed menu, nor covered by another element. One taller
# than the view is looked for at the middle of the view: its own centre is
# below it, since it shows from its beginning (``_BRING_JS``).
_ON_TOP_JS = """
el => {
  const r = el.getBoundingClientRect();
  const middle = r.height > innerHeight ? innerHeight / 2 : r.top + r.height / 2;
  const top = document.elementFromPoint(r.left + r.width / 2, middle);
  return top !== null && (top === el || el.contains(top));
}
"""

# Viewport box of an element's rendered content, or null to use its own box.
# A block element spans its whole row even when its text is one short word,
# so outlining the block would frame mostly blank space. The range around its
# contents, clipped to the element, is what a reviewer needs to find. Controls
# and replaced elements keep their own box: the control is what is reported.
_CONTENT_BOX_JS = """
(el) => {
  const ownBox = 'img, svg, video, canvas, iframe, object, embed, '
    + 'input, select, textarea, button, [role="button"]';
  if (el.matches(ownBox)) return null;
  if (!/\\S/.test(el.textContent || '')) return null;
  const box = el.getBoundingClientRect();
  const range = document.createRange();
  range.selectNodeContents(el);
  const text = range.getBoundingClientRect();
  const left = Math.max(text.left, box.left);
  const top = Math.max(text.top, box.top);
  const right = Math.min(text.right, box.right);
  const bottom = Math.min(text.bottom, box.bottom);
  if (right - left < 2 || bottom - top < 2) return null;
  return {x: left, y: top, width: right - left, height: bottom - top};
}
"""

# Page shown on every side of an element in its picture, and the most the
# picture is high.
_PICTURE_PAD_PX = 56
_PICTURE_HEIGHT_PX = 700

# Scrolls the page to an element for its picture: to the middle of the view.
# One too tall for that begins below most headers instead, as in the page
# inspector (toCentre() in Inspector.tsx): its picture shows its beginning,
# not whichever part the page was at. A low window has no room for the header:
# the picture needs all of it. With ``stay``, a view that stands further on in
# an element larger than itself stays there.
_BRING_JS = (
    f"(el, stay, pad = {_PICTURE_PAD_PX}, picture = {_PICTURE_HEIGHT_PX})"
    """ => {
  const box = el.getBoundingClientRect(), tall = box.height + 2 * pad > innerHeight;
  if (stay && box.height > innerHeight && box.top < 0 && box.bottom > 0) return;
  // "instant" overrides a page's smooth-scroll CSS, which would otherwise
  // leave the box measured mid-animation.
  el.scrollIntoView(
    {block: tall ? "start" : "center", inline: "nearest", behavior: "instant"});
  const header = Math.max(0, Math.min(130, innerHeight - picture));
  if (tall) scrollBy({top: el.getBoundingClientRect().top - pad - header, behavior: "instant"});
}
"""
)


def _clip_around(box: FloatRect, view: ViewportSize) -> FloatRect | None:
    """The part of the view an element's picture shows, or ``None`` for no part."""
    x = max(0, box["x"] - _PICTURE_PAD_PX)
    y = max(0, box["y"] - _PICTURE_PAD_PX)
    width = min(box["width"] + 2 * _PICTURE_PAD_PX, view["width"] - x)
    height = min(box["height"] + 2 * _PICTURE_PAD_PX, _PICTURE_HEIGHT_PX, view["height"] - y)
    if width < 2 or height < 2:
        return None
    return {"x": x, "y": y, "width": width, "height": height}


# One view of the page for the pictures of several elements
# (``JsFetcher._capture_elements``). Scrolls to the first of them as
# ``_capture_element`` does and answers, for each selector, the place of its
# element, or null when it has to wait for another view. Others join only when
# scrolling to them would scroll nothing: elements side by side, at the top or
# the end of a page, or in a header that is fixed. So each one gets the view it
# would get alone, and a header or a cookie banner that covers it here covers
# it there too.
#
# Rejected: one screenshot for every element that is whole in the view. It
# saves another 0.2 seconds a page (27 pages of 11 sites, 2026-12-23), but a
# header, a banner or a chat button can then cover an element that shows when
# the page is scrolled to it, and each picture is only as right as the tests
# that look for that.
_SHARED_VIEW_JS = (
    """
async ({selectors, pad}) => {
  const contentBox = """
    + _CONTENT_BOX_JS
    + """;
  const bring = """
    + _BRING_JS
    + """;
  const box = (el) => el.getBoundingClientRect();
  const hasSize = (el) => box(el).width >= 2 && box(el).height >= 2;
  const elements = selectors.map((selector) => {
    try { return document.querySelector(selector); } catch (e) { return null; }
  });
  // Not the parts of a drawing (SVG): this box leaves out the lines around them.
  const found = elements.filter((el) => el && !el.ownerSVGElement && hasSize(el));
  if (!found.length) return elements.map(() => null);

  // An element and those around it as the page draws them, shadow roots included.
  const upFrom = (el) => {
    const line = [];
    for (let n = el; n; n = n.assignedSlot || n.parentElement || n.getRootNode().host) line.push(n);
    return line;
  };
  // Tries it, then puts everything back: with scroll(), because old libraries
  // (MooTools, Prototype.js) put a scrollTo() of their own on every element.
  // Without a doctype, the page may have scrolled and no element with it.
  // That the element ends up where it was is not enough. A box that scrolls and
  // the page around it can move by as much, one up and one down, and bring into
  // sight what the box had cut off.
  const near = (a, b) => Math.abs(a - b) <= 1;
  const scrollsNothing = (el) => {
    const page = {left: scrollX, top: scrollY, behavior: "instant"};
    const around = upFrom(el).map((n) => [n, n.scrollLeft, n.scrollTop]);
    bring(el);
    const still = near(scrollX, page.left) && near(scrollY, page.top)
      && around.every(([n, left, top]) => near(n.scrollLeft, left) && near(n.scrollTop, top));
    for (const [n, left, top] of around) n.scroll({left, top, behavior: "instant"});
    if (scrollX !== page.left || scrollY !== page.top) scroll(page);
    return still;
  };
  const first = found[0];
  bring(first);
  const together = found.filter((el) => el === first || scrollsNothing(el));

  // Two frames let the page's own code react to the scroll. The timer is for a
  // tab that is not being drawn and so gets no frames.
  await new Promise((done) => {
    requestAnimationFrame(() => requestAnimationFrame(done));
    setTimeout(done, 150);
  });
  // An image that loads or a part that fades in when it comes near needs time.
  // One screenshot after another gave it that, so the elements it shows with,
  // all but the first, wait for a view of their own. The page's own lists leave
  // out its shadow roots. A frame cannot say that all in it has come, so it
  // counts as one that loads.
  const roots = (root) => [root, ...[...root.querySelectorAll("*")]
    .flatMap((n) => n.shadowRoot ? roots(n.shadowRoot) : [])];
  const changing = roots(document).flatMap((root) => [
    ...[...root.querySelectorAll("img, iframe")].filter((n) => !n.complete),
    ...root.getAnimations().filter((a) => a.playState === "running").map((a) => a.effect.target),
  ]).filter((el) => el && el.checkVisibility()).map(box);
  // The picture's edges as in _clip_around: one that would begin outside the
  // window begins at its edge, and ends further on.
  const ready = (el) => {
    const r = box(el), left = Math.max(0, r.left - pad), top = Math.max(0, r.top - pad);
    return upFrom(el).every((n) => getComputedStyle(n).opacity === "1")
      && !changing.some((a) => a.right > left && a.left < left + r.width + 2 * pad
        && a.bottom > top && a.top < top + r.height + 2 * pad);
  };
  // The page's own code may have taken an element out, or hidden it, since.
  return elements.map((el) => {
    if (!together.includes(el) || !hasSize(el) || (el !== first && !ready(el))) return null;
    const r = box(el);
    return {x: r.x, y: r.y, width: r.width, height: r.height, mark: contentBox(el)};
  });
}
"""
)


def _cut_out(view_image: Image.Image, place: Any, view: ViewportSize) -> bytes | None:
    """One element's picture, cut out of a screenshot of the whole view.

    The same size as a screenshot of that part alone: Playwright rounds the
    size of a clip down.
    """
    clip = _clip_around(place, view)
    if clip is None:
        return None
    x, y = round(clip["x"]), round(clip["y"])
    right = x + math.floor(clip["width"] + 1e-3)
    bottom = y + math.floor(clip["height"] + 1e-3)
    output = io.BytesIO()
    # The outline is drawn on a copy that is packed again, so pack this lightly.
    view_image.crop((x, y, right, bottom)).save(output, format="PNG", compress_level=1)
    mark = place["mark"] or place
    return _draw_issue_outline(
        output.getvalue(),
        left=mark["x"] - x,
        top=mark["y"] - y,
        width=mark["width"],
        height=mark["height"],
    )


def _draw_issue_outline(
    png: bytes,
    *,
    left: float,
    top: float,
    width: float,
    height: float,
    gap: int = _MARKER_GAP_PX,
) -> bytes:
    """Outline the reported element on screenshot bytes.

    ``left``, ``top``, ``width`` and ``height`` locate the element in image
    pixels. The rectangle follows the element's real extent, drawn just
    outside it, so a reviewer sees exactly what was flagged and can still
    read it. Edges beyond the image are clamped to it, so an element larger
    than the capture is framed by the image border. The annotation is applied
    after capture instead of mutating the audited DOM; the shape and the UI
    caption keep the marker from relying on color alone.
    """

    with Image.open(io.BytesIO(png)) as source:
        image = source.convert("RGBA")
    if left >= image.width or top >= image.height or left + width <= 0 or top + height <= 0:
        return png
    band = 2 * _MARKER_HALO_PX + _MARKER_STROKE_PX
    reach = gap + band
    x0, y0 = math.floor(left) - reach, math.floor(top) - reach
    x1, y1 = math.ceil(left + width) + reach, math.ceil(top + height) + reach

    def clamped(inset: int) -> tuple[int, int, int, int]:
        return (
            max(0, x0 + inset),
            max(0, y0 + inset),
            min(image.width - 1, x1 - inset),
            min(image.height - 1, y1 - inset),
        )

    draw = ImageDraw.Draw(image)
    # Pillow draws a rectangle's border inward from its bounds: the white band
    # spans both halos, then the red stroke is painted over its middle.
    draw.rectangle(clamped(0), outline=_MARKER_WHITE, width=band)
    draw.rectangle(clamped(_MARKER_HALO_PX), outline=_MARKER_RED, width=_MARKER_STROKE_PX)
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


#: How long a page waits for a bot check to clear by itself. In a scan with a
#: window, a person is asked after that (``JsFetcher._past_bot_check``).
BOT_CHECK_WAIT_SECONDS = 15.0


async def _let_through(route: Route) -> None:
    """Send a request on as it is, after every other rule has seen it."""
    with contextlib.suppress(PlaywrightError):
        await route.fallback()


async def _bot_check_cleared(
    page: Page, answers: list[Response], *, waiting: Callable[[], bool]
) -> Response | None:
    """The real page's answer once the bot check on ``page`` has gone.

    None when ``waiting`` turned false first. A bot check such as
    Cloudflare's "Just a moment..." answers 403 or 503 with a page of its own
    (``render_detect.bot_check_service``). In a browser it may clear by itself
    after a few seconds, or once a person answers it; the site then loads the
    real page, with an answer of its own. Until 2026-12-19 the page was read
    at once: a check that cleared was saved with the check's 403 and the real
    page's code, so no browser check ran on it, and one that did not clear
    had no chance to. Now the page is read once a second until the check has
    gone, and the answer kept is the latest one for the page itself
    (``answers``, main-frame navigations). A check is known by its page's
    words or by its answer's header: AWS WAF's sends an empty page with HTTP
    202 (``render_detect.bot_check_from_headers``).
    """
    while waiting():
        await asyncio.sleep(1.0)
        if page.is_closed():
            raise FetchError("The browser tab closed at a bot check.")
        body = await _page_bytes(page)
        if body and not _is_bot_check(answers[-1], body):
            with contextlib.suppress(Exception):
                await page.wait_for_load_state("load", timeout=10_000)
            return answers[-1]
    return None


def _for_seconds(seconds: float) -> Callable[[], bool]:
    """True until ``seconds`` from now."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    return lambda: loop.time() < deadline


def _same_page(address: str, other: str) -> bool:
    """Whether two addresses differ at most after their path: a bot check may
    add its own query to the page's address and leave it there."""
    one, two = urlsplit(address), urlsplit(other)
    return (one.scheme, one.netloc.lower(), one.path or "/") == (
        two.scheme,
        two.netloc.lower(),
        two.path or "/",
    )


def _route(address: str) -> str:
    """The page an address names after its "#", as in "#/projects?open=1"."""
    return urlsplit(address).fragment.partition("?")[0]


def _is_bot_check(answer: Response, body: bytes) -> bool:
    """Whether a page's answer, with the page's code as it is now, is a bot check."""
    return is_challenge_response(answer.status, body, header=bot_check_from_headers(answer.headers))


async def _page_bytes(page: Page) -> bytes:
    """The page's code as it is now; empty while it is between two pages."""
    try:
        return (await page.content()).encode("utf-8", errors="replace")
    except Exception:
        return b""


def _empty_error_answer(
    exc: Exception, answers: Sequence[Response], url: str
) -> FetchResult | None:
    """The page's own answer, when the site sent an error status and no content.

    The full Chromium (``scan_browser.FULL_CHROMIUM``) then shows an error page
    of its own, and Playwright reports a load that failed, though the site did
    answer. Without this the status was lost: a sign-in scan saved such a page
    with none, and a public scan asked for it a second time. The stripped-down
    browser used before 2026-12-14 showed an empty page. Nothing is read from
    the tab, which holds the browser's words, not the site's.
    """
    if not answers or "ERR_HTTP_RESPONSE_CODE_FAILURE" not in str(exc):
        return None
    answer = answers[-1]
    # As for every other page: an address that keeps its "#/route".
    fragment = urlsplit(url).fragment
    return FetchResult(
        url=f"{answer.url}#{fragment}" if fragment else answer.url,
        status_code=answer.status,
        content_type=answer.headers.get("content-type", "text/html"),
        body=b"",
        retry_after=parse_retry_after(answer.headers.get("retry-after")),
        bot_check_header=bot_check_from_headers(answer.headers),
    )


class RenderedPageTooLargeError(FetchError):
    """The caller-set rendered-HTML bound was exceeded before extraction.

    This is distinct from a navigation failure so a protected companion can
    record a safe coverage limitation instead of incorrectly asking the
    auditor to repeat MFA.
    """


class JsFetcher:
    """Shared-browser Playwright fetcher. Use as an async context manager.

    Pass ``axe_analyzer`` to run a WCAG axe-core scan on every fetched
    page; the violations show up on the returned :class:`FetchResult`'s
    ``axe_violations`` attribute. Pass ``None`` (the default) to skip
    the axe pass, crawl is materially faster (~50-150 ms per page saved)
    so we make it explicit, not implicit.
    """

    def __init__(
        self,
        *,
        user_agent: str,
        viewport: ViewportSize | None = None,
        nav_timeout_ms: int = _NAV_TIMEOUT_MS,
        idle_timeout_ms: int | None = None,
        axe_analyzer: AxeAnalyzer | None = None,
        axe_level: Level = "AA",
        wcag_version: WcagVersion = LEGACY_WCAG_VERSION,
        keyboard_probe: KeyboardProbe | None = None,
        responsive_probe: ResponsiveProbe | None = None,
        focus_probe: FocusProbe | None = None,
        markup_probe: MarkupProbe | None = None,
        visual_probe: VisualProbe | None = None,
        interaction_probe: InteractionProbe | None = None,
        form_error_probe: ErrorIdentificationProbe | None = None,
        capture_screenshots: bool = False,
        shared_context: BrowserContext | None = None,
        shared_pages: tuple[Page, ...] = (),
        copied_session: bool = False,
        private_context: bool = False,
        may_open: Callable[[str], bool] = lambda _address: True,
        may_check: Callable[[str], bool] = lambda _address: True,
        max_rendered_html_chars: int | None = None,
        headless: bool = True,
        minimized: bool = False,
        tabs: int = 1,
        minimizer: MinimizedWindows | None = None,
        bot_check_pause: BotCheckPause | None = None,
        search_explorer: SearchExplorer | None = None,
        alfa_worker: AlfaWorker | None = None,
        http_credentials: Mapping[str, Any] | None = None,
        address_rule: ScanAddressRule | None = None,
    ) -> None:
        self._user_agent = user_agent
        # Which addresses this scan's pages may go to
        # (``audit.crawler.scan_browser``). A shared (signed-in) context has
        # its own policy and is not given one.
        self._address_rule = address_rule
        # The start address's sign-in (``audit.crawler.start_sign_in``), as
        # Playwright ``http_credentials`` limited to that address's origin.
        # Each page's own context gets it; a shared (signed-in) context is
        # the caller's and is used as it is.
        self._http_credentials: HttpCredentials | None = (
            cast("HttpCredentials", dict(http_credentials)) if http_credentials else None
        )
        self._viewport = viewport or _DEFAULT_VIEWPORT
        self._nav_timeout_ms = nav_timeout_ms
        # None means "use the module default"; the orchestrator passes the
        # crawl's configured budget through unconditionally.
        self._idle_timeout_ms = _IDLE_TIMEOUT_MS if idle_timeout_ms is None else idle_timeout_ms
        self._axe_analyzer = axe_analyzer
        # Alfa, checked like axe: a snapshot of this tab right after axe,
        # on the same quiet page, and (through the interaction probe) in
        # each state a click opens. Same level and WCAG version as axe.
        self._alfa_worker = alfa_worker
        self._axe_level: Level = axe_level
        self._wcag_version: WcagVersion = wcag_version
        # SC 2.1.2 keyboard probe. When set, runs *after* the axe scan
        # (which is read-only) but before the page closes. Order
        # matters: the probe presses Tab/Esc and alters focus state,
        # so axe must come first.
        self._keyboard_probe = keyboard_probe
        # Responsive/zoom probe. Runs after Click-Through, because it
        # resizes the viewport and injects CSS, and restores the viewport
        # when done. Until 2026-12-25 it measured whatever Click-Through had
        # left open; now the page is loaded again first (``_load_for_checks``).
        self._responsive_probe = responsive_probe
        # SC 2.4.11 focus probe. Runs before the responsive probe (it reads
        # geometry at the normal viewport) but after axe/keyboard. It only
        # focuses elements + reads layout, no lasting DOM mutation.
        self._focus_probe = focus_probe
        # Page code check. Runs right after axe and before anything that
        # presses keys or clicks, so it reads the page code as it loaded.
        # Read-only: it changes nothing on the page.
        self._markup_probe = markup_probe
        # SC 1.3.2 visual probe. Screenshots the page, must run before the
        # responsive probe resizes the viewport. No-op without a vision model.
        self._visual_probe = visual_probe
        # Interaction probe. Runs after every read-only pass and after the
        # probes that only move focus, but BEFORE the responsive probe:
        # it clicks things, so the DOM it leaves behind is not the DOM the
        # page loaded with, and a viewport-resize check must not inherit
        # an opened menu. Off unless explicitly attached, it is the most
        # expensive pass here (one axe run per revealed state).
        self._interaction_probe = interaction_probe
        # SC 3.3.1 form error check. Runs LAST of all, after the screenshots
        # and site search: it presses each form's submit control and loads
        # the page again between forms, so nothing may read the page after
        # it. Off unless attached, and never in a sign-in scan's private
        # context.
        self._form_error_probe = form_error_probe
        # Page states already found clean by the checks that use the page, on
        # any page of this scan (``audit.analyzer.state_checks``).
        self._clean_states: CleanStates = set()
        # When set, capture an outlined screenshot of each live-page
        # finding's element before the context closes (see ``_capture_element``).
        self._capture_screenshots = capture_screenshots
        # The pages whose last screenshot had no answer in time (``_screenshot``).
        self._no_screenshots: WeakSet[Page] = WeakSet()
        # Protected scans own one manually-authenticated BrowserContext in the
        # local companion.  Reusing it here keeps cookies/session state in
        # memory without serialising them or creating a fresh anonymous
        # context per page.  Public scans keep the original isolated-context
        # behavior.
        self._shared_context = shared_context
        if shared_pages and shared_context is None:
            raise ValueError("shared_pages requires shared_context")
        self._shared_pages = shared_pages
        # ``copied_session``: the tabs hold copies of the sign-in tab's
        # sessionStorage, so a sign-in page in one of them is checked in
        # the others before it is believed (``audit.crawler.tab_pool``).
        self.tab_pool: TabPool | None = (
            TabPool(shared_pages, copied_session=copied_session) if shared_pages else None
        )
        # A protected companion must never put target paths, redirect URLs, or
        # browser exception text (which can contain query/session material)
        # into the application log. Public crawling keeps the useful existing
        # diagnostics; the companion receives a generic FetchError instead.
        self._private_context = private_context
        # Whether the scan may open an address. A shared (signed-in) context lets
        # its pages load more than that by themselves
        # (``ManualAuthenticationSession.create_shared_js_fetcher``).
        self._may_open = may_open
        # Whether it may check the page that an address led to. The site can send the
        # browser on to another website.
        self._may_check = may_check
        # Public local scans can opt into a visible browser so the auditor can
        # watch page navigation. Protected scans inject their already-headed
        # shared context and ignore this launch preference.
        self._headless = headless
        # "Open but minimized" (New scan): a visible browser whose window is
        # kept minimized (``crawler.minimized_browser``). Only with a visible
        # browser of this fetcher's own; a sign-in scan's session minimizes
        # its own browser, and passes what does it as ``minimizer``.
        self._minimized = minimized and not headless and shared_context is None
        self._minimizer = minimizer
        # A visible browser of this fetcher's own has one window with this
        # many tabs, one per worker ("Pages at once"), as a sign-in scan has
        # (the developer's decision, 2026-12-22; see ``_open_window``).
        self._tabs = tabs
        # What each of those tabs refused, and the popups it left open.
        self._guards: dict[Page, PageGuard] = {}
        self._popups: dict[Page, list[Page]] = {}
        # The tab in front of the person at a bot check (``_on_screen``).
        self._asking: Page | None = None
        # Asks the person to pass a bot check; None in a scan with no window.
        self._bot_check_pause = bot_check_pause
        self._search_explorer = search_explorer
        # Save the page's CSS beside its saved copy (and each captured
        # state's), so the inspector need not fetch it from the live site.
        # Every fetcher does this, whichever scan built it (anonymous, sign-in,
        # helper app): the CSS is stored wherever the saved copy itself is
        # stored, by the same code. The cache lives as long as this fetcher,
        # which is one crawl.
        self._sheet_cache = SheetCache(address_rule=address_rule)
        if max_rendered_html_chars is not None and max_rendered_html_chars <= 0:
            raise ValueError("max_rendered_html_chars must be positive when configured")
        self._max_rendered_html_chars = max_rendered_html_chars
        self._pw: Playwright | None = None
        self._browser: Browser | None = None

    async def __aenter__(self) -> Self:
        if self._shared_context is not None:
            return self
        from playwright.async_api import async_playwright

        self._pw = await async_playwright().start()
        self._browser = await launch_scan_browser(self._pw, headless=self._headless)
        if not self._headless:
            try:
                await self._open_window(self._browser)
            except BaseException:
                # The crawl never gets this fetcher, so nothing else closes it.
                await self.__aexit__(None, None, None)
                raise
        return self

    async def _open_window(self, browser: Browser) -> None:
        """Open the scan's one window, with a tab for each worker.

        Its tabs share one session, so pages share cookies and stored data
        for the whole scan. The developer chose that over a window per page
        (Shown) and a window per worker (Open but minimized), 2026-12-22: the
        reasons and the cost are in ``crawler.minimized_browser``. A scan
        with no window still gives each page a session of its own (``_fetch``).
        """
        context = await browser.new_context(
            user_agent=self._user_agent,
            service_workers="block",
            accept_downloads=False,
            http_credentials=self._http_credentials,
            # A minimized window has no viewport of its own: Playwright would
            # resize it, which shows it. Its tabs are sized one by one.
            **({"no_viewport": True} if self._minimized else {"viewport": self._viewport}),
        )
        if self._minimized:
            await prepare_minimized_context(context)
        else:
            await refuse_print_dialogs(context)
        # On for as long as the window is open. The browser turns this on and off
        # in every tab at once, and waits for each: Click-Through, which has a
        # rule of its own (``safety.exploration_guard``), waited in one tab until
        # a page stuck in another was given up, 10 minutes later (2026-12-25).
        await context.route("**/*", _let_through)

        async def open_tab() -> Page:
            page = await context.new_page()
            if self._minimized:
                await prepare_scan_tab(page, self._viewport)
                if self._minimizer is not None:
                    self._minimizer.add_scan_tab(page)
            if self._address_rule is not None:
                self._guards[page] = await guard_page(
                    page, self._address_rule, credentials=self._http_credentials
                )
            popups: list[Page] = []
            self._popups[page] = popups
            # Functions of our own: Playwright takes no built-in method.
            page.on("popup", lambda popup: popups.append(popup))
            if self._asking is not None:
                # A new tab opens in front, over the check a person is at.
                with contextlib.suppress(PlaywrightError):
                    await self._asking.bring_to_front()
            return page

        tabs = [await open_tab() for _ in range(max(self._tabs, 1))]
        self.tab_pool = TabPool(tuple(tabs), open_tab=open_tab)
        if self._minimized:
            cover = await open_cover_tab(context)
            self._minimizer = MinimizedWindows(lambda: context.pages)
            self._minimizer.watch(context, scan_pages=tabs, cover=cover)
            await self._minimizer.start()
        else:
            # The first tab gets the first page, so show that one.
            await tabs[0].bring_to_front()

    async def _tidy_tab(self, page: Page) -> None:
        """Ready one of this fetcher's own tabs for its next page."""
        popups = self._popups.get(page)
        if popups is None:
            return  # A sign-in scan's tab: its session closes popups itself.
        while popups:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(popups.pop().close(run_before_unload=False), CLOSE_LIMIT_S)
        if page.is_closed():
            self._popups.pop(page, None)
            self._guards.pop(page, None)

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._browser is not None:
            # Only this fetcher's own window; a sign-in session stops its own.
            if self._minimizer is not None:
                await self._minimizer.stop()
                self._minimizer = None
            await self._browser.close()
            self._browser = None
        if self._pw is not None:
            await self._pw.stop()
            self._pw = None

    @property
    def browser_closed(self) -> bool:
        """True once the browser this fetcher renders with has gone away,
        or the person closed its window: the scan has one window, and the
        browser can go on running without it.

        Every page after that fails at once, through no fault of the page,
        so the crawl stops rather than spend each waiting page's tries
        (``orchestrator._worker``). False before the browser starts and
        after this fetcher closes it itself. A sign-in scan that has lost
        its last tab is in the same position, whatever its browser does.
        """
        if self.tab_pool is not None and self.tab_pool.ran_out:
            return True
        if self._shared_context is not None:
            browser = self._shared_context.browser
        else:
            browser = self._browser
        return browser is not None and not browser.is_connected()

    async def _past_bot_check(
        self, page: Page, url: str, resp: Response, answers: list[Response]
    ) -> Response:
        """The page's answer once a bot check on it has gone, or the check's.

        A page that is no bot check returns at once, so this costs nothing
        elsewhere. A check that does not clear by itself is put to the person
        when the scan has a window (``audit.crawler.bot_check_pause``).
        """
        if not answers:
            answers.append(resp)
        if not _is_bot_check(resp, await _page_bytes(page)):
            return resp
        pause = self._bot_check_pause
        passes = pause.passes if pause is not None else 0

        def a_moment() -> Callable[[], bool]:
            # For the check to clear by itself. Not once the person chose to
            # skip bot checks: 15 seconds a page would add hours to a large
            # site that blocks every page, after they were told no page waits.
            in_time = _for_seconds(BOT_CHECK_WAIT_SECONDS)
            return lambda: in_time() and (pause is None or pause.asks)

        cleared = await self._page_after_check(page, url, answers, waiting=a_moment())
        if cleared is not None or pause is None:
            return cleared or resp
        async with pause.turn:
            if pause.passes != passes:
                # Passed in another tab while this one waited its turn: the
                # window's session is let in now, so ask the site again.
                resp = await self._load_again(page, url) or resp
                if not _is_bot_check(resp, await _page_bytes(page)):
                    return resp
                cleared = await self._page_after_check(page, url, answers, waiting=a_moment())
                if cleared is not None:
                    return cleared
            if not pause.asks:
                return resp
            if page.is_closed():
                raise FetchError("The browser tab closed at a bot check.")
            service = bot_check_service(
                resp.status, await _page_bytes(page), header=bot_check_from_headers(resp.headers)
            )
            with pause.ask(page.url, service):
                async with self._on_screen(page):
                    cleared = await self._page_after_check(
                        page, url, answers, waiting=lambda: pause.asks
                    )
            if cleared is None:
                return resp
            pause.passed()
            return cleared

    async def _page_after_check(
        self, page: Page, url: str, answers: list[Response], *, waiting: Callable[[], bool]
    ) -> Response | None:
        """The answer for ``url`` once the bot check in its tab has gone.

        None when ``waiting`` turned false first. The tab is in front of a
        person, who can open another address in it. That is not the check
        passed: until 2026-12-24 whatever they opened was saved as this page.
        So a tab that ends up at another address loads ``url`` again, and if
        the check is still there the wait goes on. A site that sends the page
        on after its check costs one more load, and shows the same page.
        """
        while True:
            cleared = await _bot_check_cleared(page, answers, waiting=waiting)
            if cleared is None or _same_page(page.url, url):
                return cleared
            with contextlib.suppress(PlaywrightError):
                again = await self._load_again(page, url)
                if again is not None and not _is_bot_check(again, await _page_bytes(page)):
                    return again

    async def _load_again(self, page: Page, url: str) -> Response | None:
        """Load ``url`` in a tab that may be at it already, or anywhere else."""
        answer = await page.goto(url, timeout=self._nav_timeout_ms, wait_until="load")
        # None for an address that differs from the tab's only after its "#".
        return answer or await page.reload(timeout=self._nav_timeout_ms, wait_until="load")

    @contextlib.asynccontextmanager
    async def _on_screen(self, page: Page) -> AsyncIterator[None]:
        """``page`` in front of its window, on screen, for the block.

        A tab another worker's checks open meanwhile takes the front, and
        when it closes Chromium fronts the tab that opened it, so ``page`` is
        put back in front then: the person may be in the middle of the check.
        """
        minimizer = self._minimizer
        tasks: set[asyncio.Task[None]] = set()
        self._asking = page

        async def front() -> None:
            # Not once the check is over: it would raise a minimized window.
            if self._asking is page:
                with contextlib.suppress(Exception):
                    await page.bring_to_front()

        def front_again(_closed: Page) -> None:
            task = asyncio.create_task(front())
            tasks.add(task)
            task.add_done_callback(tasks.discard)

        def opened(other: Page) -> None:
            other.on("close", front_again)

        page.context.on("page", opened)
        try:
            if minimizer is not None:
                await minimizer.show(page)
            else:
                await front()
            yield
        except asyncio.CancelledError:
            # The scan is being stopped: its browser is about to close.
            minimizer = None
            raise
        finally:
            self._asking = None
            page.context.remove_listener("page", opened)
            # Before any check reads the page: a minimized window does not
            # draw its front tab.
            if minimizer is not None:
                await minimizer.hide_again()

    async def fetch(self, url: str, *, pace: Pace | None = None) -> FetchResult:
        """Render ``url`` with chromium and return the settled HTML.

        Raises :class:`FetchError` on navigation failure or timeout, when the
        page stops answering (``audit.crawler.stuck_page``), and for an address
        that the scan may not open (``may_open``).

        A sign-in page in a tab holding a copied session is not believed until
        the other tabs show it too: the page is loaded again in each, before
        any check runs on it, and if one shows the real page the scan falls
        back to that tab alone (``audit.crawler.tab_pool``). ``pace`` is
        awaited before each of these extra loads, because the caller's turn
        of the request limit covers one load.
        """
        if not self._may_open(url):
            raise FetchError("the scan may not open this address")
        asked: dict[Page, bool] = {}  # What each tab showed (``TabPool.settles``).
        while True:
            with contextlib.suppress(_AskAnotherTabError):
                return await self._fetch(url, asked, pace)

    async def _fetch(self, url: str, asked: dict[Page, bool], pace: Pace | None) -> FetchResult:
        if self._browser is None and self._shared_context is None:
            raise RuntimeError("JsFetcher used outside its async context")
        ctx: BrowserContext | None = None
        owns_context = False
        if self._shared_context is not None:
            ctx = self._shared_context
        elif self.tab_pool is None:
            browser = self._browser
            if browser is None:  # Defensive narrowing for static type checking.
                raise RuntimeError("JsFetcher browser is unavailable")
            ctx = await browser.new_context(
                user_agent=self._user_agent,
                viewport=self._viewport,
                service_workers="block",
                accept_downloads=False,
                http_credentials=self._http_credentials,
            )
            owns_context = True
        page: Page | None = None
        guard: PageGuard | None = None
        pool = self.tab_pool
        in_doubt = True  # The tab, until the visit says that it is fine.
        try:
            if pool is not None:
                page = await pool.acquire(asked)
                if asked and pace is not None:
                    # With the tab in hand, so the load starts when its turn comes.
                    await pace(url)
                guard = self._guards.get(page)
                if guard is not None:
                    guard.refused = None  # The last page's.
            else:
                if ctx is not None:
                    page = await ctx.new_page()
                else:  # Defensive narrowing for static type checking.
                    raise RuntimeError("JsFetcher has no browser context")
                if self._address_rule is not None:
                    guard = await guard_page(
                        page, self._address_rule, credentials=self._http_credentials
                    )
            # Watched from here: the waits above are not the page's doing.
            visit = self._visit(page, guard, url, asked, pace)
            pause = self._bot_check_pause
            try:
                fetched, in_doubt = await visit_while_it_answers(
                    page, visit, for_a_person=lambda: pause is not None and pause.waiting
                )
            except PageGivenUpError as given_up:
                if pool is not None and not pool.opens_new_tabs:
                    # Each try could cost the scan one more signed-in tab.
                    given_up.try_again = False
                raise
            return fetched
        finally:
            # A shared authenticated context belongs to the companion, which
            # wipes it only when the scan reaches a terminal state.  Close the
            # per-page tab, never the session itself.  A public scan with no
            # window keeps the "new context per fetch" isolation guarantee.
            if pool is not None:
                if page is not None:
                    await self._tidy_tab(page)
                    await pool.release(page, in_doubt=in_doubt)
            elif owns_context and ctx is not None:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(ctx.close(), CLOSE_LIMIT_S)
            elif page is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(page.close(), CLOSE_LIMIT_S)

    async def _visit(
        self,
        page: Page,
        guard: PageGuard | None,
        url: str,
        asked: dict[Page, bool],
        pace: Pace | None = None,
    ) -> FetchResult:
        """Load ``url`` in ``page`` and run every check on it.

        Most of this waits for the page without a limit of its own, so it is
        run only under ``visit_while_it_answers``.
        """
        pool = self.tab_pool
        alfa_checks = AlfaPageChecks() if self._alfa_worker is not None else None
        alfa_handed_over = False
        try:
            # The site's answers for the page itself, in order: see
            # ``_empty_error_answer``.
            answers: list[Response] = []
            main_frame = page.main_frame

            def note_answer(response: Response) -> None:
                request = response.request
                if request.is_navigation_request() and request.frame == main_frame:
                    answers.append(response)

            page.on("response", note_answer)
            try:
                resp = await open_page(page, url, timeout_ms=self._nav_timeout_ms)
                if resp is None:  # Never invent a 200.
                    raise FetchError("Browser navigation returned no document response.")
                # While the answers are still noted: a bot check that clears
                # loads the real page with an answer of its own.
                resp = await self._past_bot_check(page, url, resp, answers)
            except Exception as exc:
                empty = _empty_error_answer(exc, answers, url)
                if pool is not None and asked and not pool.settles(page, asked, sign_in=False):
                    if not await opens_pages(page):
                        # It would take the next tab with it too, and so every tab.
                        raise PageGivenUpError("The page did not let go of its tab.") from exc
                    raise _AskAnotherTabError from exc
                if empty is not None:
                    return empty
                if self._private_context:
                    raise FetchError("Protected browser navigation failed.") from exc
                if guard is not None and guard.refused:
                    raise FetchError(f"{url}: {guard.refused}") from exc
                raise FetchError(f"{url}: {exc}") from exc
            finally:
                page.remove_listener("response", note_answer)
            # networkidle can reasonably time out on pages with live connections;
            # we still want the rendered HTML in that case.
            with contextlib.suppress(Exception):
                await page.wait_for_load_state("networkidle", timeout=self._idle_timeout_ms)
            # Then for the frameworks to finish filling the page in.
            await settle_dom(page)
            if self._max_rendered_html_chars is not None:
                # Transfer only a scalar bound check to Python before asking
                # Playwright to serialize the full DOM. This prevents an
                # unexpectedly enormous authenticated document becoming a
                # retained FetchResult/evidence candidate in the companion.
                rendered_chars = await page.evaluate(
                    "() => document.documentElement ? document.documentElement.outerHTML.length : 0"
                )
                if (
                    not isinstance(rendered_chars, int)
                    or rendered_chars > self._max_rendered_html_chars
                ):
                    raise RenderedPageTooLargeError(
                        "Rendered page exceeded the configured extraction limit."
                    )
            html = await page.content()
            if pool is not None and pool.copied_session:
                # Before any check runs, so nothing is measured or kept from
                # a page that only a stale copy of the session would show.
                # Which tabs showed the page decides, never whether the scan
                # has fallen back since: a copy can still be loading its page
                # at that moment. Until 2026-12-23 that page went unchecked,
                # and a sign-in page there was saved as the site's page.
                on_sign_in = looks_like_authentication_page(
                    page.url, html.encode("utf-8", errors="replace")
                )
                if on_sign_in or (asked and not 200 <= resp.status < 300):
                    # A server's error (5xx) can have a password field too, and
                    # is an error all the same: the tab may be signed in.
                    if not pool.settles(page, asked, sign_in=on_sign_in and resp.status < 500):
                        raise _AskAnotherTabError
                elif any(asked.values()):
                    # This tab shows the real page where others showed a
                    # sign-in page: they were signed out.
                    await pool.fall_back(page)
            status = resp.status
            headers = resp.headers
            # The CSS of the document just serialized, read before any probe
            # touches the page. Never fatal (``capture_styles`` returns None
            # on any failure), like the screenshot pass below.
            styles: StyleSnapshot | None = None
            frames: tuple[SavedFrame, ...] = ()
            if 200 <= status < 300 and "text/html" in headers.get("content-type", "text/html"):
                styles = await self._snapshot_styles(page)
                # The frames' documents, at the same moment as the page's, so
                # the inspector can show them as the scan saw them. In a
                # sign-in scan too (the developer's decision, 2026-12-01):
                # the inspector opens a desktop sign-in report like any
                # other, and without the frames it could not show what they
                # held. A frame there can hold another service's signed-in
                # content; it is kept on this computer like the page itself,
                # and the one "do not store rendered pages" choice leaves
                # out both (orchestrator._record_page keeps frames only with
                # the page's saved copy). The hosted protected companion
                # keeps no page code at all, so this changes nothing there.
                frames = await capture_frames(page)
            # ``Response.url`` omits the fragment because fragments are not
            # sent over HTTP. ``Page.url`` retains React/Vue hash-router
            # routes such as ``#/projects`` and also reflects client-side
            # redirects, so it is the rendered document identity we need.
            final_url = page.url
            if not self._may_check(final_url):
                # Before the checks, which would press keys there. Nothing of the page is
                # kept. The caller decides what this means for the scan.
                return FetchResult(
                    url=final_url,
                    status_code=status,
                    content_type=headers.get("content-type", "text/html"),
                    body=b"",
                    retry_after=None,
                )
            # Run axe against the fully-rendered DOM. We do this *before*
            # closing the context so the page is still live; the analyzer
            # injects axe.min.js and calls `axe.run` over the document.
            # On any axe failure the analyzer logs + returns []; one bad
            # page must never tank a 1000-page crawl.
            axe_violations: list[AxeViolation] = []
            # None: this fetch had no axe to run. False: axe was asked and
            # failed (logged with the reason), so the page is not counted as
            # checked and nothing compares page states with an empty result.
            axe_checked: bool | None = None
            if (
                self._axe_analyzer is not None
                and 200 <= status < 300
                and "text/html" in headers.get("content-type", "text/html")
            ):
                with live_progress.check("axe"):
                    # "Needs review" results too (axe's incomplete), stored
                    # as cant_tell and shown as Not sure: dropping them hid
                    # every element axe could not decide on.
                    try:
                        axe_violations = await self._axe_analyzer.run(
                            page,
                            level=self._axe_level,
                            version=self._wcag_version,
                            include_incomplete=True,
                        )
                        axe_checked = True
                    except AxeError as exc:
                        axe_checked = False
                        check_log.not_run(
                            "axe",
                            scope="page",
                            url=None if self._private_context else final_url,
                            protected=self._private_context,
                            reason=str(exc),
                        )
            # Alfa's snapshot of the loaded page, right after axe and on the
            # same quiet page, so both engines judge one page state. Only the
            # snapshot holds the tab; the rules run in the background.
            if alfa_checks is not None and self._alfa_worker is not None:
                if 200 <= status < 300 and "text/html" in headers.get("content-type", "text/html"):
                    try:
                        with live_progress.check("alfa"):
                            alfa_checks.load = await self._alfa_worker.submit(
                                page, level=self._axe_level, version=self._wcag_version
                            )
                    except AlfaError as exc:
                        alfa_checks.load_error = str(exc)
                else:
                    # Not a page the checks run on; the orchestrator logs why
                    # (``_not_checked_reason``) for every check at once.
                    alfa_checks = None
            # Page code check, right after axe and on the same quiet page.
            # It only reads, and never raises (each rule is isolated).
            markup_findings: list[MarkupFinding] = []
            markup_check_ran = False
            if (
                self._markup_probe is not None
                and 200 <= status < 300
                and "text/html" in headers.get("content-type", "text/html")
            ):
                with live_progress.check("markup"):
                    markup_findings = await self._markup_probe.run(page)
                markup_check_ran = True
            # The next two checks move through the page as a person with a
            # keyboard does, and a page can start a video because of that. So
            # the motion check, which comes after them, has to know which ones
            # were already playing: those started by themselves.
            playing = None
            if (
                self._visual_probe is not None
                and 200 <= status < 300
                and "text/html" in headers.get("content-type", "text/html")
            ):
                playing = await self._visual_probe.what_plays(page)
            # Keyboard probe (SC 2.1.2) runs *after* axe because it
            # presses keys and alters focus, axe needs a quiet DOM.
            # Same gating as axe (success page, HTML content). Probe
            # itself never raises (it catches internally).
            keyboard_traps: list[KeyboardTrap] = []
            # The next checks use the page: they press keys, move the focus, scroll and
            # click. So each of them can be why the page asks for something, also later.
            # With none of them on, the page is left alone, and may go on by itself.
            uses_the_page = any(
                probe is not None
                for probe in (
                    self._keyboard_probe,
                    self._focus_probe,
                    self._visual_probe,
                    self._interaction_probe,
                    self._responsive_probe,
                )
            )
            if uses_the_page and _not_checked_reason(status, headers) is None:
                mark_operated(page)
            # Neither the keyboard nor the focus check can find anything on a page
            # where Tab has nowhere to stop.
            focusable = (
                self._keyboard_probe is not None or self._focus_probe is not None
            ) and await page_has_focusable(page)
            if (
                self._keyboard_probe is not None
                and focusable
                and 200 <= status < 300
                and "text/html" in headers.get("content-type", "text/html")
            ):
                with live_progress.check("keyboard"):
                    keyboard_traps = await self._keyboard_probe.run(page)
            # Focus probe runs before the viewport-mutating responsive probe.
            focus = FocusResult(
                findings=[], checked=self._focus_probe is not None and not focusable
            )
            if (
                self._focus_probe is not None
                and focusable
                and 200 <= status < 300
                and "text/html" in headers.get("content-type", "text/html")
            ):
                with live_progress.check("focus"):
                    focus = await self._focus_probe.run(page)

            # Visual (VLM) probe, screenshots, so also before the responsive
            # probe mutates the viewport.
            visual = VisualResult(findings=[], motion_checked=False, reading_order_checked=False)
            if (
                self._visual_probe is not None
                and 200 <= status < 300
                and "text/html" in headers.get("content-type", "text/html")
            ):
                with live_progress.check("visual"):
                    visual = await self._visual_probe.run(page, playing)

            if self._capture_screenshots:
                # A sign-in scan's tab may have had such a page before this one.
                self._no_screenshots.discard(page)

            # Interaction probe, clicks controls and re-runs axe on each
            # state a click reveals. Given the load-state violations as a
            # baseline so anything already reported is never reported
            # again, however many revealed states it survives into.
            # Held per fetch, not on the probe: the probe is shared by every
            # concurrent worker, so a count stored on it is raced.
            interaction = InteractionResult()
            interaction_evaluated = False
            # The page's other checks, for the states that Click-Through opens.
            state_checks = StateChecks(
                markup=self._markup_probe,
                visual=self._visual_probe,
                keyboard=self._keyboard_probe,
                focus=self._focus_probe,
                responsive=self._responsive_probe,
                forms=self._form_error_probe,
                photograph=self._capture_element if self._capture_screenshots else None,
                private=self._private_context,
                clean=self._clean_states,
            )
            for found in (keyboard_traps, focus.findings, markup_findings, visual.findings):
                state_checks.already_reported(found)
            search_result = None
            if (
                self._interaction_probe is not None
                and 200 <= status < 300
                and "text/html" in headers.get("content-type", "text/html")
            ):
                with live_progress.check("interaction"):
                    interaction = await self._interaction_probe.run(
                        page,
                        baseline=axe_violations,
                        # The probe photographs a revealed element while its
                        # state is still open; the pass below runs after the
                        # sweep has closed everything it opened. Passing the
                        # capture function per call keeps the shared probe
                        # free of crawler details and of per-page state.
                        capture_screenshot=(
                            self._capture_element if self._capture_screenshots else None
                        ),
                        capture_styles=self._snapshot_styles,
                        alfa_checks=alfa_checks,
                        use_axe=axe_checked is not False,
                        state_checks=state_checks,
                    )
                interaction_evaluated = interaction.evaluated

            responsive_findings: list[ResponsiveFinding] = []
            responsive_check_ran = False

            async def load_again(check: str = "interaction") -> bool:
                return await self._load_for_checks(page, url, final_url, pace, check)

            if (
                self._responsive_probe is not None
                and 200 <= status < 300
                and "text/html" in headers.get("content-type", "text/html")
                # Click-Through leaves menus and panels open, and this check
                # judges the page as it opens.
                and (not interaction.states or await load_again("responsive"))
            ):
                responsive_check_ran = True
                with live_progress.check("responsive"):
                    # Photographed inside the probe, while each failure holds:
                    # the pass below runs after the page is restored, when
                    # the element shows whole.
                    responsive_findings = await self._responsive_probe.run(
                        page,
                        shot=(
                            (lambda p, sel: self._capture_element(p, sel, center=True))
                            if self._capture_screenshots
                            else None
                        ),
                    )

            # Per-finding element screenshots, captured LAST, after every
            # probe has produced its findings but before the context closes
            # (the page is still live). One bad selector or a screenshot
            # failure must never break the crawl, so the whole loop is
            # wrapped: on any error we log and ship whatever we captured.
            # Seeded with the probe's, which were taken in the states that
            # revealed them. The loop below cannot retake these and must not
            # overwrite them.
            screenshots: dict[str, bytes] = dict(interaction.screenshots)
            for finding in responsive_findings:
                if finding.screenshot:
                    screenshots[finding.target_hash] = finding.screenshot
            if self._capture_screenshots:
                try:
                    all_findings: list[Any] = [
                        *axe_violations,
                        *keyboard_traps,
                        *focus.findings,
                        *markup_findings,
                        *visual.findings,
                        *responsive_findings,
                        # Revealed findings whose element outlived the sweep --
                        # content appended to the page rather than shown in a
                        # dialog. Skipped by the `th in screenshots` guard when
                        # the probe already photographed them.
                        *interaction.findings,
                    ]
                    wanted: dict[str, str] = {}
                    for finding in all_findings:
                        # Every browser finding exposes these two evidence
                        # attributes directly. AxeViolation intentionally does
                        # not implement the probe-specific to_repo_kwargs()
                        # adapter, so using that method here caused the first
                        # axe result to abort screenshot capture for the page.
                        selector = finding.target_selector
                        th = finding.target_hash
                        if th in screenshots:
                            continue
                        if selector in ("", "body", "html", "(unknown)", "(none)"):
                            continue
                        wanted.setdefault(th, selector)
                    # As many as the cap leaves room for, in the order found.
                    # One that gives no picture leaves its place to the next.
                    while wanted and len(screenshots) < MAX_SHOTS_PER_PAGE:
                        room = MAX_SHOTS_PER_PAGE - len(screenshots)
                        batch = {th: wanted.pop(th) for th in list(wanted)[:room]}
                        pictures = await self._capture_elements(page, list(batch.values()))
                        for th, selector in batch.items():
                            if selector in pictures:
                                screenshots[th] = pictures[selector]
                    if alfa_checks is not None:
                        # The page states Click-Through saved, so an
                        # occurrence found after a click is photographed in
                        # its state. Axe's own copy of a state wins over the
                        # copy kept for Alfa, as when the states are saved.
                        saved_states = {
                            capture.state_key: capture
                            for capture in (
                                *interaction.tentative_captures,
                                *interaction.captures,
                            )
                        }
                        # Alfa's cell on the progress page reads "Checking"
                        # for this step: the wait for the page's Alfa checks
                        # and the pictures of their occurrences. Its snapshot
                        # of the loaded page had already marked it done, so
                        # for the minutes a page's checks queue behind other
                        # pages' on what was one Alfa process, and the half minute
                        # its pictures take, no cell read "Checking" and the
                        # row looked finished but for the document check,
                        # which starts only once the page is saved (report
                        # 96, 2026-11-30: 2-3 minutes a page).
                        with live_progress.check("alfa"):
                            await self._capture_alfa(page, alfa_checks, screenshots, saved_states)
                    if len(screenshots) >= MAX_SHOTS_PER_PAGE:
                        # Says why later occurrences on this page have no
                        # picture: the cap, not a failure.
                        log.info(
                            "screenshots.limit_reached",
                            limit=MAX_SHOTS_PER_PAGE,
                            **(
                                {"protected_context": True}
                                if self._private_context
                                else {"url": final_url}
                            ),
                        )
                except Exception as exc:
                    if self._private_context:
                        log.warning("screenshot.capture_failed", protected_context=True)
                    else:
                        log.warning("screenshot.capture_failed", url=final_url, error=str(exc))

            if (
                self._search_explorer is not None
                and self._search_explorer.entry_url in {normalize(url), normalize(final_url)}
                and 200 <= status < 300
            ):
                search_result = await self._search_explorer.run(
                    page,
                    baseline=(*axe_violations, *(item.violation for item in interaction.findings)),
                    alfa_checks=alfa_checks,
                    use_axe=axe_checked is not False,
                )

            form_findings: tuple[FormFinding, ...] = ()
            form_screenshots: dict[str, tuple[bytes | None, bytes | None]] = {}
            form_check_ran = False
            form_outcomes: dict[str, int] = {}
            # Runs in a sign-in scan too since 2026-11-16, when the scan asked
            # for it (the developer's decision: the sign-in form offers every
            # setting the public form does). Until then this refused any
            # signed-in browser, because a press there acts as the person
            # signed in; the form now says so beside the choice, and it is
            # off by default in a sign-in scan.
            if (
                self._form_error_probe is not None
                and 200 <= status < 300
                and "text/html" in headers.get("content-type", "text/html")
                and self._may_open_again(page)
            ):
                # The form, outlined, before and after its submit press, when
                # the scan keeps screenshots; centred, so the picture has the
                # form's surroundings.
                with live_progress.check("forms"):
                    form_results = await self._form_error_probe.run(
                        page,
                        capture=(
                            (
                                lambda p, selector: self._capture_element(
                                    p, selector, center=True, stay=True
                                )
                            )
                            if self._capture_screenshots
                            else None
                        ),
                    )
                form_check_ran = True
                for r in form_results:
                    form_outcomes[r.outcome] = form_outcomes.get(r.outcome, 0) + 1
                failed = [r for r in form_results if r.outcome == "fail"]
                form_findings = tuple(FormFinding.from_result(r) for r in failed)
                form_screenshots = {
                    finding.target_hash: (r.before_png, r.after_png)
                    for finding, r in zip(form_findings, failed, strict=True)
                    if r.before_png or r.after_png
                }

            # LAST of all: it loads the page again for each state it opens.
            if state_checks.wants_revisits and self._interaction_probe is not None:
                state_checks.already_reported(responsive_findings)
                state_checks.already_reported(form_findings)
                if not await state_checks.revisit(page, self._interaction_probe, load_again):
                    interaction = dataclasses.replace(
                        interaction,
                        limits=tuple(sorted({*interaction.limits, STATE_CHECKS_LIMIT})),
                    )
                for outcome, count in state_checks.form_outcomes.items():
                    form_outcomes[outcome] = form_outcomes.get(outcome, 0) + count

            fetched = FetchResult(
                url=final_url,
                status_code=status,
                content_type=headers.get("content-type", "text/html"),
                body=html.encode("utf-8", errors="replace"),
                retry_after=parse_retry_after(headers.get("retry-after")),
                bot_check_header=bot_check_from_headers(headers),
                axe_violations=tuple(axe_violations),
                axe_checked=axe_checked,
                keyboard_traps=tuple(keyboard_traps),
                responsive_findings=tuple(responsive_findings),
                responsive_check_ran=responsive_check_ran,
                state_findings=tuple(state_checks.findings),
                focus_findings=tuple(focus.findings),
                focus_check_ran=focus.checked,
                markup_findings=tuple(markup_findings),
                markup_check_ran=markup_check_ran,
                visual_findings=tuple(visual.findings),
                motion_check_ran=visual.motion_checked,
                reading_order_check_ran=visual.reading_order_checked,
                interaction_findings=interaction.findings,
                interaction_states=interaction.states,
                interaction_captures=interaction.captures,
                interaction_tentative_captures=interaction.tentative_captures,
                interaction_evaluated=interaction_evaluated,
                interaction_controls=interaction.controls_discovered,
                interaction_clicks_attempted=interaction.clicks_attempted,
                interaction_clicks_succeeded=interaction.clicks_succeeded,
                interaction_controls_operated=interaction.controls_operated,
                interaction_blocked_controls=interaction.blocked_controls,
                interaction_limits=interaction.limits,
                interaction_dialogs_opened=interaction.dialogs_opened,
                interaction_dialogs_stuck=interaction.dialogs_stuck,
                interaction_detail=interaction.detail,
                interaction_stopped_by=interaction.stopped_by,
                discovered_urls=tuple(
                    sorted(set(interaction.urls) | set(search_result.urls if search_result else ()))
                ),
                revealed_links=interaction.revealed_links,
                search_result=search_result,
                screenshots=screenshots,
                styles=styles,
                frames=frames,
                form_findings=form_findings,
                form_screenshots=form_screenshots,
                form_check_ran=form_check_ran,
                form_outcomes=form_outcomes,
                alfa_checks=alfa_checks,
            )
            alfa_handed_over = True
            return fetched
        finally:
            # A fetch that failed after Alfa snapshots were taken returns no
            # result to await them, so stop them here rather than leave them
            # running for a page that will not be saved.
            if alfa_checks is not None and not alfa_handed_over:
                alfa_checks.cancel()

    async def _capture_alfa(
        self,
        page: Page,
        checks: AlfaPageChecks,
        screenshots: dict[str, bytes],
        saved_states: Mapping[str, StateCapture] | None = None,
    ) -> None:
        """Photograph Alfa's occurrences, as the pass above does axe's.

        Alfa checks in the background, so this waits (up to
        ``ALFA_SHOT_WAIT_S``, which costs the scan nothing: the page is
        saved only after these checks finish) for this page's checks, then
        outlines each
        occurrence's element, found by the XPath Alfa reports. Like axe's,
        an element no longer shown (inside a menu the sweep closed again)
        gets no picture.
        """
        tasks = checks.tasks()
        if not tasks:
            return
        done, pending = await asyncio.wait(tasks, timeout=ALFA_SHOT_WAIT_S)
        if pending:
            log.info(
                "alfa.screenshots_partial",
                waited_s=ALFA_SHOT_WAIT_S,
                checks_not_finished=len(pending),
                **({"protected_context": True} if self._private_context else {"url": page.url}),
            )
        # What the loaded page itself showed. An occurrence found only in a
        # page state a click opened is photographed in that state's saved
        # copy (``_capture_in_saved_state``): by now the sweep has closed
        # the menu or dialog again, and a screenshot of the loaded page
        # showed a closed menu with no outline (5 of 6 sampled, 2026-11-24).
        # Without a saved copy it is photographed on the loaded page only if
        # its element is really in view.
        at_load: set[str] = set()
        load = checks.load
        if load is not None and load in done and not load.cancelled() and not load.exception():
            at_load = {finding.target_hash for finding in load.result().findings}
        state_of = {state.task: state.state_key for state in checks.states}
        found = [
            (task, finding)
            for task in tasks
            if task in done and not task.cancelled() and task.exception() is None
            for finding in task.result().findings
        ]
        # Definite failures first, then "a person must decide", each round
        # on the loaded page and then in saved states: the page's screenshot
        # cap is shared, and hundreds of Focus Visible leads used it up
        # before a link with no name got its picture (2026-11-25).
        for failures in (True, False):
            in_states: dict[str, list[tuple[str, str, bool]]] = {}
            for task, finding in found:
                if (finding.outcome == "failed") is not failures:
                    continue
                if len(screenshots) >= MAX_SHOTS_PER_PAGE:
                    return
                if finding.target_hash in screenshots:
                    continue
                path = alfa_xpath(finding.target_hint)
                if path is None:
                    continue
                after_click = task is not load and finding.target_hash not in at_load
                state_key = state_of.get(task, "")
                focus = finding.rule_id in FOCUS_SCREENSHOT_RULES
                if after_click and saved_states and state_key in saved_states:
                    in_states.setdefault(state_key, []).append((finding.target_hash, path, focus))
                    continue
                png = await self._capture_element(
                    page, f"xpath={path}", center=True, must_be_seen=after_click, focus=focus
                )
                if png:
                    screenshots[finding.target_hash] = png
            for state_key, targets in in_states.items():
                if len(screenshots) >= MAX_SHOTS_PER_PAGE:
                    return
                await self._capture_in_saved_state(
                    page, (saved_states or {})[state_key], targets, screenshots
                )

    async def _load_for_checks(
        self, page: Page, url: str, landed: str, pace: Pace | None, check: str
    ) -> bool:
        """Load the page anew after Click-Through used it, for the checks after it.

        ``url`` is what the scan opened first, and ``landed`` where that led. The
        same address is opened again, because the one a page gives itself may not
        load. False, and logged, when the site does not show the same page now: it
        failed, asks for a sign-in, or shows a bot check. ``check`` is the one that
        needs it, for the log.
        """
        reason = "The page did not load again after Click-Through."
        try:
            if pace is not None:
                await pace(url)  # Each load takes its turn of the request limit.
            answer = await open_page(page, url, timeout_ms=self._nav_timeout_ms)
            with contextlib.suppress(Exception):
                await page.wait_for_load_state("networkidle", timeout=self._idle_timeout_ms)
            await settle_dom(page)
            mark_operated(page)
            if (
                answer is not None
                and 200 <= answer.status < 300
                and _same_page(page.url, landed)
                and _route(page.url) == _route(landed)
                and not _is_bot_check(answer, await _page_bytes(page))
            ):
                return True
            reason = "The site showed another page when it was loaded again after Click-Through."
        except Exception as exc:
            reason = check_log.failure(
                "Loading the page again after Click-Through", exc, protected=self._private_context
            )
        check_log.not_run(
            check,
            scope="page",
            url=None if self._private_context else landed,
            protected=self._private_context,
            reason=reason,
        )
        return False

    def _may_open_again(self, page: Page) -> bool:
        """Whether the form check may open the page's address again. Logged if not.

        The scan opened an address that it may open. But the page can have put a token
        into its own address since, as in "#/form?token=...".
        """
        if self._may_open(page.url):
            return True
        check_log.not_run(
            "forms",
            scope="page",
            protected=self._private_context,
            reason=(
                "The page's address now has a part that can be a secret, so the scan did "
                "not open the page again, which this check does before it presses anything."
            ),
        )
        return False

    async def _capture_in_saved_state(
        self,
        page: Page,
        capture: StateCapture,
        targets: list[tuple[str, str, bool]],
        screenshots: dict[str, bytes],
    ) -> None:
        """Photograph ``targets`` (target hash, XPath, with focus) in a saved page state.

        Opens a scratch tab and serves it the state's saved copy at the
        page's own address, so the page's relative addresses load from the
        site as they did. It is the copy the Inspector shows for the state,
        prepared the same way: scripts blocked (a ``script-src 'none'``
        policy, so a script cannot change the copy or act on the site), the
        saved CSS in place of the page's stylesheets, and the copy's own
        security policy tag removed so the saved CSS applies. Other frames
        are not loaded. A target not visible in the copy gets no screenshot
        (``must_be_seen``), as on the loaded page.
        """
        scratch: Page | None = None
        try:
            document = _saved_state_document(
                gzip.decompress(capture.html).decode("utf-8", errors="replace"), capture.styles
            )
            scratch = await page.context.new_page()
            # What this copy asks for came up when Axcess clicked.
            mark_operated(scratch)
            if page.viewport_size:
                await scratch.set_viewport_size(page.viewport_size)
            main = scratch.main_frame
            served = False

            async def serve(route: Any) -> None:
                nonlocal served
                request = route.request
                if request.is_navigation_request():
                    if request.frame == main and not served:
                        served = True
                        await route.fulfill(
                            status=200,
                            content_type="text/html; charset=utf-8",
                            body=document,
                            headers={"Content-Security-Policy": "script-src 'none'"},
                        )
                    else:
                        await route.abort()
                    return
                # Stylesheets, images and fonts as the page loads them; a
                # guard the context still has decides as usual.
                await route.fallback()

            await scratch.route("**/*", serve)
            with contextlib.suppress(Exception):
                await scratch.goto(page.url, wait_until="load", timeout=15_000)
            for target_hash, path, focus in targets:
                if len(screenshots) >= MAX_SHOTS_PER_PAGE:
                    return
                png = await self._capture_element(
                    scratch, f"xpath={path}", center=True, must_be_seen=True, focus=focus
                )
                if png:
                    screenshots[target_hash] = png
        except Exception as exc:
            log.info(
                "alfa.state_screenshots_failed",
                error_type=type(exc).__name__,
                **({"protected_context": True} if self._private_context else {"url": page.url}),
            )
        finally:
            if scratch is not None:
                with contextlib.suppress(Exception):
                    await scratch.close()

    async def _snapshot_styles(self, page: Page) -> StyleSnapshot | None:
        """The live page's CSS and fingerprint, sharing this crawl's sheet cache."""
        snapshot = await capture_styles(page, self._sheet_cache)
        if snapshot is None and not self._private_context:
            log.info("styles.not_saved", url=page.url)
        return snapshot

    async def _screenshot(self, page: Page, **options: Any) -> bytes:
        """A screenshot of ``page``, unless the last one had no answer in time.

        It waits for every frame, so a frame whose script never ends holds each
        one for Playwright's full 30 seconds, and then there is no picture: 11
        minutes for a page with 23 occurrences. So after the first such wait no
        other is tried on that page. The 30 seconds stay: a page that works can
        need long on a busy computer.
        """
        if page in self._no_screenshots:
            raise BrowserTimeout("The page's last screenshot had no answer in time.")
        try:
            return await page.screenshot(**PICTURE_OPTIONS, **options)
        except BrowserTimeout:
            self._no_screenshots.add(page)
            log.info(
                "screenshots.no_answer",
                **({"protected_context": True} if self._private_context else {"url": page.url}),
            )
            raise

    async def _capture_elements(self, page: Page, selectors: list[str]) -> dict[str, bytes]:
        """Pictures of many elements, each as ``_capture_element`` would take it.

        A screenshot takes about as long for one element as for the whole
        view, and one for each element took up to half of a page's time in the
        browser. So the elements that show in one view as they would alone
        (``_SHARED_VIEW_JS``) are cut out of one screenshot. Every element
        without a picture after that is taken alone: one the script does not
        find or measure, and all that still wait when a view or its
        screenshot fails.
        """
        pictures: dict[str, bytes] = {}
        waiting = list(dict.fromkeys(selectors))
        view = page.viewport_size or _DEFAULT_VIEWPORT
        mark_operated(page)  # It scrolls, and a page can ask for something then.
        with contextlib.suppress(Exception):
            while waiting:
                places = await page.evaluate(
                    _SHARED_VIEW_JS, {"selectors": waiting, "pad": _PICTURE_PAD_PX}
                )
                shown = {s: place for s, place in zip(waiting, places, strict=True) if place}
                if not shown:
                    break
                with Image.open(io.BytesIO(await self._screenshot(page))) as image:
                    if image.size != (view["width"], view["height"]):
                        break  # Not one image pixel for each page pixel.
                    for selector, place in shown.items():
                        png = _cut_out(image, place, view)
                        if png:
                            pictures[selector] = png
                waiting = [selector for selector in waiting if selector not in shown]
        for selector in dict.fromkeys(selectors):
            if selector not in pictures:
                png = await self._capture_element(page, selector, center=True)
                if png:
                    pictures[selector] = png
        return pictures

    async def _capture_element(
        self,
        page: Page,
        selector: str,
        *,
        center: bool = False,
        stay: bool = False,
        must_be_seen: bool = False,
        focus: bool = False,
    ) -> bytes | None:
        """Screenshot the element at ``selector`` with its location outlined.

        Returns contextual PNG bytes with the element's rendered content
        outlined, or ``None`` if the element is missing, off-screen, too
        small, or anything goes wrong. The whole body is defensive, an
        invalid CSS selector, a detached node, or a screenshot timeout
        returns ``None`` rather than raising, so one bad finding never breaks
        the page's capture pass.

        ``center`` scrolls the element to the middle of the viewport first,
        so the capture has context on every side even when the element sat
        at a viewport edge. One too tall for that shows from its beginning
        (``_BRING_JS``). The interaction probe does not ask for it: it
        photographs revealed states, and a scroll there could close a menu
        that dismisses itself on scroll.

        ``stay``, with ``center``, does not go back to the beginning of an
        element larger than the viewport when the page stands further on in
        it. The form check asks for it: after its press the page stands at the
        button, or at the error it went to, and the picture has to show that.

        ``must_be_seen`` photographs the element only when it is the topmost
        thing at its own centre (``_ON_TOP_JS``). An element inside a menu
        that is closed again keeps a box but is clipped or covered; its
        screenshot would show the page with no outline, which misleads more
        than no screenshot does.

        ``focus`` takes the picture with keyboard focus on the element, for
        Focus Visible (``FOCUS_SCREENSHOT_RULES``): the reviewer decides
        whether a focus indicator shows, which a picture without focus
        cannot answer. A key press first (Shift, which does nothing on its
        own) tells the browser the keyboard is in use, so the site's
        ``:focus-visible`` styles apply as they would for a keyboard user;
        Click-Through's mouse clicks had told it otherwise. Focus is removed
        again afterwards. An element that does not take focus gets no
        picture, so a picture never shows an unfocused element as focused.
        The outline sits further out (``_FOCUS_MARKER_GAP_PX``) so it does
        not cover the focus ring.
        """
        try:
            loc = page.locator(selector).first
            if await loc.count() == 0:
                return None
            box = await loc.bounding_box()
            if box is None or box["width"] < 2 or box["height"] < 2:
                return None
            # Keep enough nearby page context for the marker to be useful.
            # Annotation happens on the PNG, never in the audited page DOM.
            vp = page.viewport_size or _DEFAULT_VIEWPORT
            mark_operated(page)  # As in ``_capture_elements``.
            with contextlib.suppress(Exception):
                if center:
                    await loc.evaluate(_BRING_JS, stay)
                else:
                    await loc.scroll_into_view_if_needed(timeout=1500)
            box = await loc.bounding_box()
            if box is None:
                return None
            if must_be_seen and not await loc.evaluate(_ON_TOP_JS):
                return None
            if focus:
                await press_key(page, "Shift")
                await loc.focus(timeout=1500)
                if not await loc.evaluate("el => el === document.activeElement"):
                    return None
                # A focus ring may fade in; give it a moment, then measure
                # again, since focus can change the element's size.
                await page.wait_for_timeout(150)
                box = await loc.bounding_box()
                if box is None:
                    return None
            mark: Any = None
            if not focus:
                # The control itself is what a focus ring surrounds, so a
                # focused picture outlines the element's own box.
                with contextlib.suppress(Exception):
                    mark = await loc.evaluate(_CONTENT_BOX_JS)
            if not mark:
                mark = box
            clip = _clip_around(box, vp)
            if clip is None:
                return None
            png = await self._screenshot(page, clip=clip)
            return _draw_issue_outline(
                png,
                left=mark["x"] - clip["x"],
                top=mark["y"] - clip["y"],
                width=mark["width"],
                height=mark["height"],
                gap=_FOCUS_MARKER_GAP_PX if focus else _MARKER_GAP_PX,
            )
        except Exception:
            return None
        finally:
            if focus:
                with contextlib.suppress(Exception):
                    await page.evaluate(
                        "() => document.activeElement && document.activeElement.blur()"
                    )


_CSP_META = re.compile(r"<meta\b[^>]*http-equiv\s*=\s*[\"']?content-security-policy[^>]*>", re.I)
_STYLE_BLOCK = re.compile(r"<style\b[^>]*>[\s\S]*?</style>", re.I)
_LINK_TAG = re.compile(r"<link\b[^>]*>", re.I)
_REL = re.compile(r"\brel\s*=\s*(\"([^\"]*)\"|'([^']*)'|([^\s>]+))", re.I)


def _saved_state_document(html: str, styles: StyleSnapshot | None) -> str:
    """A saved page state, ready to render as the Inspector renders it.

    Mirrors the Inspector's ``prepareDocument`` (routes/Inspector.tsx) for
    the parts a tab at the page's own address needs: without the copy's
    security policy tag, and, when the scan saved the state's CSS, with that
    CSS in place of the page's stylesheets and style blocks, last in
    ``<head>`` where the page's own CSS ended.
    """
    html = _CSP_META.sub("", html)
    if styles is None or not styles.sheets:
        return html

    def keep_link(match: re.Match[str]) -> str:
        rel = _REL.search(match.group(0))
        value = (rel.group(2) or rel.group(3) or rel.group(4) or "") if rel else ""
        return "" if "stylesheet" in value.lower().split() else match.group(0)

    html = _STYLE_BLOCK.sub("", _LINK_TAG.sub(keep_link, html))
    css = concatenate([(sheet.css, sheet.media) for sheet in styles.sheets])
    tag = "<style data-axcess-saved-styles>" + css.replace("</style", "<\\/style") + "</style>"
    close = re.search(r"</head>", html, re.I)
    if close:
        return html[: close.start()] + tag + html[close.start() :]
    body = re.search(r"<body\b", html, re.I)
    if body:
        return html[: body.start()] + tag + html[body.start() :]
    return tag + html


def _not_checked_reason(status: int, headers: dict[str, str]) -> str | None:
    """Why the page checks did not run on a fetched page, or ``None`` if they could.

    Every browser check runs only on a successful HTML page. This is the one
    place that says so in words, for the log and the report.
    """
    content_type = headers.get("content-type", "text/html")
    if not 200 <= status < 300:
        return f"The page answered with HTTP status {status}, not a success (200-299)."
    if "text/html" not in content_type:
        return f"The page is not HTML (its content type is {content_type[:80]})."
    return None
