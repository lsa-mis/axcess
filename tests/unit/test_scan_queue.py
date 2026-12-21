"""The line of scans waiting to start (audit.web.scan_queue)."""

from __future__ import annotations

import pytest

from audit.crawler.orchestrator import CrawlConfig
from audit.web.continuing import ContinueScanRequest
from audit.web.scan_queue import ScanQueue, WaitingFullError


def _config(seed: str) -> CrawlConfig:
    return CrawlConfig(seed_url=seed)


def test_scans_start_in_the_order_they_were_added() -> None:
    line = ScanQueue()
    first = line.add(_config("https://a.example/"))
    second = line.add(_config("https://b.example/"))

    assert [view.place for view in line.views(hide_sign_in=False)] == [1, 2]
    assert line.next() is first
    assert line.view(second).place == 1
    assert line.next() is second
    assert line.next() is None


def test_a_cancelled_scan_leaves_the_line_and_the_rest_move_up() -> None:
    line = ScanQueue()
    first = line.add(_config("https://a.example/"))
    second = line.add(_config("https://b.example/"))

    assert line.cancel(first.id) is first
    assert line.cancel(first.id) is None
    assert [view.id for view in line.views(hide_sign_in=False)] == [second.id]
    assert line.view(second).place == 1


def test_the_line_has_a_limit() -> None:
    line = ScanQueue(max_waiting=2)
    line.add(_config("https://a.example/"))
    line.add(_config("https://b.example/"))
    with pytest.raises(WaitingFullError):
        line.add(_config("https://c.example/"))


def test_quitting_forgets_the_line_and_takes_no_more() -> None:
    line = ScanQueue()
    line.add(_config("https://a.example/"))

    assert line.close() == 1
    assert line.next() is None
    with pytest.raises(WaitingFullError):
        line.add(_config("https://b.example/"))


def test_a_start_address_sign_in_is_never_shown_and_hidden_from_programs() -> None:
    line = ScanQueue()
    signed = line.add(_config("https://user:secret@a.example/"))
    public = line.add(_config("https://b.example/"))

    assert signed.made_with_sign_in is True
    assert signed.address == "https://a.example/"
    assert "secret" not in repr(signed)
    shown = line.views(hide_sign_in=True)
    # The hidden one keeps its place, so the next one's place stays true.
    assert [(view.id, view.place) for view in shown] == [(public.id, 2)]
    assert "secret" not in str(line.views(hide_sign_in=False))


def test_a_waiting_continue_keeps_no_password() -> None:
    line = ScanQueue()
    request = ContinueScanRequest(user_name="me", password="secret")
    entry = line.add(_config("https://a.example/"), continues_report=7, request=request)

    assert entry.request is not None
    assert entry.request.password is None
    assert entry.request.user_name is None
    assert line.continuing(7) is entry
    assert line.continuing(8) is None
