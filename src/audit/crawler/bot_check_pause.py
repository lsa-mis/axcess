"""Hold a scan at a bot check until the person passes it in the scan's window.

A scan whose browser has a window (Shown, or Open but minimized) used to
save a page a bot check stopped, after a minute, and go on; when that page
was the start page, the scan was over. Now (the developer's request,
2026-12-22) the scan waits for the person: the window comes on screen with
the page that met the check in front, the progress page says what to do, no
worker takes a new page, and the scan goes on by itself once the check has
gone. Public scans and sign-in scans both do this. A scan with no window has
nowhere for a person to answer, so it saves the page as before.

**What counts as a bot check** is decided where it always was
(``render_detect.bot_check_service``); this module only waits. A check gets
``js_fetcher.BOT_CHECK_WAIT_SECONDS`` to clear by itself first, so a person
is asked only when it does not. Axcess never answers a check, and does
nothing to look less like a program: the person answers, or it stays.

**One check at a time.** Several tabs often meet the same check together.
They share the window's session, so passing it in one tab usually passes it
for all: the first tab asks, the others wait their turn (``turn``) and load
their page again once it is passed (``passes``), and ask only if they still
meet a check.

**How it ends.** The check goes; or the person chooses "Skip
bot checks", because some checks refuse a browser run by a program whoever
answers. Then this run asks no more (``skip``): the pages checks
stop are saved with that reason, and Continue scan tries them again.
Rejected: skipping only the one page. A site that checks one page usually
checks the next, so the person would press the same button page after page.
Rejected too: giving up after some minutes. The person may be away from the
computer, and a scan that gave up while they were is the problem this
solves; it waits as long as it takes, as for a lost connection
(``audit.crawler.connection``). Stop scan ends the wait as usual.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager

from audit.crawler import live_progress
from audit.crawler.render_detect import BotCheckService
from audit.logging import get_logger

log = get_logger(__name__)

#: The running crawls' pauses, by scan, for the "Skip bot checks" route. In
#: the process running the crawl, like ``live_progress``.
_pauses: dict[int, BotCheckPause] = {}


class BotCheckPause:
    """One crawl's wait for a person at a bot check."""

    def __init__(self, scan_id: int) -> None:
        self._scan_id = scan_id
        self._over = asyncio.Event()
        self._over.set()
        #: Held by the tab that asks; the others wait here.
        self.turn = asyncio.Lock()
        #: How many checks a person has passed in this run.
        self.passes = 0
        #: False once the person chose to go on without passing.
        self.asks = True
        _pauses[scan_id] = self

    @property
    def waiting(self) -> bool:
        """True while the scan waits for the person."""
        return not self._over.is_set()

    async def wait_until_over(self) -> None:
        """Return at once unless the scan waits for the person; then wait too."""
        await self._over.wait()

    @contextmanager
    def ask(self, url: str, service: BotCheckService | None) -> Iterator[None]:
        """The scan waits for the person at ``url`` for the length of the block."""
        self._over.clear()
        live_progress.bot_check_waiting(self._scan_id, url=url, service=service)
        # No address: a sign-in scan's stay out of the log.
        log.info("crawl.bot_check_waiting", scan_id=self._scan_id, service=service)
        try:
            yield
        finally:
            live_progress.bot_check_over(self._scan_id)
            self._over.set()

    def passed(self) -> None:
        """The person passed the check."""
        self.passes += 1
        log.info("crawl.bot_check_passed", scan_id=self._scan_id)

    def skip(self) -> None:
        """Stop waiting, and do not ask again in this run."""
        self.asks = False
        # At once, not when the tab next looks: until then the progress page
        # would go on asking, with the button that was just pressed.
        live_progress.bot_check_over(self._scan_id)
        log.info("crawl.bot_checks_skipped", scan_id=self._scan_id)

    def forget(self) -> None:
        """The crawl has ended."""
        if _pauses.get(self._scan_id) is self:
            del _pauses[self._scan_id]


def skip(scan_id: int) -> bool:
    """End ``scan_id``'s wait at a bot check. False when it is not waiting."""
    pause = _pauses.get(scan_id)
    if pause is None or not pause.waiting:
        return False
    pause.skip()
    return True
