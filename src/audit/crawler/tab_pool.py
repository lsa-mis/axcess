"""The tabs a scan's workers share, in the one window its browser has.

Every scan with a window works this way: a sign-in scan, and since
2026-12-22 a public scan that is Shown or Open but minimized. One tab per
worker, all in one browser session. A public scan can open a tab again
(``open_tab``) when a page crashed one or the person closed it; a sign-in
scan cannot, because a new tab may start signed out, so it goes on with the
tabs it has left.

The rest is about the sign-in. A sign-in scan reuses tabs that already hold
the session. A site that keeps its sign-in in ``sessionStorage`` keeps it
per tab, so
every tab after the first starts from a copy of the first tab's storage
(``audit.protected.handoff``). A copy can stop working: a site that issues
a new token on every refresh can sign out the tabs whose copy is now stale,
and their pages then load as the sign-in page.

So a page that lands on a sign-in page in a copied tab is never taken at its
word. The fetcher loads it again in the first tab (``primary``). If the
first tab shows the real page, the copy was signed out: ``fall_back`` closes
every other tab and the rest of the scan runs in the first tab alone, as
sign-in scans of these sites did before. If the first tab shows a sign-in
page too, the page really is one (or the whole sign-in has ended), the copy
was not at fault, and nothing changes.

The first tab's own copy of the session is never at risk from this: it is
the tab the auditor signed in with, or the first copy, and the other tabs
are only ever compared against it.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from audit.logging import get_logger

if TYPE_CHECKING:
    from playwright.async_api import Page

log = get_logger(__name__)


class TabPool:
    """Lend tabs to workers; on request, shrink to the first tab for good."""

    def __init__(
        self,
        pages: tuple[Page, ...],
        *,
        copied_session: bool = False,
        open_tab: Callable[[], Awaitable[Page]] | None = None,
        crashed: Callable[[Page], bool] = lambda _page: False,
    ) -> None:
        if not pages:
            raise ValueError("A tab pool needs at least one tab.")
        self._primary = pages[0]
        self._idle: list[Page] = list(pages)
        self._tabs: set[Page] = set(pages)
        self._open_tab = open_tab
        self._crashed = crashed
        self._size = len(pages)
        #: True when the tabs after the first hold a copy of its
        #: sessionStorage, which is what can go stale.
        self.copied_session = copied_session and len(pages) > 1
        #: Set once the pool has fallen back to the first tab.
        self.fell_back = False
        self._changed = asyncio.Condition()

    @property
    def primary(self) -> Page:
        return self._primary

    @property
    def size(self) -> int:
        """How many tabs the scan started with."""
        return self._size

    @property
    def all_closed(self) -> bool:
        """Whether no tab is left: the person closed the scan's window.

        The browser itself can go on running without one, so its own
        connection does not tell. A tab that ``crashed`` was not closed by the
        person, and another can take its place: a scan with one worker has one
        tab, and one page that crashed it ended the whole scan (2026-12-24).
        """
        return all(page.is_closed() and not self._replaceable(page) for page in self._tabs)

    def _replaceable(self, page: Page) -> bool:
        return self._open_tab is not None and self._crashed(page)

    @property
    def checks_copies(self) -> bool:
        """Whether a sign-in page in a copied tab should be checked again."""
        return self.copied_session and not self.fell_back

    async def acquire(self, *, primary: bool = False) -> Page:
        """Wait for a free tab; with ``primary``, for the first tab only."""
        async with self._changed:
            while True:
                page = self._primary if primary else next(iter(self._idle), None)
                if page is not None and page in self._idle:
                    self._idle.remove(page)
                    ready = await self._in_place_of(page)
                    if ready is not None:
                        return ready
                    continue
                await self._changed.wait()

    async def release(self, page: Page) -> None:
        """Give a tab back. After a fall-back, any tab but the first closes."""
        async with self._changed:
            ready = await self._in_place_of(page)
            if ready is None:
                pass  # The other tabs go on without it.
            elif self.fell_back and ready is not self._primary:
                await _close(ready)
            else:
                self._idle.append(ready)
            self._changed.notify_all()

    async def _in_place_of(self, page: Page) -> Page | None:
        """``page``, or, when it has closed, the tab that takes its place.

        A tab closes when its page crashed or froze (``audit.crawler.tab_watch``)
        or when the person closed it. Another is opened where that is
        possible, so one bad page does not cost the scan a worker. Where it is
        not (a sign-in scan), the tab is dropped, None: handed out again, it
        would fail every page it was given. Once every tab is closed, the
        person closed the window: the tab is returned as it is, and the scan
        ends (``all_closed``).
        """
        if not page.is_closed() or self.all_closed:
            return page
        opened: Page | None = None
        if self._open_tab is not None:
            with contextlib.suppress(Exception):
                opened = await self._open_tab()
        self._tabs.discard(page)
        if opened is not None:
            self._tabs.add(opened)
        if page is self._primary:
            self._primary = opened or next(iter(self._tabs), page)
        return opened

    async def fall_back(self) -> bool:
        """Use only the first tab from now on. True the first time only.

        Idle copies close now; copies a worker holds close when it gives them
        back. A worker already loading a page in a copy finishes that page.
        """
        async with self._changed:
            if self.fell_back:
                return False
            self.fell_back = True
            for page in [tab for tab in self._idle if tab is not self._primary]:
                self._idle.remove(page)
                await _close(page)
            self._changed.notify_all()
        log.warning("signed_in_tabs.fell_back", tabs=self._size)
        return True


async def _close(page: Page) -> None:
    with contextlib.suppress(Exception):
        await page.close(run_before_unload=False)
