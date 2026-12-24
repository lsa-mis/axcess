"""Work whose answer every page can use: done once in a scan, not once a page.

A site's logo, icons and banners are on most of its pages. Until 2026-12-23
every page downloaded them, read the text in them (OCR) and asked the vision
model about them again. Over 200 pages of a real report that was 1,301
downloads of 504 addresses, 1,301 readings of 115 files, and 412 questions to
the model, of which 8 were different. The model answers one question at a time:
that scan, of 212 pages, took 52 minutes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Hashable
from dataclasses import dataclass, field
from typing import Generic, TypeVar

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")

#: How many answers of one kind a scan keeps. Past that the oldest goes, and is
#: worked out again if another page needs it. The largest real report (2,222
#: pages) has 2,549 image addresses. An answer holds no image, and nothing of a
#: page but the image's address: 10,000 downloads, 10,000 readings and 10,000
#: answers of the model take 16 to 25 MB together, at the sizes in seven real
#: reports.
KEPT_ANSWERS = 10_000


@dataclass
class _Attempt:
    """One page doing the work, while the others that need it wait."""

    over: asyncio.Event = field(default_factory=asyncio.Event)
    failure: Exception | None = None


class OncePerScan(Generic[K, V]):
    """Give every page that asks for ``key`` the answer the first one got.

    Pages that ask while one is doing the work wait for it, and get the same
    answer, or the same failure. Only an answer is kept, so the next page that
    asks after a failure tries again. When the page doing the work ends before
    the work is done, one of the waiting pages does it instead.

    Rejected: letting each waiting page try again itself after a failure. An
    image that never answers then holds every page for two time limits, the
    other page's and its own. Also rejected: a task of its own for the work,
    which goes on after its page and the scan have ended unless the scan finds
    it and stops it.

    Each run of a scan makes its own, so a scan continued after a stop starts
    with nothing kept. The work must not ask for another key: two that wait for
    each other would wait for ever.
    """

    def __init__(self, *, keep: int = KEPT_ANSWERS) -> None:
        self._keep = keep
        self._answers: dict[K, V] = {}
        self._attempts: dict[K, _Attempt] = {}

    async def get(self, key: K, work: Callable[[], Awaitable[V]]) -> V:
        """The kept answer for ``key``, or the one ``work`` gives now."""
        while key not in self._answers and key in self._attempts:
            attempt = self._attempts[key]
            await attempt.over.wait()
            if attempt.failure is not None:
                try:
                    raise attempt.failure
                finally:
                    # A raised failure holds this frame. If the frame held the
                    # failure too, both would stay in memory with the image's
                    # bytes. So neither this nor the code below keeps it.
                    del attempt
        if key in self._answers:
            return self._answers[key]
        self._attempts[key] = _Attempt()
        try:
            answer = self._answers[key] = await work()
        except Exception as failure:
            self._attempts[key].failure = failure
            raise
        finally:
            self._attempts.pop(key).over.set()
        if len(self._answers) > self._keep:
            del self._answers[next(iter(self._answers))]
        return answer
