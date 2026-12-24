"""The signed-in tabs a sign-in scan's workers share.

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
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Mapping
from typing import TYPE_CHECKING

from audit.logging import get_logger

if TYPE_CHECKING:
    from playwright.async_api import Page

log = get_logger(__name__)


class TabPool:
    """Lend tabs to workers; on request, shrink to one tab for good."""

    def __init__(self, pages: tuple[Page, ...], *, copied_session: bool = False) -> None:
        if not pages:
            raise ValueError("A tab pool needs at least one tab.")
        #: The tabs in use: all of them, or one after a fall-back.
        self._open: list[Page] = list(pages)
        self._idle: list[Page] = list(pages)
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
        """Wait for a free tab: one left to ask, or any once none is left."""
        async with self._changed:
            while True:
                # Read again after each wait: a fall-back can have closed tabs.
                wanted = self._left_to_ask(asked or {}) or self._open
                for tab in self._idle:
                    if tab in wanted:
                        self._idle.remove(tab)
                        return tab
                await self._changed.wait()

    async def release(self, page: Page) -> None:
        """Give a tab back. After a fall-back, any tab but the one kept closes."""
        async with self._changed:
            if page not in self._open:
                await _close(page)
            else:
                self._idle.append(page)
            self._changed.notify_all()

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


async def _close(page: Page) -> None:
    with contextlib.suppress(Exception):
        await page.close(run_before_unload=False)
