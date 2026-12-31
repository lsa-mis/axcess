"""Continue scan for the pages and documents a report missed (2026-12-18).

Since 2026-12-19 a run may sign in to Google, and then also checks the
Google files that needed a sign-in.

audit.web.continuing: any report that missed pages (over its page limit,
not reached before it was stopped, beyond its link depth) or documents
(over the document limit, not checked before it ended, no answer in time)
can be continued, with this run's own limits. audit.db.scan_runs keeps each
run, because a run's limits count that run only. Every count and every
queued address stays within one report.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from audit.crawler import orchestrator
from audit.crawler.orchestrator import CrawlConfig
from audit.crawler.page_progress import PageProgress
from audit.db import crawl_coverage, queue, scan_runs
from audit.db.reports import scan_coverage
from audit.web import continuing
from audit.web.scan_settings import PUBLIC_MAX_PAGES

SEED = "https://continue.example.test/"
MIGRATION = Path(__file__).parents[2] / "src/audit/db/migrations/0053_scan_runs"


def _scan(
    conn: sqlite3.Connection,
    status: str = "completed",
    *,
    config: dict[str, Any] | None = None,
    page_count: int = 0,
) -> int:
    stored = {"max_pages": 2, "max_depth": 2, "max_documents": 1, **(config or {})}
    cur = conn.execute(
        "INSERT INTO scans (seed_url, status, page_count, config_json, finished_at) "
        "VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)",
        (SEED, status, page_count, json.dumps(stored)),
    )
    return int(cur.lastrowid or 0)


def _page(conn: sqlite3.Connection, scan_id: int, url: str) -> None:
    conn.execute(
        "INSERT INTO pages (scan_id, url_normalized, status_code, render_mode) "
        "VALUES (?, ?, 200, 'static')",
        (scan_id, url),
    )
    crawl_coverage.set_outcome(conn, scan_id=scan_id, url=url, outcome="visited", depth=0)


def _known(
    conn: sqlite3.Connection, scan_id: int, path: str, depth: int, via: crawl_coverage.Via = "link"
) -> str:
    url = SEED + path
    crawl_coverage.note_known(conn, scan_id=scan_id, url=url, depth=depth, via=via)
    return url


def _file(conn: sqlite3.Connection, scan_id: int, name: str, reason: str | None) -> int:
    cur = conn.execute(
        "INSERT INTO linked_files (scan_id, url, file_type, found_by, status, reason) "
        "VALUES (?, ?, 'pdf', 'extension', ?, ?)",
        (scan_id, SEED + name, "could_not_check" if reason else "not_sure", reason),
    )
    return int(cur.lastrowid or 0)


def _row(conn: sqlite3.Connection, scan_id: int) -> dict[str, Any]:
    return dict(conn.execute("SELECT * FROM scans WHERE id = ?", (scan_id,)).fetchone())


def _queued(conn: sqlite3.Connection, scan_id: int) -> list[tuple[str, int]]:
    rows = conn.execute(
        "SELECT json_extract(payload_json, '$.url'), json_extract(payload_json, '$.depth') "
        "FROM jobs WHERE state = 'pending' AND json_extract(payload_json, '$.scan_id') = ? "
        "ORDER BY id",
        (scan_id,),
    ).fetchall()
    return [(str(r[0]), int(r[1])) for r in rows]


def _limited_report(conn: sqlite3.Connection) -> int:
    """A finished report that stopped at its page limit of 2, with more found."""
    scan_id = _scan(conn, page_count=2)
    _page(conn, scan_id, SEED)
    _page(conn, scan_id, SEED + "a")
    _known(conn, scan_id, "b", 1)
    _known(conn, scan_id, "c", 2)
    _known(conn, scan_id, "deep", 3)
    _known(conn, scan_id, "deeper", 4)
    _known(conn, scan_id, "only-in-sitemap", 1, via="sitemap")
    return scan_id


# --- what a report missed ------------------------------------------------------


def test_the_page_limit_starts_high_enough_for_the_pages_waiting() -> None:
    # "131 pages not visited yet, continue scan" on a 30-page report.
    assert continuing.starting_page_limit(30, 131) == 131
    # Never lower than the report's own: the run visits pages it finds too.
    assert continuing.starting_page_limit(30, 5) == 30
    assert continuing.starting_page_limit(None, 131) is None
    assert continuing.starting_page_limit(30, 10**6) == PUBLIC_MAX_PAGES


def test_a_run_left_without_a_page_limit_starts_where_the_dialog_does(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id = _limited_report(tmp_db)
    options = continuing.continue_options(tmp_db, _row(tmp_db, scan_id))
    assert options is not None
    form: dict[str, Any] = {"max_pages": 2, "max_depth": 2, "max_documents": 1}
    continuing.apply_starting_page_limit(form, None, options)
    continuing.apply_choices(form, None)
    assert form["max_pages"] == 3
    # The person's own choice is put over it.
    chosen: dict[str, Any] = {"max_pages": 2, "max_depth": 2, "max_documents": 1}
    request = continuing.ContinueScanRequest(max_pages=1)
    continuing.apply_starting_page_limit(chosen, request, options)
    continuing.apply_choices(chosen, request)
    assert chosen["max_pages"] == 1
    # A run that visits no page keeps the report's page limit.
    kept: dict[str, Any] = {"max_pages": 2, "max_depth": 2, "max_documents": 1}
    continuing.apply_starting_page_limit(
        kept, continuing.ContinueScanRequest(visit_pages=False), options
    )
    assert kept["max_pages"] == 2


def test_unvisited_pages_are_shallowest_first_and_a_folder_twin_once(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id = _scan(tmp_db)
    _known(tmp_db, scan_id, "deep", 3)
    _known(tmp_db, scan_id, "guides", 1)
    _known(tmp_db, scan_id, "guides/", 1)
    _known(tmp_db, scan_id, "map", 1, via="sitemap")
    pages = crawl_coverage.unvisited_pages(tmp_db, scan_id=scan_id)
    assert [(p.url, p.min_depth, p.linked) for p in pages] == [
        (SEED + "guides/", 1, True),
        (SEED + "map", 1, False),
        (SEED + "deep", 3, True),
    ]


def test_a_report_stopped_at_its_page_limit_can_be_continued(tmp_db: sqlite3.Connection) -> None:
    scan_id = _limited_report(tmp_db)
    _file(tmp_db, scan_id, "over.pdf", "limit")
    _file(tmp_db, scan_id, "slow.pdf", "timed_out")
    _file(tmp_db, scan_id, "cut.pdf", "not_checked")
    _file(tmp_db, scan_id, "locked.pdf", "password")
    _file(tmp_db, scan_id, "fine.pdf", None)

    options = continuing.continue_options(tmp_db, _row(tmp_db, scan_id))

    assert options is not None and not options.site_sign_in
    # b, c and the sitemap's page are within the link depth of 2.
    assert options.pages_waiting == 3
    assert [(d.depth, d.pages) for d in options.pages_beyond_depth] == [(3, 1), (4, 1)]
    assert (options.documents.limit, options.documents.timed_out) == (1, 1)
    assert (options.documents.not_checked, options.documents.waiting) == (1, 0)
    # The page limit of 2 is raised to the 3 pages waiting, so continuing at
    # once visits them all (the developer, 2026-12-19).
    assert (options.max_pages, options.max_depth, options.max_documents) == (3, 2, 1)
    # "Not finished" is still only a report Axcess closed mid-scan.
    assert not continuing.can_continue(tmp_db, scan_id)
    assert continuing.can_continue_report(tmp_db, _row(tmp_db, scan_id))


@pytest.mark.parametrize("status", ["completed", "interrupted", "failed"])
def test_a_report_that_missed_nothing_has_nothing_to_continue(
    tmp_db: sqlite3.Connection, status: str
) -> None:
    scan_id = _scan(tmp_db, status, page_count=1)
    _page(tmp_db, scan_id, SEED)
    options = continuing.continue_options(tmp_db, _row(tmp_db, scan_id))
    assert options is not None and options.missed() == 0
    assert not continuing.can_continue_report(tmp_db, _row(tmp_db, scan_id))


def test_a_running_report_has_no_options(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan(tmp_db, "running")
    _known(tmp_db, scan_id, "b", 1)
    assert continuing.continue_options(tmp_db, _row(tmp_db, scan_id)) is None


def test_a_sign_in_report_is_continued_after_a_new_sign_in(tmp_db: sqlite3.Connection) -> None:
    """Until 2026-12-22 it could not be: its signed-in browser had closed."""
    scan_id = _scan(tmp_db, "interrupted", config={"resumable": False, "browser_only": True})
    _known(tmp_db, scan_id, "b", 1)
    options = continuing.continue_options(tmp_db, _row(tmp_db, scan_id))
    assert options is not None and options.pages_waiting == 1
    assert options.site_sign_in
    assert continuing.can_continue_report(tmp_db, _row(tmp_db, scan_id))


def test_a_page_the_scan_stopped_in_the_middle_of_is_finished(tmp_db: sqlite3.Connection) -> None:
    """It is in the report, so it is not among the pages the report missed."""
    scan_id = _scan(tmp_db, "interrupted", page_count=2)
    _page(tmp_db, scan_id, SEED)
    _page(tmp_db, scan_id, SEED + "half")
    PageProgress(tmp_db, scan_id=scan_id, url=SEED + "half").mark_saved("page")
    options = continuing.continue_options(tmp_db, _row(tmp_db, scan_id))
    assert options is not None and options.missed()
    assert (options.pages_waiting, options.pages_half_checked) == (0, 1)
    prepared = continuing.prepare_run(
        tmp_db, _row(tmp_db, scan_id), None, CrawlConfig(seed_url=SEED, max_pages=5)
    )
    assert prepared.half_checked_pages == 1
    assert _queued(tmp_db, scan_id) == [(SEED + "half", 0)]


def test_a_half_checked_page_that_is_tried_again_anyway_counts_once(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id = _scan(tmp_db, "interrupted", page_count=1)
    _page(tmp_db, scan_id, SEED + "half")
    PageProgress(tmp_db, scan_id=scan_id, url=SEED + "half").mark_saved("page")
    tmp_db.execute("UPDATE pages SET status_code = NULL, load_problem = 'no_answer'")
    options = continuing.continue_options(tmp_db, _row(tmp_db, scan_id))
    assert options is not None
    assert options.pages_failed + options.pages_half_checked == 1


def test_another_reports_pages_and_documents_do_not_count(tmp_db: sqlite3.Connection) -> None:
    mine = _scan(tmp_db)
    other = _limited_report(tmp_db)
    _file(tmp_db, other, "over.pdf", "limit")
    queue.enqueue(tmp_db, "fetch", {"scan_id": other, "url": SEED + "x", "depth": 1})
    tmp_db.execute("UPDATE jobs SET state = 'failed'")
    options = continuing.continue_options(tmp_db, _row(tmp_db, mine))
    assert options is not None and options.missed() == 0


# --- what a run puts in the queue ----------------------------------------------


def test_continuing_queues_the_linked_pages_within_the_depth_shallowest_first(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id = _limited_report(tmp_db)
    over = _file(tmp_db, scan_id, "over.pdf", "limit")
    queue.enqueue(
        tmp_db, "fetch", {"scan_id": scan_id, "url": SEED + "broke", "depth": 1}, dedupe_key="x"
    )
    tmp_db.execute("UPDATE jobs SET state = 'failed'")
    config = CrawlConfig(seed_url=SEED, max_depth=3)

    prepared = continuing.prepare_run(tmp_db, _row(tmp_db, scan_id), None, config)

    # The sitemap-only page is left to the crawl's own sitemap step, and
    # "deeper" (depth 4) is past the new depth of 3.
    assert _queued(tmp_db, scan_id) == [
        (SEED + "broke", 1),
        (SEED + "b", 1),
        (SEED + "c", 2),
        (SEED + "deep", 3),
    ]
    assert (prepared.pages_queued, prepared.failed_pages_retried) == (3, 1)
    assert prepared.documents_reopened == 1
    status = tmp_db.execute("SELECT status FROM linked_files WHERE id = ?", (over,)).fetchone()
    assert status[0] == "pending"
    assert _row(tmp_db, scan_id)["status"] == "running"


def test_a_run_that_leaves_documents_out_reopens_none(tmp_db: sqlite3.Connection) -> None:
    scan_id = _limited_report(tmp_db)
    over = _file(tmp_db, scan_id, "over.pdf", "limit")
    request = continuing.ContinueScanRequest(check_documents=False)
    continuing.prepare_run(
        tmp_db, _row(tmp_db, scan_id), request, CrawlConfig(seed_url=SEED, max_depth=2)
    )
    status = tmp_db.execute("SELECT status FROM linked_files WHERE id = ?", (over,)).fetchone()
    assert status[0] == "could_not_check"
    assert len(_queued(tmp_db, scan_id)) == 2


def test_a_documents_only_run_queues_no_page(tmp_db: sqlite3.Connection) -> None:
    scan_id = _limited_report(tmp_db)
    _file(tmp_db, scan_id, "over.pdf", "limit")
    request = continuing.ContinueScanRequest(visit_pages=False)
    config = CrawlConfig(seed_url=SEED, visit_pages=continuing.visits_pages(request))
    prepared = continuing.prepare_run(tmp_db, _row(tmp_db, scan_id), request, config)
    assert _queued(tmp_db, scan_id) == []
    assert prepared.documents_reopened == 1
    assert not orchestrator._reads_sitemaps(config)


def test_continuing_one_report_queues_nothing_for_another(tmp_db: sqlite3.Connection) -> None:
    mine = _limited_report(tmp_db)
    other = _limited_report(tmp_db)
    continuing.prepare_run(tmp_db, _row(tmp_db, mine), None, CrawlConfig(seed_url=SEED))
    assert _queued(tmp_db, other) == []


# --- the person's choices ---------------------------------------------------------


def test_a_run_must_visit_pages_or_check_documents() -> None:
    request = continuing.ContinueScanRequest(visit_pages=False, check_documents=False)
    assert continuing.choice_refusal(request) == (
        ["visit_pages", "check_documents"],
        continuing.NOTHING_CHOSEN,
    )
    assert continuing.choice_refusal(None) is None


def test_a_limit_out_of_range_is_refused_by_name() -> None:
    refused = continuing.choice_refusal(continuing.ContinueScanRequest(max_depth=99))
    assert refused is not None and refused[0] == ["max_depth"]
    assert "Max link depth" in refused[1]


def test_the_run_limits_replace_only_the_parts_it_keeps() -> None:
    form: dict[str, Any] = {"max_pages": 2, "max_depth": 2, "max_documents": 1}
    continuing.apply_choices(
        form, continuing.ContinueScanRequest(max_pages=50, max_depth=4, all_documents=True)
    )
    assert form == {"max_pages": 50, "max_depth": 4, "max_documents": None}

    kept: dict[str, Any] = {"max_pages": 2, "max_depth": 2, "max_documents": 1}
    continuing.apply_choices(
        kept, continuing.ContinueScanRequest(visit_pages=False, max_pages=50, max_depth=4)
    )
    assert kept == {"max_pages": 2, "max_depth": 2, "max_documents": 1}


# --- a run signed in to Google (2026-12-19) ----------------------------------------

DOC = "https://docs.google.com/document/d/1ZgSJQ3EuyzIiNEN2C2xdgm_eAQ2sVBkGIBLPiWEBMkE/edit"


def _google_file(
    conn: sqlite3.Connection, scan_id: int, *, file_type: str = "google_doc", status: int = 401
) -> int:
    """A Google file that sent Google's sign-in page (HTTP 401), or another error."""
    cur = conn.execute(
        "INSERT INTO linked_files (scan_id, url, file_type, found_by, status, reason, "
        "http_status) VALUES (?, ?, ?, 'host', 'could_not_check', 'http_error', ?)",
        (scan_id, f"{DOC}?{file_type}{status}", file_type, status),
    )
    return int(cur.lastrowid or 0)


def _status(conn: sqlite3.Connection, file_id: int) -> str:
    row = conn.execute("SELECT status FROM linked_files WHERE id = ?", (file_id,)).fetchone()
    return str(row[0])


def test_a_report_counts_the_google_files_that_need_a_sign_in(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan(tmp_db)
    _google_file(tmp_db, scan_id)
    _google_file(tmp_db, scan_id, file_type="google_drive")
    _google_file(tmp_db, scan_id, status=404)  # a broken link: no sign-in helps
    # A PDF behind the site's own sign-in: a Google sign-in does not open it.
    tmp_db.execute(
        "INSERT INTO linked_files (scan_id, url, file_type, found_by, status, reason, "
        "http_status) VALUES (?, ?, 'pdf', 'extension', 'could_not_check', 'http_error', 401)",
        (scan_id, SEED + "private.pdf"),
    )
    other = _scan(tmp_db)
    _google_file(tmp_db, other)
    options = continuing.continue_options(tmp_db, _row(tmp_db, scan_id))
    assert options is not None
    assert options.documents.google_sign_in == 2
    # Only those files are left, and they make the report one to continue.
    assert options.missed() == 2
    assert continuing.can_continue_report(tmp_db, _row(tmp_db, scan_id))


def test_only_a_run_signed_in_to_google_reopens_them(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan(tmp_db, "interrupted")
    google = _google_file(tmp_db, scan_id)
    broken = _google_file(tmp_db, scan_id, status=404)
    without = continuing.prepare_run(
        tmp_db, _row(tmp_db, scan_id), None, CrawlConfig(seed_url=SEED)
    )
    assert without.documents_reopened == 0
    assert _status(tmp_db, google) == "could_not_check"

    tmp_db.execute("UPDATE scans SET status = 'interrupted' WHERE id = ?", (scan_id,))
    request = continuing.ContinueScanRequest(google_sign_in=True)
    signed_in = continuing.prepare_run(
        tmp_db, _row(tmp_db, scan_id), request, CrawlConfig(seed_url=SEED, google_sign_in=True)
    )
    assert signed_in.documents_reopened == 1
    assert (_status(tmp_db, google), _status(tmp_db, broken)) == ("pending", "could_not_check")


def test_a_google_sign_in_needs_the_documents() -> None:
    request = continuing.ContinueScanRequest(check_documents=False, google_sign_in=True)
    assert continuing.choice_refusal(request) == (
        ["google_sign_in"],
        continuing.GOOGLE_NEEDS_DOCUMENTS,
    )


def test_a_run_waiting_for_google_keeps_no_start_address_password() -> None:
    request = continuing.ContinueScanRequest(
        user_name="ada", password="s3cret", google_sign_in=True
    )
    waiting = continuing.ContinueAfterSignIn.waiting(7, request, CrawlConfig(seed_url=SEED))
    assert waiting.request is not None
    assert (waiting.request.user_name, waiting.request.password) == (None, None)
    assert waiting.request.google_sign_in is True
    assert waiting.scan_id == 7


# --- each run, and how the report says it ended -----------------------------------


def test_the_migration_gives_every_report_its_first_run(tmp_db: sqlite3.Connection) -> None:
    tmp_db.executescript(MIGRATION.with_suffix(".rollback.sql").read_text())
    scan_id = _scan(tmp_db, config={"max_pages": 40, "max_depth": 3, "max_documents": 7})
    tmp_db.execute(
        "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'completed', ?)",
        (SEED, "not json"),
    )
    tmp_db.executescript(MIGRATION.with_suffix(".sql").read_text())
    rows = tmp_db.execute("SELECT * FROM scan_runs ORDER BY scan_id").fetchall()
    assert [(r["scan_id"], r["run"]) for r in rows] == [(scan_id, 1), (scan_id + 1, 1)]
    assert (rows[0]["max_pages"], rows[0]["max_depth"], rows[0]["max_documents"]) == (40, 3, 7)
    assert rows[1]["max_pages"] is None
    assert all(r["finished_at"] is None for r in rows)


def test_each_run_keeps_its_own_limits_and_pages(tmp_db: sqlite3.Connection) -> None:
    scan_id = _limited_report(tmp_db)
    assert scan_runs.begin(tmp_db, scan_id, max_pages=2, max_depth=2, max_documents=1) == 1
    # The same run taken over again adds nothing.
    assert scan_runs.begin(tmp_db, scan_id, max_pages=2, max_depth=2, max_documents=1) == 1
    scan_runs.close_latest(tmp_db, scan_id, ended="page_limit")
    assert scan_runs.begin(tmp_db, scan_id, max_pages=50, max_depth=3, max_documents=None) == 2
    _page(tmp_db, scan_id, SEED + "b")
    tmp_db.execute("UPDATE scans SET page_count = 3 WHERE id = ?", (scan_id,))

    coverage = scan_coverage(tmp_db, _row(tmp_db, scan_id), page_count=3)

    first, second = coverage.runs
    assert (first.ended, first.page_limit, first.pages_added) == ("page_limit", 2, 2)
    assert (second.page_limit, second.document_limit, second.pages_at_start) == (50, None, 2)
    assert second.pages_added == 1
    # 3 pages is over the first run's limit of 2, but the latest run added
    # 1 of its 50: it visited every page it was allowed to.
    assert coverage.ended == "all_found"
    assert (coverage.run_page_limit(), coverage.pages_this_run()) == (50, 1)


def test_a_documents_only_run_keeps_the_pages_ending(tmp_db: sqlite3.Connection) -> None:
    scan_id = _limited_report(tmp_db)
    scan_runs.begin(tmp_db, scan_id, max_pages=2, max_depth=2, max_documents=1)
    scan_runs.close_latest(tmp_db, scan_id, ended="page_limit")
    scan_runs.begin(tmp_db, scan_id, max_pages=0, max_depth=2, max_documents=10)
    coverage = scan_coverage(tmp_db, _row(tmp_db, scan_id), page_count=2)
    assert coverage.ended == "page_limit"
    assert coverage.runs[-1].page_limit == 0


def test_continuing_closes_the_run_that_ends(tmp_db: sqlite3.Connection) -> None:
    scan_id = _limited_report(tmp_db)
    scan_runs.begin(tmp_db, scan_id, max_pages=2, max_depth=2, max_documents=1)
    prepared = continuing.prepare_run(
        tmp_db, _row(tmp_db, scan_id), None, CrawlConfig(seed_url=SEED)
    )
    first = scan_runs.rows(tmp_db, scan_id)[0]
    assert (first["ended"], first["pages_at_end"]) == ("page_limit", 2)
    assert first["finished_at"] is not None
    assert prepared.run == 2


def test_a_report_with_no_run_recorded_gets_its_first_before_continuing(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id = _limited_report(tmp_db)
    tmp_db.execute("DELETE FROM scan_runs WHERE scan_id = ?", (scan_id,))
    continuing.prepare_run(tmp_db, _row(tmp_db, scan_id), None, CrawlConfig(seed_url=SEED))
    runs = scan_runs.rows(tmp_db, scan_id)
    assert [(r["run"], r["ended"]) for r in runs] == [(1, "page_limit")]


# --- a run cut off when Axcess closed (2026-12-22) -----------------------------


def _cut_off(
    conn: sqlite3.Connection,
    *,
    max_pages: int | None = 5,
    max_documents: int | None = 3,
    pages: int = 2,
    waiting: bool = True,
    documents: bool = True,
) -> int:
    """A run Axcess closed on, after it saved ``pages`` pages."""
    scan_id = _scan(conn, "interrupted", config={"linked_files_enabled": documents})
    scan_runs.begin(conn, scan_id, max_pages=max_pages, max_depth=2, max_documents=max_documents)
    for number in range(pages):
        _page(conn, scan_id, f"{SEED}{number}")
    if waiting:
        queue.enqueue(conn, "fetch", {"scan_id": scan_id, "url": SEED + "next", "depth": 1})
    return scan_id


def test_a_cut_off_run_carries_on_with_what_its_limits_had_left(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id = _cut_off(tmp_db)
    checked = _file(tmp_db, scan_id, "done.pdf", None)
    tmp_db.execute(
        "UPDATE linked_files SET checked_at = datetime('now', '+1 minute') WHERE id = ?",
        (checked,),
    )
    request = continuing.carry_on(tmp_db, _row(tmp_db, scan_id))
    assert request is not None
    assert (request.visit_pages, request.max_pages, request.max_depth) == (True, 3, 2)
    assert (request.check_documents, request.max_documents) == (True, 2)
    assert continuing.choice_refusal(request) is None


def test_a_cut_off_run_without_limits_carries_on_without_them(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id = _cut_off(tmp_db, max_pages=None, max_documents=None)
    request = continuing.carry_on(tmp_db, _row(tmp_db, scan_id))
    assert request is not None
    assert (request.all_pages, request.max_pages) == (True, None)
    assert (request.all_documents, request.max_documents) == (True, None)


def test_only_the_run_that_was_cut_off_counts_toward_its_limit(
    tmp_db: sqlite3.Connection,
) -> None:
    """A continued run's limit counts the pages that run adds."""
    scan_id = _cut_off(tmp_db, max_pages=2)
    tmp_db.execute("UPDATE pages SET fetched_at = datetime('now', '-1 hour')")
    scan_runs.close_latest(tmp_db, scan_id, ended="page_limit")
    scan_runs.begin(tmp_db, scan_id, max_pages=10, max_depth=3, max_documents=3)
    _page(tmp_db, scan_id, SEED + "added")
    request = continuing.carry_on(tmp_db, _row(tmp_db, scan_id))
    assert request is not None and (request.max_pages, request.max_depth) == (9, 3)


def test_documents_the_person_left_out_stay_out(tmp_db: sqlite3.Connection) -> None:
    scan_id = _cut_off(tmp_db)
    request = continuing.carry_on(tmp_db, _row(tmp_db, scan_id), check_documents=False)
    assert request is not None and not request.check_documents


def test_a_run_cut_off_with_only_documents_left_checks_those(tmp_db: sqlite3.Connection) -> None:
    scan_id = _cut_off(tmp_db, waiting=False)
    assert continuing.carry_on(tmp_db, _row(tmp_db, scan_id)) is None
    _file(tmp_db, scan_id, "cut.pdf", "not_checked")
    request = continuing.carry_on(tmp_db, _row(tmp_db, scan_id))
    assert request is not None
    assert (request.visit_pages, request.check_documents) == (False, True)


def test_a_run_at_its_page_limit_does_not_carry_on(tmp_db: sqlite3.Connection) -> None:
    scan_id = _cut_off(tmp_db, max_pages=2)
    assert continuing.carry_on(tmp_db, _row(tmp_db, scan_id)) is None


def test_a_page_cut_off_during_its_checks_is_not_counted_as_done(
    tmp_db: sqlite3.Connection,
) -> None:
    """It is saved before its last checks. The next run visits it again, so
    it must not take two places in the page limit, nor stay unfinished when
    it was the limit's last page."""
    scan_id = _cut_off(tmp_db, max_pages=2, pages=1, waiting=False)
    _page(tmp_db, scan_id, SEED + "half")
    queue.enqueue(tmp_db, "fetch", {"scan_id": scan_id, "url": SEED + "half", "depth": 1})
    assert queue.lease(tmp_db, "fetch", 120, scan_id=scan_id) is not None
    request = continuing.carry_on(tmp_db, _row(tmp_db, scan_id))
    assert request is not None and (request.visit_pages, request.max_pages) == (True, 1)


def test_a_crash_before_any_page_does_not_carry_on(tmp_db: sqlite3.Connection) -> None:
    """A page that makes Axcess crash must not do it again at every start. A
    quit is the person's own, so there the scan carries on."""
    stuck = _cut_off(tmp_db, pages=0)
    assert continuing.carry_on(tmp_db, _row(tmp_db, stuck), crashed=True) is None
    assert continuing.carry_on(tmp_db, _row(tmp_db, stuck)) is not None
    moved = _cut_off(tmp_db, pages=1)
    assert continuing.carry_on(tmp_db, _row(tmp_db, moved), crashed=True) is not None


def test_a_scan_a_person_stopped_does_not_carry_on(tmp_db: sqlite3.Connection) -> None:
    """Stop empties the queue."""
    scan_id = _cut_off(tmp_db, waiting=False, documents=False)
    _known(tmp_db, scan_id, "missed", 1)
    assert continuing.can_continue_report(tmp_db, _row(tmp_db, scan_id))
    assert continuing.carry_on(tmp_db, _row(tmp_db, scan_id)) is None


@pytest.mark.parametrize("visit_pages", [True, False])
def test_the_pages_being_loaded_when_axcess_closed_are_free_at_once(
    tmp_db: sqlite3.Connection, visit_pages: bool
) -> None:
    """Their workers are gone, but their leases had up to two minutes left: a
    scan continued sooner found no page to take and ended at once (scans 109
    and 111, 2026-12-22)."""
    scan_id, other = _scan(tmp_db, "interrupted"), _scan(tmp_db, "interrupted")
    for scan in (scan_id, other):
        queue.enqueue(tmp_db, "fetch", {"scan_id": scan, "url": SEED + "next", "depth": 1})
    held = [queue.lease(tmp_db, "fetch", 120, scan_id=scan) for scan in (scan_id, other)]
    assert all(held)
    assert queue.lease(tmp_db, "fetch", 120, scan_id=scan_id) is None

    prepared = continuing.prepare_run(
        tmp_db,
        _row(tmp_db, scan_id),
        None,
        CrawlConfig(seed_url=SEED, visit_pages=visit_pages),
    )

    assert prepared.pages_released == 1
    job = queue.lease(tmp_db, "fetch", 120, scan_id=scan_id)
    # The try the closed run used does not count against the page.
    assert job is not None and job.attempts == 1
    # Another scan's pages stay with their workers.
    assert queue.lease(tmp_db, "fetch", 120, scan_id=other) is None
