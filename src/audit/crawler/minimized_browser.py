"""Keep a scan's visible browser minimized: "Open but minimized" (New scan).

A scan's browser can be hidden (headless, the default), shown, or open but
minimized. The third keeps a real, visible Chromium (a site that treats a
headless browser differently sees an ordinary one, and a sign-in scan keeps
the very browser the person signed in to, with no handoff to a second one)
while staying out of the person's way. Both kinds of scan use this module:
the public scan's page fetcher (``crawler.js_fetcher``) and the sign-in
session (``protected.session``).

Ported from Regan Maharjan's "Keep the sign-in browser hidden for the whole
login scan" (commit 21bc0e59, 2026-09-17), which did this for sign-in scans
until the headless handoff replaced it (PR #21, 2026-09-22). His
measurements, on macOS, are why each part exists:

* Minimizing once is not enough. Playwright resizes the real window on every
  viewport change, and Chromium answers a resize of a minimized window by
  showing it. So a context kept minimized has no default viewport
  (``no_viewport``): the viewport is emulated, each scan tab is sized
  explicitly (:func:`prepare_scan_tab`), and the window is left alone.
  Measured again on Linux (Wayland, Chromium 145, 2026-12-14): with a default
  viewport the first resize or navigation put the window back; without one it
  stayed minimized through both and through a new tab.
* Chromium stops drawing the front tab of a minimized window, and on macOS a
  screenshot of that tab never returned. An inert cover tab
  (:func:`open_cover_tab`) sits in front and the scan tabs work behind it.
  On Linux the screenshot returned either way.
* A new tab raises a minimized window on macOS, so while scanning a page's
  request for one is refused in the page (:data:`MINIMIZED_PAGE_SCRIPT`), and
  where it was headed is still reported to Click-Through's guard
  (``report_refused_popup``) so pages reachable only that way are not lost.
  ``print()`` and file choosers are refused too.
* Something not yet met can still raise the window, so :class:`MinimizedWindows`
  re-reads every window's state twice a second and when a tab opens or
  closes, and minimizes it again. A window that will not minimize is moved
  off screen instead (it does not move on Wayland, which lets no program
  place its windows), and one that cannot be managed is left alone after a
  few seconds.

A window has to be on screen before it can be minimized: asked to open one
already minimized (``Target.createTarget`` with ``windowState``), Chromium
opened it normally, on Wayland and on X11 (measured 2026-12-14). So the only
way not to flash is not to open windows during the scan. A sign-in scan has
one window, made before it is minimized. A public scan gave each page a new
browser context, and a visible Chromium shows each context as a window: 11
windows for 11 pages, each on screen for 0.2 to 4.2 seconds (measured from
outside, through the window manager, 2026-12-14). :class:`ReusedWindows` now
opens one window for each worker ("Pages at once") as the scan starts, and
minimizes each one itself the moment it exists, so the windows show once,
together, and are reused for every page: 8 windows for the same 11 pages,
each on screen for 0.8 to 1.4 seconds at the start and none after (measured
the same way). Each page still starts with nothing left by the one before
(the developer's choice over one window shared by every page, 2026-12-14):
it gets a new tab, and the window's cookies, permissions and stored site
data are cleared after each page. Checked with a real page that stores
cookies, local and session storage, IndexedDB and cache storage: each load
in the reused window found none of them. Clearing an origin also cleared
what a frame of that origin stored inside another site's page.

On macOS those windows showed twice. Fronting a tab puts its minimized window
back on screen, and the first pass of the watch fronted every cover tab, just
after each window was minimized. A cover that is its window's only tab is in
front already, so :meth:`MinimizedWindows.watch` takes it as fronted. Measured
with 8 windows on GitHub's Mac, five times each way (2026-12-25): shown twice
and away after 16 seconds before, once and away after 7 seconds with this.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from audit.analyzer.interaction.safety import report_refused_popup
from audit.crawler.stuck_page import CLOSE_LIMIT_S
from audit.logging import get_logger

if TYPE_CHECKING:
    from playwright.async_api import Browser, BrowserContext, CDPSession, Page, ViewportSize

log = get_logger(__name__)

__all__ = [
    "MINIMIZED_PAGE_SCRIPT",
    "MinimizedWindows",
    "open_cover_tab",
    "prepare_minimized_context",
    "prepare_scan_tab",
]

# A tab the scanned site opens for itself was never evidence: a sign-in
# scan's route guard closes it on arrival, and Click-Through closes the ones
# it causes. Closing it is too late for the window, though. On macOS Chromium
# raises a minimized window the moment a tab is created in it, so every such
# click put the browser back in front of the person. While the window is kept
# minimized, the request is refused where it starts instead, and only the
# request for a *new* tab: ``window.open(url, "_self")``, a named frame, and
# every ordinary navigation go through untouched, because a site that
# redirects that way has to keep working. Where a refused tab was headed is
# reported through a binding, as its first request used to be, because a
# button that opens a tab leaves no href for the crawler to find (see
# ``report_refused_popup``). Playwright starts Chromium with popup blocking
# off, so a tab opened without a gesture was learned from before and still is.
#
# The ways in are wider than ``window.open``. A script can build an anchor it
# never attaches and call ``click()`` on it, call ``form.submit()`` (which
# fires no event), or put the link inside a shadow root, where ``event.target``
# names the host. Each is covered below. What is not: a closed shadow root,
# and a synthetic event dispatched at a detached node. ``MinimizedWindows``
# minimizes the window again for those; they cost a flash, not the scan.
#
# Native dialogs get the same treatment. ``print()`` blocks its tab on a
# preview nobody can see: a click that reached it never returned. A file
# chooser is refused in the page rather than left to Playwright to intercept,
# because an intercepted chooser stays pending, and measured on macOS one in
# six of those put the minimized window back on screen when the tab navigated.
#
# Regan Maharjan's script (commit 21bc0e59), unchanged.
MINIMIZED_PAGE_SCRIPT = """
(() => {
  try {
    Object.defineProperty(window, "print", {
      configurable: false,
      get: () => () => undefined,
      set: () => {},
    });
  } catch (_) {}

  const report = (url) => {
    try {
      const send = window.__axcessPopupRefused;
      if (url && typeof send === "function") send(new URL(String(url), document.baseURI).href);
    } catch (_) {}
  };

  // A target that names a browsing context which already exists is a
  // navigation inside the page: this window, an ancestor, or any frame under
  // the same top. A cross-origin frame hides its own name, but the element
  // that embeds it is readable from its parent.
  const namesExistingContext = (name) => {
    const search = (win, depth) => {
      if (depth > 8) return false;
      try { if (win.name === name) return true; } catch (_) {}
      try {
        for (const el of win.document.querySelectorAll("iframe[name], frame[name], object[name]")) {
          if (el.getAttribute("name") === name) return true;
        }
      } catch (_) {}
      try {
        for (let i = 0; i < win.frames.length; i++) {
          if (search(win.frames[i], depth + 1)) return true;
        }
      } catch (_) {}
      return false;
    };
    let top = window;
    try { top = window.top || window; } catch (_) {}
    return search(top, 0);
  };
  const opensNewContext = (target) => {
    const name = String(target === undefined || target === null ? "" : target).trim();
    if (/^_(self|top|parent)$/i.test(name)) return false;
    if (!name || /^_blank$/i.test(name)) return true;
    return !namesExistingContext(name);
  };
  const baseTarget = () => {
    const base = document.querySelector("base[target]");
    return base ? base.getAttribute("target") : "";
  };

  // What the caller gets instead of a window. ``null`` is what a popup
  // blocker returns, but code written against a browser that allows popups
  // goes straight to ``w.focus()`` or ``w.location = url`` and would throw
  // half way through its handler, leaving the page in a state a public scan
  // never sees.
  const inertWindow = () => {
    let closed = false;
    const location = {
      get href() { return "about:blank"; },
      set href(value) { report(value); },
      assign: report,
      replace: report,
      reload() {},
      toString: () => "about:blank",
    };
    return {
      get closed() { return closed; },
      close() { closed = true; },
      focus() {}, blur() {}, print() {}, postMessage() {},
      addEventListener() {}, removeEventListener() {},
      dispatchEvent: () => false,
      document: document.implementation.createHTMLDocument(""),
      get location() { return location; },
      set location(value) { report(value); },
      opener: window,
      name: "",
      length: 0,
    };
  };
  const nativeOpen = window.open;
  const open = function (url, target) {
    // No target, or an empty one, means a new tab.
    if (!opensNewContext(target)) return nativeOpen.apply(window, arguments);
    report(url);
    return inertWindow();
  };
  try {
    // An accessor, not a read-only value: strict-mode code that assigns its
    // own wrapper to window.open must not throw.
    Object.defineProperty(window, "open", { configurable: false, get: () => open, set: () => {} });
  } catch (_) {
    try { window.open = open; } catch (_) {}
  }

  const isElement = (node) => !!node && node.nodeType === 1;
  const isFileInput = (node) =>
    isElement(node) && node.localName === "input" &&
    String(node.getAttribute("type") || "").toLowerCase() === "file";
  const isLink = (node) =>
    isElement(node) && (node.localName === "a" || node.localName === "area") &&
    (node.hasAttribute("href") || node.hasAttributeNS("http://www.w3.org/1999/xlink", "href"));
  const hrefOf = (node) =>
    node.getAttribute("href") || node.getAttributeNS("http://www.w3.org/1999/xlink", "href");
  const isNewTabLink = (node) =>
    isLink(node) && opensNewContext(node.getAttribute("target") || baseTarget() || "_self");
  const formTarget = (form, submitter) =>
    (submitter && submitter.getAttribute && submitter.getAttribute("formtarget")) ||
    form.getAttribute("target") || baseTarget() || "_self";

  try {
    const showPicker = HTMLInputElement.prototype.showPicker;
    if (typeof showPicker === "function") {
      HTMLInputElement.prototype.showPicker = function () {
        if (!isFileInput(this)) return showPicker.call(this);
      };
    }
  } catch (_) {}
  for (const name of ["showOpenFilePicker", "showSaveFilePicker", "showDirectoryPicker"]) {
    try {
      if (typeof window[name] === "function") {
        window[name] = () => Promise.reject(new DOMException("Aborted", "AbortError"));
      }
    } catch (_) {}
  }
  try {
    // An element the page never attached has no path to this document, so
    // the listeners below never hear its click. Anchors navigate detached.
    const click = HTMLElement.prototype.click;
    HTMLElement.prototype.click = function () {
      if (isFileInput(this)) return;
      if (isNewTabLink(this)) { report(hrefOf(this)); return; }
      return click.apply(this, arguments);
    };
  } catch (_) {}
  try {
    // form.submit() fires no submit event.
    const submit = HTMLFormElement.prototype.submit;
    HTMLFormElement.prototype.submit = function () {
      if (opensNewContext(formTarget(this, null))) return;
      return submit.apply(this, arguments);
    };
  } catch (_) {}

  const onClick = (event) => {
    // composedPath sees into open shadow roots; event.target stops at the host.
    const path = typeof event.composedPath === "function" ? event.composedPath() : [event.target];
    // Reached by a direct click, a label, or a script calling input.click().
    if (isFileInput(path[0])) { event.preventDefault(); return; }
    const link = path.find(isLink);
    if (!link) return;
    const newWindowGesture = event.button === 1 || event.ctrlKey || event.metaKey || event.shiftKey;
    if (newWindowGesture || isNewTabLink(link)) {
      event.preventDefault();
      report(hrefOf(link));
    }
  };
  window.addEventListener("click", onClick, true);
  window.addEventListener("auxclick", onClick, true);
  window.addEventListener("submit", (event) => {
    const form = event.target;
    if (!isElement(form) || form.localName !== "form") return;
    if (opensNewContext(formTarget(form, event.submitter))) event.preventDefault();
  }, true);
})();
"""

# The tab left in front of a minimized window. It never navigates anywhere.
# A person who opens the window from the Dock or taskbar reads this, so it
# says what is happening, that the window goes away again, and how not to
# stop the scan. Plain language (docs/plain-language.md).
_COVER_PAGE_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Axcess is scanning in this window</title>
<style>
  body { font: 18px/1.5 system-ui, sans-serif; margin: 0; padding: 3rem; color: #1a1a1a; }
  main { max-width: 38rem; }
  h1 { font-size: 1.6rem; margin: 0 0 1rem; }
</style>
</head>
<body>
<main>
<h1>Axcess is scanning in this window</h1>
<p>Axcess is checking pages in this window, behind this tab. You can see
its progress in Axcess.</p>
<p>You chose to keep this window minimized while Axcess scans, so Axcess
minimizes it again if you open it.</p>
<p><strong>Leave this window open. Closing it, or quitting Chromium,
interrupts the scan.</strong></p>
</main>
</body>
</html>
"""
_HIDE_RECHECK_SECONDS = 0.5
# Consecutive passes that fail to minimize the windows before they are left alone.
_HIDE_GIVE_UP_AFTER = 10
# Once given up on, the windows' state is still read, this many passes apart.
_GAVE_UP_LOOK_EVERY = 10
# How many more passes :meth:`MinimizedWindows.start` waits for the OS to
# finish animating.
_HIDE_SETTLE_PASSES = 4
# A minimize ignored this many times running is not an animation in the way.
_PARK_AFTER_IGNORED_MINIMIZES = 6
# How far off any display the fallback moves a window that will not minimize.
# A new window's own minimize: how often it is asked, and how far apart.
_MINIMIZE_NOW_TRIES = 10
_MINIMIZE_NOW_PAUSE_SECONDS = 0.1
_OFFSCREEN_EDGE = -10_000

_REFUSED_POPUP_BINDING = "__axcessPopupRefused"


def _ignore_file_chooser(_chooser: object) -> None:
    """Leave a file chooser unanswered; nothing is ever uploaded by a scan."""


def _on_refused_popup(source: dict[str, Any], url: object) -> None:
    """Hand a refused popup's destination to whoever is exploring that tab."""

    page = source.get("page")
    if page is not None and isinstance(url, str):
        report_refused_popup(page, url)


async def prepare_minimized_context(context: BrowserContext) -> None:
    """Refuse new tabs, ``print()`` and file choosers in every later document.

    Call before the context's scan tabs load anything. The context itself
    must have been made with ``no_viewport=True``.
    """

    await context.expose_binding(_REFUSED_POPUP_BINDING, _on_refused_popup)
    await context.add_init_script(MINIMIZED_PAGE_SCRIPT)


async def prepare_scan_tab(page: Page, viewport: ViewportSize) -> None:
    """Size a scan tab explicitly, since its context has no default viewport.

    The scan's standard viewport, so findings do not vary with the size of
    the window. Should a file chooser open despite the page script, a
    listener makes Playwright hold it rather than let Chromium put a native
    dialog on screen.
    """

    await page.set_viewport_size(viewport)
    page.on("filechooser", _ignore_file_chooser)


async def open_cover_tab(context: BrowserContext) -> Page:
    """Put an inert tab in front of a window that is about to be minimized.

    Chromium stops drawing the front tab of a minimized window, and a
    screenshot of that tab never returns: measured on macOS, every capture
    timed out, while the same capture of a tab behind the front one took
    40 ms. So no scan tab may be in front. A new tab opens in front, so open
    this after the context's scan tabs.
    """

    cover = await context.new_page()
    await cover.set_content(_COVER_PAGE_HTML)
    return cover


class MinimizedWindows:
    """Keep every window of a scan's browser minimized until :meth:`stop`.

    ``pages`` lists every open tab of the browser, in every context. Each
    context that holds scan tabs is registered with :meth:`watch`, with its
    cover tab. The sign-in scan has one context, made before the scan; a
    public scan registers one for each of its windows (:class:`ReusedWindows`).
    """

    def __init__(self, pages: Callable[[], Iterable[Page]]) -> None:
        self._pages = pages
        self._covers: dict[BrowserContext, Page] = {}
        self._fronted: set[Page] = set()
        self._scan_pages: set[Page] = set()
        self._minimized = False
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._recheck = asyncio.Event()
        # A tab opened or closed since the last pass: which tab is in front,
        # and which windows exist, both have to be looked at again.
        self._tabs_changed = False
        self._failures = 0
        self._cdp: Any | None = None
        self._cdp_anchor: Page | None = None
        self._window_pages: dict[int, list[Page]] = {}
        self._minimize_ignored: dict[int, int] = {}
        # Windows the off-screen fallback moved, and where the OS let each go.
        self._parked: dict[int, dict[str, Any]] = {}

    @property
    def minimized(self) -> bool:
        """Whether every window was minimized when last checked."""

        return self._minimized

    def watch(self, context: BrowserContext, *, scan_pages: Iterable[Page], cover: Page) -> None:
        """Keep ``context``'s windows minimized, with ``cover`` in front."""

        self._covers[context] = cover
        if context.pages == [cover]:
            # A window's only tab is its front tab. Fronting it again would
            # change nothing but put the window back on screen (macOS).
            self._fronted.add(cover)
        self._scan_pages.update(scan_pages)
        context.on("page", self._on_page)
        context.on("close", self._forget_context)
        for page in context.pages:
            page.on("close", self._on_page_closed)
        self._changed()

    async def minimize_now(self, cdp: CDPSession) -> bool:
        """Minimize the window of the tab ``cdp`` is attached to, at once.

        For a window just opened: the watch loop's pass asks every tab for
        its window, one after another, and a new window stayed on screen for
        up to 4 seconds waiting for it while other pages loaded (measured,
        2026-12-14). The OS ignores a minimize while the window is still
        appearing, so this asks again for a moment. The watch loop still
        checks the window after.
        """

        try:
            reply = await cdp.send("Browser.getWindowForTarget")
            window_id = reply.get("windowId")
            if not isinstance(window_id, int):
                return False
            for _ in range(_MINIMIZE_NOW_TRIES):
                if await self._minimize_window(cdp, window_id):
                    return True
                await asyncio.sleep(_MINIMIZE_NOW_PAUSE_SECONDS)
        except Exception:
            log.info("browser.minimize_now_failed")
        return False

    def add_scan_tab(self, page: Page) -> None:
        """A scan tab opened in a context already watched."""

        self._scan_pages.add(page)

    def release(self, context: BrowserContext) -> None:
        """Stop watching ``context``. Call before closing it.

        Otherwise its cover tab, closing first, looks closed by accident
        beside a scan tab still open, and is opened again in a context that
        is closing, whose close then never returned (measured, 2026-12-14).
        """

        cover = self._covers.pop(context, None)
        if cover is not None:
            self._fronted.discard(cover)
        self._scan_pages.difference_update(context.pages)
        self._changed()

    async def start(self) -> bool:
        """Minimize every window now, and keep them minimized from then on.

        Returns whether every window is minimized now. The OS ignores a
        minimize while it is still animating, as a window leaves fullscreen,
        measured at one or two passes; waiting that out here means the
        answer is the true one.
        """

        async with self._lock:
            self._failures = 0
            self._minimized = await self._hide_windows()
            for _ in range(_HIDE_SETTLE_PASSES):
                if self._minimized or self._parked or not self._window_pages:
                    break
                await asyncio.sleep(_HIDE_RECHECK_SECONDS)
                self._minimized = await self._hide_windows()
        if self._task is None:
            self._task = asyncio.create_task(self._keep_minimized())
        return self._minimized

    async def stop(self) -> None:
        """Stop minimizing. The browser is about to close."""

        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        await self._drop_cdp()

    def _changed(self) -> None:
        self._tabs_changed = True
        self._failures = 0
        self._recheck.set()

    def _on_page(self, page: Page) -> None:
        """A tab appeared: the window may be on screen again."""

        page.on("close", self._on_page_closed)
        self._changed()

    def _on_page_closed(self, page: Page) -> None:
        # Chromium then fronts another tab: perhaps a scan tab, in front of a
        # window that is minimized.
        self._scan_pages.discard(page)
        self._fronted.discard(page)
        self._changed()

    def _forget_context(self, context: BrowserContext) -> None:
        cover = self._covers.pop(context, None)
        if cover is not None:
            self._fronted.discard(cover)
        self._changed()

    async def _keep_minimized(self) -> None:
        """Minimize the browser again whenever something puts it back on screen.

        Minimizing once was not enough. A scan runs for minutes against a
        site nobody here has read: a tab that slips past the page script, a
        native dialog, or a Chromium behaviour not yet met can each raise the
        window again, and the person was left looking at it for the rest of
        the scan. So the windows' state is re-read twice a second, and at
        once when a tab opens or closes.

        It does not fight for ever. On a computer where nothing works, asking
        twice a second would move and resize a window the person is trying
        to place themselves; after a few seconds of failure the windows are
        left alone until a tab opens or closes.
        """

        idle_passes = 0
        while True:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._recheck.wait(), _HIDE_RECHECK_SECONDS)
            self._recheck.clear()
            async with self._lock:
                if not self._live_pages():
                    # A public scan between pages has no window: nothing to
                    # minimize, and nothing failed.
                    self._failures = 0
                    self._tabs_changed = False
                    continue
                gave_up = self._failures >= _HIDE_GIVE_UP_AFTER
                if gave_up and not self._tabs_changed:
                    # Still worth a look now and then: the person may have
                    # minimized it themselves.
                    idle_passes += 1
                    if idle_passes % _GAVE_UP_LOOK_EVERY:
                        continue
                try:
                    if not self._tabs_changed and await self._windows_settled():
                        self._failures = 0
                        continue
                    if gave_up:
                        continue
                    log.info(
                        "browser.minimized_again",
                        reason="tab_changed" if self._tabs_changed else "window_restored",
                    )
                    self._minimized = await self._hide_windows()
                    settled = await self._windows_settled()
                except Exception:
                    await self._drop_cdp()
                    self._minimized = False
                    settled = False
                self._failures = 0 if settled else self._failures + 1
                if self._failures == _HIDE_GIVE_UP_AFTER:
                    log.warning("browser.minimize_gave_up")

    async def _hide_windows(self) -> bool:
        """Front each cover tab, then minimize every window of the browser.

        Returns whether every window is minimized, which is the only state
        known to leave nothing on screen.
        """

        try:
            await self._front_covers()
            self._tabs_changed = False
            cdp = await self._cdp_session()
            windows = await self._windows(refresh=True)
            covers = set(self._covers.values())
            # No window to ask about is not the same as nothing on screen.
            minimized = bool(windows)
            for window_id, pages in windows.items():
                covered = any(page in covers for page in pages)
                holds_scan_tab = any(page in self._scan_pages for page in pages)
                if holds_scan_tab and not covered:
                    # A scan tab in a window of its own (an SSO popup window
                    # kept for its sessionStorage, a tab the person dragged
                    # out) would be the front tab of a minimized window, where
                    # its screenshots hang. A new tab cannot be aimed at a
                    # window, so this one is moved aside instead: still drawn.
                    await self._park_window(cdp, window_id)
                    minimized = False
                else:
                    minimized = await self._minimize_window(cdp, window_id) and minimized
            return minimized
        except Exception:
            await self._drop_cdp()
            return False

    async def _front_covers(self) -> None:
        """Put each context's cover tab in front, opening it again if closed.

        Fronting a tab raises a minimized window, so only a cover whose
        window can have changed since it was last fronted.
        """

        for context, cover in list(self._covers.items()):
            if self._covers.get(context) is not cover:
                # Released while an earlier cover was being fronted.
                continue
            if cover.is_closed():
                if not any(page in self._scan_pages for page in context.pages):
                    # The context is done with (a public scan's page finished).
                    self._covers.pop(context, None)
                    continue
                cover = await open_cover_tab(context)
                self._covers[context] = cover
                cover.on("close", self._on_page_closed)
            elif cover not in self._fronted:
                await cover.bring_to_front()
            self._fronted.add(cover)

    async def _minimize_window(self, cdp: Any, window_id: int) -> bool:
        state = (await self._window_bounds(cdp, window_id)).get("windowState")
        if state in {"fullscreen", "maximized"}:
            # Chromium refuses to minimize a fullscreen window outright, and
            # the OS is still animating for a moment after it leaves either
            # state. Step down now; the next pass minimizes.
            await cdp.send(
                "Browser.setWindowBounds",
                {"windowId": window_id, "bounds": {"windowState": "normal"}},
            )
            return False
        await cdp.send(
            "Browser.setWindowBounds",
            {"windowId": window_id, "bounds": {"windowState": "minimized"}},
        )
        if (await self._window_bounds(cdp, window_id)).get("windowState") == "minimized":
            self._minimize_ignored.pop(window_id, None)
            self._parked.pop(window_id, None)
            return True
        # Ignored while an animation plays is ordinary (on Linux the state
        # changed a few passes later); ignored every time is a Chromium build
        # that does not minimize at all.
        ignored = self._minimize_ignored.get(window_id, 0) + 1
        self._minimize_ignored[window_id] = ignored
        if ignored >= _PARK_AFTER_IGNORED_MINIMIZES:
            await self._park_window(cdp, window_id)
        return False

    async def _park_window(self, cdp: Any, window_id: int) -> None:
        """Move a window that cannot be minimized as far off screen as it goes.

        macOS keeps a strip of any titled window reachable (measured: 40 px),
        so a moved window is out of the way, not out of sight, and is never
        reported as minimized.
        """

        if window_id in self._parked:
            return
        await cdp.send(
            "Browser.setWindowBounds",
            {
                "windowId": window_id,
                "bounds": {
                    "windowState": "normal",
                    "left": _OFFSCREEN_EDGE,
                    "top": _OFFSCREEN_EDGE,
                    "width": 1280,
                    "height": 800,
                },
            },
        )
        after = await self._window_bounds(cdp, window_id)
        self._parked[window_id] = {key: after.get(key) for key in ("left", "top")}

    async def _windows_settled(self) -> bool:
        """Whether every window is still where minimizing left it.

        Also refreshes ``minimized``: minimized everywhere, or not.
        """

        cdp = await self._cdp_session()
        windows = await self._windows()
        settled = bool(windows)
        minimized = bool(windows)
        for window_id in windows:
            try:
                bounds = await self._window_bounds(cdp, window_id)
            except Exception:
                # The window is gone (its last tab closed, or the person
                # closed it). Look again next pass.
                self._tabs_changed = True
                return False
            if bounds.get("windowState") == "minimized":
                continue
            minimized = False
            parked = self._parked.get(window_id)
            if parked is None or any(bounds.get(k) != v for k, v in parked.items()):
                settled = False
        self._minimized = minimized and settled
        return settled

    @staticmethod
    async def _window_bounds(cdp: Any, window_id: int) -> dict[str, Any]:
        reply = await cdp.send("Browser.getWindowBounds", {"windowId": window_id})
        bounds = reply.get("bounds", {})
        return bounds if isinstance(bounds, dict) else {}

    def _live_pages(self) -> list[Page]:
        return [page for page in self._pages() if not page.is_closed()]

    async def _cdp_session(self) -> Any:
        """One DevTools session for window management, attached to a live tab.

        The ``Browser`` domain answers for every window, whichever tab the
        session is attached to.
        """

        if self._cdp is not None:
            return self._cdp
        covers = [cover for cover in self._covers.values() if not cover.is_closed()]
        anchor = next(iter(covers), None) or next(iter(self._live_pages()), None)
        if anchor is None:
            raise RuntimeError("The scan browser has no open tab.")
        self._cdp = await anchor.context.new_cdp_session(anchor)
        if anchor is not self._cdp_anchor:
            self._cdp_anchor = anchor
            anchor.on("close", self._forget_cdp)
        return self._cdp

    def _forget_cdp(self, _page: Page) -> None:
        self._cdp = None
        self._cdp_anchor = None

    async def _drop_cdp(self) -> None:
        """Detach a session that failed, so a retry does not pile up sessions."""

        session, self._cdp = self._cdp, None
        if session is not None:
            with contextlib.suppress(Exception):
                await session.detach()

    async def _windows(self, *, refresh: bool = False) -> dict[int, list[Page]]:
        """Every native window of the browser, with the tabs each one holds.

        Not only the scan's own: an identity provider may have opened one,
        and the person can drag a tab out of any of them.
        """

        if self._window_pages and not refresh:
            return self._window_pages
        found: dict[int, list[Page]] = {}
        for page in self._live_pages():
            session: Any | None = None
            # A tab can close between being listed and being asked.
            with contextlib.suppress(Exception):
                session = await page.context.new_cdp_session(page)
                window_id = (await session.send("Browser.getWindowForTarget")).get("windowId")
                if isinstance(window_id, int):
                    found.setdefault(window_id, []).append(page)
            if session is not None and session is not self._cdp:
                with contextlib.suppress(Exception):
                    await session.detach()
        self._window_pages = found
        # Forget windows that closed, so an id Chromium reuses starts afresh.
        for gone in set(self._parked) - set(found):
            self._parked.pop(gone, None)
        for gone in set(self._minimize_ignored) - set(found):
            self._minimize_ignored.pop(gone, None)
        return found


# Where a window's pages went, kept to clear what they stored. Bounded: a page
# that reaches more origins than this has its window replaced.
_MAX_ORIGINS_PER_WINDOW = 500


@dataclass(eq=False)
class _Window:
    context: BrowserContext
    context_id: str
    cover: Page
    cdp: CDPSession
    origins: set[str] = field(default_factory=set)
    # More origins than it tracks: it is replaced, not partly cleared.
    too_many_origins: bool = False


class ReusedWindows:
    """One minimized window per worker of a public scan, reused for every page.

    A public scan gave each page a new browser context, which a visible
    Chromium shows as a new window, so each page flashed on screen before it
    was minimized. Here a worker takes an idle window, or makes one the first
    time (a context with its cover tab, which is the window), and each page
    gets a new tab in it, opened behind the cover. After the page the tab is
    closed and the window's cookies, permissions and stored site data (local
    storage, IndexedDB, cache storage) are cleared, so the next page starts
    as a fresh context would: a new tab also starts with no sessionStorage
    and no history. What carries over is the browser's HTTP cache, which
    changes how fast a page loads, not what it shows. A window that cannot be
    cleared is closed, and the next page gets a new one.
    """

    def __init__(
        self,
        browser: Browser,
        minimizer: MinimizedWindows,
        *,
        viewport: ViewportSize,
        context_options: Mapping[str, Any],
    ) -> None:
        self._browser = browser
        self._minimizer = minimizer
        self._viewport = viewport
        self._context_options = dict(context_options)
        self._idle: list[_Window] = []
        self._busy: dict[Page, _Window] = {}
        self._browser_cdp: CDPSession | None = None

    async def open(self, count: int) -> None:
        """Open ``count`` windows together, one per worker, before any page.

        So any moment a window shows before it is minimized comes once, at
        the start of the scan, not each time another worker begins.
        """

        results = await asyncio.gather(
            *(self._open_window() for _ in range(max(count, 0))), return_exceptions=True
        )
        for result in results:
            if isinstance(result, _Window):
                self._idle.append(result)
            else:
                # The first page that needs a window opens it again.
                log.info("browser.minimized_window_not_opened", error=str(result))

    async def acquire(self) -> Page:
        """A new tab for one page, in an idle window or a new one."""

        window = self._idle.pop() if self._idle else await self._open_window()
        try:
            page = await self._new_tab(window)
        except Exception:
            await self._discard(window)
            raise
        self._busy[page] = window
        return page

    async def release(self, page: Page) -> None:
        """Close the page's tab and clear its window for the next page."""

        window = self._busy.pop(page, None)
        if window is None:
            return
        try:
            await asyncio.wait_for(page.close(run_before_unload=False), CLOSE_LIMIT_S)
            # A tab a check opened and left (its own copy of a saved state).
            for other in window.context.pages:
                if other is not window.cover:
                    await asyncio.wait_for(other.close(run_before_unload=False), CLOSE_LIMIT_S)
            if window.cover.is_closed():
                raise RuntimeError("The window's cover tab closed.")
            if window.too_many_origins:
                raise RuntimeError("The page reached more origins than are tracked.")
            for origin in window.origins:
                await window.cdp.send(
                    "Storage.clearDataForOrigin", {"origin": origin, "storageTypes": "all"}
                )
            window.origins.clear()
            await window.context.clear_cookies()
            await window.context.clear_permissions()
        except Exception:
            log.info("browser.minimized_window_replaced")
            await self._discard(window)
            return
        self._idle.append(window)

    async def _open_window(self) -> _Window:
        context = await self._browser.new_context(no_viewport=True, **self._context_options)
        try:
            await prepare_minimized_context(context)
            # The context's first tab is its window: the cover, so it is in
            # front, and the scan tabs open behind it.
            cover = await open_cover_tab(context)
            cdp = await context.new_cdp_session(cover)
            info = await cdp.send("Target.getTargetInfo")
            window = _Window(context, str(info["targetInfo"]["browserContextId"]), cover, cdp)
        except BaseException:
            with contextlib.suppress(Exception):
                await context.close()
            raise

        def remember(request: Any) -> None:
            with contextlib.suppress(ValueError):
                parts = urlsplit(request.url)
                if parts.scheme in {"http", "https"} and parts.netloc:
                    origin = f"{parts.scheme}://{parts.netloc}"
                    if origin in window.origins:
                        return
                    if len(window.origins) < _MAX_ORIGINS_PER_WINDOW:
                        window.origins.add(origin)
                    else:
                        window.too_many_origins = True

        context.on("request", remember)
        self._minimizer.watch(context, scan_pages=(), cover=cover)
        await self._minimizer.minimize_now(cdp)
        return window

    async def _new_tab(self, window: _Window) -> Page:
        """A tab opened behind the cover, which stays in front.

        Playwright's ``new_page`` brings the new tab to the front, where a
        minimized window stops drawing it; the DevTools command can open it
        in the background (``background``), in the same window.
        """

        if self._browser_cdp is None:
            self._browser_cdp = await self._browser.new_browser_cdp_session()
        async with window.context.expect_page() as opened:
            await self._browser_cdp.send(
                "Target.createTarget",
                {"url": "about:blank", "browserContextId": window.context_id, "background": True},
            )
        page = await opened.value
        await prepare_scan_tab(page, self._viewport)
        self._minimizer.add_scan_tab(page)
        return page

    async def _discard(self, window: _Window) -> None:
        self._minimizer.release(window.context)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(window.context.close(), CLOSE_LIMIT_S)
