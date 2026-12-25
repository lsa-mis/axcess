"""A check of a sign-in that crosses the start of its scan, on either sign-in card.

The card asks for its sign-in every second. The server forgets a sign-in as
soon as its scan has it, so a check on its way at that moment is told "not
found". Between the real page and the real server, this holds one check until
the scan has started, and the start's own answer for as long as a test wants.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from typing import Any

_SIGN_IN = r"/api/(local|google)-sign-ins/[^/]+"


async def start_with_a_check_on_its_way(page: Any, start: Any) -> Callable[[], None]:
    """Press ``start``. The scan starts, and the check is told "not found".

    The page still waits for the start's answer then. Call what this returns
    to let that answer through.
    """
    checking, started, tell_check, tell_start = (asyncio.Event() for _ in range(4))

    async def check(route: Any) -> None:
        checking.set()
        await tell_check.wait()
        await route.continue_()

    async def begin(route: Any) -> None:
        answer = await route.fetch()
        started.set()
        await tell_start.wait()
        await route.fulfill(response=answer)

    await page.route(re.compile(rf"{_SIGN_IN}$"), check)
    await page.route(re.compile(rf"{_SIGN_IN}/start$"), begin)
    await asyncio.wait_for(checking.wait(), 30)
    await start.click()
    await asyncio.wait_for(started.wait(), 30)
    async with page.expect_response(re.compile(rf"{_SIGN_IN}$")) as told:
        tell_check.set()
    assert (await told.value).status == 404
    # Time for the page to do something about it.
    await page.wait_for_timeout(300)
    return tell_start.set
