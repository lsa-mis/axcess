"""Why a page was not scanned, and when the scan tries it again.

**Tries.** Until 2026-12-19 a page that did not load was saved at once, as
"Could not be loaded" or with its error code, and nothing tried it again:
not the scan, and not Continue scan, which tried again only pages whose
checks had crashed. A server that was busy for a minute, or one page that
timed out, left a hole in the report for good. Now (the developer's
decision, 2026-12-19) a page gets ``PAGE_TRIES`` tries in a run when:

- it got no answer at all, while its site could still be reached (a site
  that cannot be reached holds the whole scan instead, without using a try:
  ``audit.crawler.connection``); or
- the site answered "not now" (``TRY_AGAIN_STATUSES``: busy, too many
  requests, a gateway that timed out).

Between tries the page waits, longer each time (``TRY_AGAIN_WAITS_SECONDS``),
and other pages go on meanwhile: the page goes back in the queue with a
time before which it is not taken (``queue.try_later``), rather than a
worker sleeping on it. When the site says how long to wait (Retry-After,
RFC 9110 section 10.2.3), the page waits that long, up to
``RETRY_AFTER_LIMIT_SECONDS``. After its last try the page is saved with
what happened, and Continue scan tries it again (``continue_tries_again``).

Rejected: trying again at once. A busy server is still busy a second
later. Rejected too: a worker that sleeps before its next try, which holds
one of the scan's "Pages at once" for a minute while other pages wait.

Not tried again in the run: a bot check (the same browser meets the same
check; a shown window may get past it, so Continue scan tries it again),
a page not found, a sign-in wall, and any other answer that says "no".

**Reasons.** A page that was not scanned says why (``page_reason``), in
the "Pages visited" list and in the Continue scan dialog. Most reasons
come from the page's error code. The ones a code cannot tell are stored
with the page (``pages.load_problem``, migration 0054):

- ``bot_check``: the answer was a bot check's page, such as Cloudflare's
  "Just a moment..." (``render_detect.bot_check_service``). The service is
  stored too, when its page names it (``pages.bot_check``).
- ``sign_in``: the site asked for a sign-in, with HTTP 401 or by sending
  the scan to a sign-in page (the rule ``_fetched_duplicate`` uses).
- ``timed_out`` and ``connection_failed``: no answer, told apart by the
  kind of error, never by its words, which can carry page addresses.
"""

from __future__ import annotations

from typing import Literal

import httpx
from playwright.async_api import TimeoutError as BrowserTimeoutError

from audit.crawler.fetcher import AddressRefusedError, FetchResult
from audit.crawler.render_detect import (
    BotCheckService,
    bot_check_service,
    looks_like_authentication_page,
)

#: Stored with the page (``pages.load_problem``) when its code cannot say.
LoadProblem = Literal["bot_check", "sign_in", "timed_out", "connection_failed"]

#: Why a page was not scanned, as the "Pages visited" list and the Continue
#: scan dialog say it. None: the page was scanned.
PageReason = Literal[
    "bot_check",
    "sign_in",
    "timed_out",
    "connection_failed",
    "not_loaded",
    "too_many_requests",
    "server_error",
    "not_found",
    "access_refused",
    "error_status",
]

#: Tries a page gets in one run, the first included.
PAGE_TRIES = 3

#: How long a page waits before its second and third tries.
TRY_AGAIN_WAITS_SECONDS = (20.0, 60.0)

#: The longest wait a site's Retry-After is followed for, and the shortest:
#: "0" from a busy server is not a reason to ask again at once.
RETRY_AFTER_LIMIT_SECONDS = 120.0
RETRY_AFTER_MIN_SECONDS = 5.0

#: Answers that say "not now" rather than "no": request timeout, too early,
#: too many requests, and the server or a gateway in front of it failing.
#: 501 (not implemented) and 505 are a "no", and are not here.
TRY_AGAIN_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})

#: Error codes of the browser that mean the page timed out, and ones that
#: mean it could not connect. Read from the error's class and these codes
#: only; the rest of the message is never kept.
_BROWSER_TIMED_OUT = ("ERR_TIMED_OUT", "ERR_CONNECTION_TIMED_OUT")
_BROWSER_NO_CONNECTION = (
    "ERR_CONNECTION_",
    "ERR_NAME_NOT_RESOLVED",
    "ERR_ADDRESS_UNREACHABLE",
    "ERR_EMPTY_RESPONSE",
    "ERR_NETWORK_CHANGED",
    "ERR_INTERNET_DISCONNECTED",
)


class TryPageAgain(Exception):  # noqa: N818 - a signal, not an error
    """The page did not load and has tries left: queue it again after a wait."""

    def __init__(self, wait_seconds: float, why: str) -> None:
        super().__init__(why)
        self.wait_seconds = wait_seconds
        self.why = why


def wait_before_next_try(tries_used: int, retry_after: float | None = None) -> float:
    """Seconds a page waits before its next try, after ``tries_used`` tries.

    The site's own Retry-After when it sent one, kept between
    ``RETRY_AFTER_MIN_SECONDS`` and ``RETRY_AFTER_LIMIT_SECONDS``; else the
    next of ``TRY_AGAIN_WAITS_SECONDS``.
    """
    if retry_after is not None:
        return min(max(retry_after, RETRY_AFTER_MIN_SECONDS), RETRY_AFTER_LIMIT_SECONDS)
    step = min(max(tries_used, 1), len(TRY_AGAIN_WAITS_SECONDS)) - 1
    return TRY_AGAIN_WAITS_SECONDS[step]


def has_tries_left(tries_used: int) -> bool:
    """Whether a page that did not load is tried again in this run."""
    return tries_used < PAGE_TRIES


def could_not_be_asked(exc: BaseException) -> bool:
    """Whether no request can be made to the page's address, now or later.

    Such as an address with a control character in it, one that redirects to
    ``mailto:``, or one this scan may not load (``fetcher.REQUEST_FAILED``).
    Trying again changes nothing, and each such link held the end of the scan
    for the waits between tries (2026-12-25).
    """
    return isinstance(
        exc.__cause__,
        (httpx.InvalidURL, httpx.UnsupportedProtocol, AddressRefusedError, ValueError),
    )


def problem_of_error(exc: BaseException) -> LoadProblem | None:
    """``timed_out`` or ``connection_failed`` for a page that got no answer.

    From the fetch error's cause: an httpx error for a plain fetch, a
    Playwright error for the browser. None for any other failure (a redirect
    that left the scan's scope, a page too large to keep).
    """
    cause = exc.__cause__ if exc.__cause__ is not None else exc
    if isinstance(cause, (httpx.TimeoutException, BrowserTimeoutError, TimeoutError)):
        return "timed_out"
    if isinstance(cause, (httpx.NetworkError, httpx.RemoteProtocolError)):
        return "connection_failed"
    text = str(cause)
    if any(code in text for code in _BROWSER_TIMED_OUT):
        return "timed_out"
    if any(code in text for code in _BROWSER_NO_CONNECTION):
        return "connection_failed"
    return None


def sent_to_sign_in(requested: str, landed: str, result: FetchResult) -> bool:
    """Whether a redirect took the page to a sign-in page.

    ``landed`` is the normalized address the request ended at. The same rule
    ``orchestrator._fetched_duplicate`` uses to keep such a page as its own
    row: the row is the evidence that the address asks for a sign-in.
    """
    return landed != requested and is_sign_in_page(requested, result)


def is_sign_in_page(requested: str, result: FetchResult) -> bool:
    """Whether this fetch ended on a sign-in page.

    Only the first part of a page is searched. So a page that was put into UTF-8
    is searched as the server sent it too: in UTF-8 its letters can take more
    room, which moves a password field further back. The copy in UTF-8 counts as
    well, because in the bytes of UTF-16 no field can be found.
    """
    return result.is_html and any(
        looks_like_authentication_page(result.url or requested, copy)
        # A set: one search where both are the same.
        for copy in {result.body, result.sent or result.body}
    )


def problem_of_answer(
    result: FetchResult, *, sent_to_sign_in: bool
) -> tuple[LoadProblem | None, BotCheckService | None]:
    """What a page's answer says its code cannot: a bot check or a sign-in."""
    service = bot_check_service(
        result.status_code, result.body or b"", header=result.bot_check_header
    )
    if service is not None:
        return "bot_check", service
    if result.status_code == 401 or sent_to_sign_in:
        return "sign_in", None
    return None, None


def tries_again_in_run(result: FetchResult, problem: LoadProblem | None) -> bool:
    """Whether an answer is one to try again in this run (not a bot check)."""
    return result.status_code in TRY_AGAIN_STATUSES and problem != "bot_check"


def page_reason(status_code: int | None, load_problem: str | None) -> PageReason | None:
    """Why a saved page was not scanned, or None when it was.

    A stored problem first; else the error code. A page saved before
    migration 0054 has no stored problem and gets the reason its code gives.
    """
    if load_problem in ("bot_check", "sign_in", "timed_out", "connection_failed"):
        return load_problem  # type: ignore[return-value]
    if status_code is None:
        return "not_loaded"
    if status_code < 400:
        return None
    if status_code == 401:
        return "sign_in"
    if status_code == 403:
        return "access_refused"
    if status_code in (404, 410):
        return "not_found"
    if status_code == 429:
        return "too_many_requests"
    if status_code >= 500:
        return "server_error"
    return "error_status"


def continue_tries_again(status_code: int | None, load_problem: str | None) -> bool:
    """Whether Continue scan tries a saved page again.

    A page that got no answer, a "not now" answer, or a bot check, which a
    shown browser window may get past. Not a page that was not found, asked
    for a sign-in Continue scan cannot give, or refused for another reason.
    """
    if load_problem == "bot_check":
        return True
    if load_problem == "sign_in":
        return False
    return status_code is None or status_code in TRY_AGAIN_STATUSES


#: The same rule as :func:`continue_tries_again`, in SQL over ``pages p``.
CONTINUE_TRIES_AGAIN_SQL = (
    "(p.load_problem = 'bot_check' OR ((p.load_problem IS NULL OR p.load_problem <> 'sign_in') "
    "AND (p.status_code IS NULL OR p.status_code IN ("
    + ", ".join(str(code) for code in sorted(TRY_AGAIN_STATUSES))
    + "))))"
)
