"""Pages that did not load: tries, waits, and why a page was not scanned.

The developer's decision (2026-12-19): a page that gets no answer, or a
"not now" answer, is tried up to three times in a run, waiting longer each
time or as long as the site's Retry-After asks; Continue scan tries it
again after that, and a bot-checked page too. Every page that was not
scanned says why (``audit.crawler.load_problems``).
"""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from playwright.async_api import TimeoutError as BrowserTimeoutError

from audit.crawler import connection, load_problems, orchestrator
from audit.crawler.fetcher import FetchError, FetchResult
from audit.crawler.load_problems import (
    CONTINUE_TRIES_AGAIN_SQL,
    continue_tries_again,
    has_tries_left,
    page_reason,
    problem_of_answer,
    problem_of_error,
    wait_before_next_try,
)
from audit.crawler.orchestrator import CrawlConfig
from audit.crawler.render_detect import (
    bot_check_from_headers,
    bot_check_service,
    is_challenge_response,
)
from audit.db import queue
from audit.exports.pages_csv import load_result_label
from audit.web import continuing, pages_queries

CLOUDFLARE = (
    b"<!DOCTYPE html><html><head><title>Just a moment...</title></head><body>"
    b'<script src="/cdn-cgi/challenge-platform/h/b/orchestrate/chl_page/v1"></script>'
    b"</body></html>"
)


def _answer(
    status: int, body: bytes = b"<html></html>", url: str = "https://s.test/a"
) -> FetchResult:
    return FetchResult(
        url=url,
        status_code=status,
        content_type="text/html",
        body=body,
        retry_after=None,
    )


# --- which service a bot check is ---------------------------------------------


def test_a_cloudflare_challenge_names_cloudflare() -> None:
    assert bot_check_service(403, CLOUDFLARE) == "cloudflare"
    assert bot_check_service(503, CLOUDFLARE) == "cloudflare"
    assert is_challenge_response(403, CLOUDFLARE)


def test_other_services_are_named_by_their_own_markers() -> None:
    assert bot_check_service(403, b'<script src="https://x.awswaf.com/token"></script>') == (
        "aws_waf"
    )
    assert bot_check_service(403, b'<iframe src="https://geo.captcha-delivery.com/c">') == (
        "datadome"
    )


def test_words_more_than_one_service_uses_name_none() -> None:
    assert bot_check_service(503, b"<p>Checking your browser before accessing</p>") == "other"
    # A service's own marker wins over the shared words.
    assert bot_check_service(503, b"Checking your browser /cdn-cgi/challenge-platform") == (
        "cloudflare"
    )


def test_a_plain_error_page_is_no_bot_check() -> None:
    assert bot_check_service(403, b"<h1>Forbidden</h1>") is None
    # A marker with a status no bot check uses: a page that writes about one.
    assert bot_check_service(200, CLOUDFLARE) is None
    assert bot_check_service(404, CLOUDFLARE) is None


# --- tries and waits ----------------------------------------------------------


def test_a_page_gets_three_tries() -> None:
    assert has_tries_left(1)
    assert has_tries_left(2)
    assert not has_tries_left(3)


def test_each_wait_is_longer_than_the_last() -> None:
    assert wait_before_next_try(1) == 20.0
    assert wait_before_next_try(2) == 60.0
    assert wait_before_next_try(2) > wait_before_next_try(1)


def test_retry_after_is_followed_within_its_bounds() -> None:
    assert wait_before_next_try(1, 30.0) == 30.0
    # "0" from a busy server is not a reason to ask again at once.
    assert wait_before_next_try(1, 0.0) == load_problems.RETRY_AFTER_MIN_SECONDS
    # An hour is not waited.
    assert wait_before_next_try(1, 3600.0) == load_problems.RETRY_AFTER_LIMIT_SECONDS


def test_a_not_now_answer_is_tried_again_but_a_bot_check_is_not() -> None:
    assert load_problems.tries_again_in_run(_answer(503), None)
    assert load_problems.tries_again_in_run(_answer(429), None)
    assert not load_problems.tries_again_in_run(_answer(503, CLOUDFLARE), "bot_check")
    assert not load_problems.tries_again_in_run(_answer(404), None)
    assert not load_problems.tries_again_in_run(_answer(501), None)


# --- why a page was not scanned -------------------------------------------------


def test_no_answer_is_told_apart_by_the_kind_of_error() -> None:
    def failed(cause: BaseException) -> FetchError:
        try:
            raise FetchError("https://s.test/a: failed") from cause
        except FetchError as exc:
            return exc

    assert problem_of_error(failed(httpx.ReadTimeout("slow"))) == "timed_out"
    assert problem_of_error(failed(BrowserTimeoutError("Timeout 30000ms exceeded"))) == (
        "timed_out"
    )
    assert problem_of_error(failed(httpx.ConnectError("refused"))) == "connection_failed"
    assert problem_of_error(failed(Exception("net::ERR_CONNECTION_RESET at x"))) == (
        "connection_failed"
    )
    assert problem_of_error(failed(Exception("net::ERR_TIMED_OUT at x"))) == "timed_out"
    assert problem_of_error(FetchError("redirect left the scan's scope")) is None


def test_an_answer_says_bot_check_or_sign_in() -> None:
    assert problem_of_answer(_answer(403, CLOUDFLARE), sent_to_sign_in=False) == (
        "bot_check",
        "cloudflare",
    )
    assert problem_of_answer(_answer(401), sent_to_sign_in=False) == ("sign_in", None)
    assert problem_of_answer(_answer(200), sent_to_sign_in=True) == ("sign_in", None)
    assert problem_of_answer(_answer(500), sent_to_sign_in=False) == (None, None)


def test_a_redirect_to_a_sign_in_page_is_sent_to_sign_in() -> None:
    login = _answer(200, b'<form><input type="password" name="p"></form>', "https://s.test/login")
    assert load_problems.sent_to_sign_in("https://s.test/account", "https://s.test/login", login)
    # Not moved: the page asked for is a sign-in form, and it was scanned.
    assert not load_problems.sent_to_sign_in("https://s.test/login", "https://s.test/login", login)


def test_page_reason_comes_from_the_stored_problem_then_the_code() -> None:
    assert page_reason(403, "bot_check") == "bot_check"
    assert page_reason(200, "sign_in") == "sign_in"
    assert page_reason(None, "timed_out") == "timed_out"
    assert page_reason(None, None) == "not_loaded"
    assert page_reason(200, None) is None
    assert page_reason(401, None) == "sign_in"
    assert page_reason(403, None) == "access_refused"
    assert page_reason(404, None) == "not_found"
    assert page_reason(410, None) == "not_found"
    assert page_reason(429, None) == "too_many_requests"
    assert page_reason(503, None) == "server_error"
    assert page_reason(418, None) == "error_status"


_CASES: list[tuple[int | None, str | None]] = [
    (None, None),
    (None, "timed_out"),
    (None, "connection_failed"),
    (200, None),
    (200, "sign_in"),
    (401, "sign_in"),
    (403, None),
    (403, "bot_check"),
    (503, "bot_check"),
    (404, None),
    (429, None),
    (500, None),
    (501, None),
    (503, None),
]


def test_continue_s_sql_tries_again_the_same_pages_as_its_rule(
    tmp_db: sqlite3.Connection,
) -> None:
    # One rule in two languages: the SQL picks the pages to queue, the
    # Python counts them for the dialog. They must agree on every case.
    scan_id = _scan(tmp_db)
    for index, (status, problem) in enumerate(_CASES):
        tmp_db.execute(
            "INSERT INTO pages (scan_id, url_normalized, status_code, render_mode, load_problem) "
            "VALUES (?, ?, ?, 'static', ?)",
            (scan_id, f"https://s.test/{index}", status, problem),
        )
    picked = {
        str(row["url_normalized"])
        for row in tmp_db.execute(
            "SELECT url_normalized FROM pages p WHERE p.scan_id = ? AND "  # noqa: S608
            + CONTINUE_TRIES_AGAIN_SQL,
            (scan_id,),
        )
    }
    expected = {
        f"https://s.test/{index}"
        for index, (status, problem) in enumerate(_CASES)
        if continue_tries_again(status, problem)
    }
    assert picked == expected
    assert "https://s.test/7" in picked  # the bot check
    assert "https://s.test/4" not in picked  # the sign-in page
    assert "https://s.test/9" not in picked  # not found


def test_the_download_says_the_reason_in_the_list_s_words() -> None:
    assert load_result_label("error_status", 403, "bot_check", "cloudflare") == (
        "Blocked by a bot check (Cloudflare, HTTP 403)"
    )
    assert load_result_label("error_status", 503, "bot_check", "other") == (
        "Blocked by a bot check (HTTP 503)"
    )
    assert load_result_label("loaded", 200, "sign_in", None) == "Sent to a sign-in page"
    assert load_result_label("not_loaded", None, "timed_out", None) == (
        "Could not be loaded: the site did not answer in time"
    )
    assert load_result_label("not_loaded", None, "not_loaded", None) == "Could not be loaded"
    assert load_result_label("error_status", 404, "not_found", None) == "Page not found (HTTP 404)"


# --- the queue ----------------------------------------------------------------


def _scan(conn: sqlite3.Connection, seed: str = "https://s.test/") -> int:
    cur = conn.execute(
        "INSERT INTO scans (seed_url, status, page_count, finding_count, config_json) "
        "VALUES (?, 'completed', 0, 0, '{}')",
        (seed,),
    )
    return int(cur.lastrowid or 0)


def test_a_page_waiting_to_be_tried_again_is_not_taken_before_its_time(
    tmp_db: sqlite3.Connection,
) -> None:
    now = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
    queue.enqueue(tmp_db, "page", {"url": "https://s.test/a", "scan_id": 1}, dedupe_key="k")
    job = queue.lease(tmp_db, "page", 120, scan_id=1, now=now)
    assert job is not None and job.attempts == 1
    queue.try_later(tmp_db, job.id, wait_seconds=20, error="http_503", now=now)
    # Still waiting work: the crawl does not end.
    assert queue.pending_count(tmp_db, "page", scan_id=1) == 1
    assert queue.waiting_count(tmp_db, "page", scan_id=1, now=now) == 1
    assert queue.lease(tmp_db, "page", 120, scan_id=1, now=now + timedelta(seconds=10)) is None
    again = queue.lease(tmp_db, "page", 120, scan_id=1, now=now + timedelta(seconds=21))
    assert again is not None
    # The try counted, unlike ``release``.
    assert again.attempts == 2


def test_completed_pages_go_back_by_their_dedupe_key(tmp_db: sqlite3.Connection) -> None:
    for key in ("a", "b"):
        job_id = queue.enqueue(tmp_db, "page", {"url": key, "scan_id": 1}, dedupe_key=key)
        assert job_id is not None
        assert queue.lease(tmp_db, "page", 120, scan_id=1) is not None
        queue.complete(tmp_db, job_id)
    assert queue.retry_completed(tmp_db, ["a", "missing"]) == 1
    states = dict(tmp_db.execute("SELECT dedupe_key, state FROM jobs").fetchall())
    assert states == {"a": "pending", "b": "completed"}


# --- whole crawls ---------------------------------------------------------------

_SITE = "https://site.test/"


def _page(text: str) -> httpx.Response:
    return httpx.Response(
        200,
        headers={"content-type": "text/html; charset=utf-8"},
        text=f"<!doctype html><html lang=en><title>t</title><main>{text}</main></html>",
    )


def _config(**overrides: Any) -> CrawlConfig:
    settings: dict[str, Any] = {
        "seed_url": _SITE,
        "max_pages": 10,
        "rps": 100.0,
        "workers": 1,
        "js_enabled": False,
        "js_eager": False,
        "axe_enabled": False,
        "alfa_enabled": False,
        "ocr_enabled": False,
        "vlm_enabled": False,
        "semantic_enabled": False,
        "keyboard_probe_enabled": False,
        "responsive_checks_enabled": False,
        "focus_checks_enabled": False,
        "visual_checks_enabled": False,
        "interaction_checks_enabled": False,
        "synthesize_enabled": False,
        "image_extraction_enabled": False,
        "read_sitemaps": False,
        **overrides,
    }
    return CrawlConfig(**settings)


@pytest.fixture
def no_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(load_problems, "TRY_AGAIN_WAITS_SECONDS", (0.0, 0.0))
    monkeypatch.setattr(load_problems, "RETRY_AFTER_MIN_SECONDS", 0.0)

    async def reachable(host: str, port: int, *, timeout: float = 0) -> bool:
        return True

    # The site answers, so a page that gets no answer is the page's own
    # failure, not a lost connection (audit.crawler.connection).
    monkeypatch.setattr(connection, "can_reach", reachable)


async def _crawl(conn: sqlite3.Connection, site: Any) -> int:
    async with httpx.AsyncClient(transport=httpx.MockTransport(site)) as client:
        summary = await asyncio.wait_for(
            orchestrator.run_crawl(conn, _config(), http_client=client), timeout=60
        )
    return summary.scan_id


def _row(conn: sqlite3.Connection, scan_id: int, url: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT status_code, load_problem, bot_check FROM pages "
        "WHERE scan_id = ? AND url_normalized = ?",
        (scan_id, url),
    ).fetchone()
    assert row is not None, url
    return row


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_waits")
async def test_a_busy_page_is_tried_again_and_saved_when_it_loads(
    tmp_db: sqlite3.Connection,
) -> None:
    asked = {"n": 0}

    def busy_once(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/busy/":
            asked["n"] += 1
            if asked["n"] < 3:
                return httpx.Response(503, headers={"retry-after": "0"})
            return _page("Back")
        return _page('<a href="/busy/">Busy</a>')

    scan_id = await _crawl(tmp_db, busy_once)
    assert asked["n"] == 3
    row = _row(tmp_db, scan_id, "https://site.test/busy/")
    assert row["status_code"] == 200
    assert row["load_problem"] is None


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_waits")
async def test_a_page_still_busy_after_three_tries_is_saved_and_continue_tries_it(
    tmp_db: sqlite3.Connection,
) -> None:
    asked = {"n": 0}

    def always_busy(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/busy/":
            asked["n"] += 1
            return httpx.Response(503)
        return _page('<a href="/busy/">Busy</a>')

    scan_id = await _crawl(tmp_db, always_busy)
    assert asked["n"] == load_problems.PAGE_TRIES
    assert _row(tmp_db, scan_id, "https://site.test/busy/")["status_code"] == 503
    # Continue scan puts it back, with its tries.
    assert orchestrator.retry_failed_pages(tmp_db, scan_id) == 1
    state = tmp_db.execute(
        "SELECT state, attempts FROM jobs WHERE dedupe_key = ?",
        (orchestrator._dedupe_key(scan_id, "https://site.test/busy/"),),
    ).fetchone()
    assert (state["state"], state["attempts"]) == ("pending", 0)


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_waits")
async def test_a_page_with_no_answer_says_it_timed_out_after_its_tries(
    tmp_db: sqlite3.Connection,
) -> None:
    asked = {"n": 0}

    def slow_page(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/slow/":
            asked["n"] += 1
            raise httpx.ReadTimeout("no answer", request=request)
        return _page('<a href="/slow/">Slow</a>')

    scan_id = await _crawl(tmp_db, slow_page)
    assert asked["n"] == load_problems.PAGE_TRIES
    row = _row(tmp_db, scan_id, "https://site.test/slow/")
    assert row["status_code"] is None
    assert row["load_problem"] == "timed_out"
    listed = {
        page.url: page for page in pages_queries.all_scan_pages(tmp_db, scan_id, sort="url_asc")
    }
    assert listed["https://site.test/slow/"].reason == "timed_out"


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_waits")
async def test_a_bot_check_is_named_saved_once_and_counted_for_continue(
    tmp_db: sqlite3.Connection,
) -> None:
    asked = {"n": 0}

    def guarded(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/guarded/":
            asked["n"] += 1
            return httpx.Response(403, headers={"content-type": "text/html"}, content=CLOUDFLARE)
        return _page('<a href="/guarded/">Guarded</a>')

    scan_id = await _crawl(tmp_db, guarded)
    # The same browser meets the same check: not tried again in the run.
    assert asked["n"] == 1
    row = _row(tmp_db, scan_id, "https://site.test/guarded/")
    assert (row["status_code"], row["load_problem"], row["bot_check"]) == (
        403,
        "bot_check",
        "cloudflare",
    )
    scan = dict(tmp_db.execute("SELECT * FROM scans WHERE id = ?", (scan_id,)).fetchone())
    options = continuing.continue_options(tmp_db, scan)
    assert options is not None
    assert options.pages_failed == 1
    assert [
        (count.reason, count.bot_check, count.pages, count.tried_again)
        for count in options.pages_not_scanned
    ] == [("bot_check", "cloudflare", 1, True)]
    assert options.browser_window == "hidden"


def test_continue_s_browser_window_choice_is_sent_as_new_scan_sends_it() -> None:
    form: dict[str, Any] = {"show_browser": False, "minimize_browser": False}
    continuing.apply_choices(
        form, continuing.ContinueScanRequest(visit_pages=True, browser_window="shown")
    )
    assert form == {"show_browser": True, "minimize_browser": False}
    continuing.apply_choices(
        form, continuing.ContinueScanRequest(visit_pages=True, browser_window="minimized")
    )
    assert form == {"show_browser": True, "minimize_browser": True}
    # Left out: the report's own.
    continuing.apply_choices(form, continuing.ContinueScanRequest(visit_pages=True))
    assert form == {"show_browser": True, "minimize_browser": True}


def test_a_start_page_stopped_by_a_bot_check_is_named_for_the_notice(
    tmp_db: sqlite3.Connection,
) -> None:
    from audit.web import server

    scan_id = _scan(tmp_db)
    tmp_db.execute(
        "INSERT INTO pages (scan_id, url_normalized, status_code, render_mode, title, "
        "load_problem, bot_check) VALUES (?, 'https://s.test/', 403, 'js', 'Just a moment...', "
        "'bot_check', 'cloudflare')",
        (scan_id,),
    )
    blocked = server._detect_blocked_scan(
        tmp_db, scan_id, {"seed_url": "https://s.test/", "page_count": 1}
    )
    assert blocked is not None
    assert (blocked["bot_check"], blocked["bot_check_service"]) == (True, "cloudflare")


# --- real pages batch (tests/real_pages/bot_check_pages.py, 2026-12-19) --------
#
# Cut-down copies of what real sites answered, with their ids and cookies
# left out. dribbble.com's AWS WAF check was missed before the header rule.

_CLOUDFLARE_2026 = (
    b'<!DOCTYPE html><html lang="en-US"><head><title>Just a moment...</title></head><body>'
    b"<noscript>Enable JavaScript and cookies to continue</noscript>"
    b"<script>(function(){window._cf_chl_opt = {cvId: '3'};}());</script></body></html>"
)
_DATADOME_2026 = (
    b'<html lang="en"><head><title>tripadvisor.com</title></head><body style="margin:0">'
    b'<p id="cmsg">Please enable JS and disable any ad blocker</p>'
    b"<script data-cfasync=\"false\">var dd={'rt':'i','host':'geo.captcha-delivery.com'}</script>"
    b'<script data-cfasync="false" src="https://ct.captcha-delivery.com/i.js"></script>'
    b"</body></html>"
)


def test_real_cloudflare_check_is_caught_by_its_words_and_by_its_header() -> None:
    # producthunt.com, stackoverflow.com, npmjs.com, w3.org.
    assert bot_check_service(403, _CLOUDFLARE_2026) == "cloudflare"
    header = bot_check_from_headers({"server": "cloudflare", "cf-mitigated": "challenge"})
    assert header == "cloudflare"
    assert bot_check_service(403, b"", header=header) == "cloudflare"


def test_real_datadome_check_is_caught_by_its_words() -> None:
    # tripadvisor.com, leboncoin.fr. Its x-datadome header marks every
    # answer from such a site, so it is not read.
    assert bot_check_service(403, _DATADOME_2026) == "datadome"
    assert bot_check_from_headers({"x-datadome": "protected"}) is None


def test_real_aws_waf_check_with_an_empty_page_is_caught_by_its_header() -> None:
    # dribbble.com/tags/accessibility: HTTP 202, no body at all.
    assert bot_check_service(202, b"") is None  # what the words alone say
    header = bot_check_from_headers({"server": "awselb/2.0", "x-amzn-waf-action": "challenge"})
    assert header == "aws_waf"
    assert bot_check_service(202, b"", header=header) == "aws_waf"
    assert bot_check_from_headers({"x-amzn-waf-action": "captcha"}) == "aws_waf"


@pytest.mark.asyncio
async def test_a_plain_fetch_keeps_the_check_s_header_for_the_crawl() -> None:
    from audit.crawler.fetcher import StaticFetcher

    def waf(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            202,
            headers={"x-amzn-waf-action": "challenge", "content-type": "text/html"},
            content=b"",
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(waf)) as client:
        result = await StaticFetcher(client).fetch("https://dribbble.test/tags/a")
    assert result.bot_check_header == "aws_waf"
    assert problem_of_answer(result, sent_to_sign_in=False) == ("bot_check", "aws_waf")
