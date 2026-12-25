"""The line of scans waiting to start (audit.web.scan_queue), kept in the
database (audit.db.waiting_scans, migration 0056) so it outlives a quit."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from audit.config import Settings
from audit.crawler.orchestrator import CrawlConfig
from audit.crawler.search import SearchConfig
from audit.db import waiting_scans
from audit.db.schema import connect
from audit.web.continuing import ContinueScanRequest
from audit.web.scan_queue import (
    ScanQueue,
    WaitingFullError,
    WaitingScan,
    WaitingUnavailableError,
    config_for,
)
from audit.web.scan_settings import build_crawl_config, new_scan_form
from audit.web.start_address import StartChoice, with_start


@pytest.fixture
def db_path(tmp_path: Path, migrate_db: Callable[[sqlite3.Connection], None]) -> Path:
    path = tmp_path / "audit.db"
    conn = connect(path)
    migrate_db(conn)
    conn.close()
    return path


def _line(db_path: Path, **kwargs: Any) -> ScanQueue:
    """A line on ``db_path``. A second one on the same file is Axcess opened
    again after a quit."""
    return ScanQueue(lambda: connect(db_path), **kwargs)


def _form(url: str, *, search: SearchConfig | None = None, **body: Any) -> dict[str, Any]:
    return new_scan_form(
        body, url=url, search=search, static_only=False, scan_engine="axe", wcag_version="2.2"
    )


def _add(line: ScanQueue, url: str, **body: Any) -> WaitingScan:
    form = _form(url, **body)
    return line.add_new(build_crawl_config(form, Settings()), form=form, start=None)


def _report(db_path: Path) -> int:
    conn = connect(db_path)
    with conn:
        cursor = conn.execute(
            "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'interrupted', '{}')",
            ("https://a.example/",),
        )
    conn.close()
    return int(cursor.lastrowid or 0)


def _stored_text(db_path: Path) -> str:
    """Everything the line wrote, as text."""
    conn = connect(db_path)
    rows = conn.execute("SELECT * FROM waiting_scans").fetchall()
    conn.close()
    return repr([tuple(row) for row in rows])


def test_scans_start_in_the_order_they_were_added(db_path: Path) -> None:
    line = _line(db_path)
    first = _add(line, "https://a.example/")
    second = _add(line, "https://b.example/")

    assert [view.place for view in line.views(hide_sign_in=False)] == [1, 2]
    assert line.next() == first
    assert line.view(second).place == 1
    assert line.next() == second
    assert line.next() is None


def test_a_scan_of_an_address_with_wildcards_waits_under_the_address_as_typed(
    db_path: Path,
) -> None:
    """The name its report will have, not that of the site it starts at."""
    form = _form("https://a.example/")
    start = StartChoice(seed_url="https://a.example/", host_pattern="*.a.example", subdomains=True)
    config = with_start(build_crawl_config(form, Settings()), start)
    line = _line(db_path)
    entry = line.add_new(config, form=form, start=start)

    assert line.view(entry).address == "https://*.a.example/"


def test_a_cancelled_scan_leaves_the_line_and_the_rest_move_up(db_path: Path) -> None:
    line = _line(db_path)
    first = _add(line, "https://a.example/")
    second = _add(line, "https://b.example/")

    assert line.cancel(first.id) is True
    assert line.cancel(first.id) is False
    assert [view.id for view in line.views(hide_sign_in=False)] == [second.id]
    assert line.view(second).place == 1


def test_a_scan_taken_by_one_request_is_not_started_by_another(db_path: Path) -> None:
    line = _line(db_path)
    first = _add(line, "https://a.example/")
    second = _add(line, "https://b.example/")

    assert line.take(first) is True
    assert line.take(first) is False
    assert line.next() == second


def test_the_line_has_a_limit(db_path: Path) -> None:
    line = _line(db_path, max_waiting=2)
    _add(line, "https://a.example/")
    _add(line, "https://b.example/")
    with pytest.raises(WaitingFullError):
        _add(line, "https://c.example/")


def test_quitting_keeps_the_line_for_when_axcess_opens_again(db_path: Path) -> None:
    line = _line(db_path)
    first = _add(line, "https://a.example/")
    second = _add(line, "https://b.example/")

    assert line.close() == (2, 0)
    # Closed: the scan stopped by the quit starts none, and none is added.
    assert line.next() is None
    with pytest.raises(WaitingUnavailableError):
        _add(line, "https://c.example/")

    reopened = _line(db_path)
    assert reopened.forget_unstartable() == 0
    views = reopened.views(hide_sign_in=False)
    assert [view.id for view in views] == [first.id, second.id]
    assert all(view.kept_if_axcess_quits for view in views)
    assert reopened.next() == first


def test_a_database_without_the_line_refuses_as_before(tmp_path: Path) -> None:
    line = _line(tmp_path / "empty.db")

    assert len(line) == 0
    assert line.waiting() == ()
    with pytest.raises(WaitingUnavailableError):
        _add(line, "https://a.example/")


def test_a_waiting_scan_is_built_again_from_its_choices(db_path: Path) -> None:
    search = SearchConfig.model_validate(
        {
            "confirmed": True,
            "page_url": "https://user:secret@a.example/search",
            "fields": [{"target": "Search", "value": "parking"}],
        }
    )
    form = _form("https://a.example/", search=search, max_pages=25, max_depth=4)
    start = StartChoice(seed_url="https://a.example/", host_pattern="*.a.example", subdomains=True)
    _line(db_path).add_new(build_crawl_config(form, Settings()), form=form, start=start)

    entry = _line(db_path).next()
    assert entry is not None
    config = config_for(entry, Settings(), start_sign_in=None)

    assert config.seed_url == "https://a.example/"
    assert config.max_pages == 25
    assert config.max_depth == 4
    assert config.host_pattern == "*.a.example"
    assert config.allow_subdomains is True
    assert config.search is not None
    assert config.search.fields[0].value == "parking"
    # A search page's user name and password are not saved either.
    assert config.search.page_url == "https://a.example/search"
    assert "secret" not in _stored_text(db_path)


def test_a_start_address_password_is_never_saved_and_hidden_from_programs(
    db_path: Path,
) -> None:
    line = _line(db_path)
    signed = _add(line, "https://user:secret@a.example/")
    public = _add(line, "https://b.example/")

    assert signed.made_with_sign_in is True
    assert signed.address == "https://a.example/"
    assert "secret" not in repr(signed)
    assert "secret" not in _stored_text(db_path)
    assert "secret" not in str(line.views(hide_sign_in=False))
    shown = line.views(hide_sign_in=True)
    # The hidden one keeps its place, so the next one's place stays true.
    assert [(view.id, view.place) for view in shown] == [(public.id, 2)]
    assert line.view(signed).kept_if_axcess_quits is False

    # Within this run, the sign-in is still in memory when its turn comes.
    entry = line.next()
    assert entry == signed
    assert entry is not None
    sign_in = line.start_sign_in(entry)
    assert sign_in is not None
    config = config_for(entry, Settings(), start_sign_in=sign_in)
    assert config.start_sign_in is sign_in
    assert config.seed_url == "https://a.example/"


def test_quitting_forgets_only_the_scans_that_need_a_password(db_path: Path) -> None:
    line = _line(db_path)
    _add(line, "https://user:secret@a.example/")
    public = _add(line, "https://b.example/")

    assert line.close() == (1, 1)
    assert [entry.id for entry in _line(db_path).waiting()] == [public.id]


def test_opening_forgets_a_password_scan_a_crash_left_behind(db_path: Path) -> None:
    _add(_line(db_path), "https://user:secret@a.example/")
    # No close(): the last process ended without quitting properly.

    reopened = _line(db_path)
    assert reopened.forget_unstartable() == 1
    assert reopened.waiting() == ()


def test_a_waiting_continue_keeps_no_password(db_path: Path) -> None:
    report = _report(db_path)
    line = _line(db_path)
    request = ContinueScanRequest(user_name="me", password="secret", max_pages=40)
    config = CrawlConfig(seed_url="https://me:secret@a.example/")
    entry = line.add_continue(config, scan_id=report, request=request)

    assert entry.request is not None
    assert entry.request.password is None
    assert entry.request.user_name is None
    assert entry.request.max_pages == 40
    assert entry.made_with_sign_in is True
    assert "secret" not in _stored_text(db_path)
    assert line.continuing(report) == entry
    assert line.continuing(report + 1) is None
    # Within this run, the password is still in memory when its turn comes,
    # and taken once.
    assert line.continue_request(entry) == request
    assert line.continue_request(entry) == entry.request


def test_a_waiting_continue_is_kept_and_goes_with_its_report(db_path: Path) -> None:
    report = _report(db_path)
    line = _line(db_path)
    request = ContinueScanRequest(max_pages=40)
    entry = line.add_continue(
        CrawlConfig(seed_url="https://a.example/"), scan_id=report, request=request
    )
    line.close()

    reopened = _line(db_path)
    kept = reopened.continuing(report)
    assert kept == entry
    assert kept is not None
    assert reopened.continue_request(kept) == request

    conn = connect(db_path)
    with conn:
        conn.execute("DELETE FROM scans WHERE id = ?", (report,))
    conn.close()
    assert reopened.continuing(report) is None
    assert reopened.waiting() == ()


def test_a_report_waits_to_continue_once(db_path: Path) -> None:
    report = _report(db_path)
    line = _line(db_path)
    config = CrawlConfig(seed_url="https://a.example/")
    line.add_continue(config, scan_id=report, request=None)
    with pytest.raises(sqlite3.IntegrityError):
        line.add_continue(config, scan_id=report, request=None)


def test_storage_reads_nothing_from_a_database_without_the_table(tmp_path: Path) -> None:
    conn = connect(tmp_path / "empty.db")
    assert waiting_scans.has_table(conn) is False
    assert waiting_scans.count(conn) == 0
    assert waiting_scans.rows(conn) == []
    assert waiting_scans.get(conn, 1) is None
    assert waiting_scans.for_report(conn, 1) is None
    assert waiting_scans.take(conn, 1) is False
    assert waiting_scans.forget_needing_sign_in(conn) == 0
    conn.close()


def test_a_cut_off_scan_goes_to_the_front_of_the_line(db_path: Path) -> None:
    """Put there while Axcess quits, so on a closed line, and past the limit:
    it was running, and waited for nobody (2026-12-22)."""
    line = _line(db_path, max_waiting=1)
    _add(line, "https://b.example/")
    line.close()
    report = _report(db_path)
    request = ContinueScanRequest(max_pages=3)
    assert line.put_first(scan_id=report, address="https://a.example/", request=request)
    # Once is enough: it waits already.
    assert not line.put_first(scan_id=report, address="https://a.example/", request=request)

    opened = _line(db_path, max_waiting=1)
    assert [(v.address, v.place) for v in opened.views(hide_sign_in=False)] == [
        ("https://a.example/", 1),
        ("https://b.example/", 2),
    ]
    first = opened.next()
    assert first is not None
    assert (first.continues_report, first.carries_on) == (report, True)
    assert opened.continue_request(first) == request
    # Taken out by ``next``, so no other request can start it too.
    assert not opened.take(first)
    second = opened.next()
    assert second is not None and not second.carries_on


def test_without_the_table_a_cut_off_scan_is_left_not_finished(tmp_path: Path) -> None:
    line = _line(tmp_path / "old.db")
    assert not line.put_first(
        scan_id=1, address="https://a.example/", request=ContinueScanRequest()
    )
