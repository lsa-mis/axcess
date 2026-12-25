"""The tabs a scan's workers share, in the one window its browser has.

Every scan with a window works this way: a sign-in scan, and since
2026-12-22 a public scan that is Shown or Open but minimized. One tab per
worker, all in one browser session. The first part is about the sign-in, the
last about lost tabs.

A sign-in scan reuses tabs that already hold the session, one per worker. A
site that keeps its sign-in in ``sessionStorage`` keeps it per tab, so
every tab after the first starts from a copy of the first tab's storage
(``audit.protected.handoff``). A copy can stop working: a site that issues
a new token on every refresh can sign out the tabs whose copy is now stale,
and their pages then load as the sign-in page.

So a sign-in page is believed only when every tab in use shows it. The
fetcher loads the page in one tab after another. If one shows the real page,
the tabs before it were signed out: ``fall_back`` closes every other tab and
the rest of the scan runs in that one alone, as sign-in scans of these sites
did before. If every tab shows a sign-in page, the page really is one (or
the whole sign-in has ended), no copy was at fault, and nothing changes.

Only a page that loaded well proves that a tab is signed in. An error answer,
or a load that fails, says nothing about that: the next tab is asked, and the
tab with the error once more after the others.

Which tabs showed a page decides this, not whether the scan has fallen back.
A worker can still be loading a page in a copy when another one makes the
scan fall back, and that copy may be signed out as well. So the sign-in page
of a tab no longer in use is never kept: the page is loaded once more in the
tab the scan goes on in.

The first tab is no exception, even when it is the one the auditor signed in
with. All tabs start with the same token, and the one that refreshes first
goes on working, whichever it is. Nor would asking one more tab be enough:
when three of four are signed out, it is likely one of them, and agrees. The
price is a load in every tab for a page that really is a sign-in page.

One gap is left. A real page with a password field of its own, such as
"Change password", looks like a sign-in page in a tab that works too. Until
the signed-out tabs are found out, the page can be kept as one of them
shows it: as the sign-in form.

A tab can also be lost: its page or a frame in it crashed, or it runs a script
that never ends (``audit.crawler.stuck_page``), and it opens nothing any more.
In a public scan a new tab takes its place (``open_tab``), so one bad page, or a
tab the person closed, does not cost the scan a worker. In a sign-in scan none
can: on a site that keeps its sign-in per tab it
would show the sign-in page. So a tab in doubt, such as one whose page failed,
is tried before it is lent again, and before that page is loaded in yet
another tab: a page costs the scan one tab at most. A lost tab is closed, and
the scan goes on with the ones that are left. Until 2026-12-23 it was lent for
page after page, each of which failed in it. Without the last tab no page can
be opened, so the scan ends as it does when its browser closes: the pages
still waiting are not reported as pages that could not be loaded. When the
person closes every tab they have closed the window, and the scan ends too: it
is not opened again. The browser itself can go on running without one, so its
own connection does not tell. A tab that Axcess closed because of its page
(``stuck_page.was_given_up``) is not the person's doing: with one worker there
is one tab, and one page that crashed it ended the whole scan (2026-12-24).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING

from playwright.async_api import TimeoutError as BrowserTimeout

from audit.crawler.stuck_page import CLOSE_LIMIT_S, was_given_up
from audit.logging import get_logger

if TYPE_CHECKING:
    from playwright.async_api import Page

log = get_logger(__name__)

# How long a tab gets to show that it still opens pages: as long as a page
# gets to load.
_TRY_LIMIT_MS = 30_000


class NoTabLeftError(Exception):
    """Every tab was lost or closed, so no page can be opened."""


class TabPool:
    """Lend tabs to workers; on request, shrink to one tab for good."""

    def __init__(
        self,
        pages: tuple[Page, ...],
        *,
        copied_session: bool = False,
        open_tab: Callable[[], Awaitable[Page]] | None = None,
    ) -> None:
        if not pages:
            raise ValueError("A tab pool needs at least one tab.")
        #: The tabs in use: all of them, or one after a fall-back, without
        #: the ones that were lost.
        self._open: list[Page] = list(pages)
        self._idle: list[Page] = list(pages)
        #: Idle tabs that may be lost: tried before they are lent.
        self._doubtful: list[Page] = []
        self._open_tab = open_tab
        self._size = len(pages)
        #: True when the tabs hold copies of the sign-in tab's
        #: sessionStorage, which is what can go stale. Stays true after a
        #: fall-back, when a worker can still hold a copy.
        self.copied_session = copied_session and len(pages) > 1
        #: Set once the pool has fallen back to one tab.
        self.fell_back = False
        self._changed = asyncio.Condition()

    @property
    def size(self) -> int:
        """How many tabs the scan started with."""
        return self._size

    @property
    def ran_out(self) -> bool:
        """True once a page needed a tab and every one had been lost, and as
        soon as the person has closed them all."""
        return all(tab.is_closed() and not was_given_up(tab) for tab in self._open)

    @property
    def opens_new_tabs(self) -> bool:
        """Whether another tab can take the place of a lost one."""
        return self._open_tab is not None

    def settles(self, page: Page, asked: dict[Page, bool], *, sign_in: bool) -> bool:
        """Whether a tab's sign-in page or error is kept, or another tab is asked.

        ``asked`` notes what each tab showed at one address: True for a
        sign-in page, False for an error. A sign-in page is kept once every
        tab in use has shown it, and an error once a tab has given it twice.
        Nothing is kept from a tab the scan has left.
        """
        again = asked.get(page) is False
        asked[page] = sign_in
        if page not in self._open:
            return False
        return not self._left_to_ask(asked) if sign_in else again

    def _left_to_ask(self, asked: Mapping[Page, bool]) -> list[Page]:
        """The tabs in use not asked yet; after them, the ones with an error."""
        return [tab for tab in self._open if tab not in asked] or [
            tab for tab in self._open if not asked[tab]
        ]

    async def acquire(self, asked: Mapping[Page, bool] | None = None) -> Page:
        """Wait for a free tab: one left to ask, or any once none is left.

        Raises :class:`NoTabLeftError` once every tab has been lost.
        """
        while True:
            tab = await self._next_idle(asked or {})
            in_doubt = tab in self._doubtful
            if in_doubt:
                self._doubtful.remove(tab)
            if not tab.is_closed() and (not in_doubt or await opens_pages(tab)):
                return tab
            await self._lose(tab)

    async def _next_idle(self, asked: Mapping[Page, bool]) -> Page:
        async with self._changed:
            while True:
                # Read again after each wait: a fall-back can have closed tabs.
                if self.ran_out:
                    raise NoTabLeftError("Every tab was lost or closed.")
                wanted = self._left_to_ask(asked) or self._open
                for tab in self._idle:
                    if tab in wanted:
                        self._idle.remove(tab)
                        return tab
                await self._changed.wait()

    async def release(self, page: Page, *, in_doubt: bool = False) -> None:
        """Give a tab back. After a fall-back, any tab but the one kept closes.

        ``in_doubt``: the tab may be lost, as after a visit without a result.
        """
        async with self._changed:
            if page not in self._open:
                await _close(page)
            else:
                self._idle.append(page)
                if in_doubt:
                    self._doubtful.append(page)
            self._changed.notify_all()

    async def _lose(self, tab: Page) -> None:
        """Close a tab that opens nothing any more; open another if possible."""
        opened: Page | None = None
        async with self._changed:
            if self._open_tab is not None and tab in self._open and not self.ran_out:
                with contextlib.suppress(Exception):
                    opened = await self._open_tab()
            if tab in self._open:
                self._open.remove(tab)
            if opened is not None:
                self._open.append(opened)
                self._idle.append(opened)
            self._changed.notify_all()
        if self._open_tab is None:
            log.warning("signed_in_tabs.lost", left=len(self._open))
        else:
            log.warning("scan_tabs.lost", left=len(self._open), opened_again=opened is not None)
        await _close(tab)

    async def fall_back(self, kept: Page) -> bool:
        """Use only the tab ``kept`` from now on. True the first time only.

        Idle tabs close now; tabs a worker holds close when it gives them
        back. A worker already loading a page in one finishes that page,
        and a sign-in page there is still checked in ``kept``.
        """
        async with self._changed:
            if self.fell_back:
                return False
            self.fell_back = True
            self._open = [kept]
            for page in [tab for tab in self._idle if tab is not kept]:
                self._idle.remove(page)
                await _close(page)
            self._changed.notify_all()
        log.warning("signed_in_tabs.fell_back", tabs=self._size)
        return True


async def opens_pages(tab: Page) -> bool:
    """Whether ``tab`` can open another page.

    Sent to an empty page to find out. Asking it to run a script was tried
    first and lost tabs that were fine: after a page whose server never
    answers, a tab answers no script either, and still opens the next page
    (Chromium 145). Tried again after an error: for about 5 ms after a page
    the site refused, the browser's own error page interrupts the next one.
    """
    for _ in range(5):
        try:
            await tab.goto("about:blank", timeout=_TRY_LIMIT_MS, wait_until="load")
            return True
        except BrowserTimeout:
            return False
        except Exception:
            await asyncio.sleep(0.2)
    return False


async def _close(page: Page) -> None:
    with contextlib.suppress(Exception):
        await asyncio.wait_for(page.close(run_before_unload=False), CLOSE_LIMIT_S)
