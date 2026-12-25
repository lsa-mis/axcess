"""Close a tab that crashed or froze, so that no check waits on it for ever.

A tab can stop answering in two ways: its process crashes (a page that uses
all its memory), or a script of the page never ends (``while (true)``).
Playwright then leaves a call already sent to the tab unanswered for good. The
page's worker waited on it, the scan never ended, and only Stop scan got the
person out. A crashed tab also broke the pages beside it: Click-Through's
safety guard is set for the whole session, so it could not start in any other
tab (all found by stress testing the app, 2026-12-24).

Closing the tab ends every call waiting on it with an error. So this watches
every tab of a scan's browser, the ones a check opens itself included, and
closes one that crashed at once, and one that has not answered for
``SILENT_SECONDS``. The page then fails like any other (``TabLostError`` in
``js_fetcher``): tried again in a new tab after a crash, but not after a
freeze, which the page's own script would only cause again.

Rejected: a time limit on each check. There are many, each would need its own,
and a slow page would hit one while it still works. A tab that answers may
take as long as it needs.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Coroutine
from typing import TYPE_CHECKING, Any

from audit.logging import get_logger

if TYPE_CHECKING:
    from playwright.async_api import BrowserContext, Page

log = get_logger(__name__)

#: How long a tab may leave a question unanswered. A check such as axe can
#: hold a very large page's thread for a minute or more, and that page is
#: working, so this is well above it.
SILENT_SECONDS = 180.0
#: How often an answering tab is asked.
ASK_EVERY_SECONDS = 10.0


class TabWatch:
    """Watches the tabs of the browser sessions it is given."""

    def __init__(self) -> None:
        self._contexts: set[BrowserContext] = set()
        self._tasks: set[asyncio.Task[None]] = set()
        #: Tabs closed because they stopped answering.
        self.frozen: set[Page] = set()
        self._crashes: set[Page] = set()

    def watch(self, context: BrowserContext) -> None:
        """Watch every tab ``context`` has and opens. Safe to call again."""
        if context in self._contexts:
            return
        self._contexts.add(context)
        # Functions of our own: Playwright takes no built-in method.
        context.on("close", lambda closed: self._contexts.discard(closed))
        context.on("page", self._add)
        for page in context.pages:
            self._add(page)

    def crashed_or_froze(self, page: Page) -> bool:
        """Whether this closed ``page``'s tab, and not the person."""
        return page in self._crashes or page in self.frozen

    def gone(self, page: Page, error: BaseException | None = None) -> bool:
        """Whether ``page``'s tab closed or crashed. ``error``: what a call on
        it raised, which can arrive before the news of the crash does."""
        return (
            page.is_closed()
            or page in self._crashes
            or any(words in str(error) for words in ("Target crashed", "Page crashed"))
        )

    def _add(self, page: Page) -> None:
        asking = self._run(self._ask(page))

        def stop_asking(_page: Page) -> None:
            asking.cancel()

        page.on("close", stop_asking)
        page.on("crash", self._crashed)

    def _run(self, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _crashed(self, page: Page) -> None:
        log.warning("browser.tab_crashed")
        self._crashes.add(page)
        self._run(_close(page))

    async def _ask(self, page: Page) -> None:
        while not page.is_closed():
            await asyncio.sleep(ASK_EVERY_SECONDS)
            answer = asyncio.ensure_future(page.evaluate("() => 1"))
            answer.add_done_callback(_seen)
            done, _ = await asyncio.wait({answer}, timeout=SILENT_SECONDS)
            # An error is an answer too: the page moved on meanwhile.
            if not done:
                # No address: a sign-in scan's stay out of the log.
                log.warning("browser.tab_frozen", silent_seconds=SILENT_SECONDS)
                self.frozen.add(page)
                # A task of its own: the tab's close event cancels this one.
                self._run(_close(page))
                return


def _seen(answer: asyncio.Future[object]) -> None:
    """Read the outcome, so that asyncio does not report it as forgotten."""
    if not answer.cancelled():
        answer.exception()


async def _close(page: Page) -> None:
    with contextlib.suppress(Exception):
        await page.close(run_before_unload=False)
