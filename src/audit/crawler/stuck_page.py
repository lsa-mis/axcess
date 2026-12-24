"""Give a page up when it stops answering, so that it cannot hold the scan.

A page whose script never ends answers nothing: its code cannot be read, no
check can run in it, and its tab cannot even be sent to another page. Nor does
a page whose process crashes answer what it was asked before. Playwright
limits how long a page may load and a screenshot may take, but not how long
the rest may wait. Until 2026-12-23 one such page held its worker, and so the
scan, for ever, and Stop could wait for ever with it.

**When a page is given up.** Once a minute it is asked to wait 50 ms and
answer, as little as any check needs of it, and it is given up when an answer
takes ``SILENT_MINUTES``. Its tab is then closed, and the scan goes on as it
does after a page the browser cannot open. Ten minutes, because the slowest
of 3,726 real pages needed 7 for everything together (421 s, 2026-11-23, when
25 pages shared one Alfa process), and it answered between one check and the
next.

**A crash.** The page is asked at once whether it crashed itself, and given up
if so. The browser says the same when only a frame from another site crashed.
The page then goes on without the frame, but the browser opens no other page
in its tab (Chromium 145).

**Why not a limit on the whole visit.** 15 minutes in all was the first idea.
A page that works can need more, because it also waits its turn: up to 10
minutes for its Alfa checks (``js_fetcher.ALFA_SHOT_WAIT_S``) and, when the
vision model looks at the pages, up to 6 for every page before it. It answers
all that time, so its silence tells a stuck page, not its age.

**The net below that.** ``MOST_MINUTES`` gives up a page that answers and is
still not done after four hours. No such page is known; without this, a check
that never comes back would again hold the scan for ever. It is longer than
all the waits above one after the other, with the most pages at once the
``axcess`` command allows (32, so 3.2 hours for the vision model).

**Minutes are counted, not measured**, so a night the computer sleeps through
is no silence.

**Each load of a page is watched by itself.** A sign-in scan can load a page
in several tabs, one after the other (``tab_pool.TabPool.settles``). A page
given up in one tab is not loaded in the next, so it costs one silence at
most. The waits for a free tab and for the request limit are not its doing.

**Only the page itself is asked, not its frames.** The page's own results are
worth keeping when a frame, such as another site's widget, is stuck or has
crashed. So whatever can wait for a frame has a limit of its own: the checks
that go into frames, a picture (30 s) and a key press (``press_key``). Such a
frame makes a page slow, but does not hold it.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Coroutine
from typing import TYPE_CHECKING, Any, TypeVar

from audit.crawler.fetcher import FetchError, FetchResult

if TYPE_CHECKING:
    from playwright.async_api import Page

#: How often a page is asked: once a minute. Most are done before the first time.
ASK_EVERY_S = 60.0
#: A page silent for this many minutes is given up. The reasons are above.
SILENT_MINUTES = 10
#: The longest that one page may take: four hours.
MOST_MINUTES = 240
#: How long to wait for a tab or a window to close. Half a second is enough,
#: also for a stuck tab (Chromium 145), but nothing promises that it is.
CLOSE_LIMIT_S = 10.0
#: How long a page may take to say whether it crashed. A crashed one does so at
#: once. One that is only busy says nothing.
CRASH_LIMIT_S = 10.0
#: How long to wait for a key press: as long as Playwright waits for one on a
#: given element (``Locator.press``). It has no limit for one on the page.
KEY_LIMIT_S = 30.0

# With a timer, as in the checks (``js_fetcher.settle_dom`` is the first): a
# page that has replaced ``setTimeout`` answers "1 + 1", and holds them all.
_ANSWER_JS = "() => new Promise((done) => setTimeout(done, 50))"

_CRASHED = "The page crashed."

_Result = TypeVar("_Result")


class PageGivenUpError(FetchError):
    """The page stopped answering. No address in the words, which are logged."""


async def visit_while_it_answers(
    page: Page, visit: Coroutine[Any, Any, FetchResult]
) -> tuple[FetchResult, bool]:
    """The result of ``visit``, and whether a frame crashed, so its tab is lost.

    Raises :class:`PageGivenUpError` instead. A visit that is given up, or
    stopped with the scan, is ended first by closing its tab, whatever its
    script is doing.
    """
    crash = asyncio.Event()
    crashed = False

    def note_crash(_page: Page) -> None:
        nonlocal crashed
        crashed = True
        crash.set()

    page.on("crash", note_crash)
    visiting = _start(visit)
    watching = {_start(_until_silent(page)), _start(_until_crashed(page, crash))}
    kept = False
    try:
        done, _ = await asyncio.wait({visiting, *watching}, return_when=asyncio.FIRST_COMPLETED)
        if visiting not in done:
            raise PageGivenUpError(done.pop().result())
        if crashed and await _has_crashed(page):
            # The visit ended first: every check after the crash failed at once.
            raise PageGivenUpError(_CRASHED)
        kept = True
        return visiting.result(), crashed
    finally:
        page.remove_listener("crash", note_crash)
        for watcher in watching:
            watcher.cancel()
        if not visiting.done():
            await _end(visiting, page)
        if not kept:
            _stop_alfa(visiting)


async def press_key(page: Page, key: str) -> None:
    """Press ``key``. Raises ``TimeoutError`` when nothing takes it.

    A key goes to the frame with the focus. Until 2026-12-23 one from another
    site whose script never ends held the keyboard check for ever.
    """
    await asyncio.wait_for(page.keyboard.press(key), KEY_LIMIT_S)


def _start(work: Coroutine[Any, Any, _Result]) -> asyncio.Task[_Result]:
    task = asyncio.create_task(work)
    # Read, or asyncio logs an error nobody waits for, which can hold an address.
    task.add_done_callback(lambda task: task.cancelled() or task.exception())
    return task


async def _until_silent(page: Page) -> str:
    """Wait until ``page`` has stopped answering; why, in words for the log."""
    asked: asyncio.Task[Any] | None = None
    silent = 0
    try:
        for _ in range(MOST_MINUTES):
            await asyncio.sleep(ASK_EVERY_S)
            if asked is None or asked.done():
                # An error is an answer too: the page was on its way to another
                # address, or a check closed it. The visit deals with that.
                asked, silent = _start(page.evaluate(_ANSWER_JS)), 0
                continue
            silent += 1
            if silent == SILENT_MINUTES:
                return f"The page did not answer for {SILENT_MINUTES} minutes."
        return f"The page was not done after {MOST_MINUTES / 60:.0f} hours."
    finally:
        if asked is not None:
            asked.cancel()


async def _until_crashed(page: Page, crash: asyncio.Event) -> str:
    """Wait until ``page`` itself crashes, not only a frame in it."""
    while True:
        await crash.wait()
        crash.clear()
        if await _has_crashed(page):
            return _CRASHED


async def _has_crashed(page: Page) -> bool:
    """Whether ``page`` itself crashed: it then refuses what it is asked, at once.

    What it was asked before the crash is never answered. Nor is a new question
    of the same kind, when the page had not answered any of that kind yet, as
    one that is busy from its first moment on has not (Playwright 1.58). So it
    is not asked to run a script, as in ``_until_silent`` and in most checks,
    but to count its elements.
    """
    try:
        await asyncio.wait_for(page.locator("html").count(), CRASH_LIMIT_S)
    except Exception as error:
        # Playwright's documentation: the message of a crash contains "crash".
        return "crash" in str(error)
    return False


async def _end(visiting: asyncio.Task[FetchResult], page: Page) -> None:
    """End a visit, by closing its tab.

    Cancelling is not enough. A check that is cancelled first tidies up in
    the page (the text spacing check takes its style sheet out again), and
    in a stuck page it waits there again. A closed tab ends every wait in it,
    with an error that the check may take for its own and go on from. So the
    visit is cancelled until it has ended.
    """
    visiting.cancel()
    with contextlib.suppress(Exception):
        await asyncio.wait_for(page.close(), CLOSE_LIMIT_S)
    for _ in range(round(CLOSE_LIMIT_S / 0.1)):
        if visiting.done():
            return
        visiting.cancel()
        await asyncio.wait({visiting}, timeout=0.1)


def _stop_alfa(visiting: asyncio.Task[FetchResult]) -> None:
    """Stop the Alfa checks in a result that nobody gets.

    They run in the background, and a visit that ends hands them over with its
    result. One that does not end stops them itself.
    """
    if visiting.done() and not visiting.cancelled() and visiting.exception() is None:
        checks = visiting.result().alfa_checks
        if checks is not None:
            checks.cancel()
