"""The scan-long Alfa worker's client: snapshot checks and reply parsing.

The worker process itself needs Node and the pinned Alfa packages, so these
tests stop at the boundary: what Axcess accepts from the page, and what it
accepts back from the worker.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from audit.analyzer import alfa_worker
from audit.analyzer.alfa import AlfaError
from audit.analyzer.alfa_worker import AlfaSnapshot, AlfaWorker, _parse_response


class _Target:
    url = "https://example.test/page"

    def __init__(self, returns: Any) -> None:
        self.returns = returns

    async def evaluate(self, expression: str, arg: Any = None) -> Any:
        return self.returns


def _ready_worker(monkeypatch: pytest.MonkeyPatch) -> AlfaWorker:
    worker = AlfaWorker()

    async def started() -> None:
        worker._snapshot_script = "async () => '{}'"

    monkeypatch.setattr(worker, "start", started)
    return worker


_GOOD = json.dumps({"url": "https://example.test/page", "node": {"type": "document"}, "device": {}})


@pytest.mark.asyncio
async def test_snapshot_keeps_a_valid_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    worker = _ready_worker(monkeypatch)

    snap = await worker.snapshot(_Target(_GOOD))

    assert snap == AlfaSnapshot(url="https://example.test/page", payload=_GOOD)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("returned", "reason"),
    [
        (None, "no snapshot"),
        ("not json", "not valid JSON"),
        ('{"node": [], "device": {}}', "unexpected shape"),
        # A page that replaced JSON.stringify to smuggle a second request.
        (_GOOD + '\n{"id": 2}', "not valid JSON"),
    ],
)
async def test_snapshot_refuses_what_the_page_should_not_send(
    monkeypatch: pytest.MonkeyPatch, returned: Any, reason: str
) -> None:
    worker = _ready_worker(monkeypatch)

    with pytest.raises(AlfaError, match=reason):
        await worker.snapshot(_Target(returned))


@pytest.mark.asyncio
async def test_snapshot_puts_a_multiline_snapshot_on_one_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = _ready_worker(monkeypatch)
    pretty = json.dumps(json.loads(_GOOD), indent=2)

    snap = await worker.snapshot(_Target(pretty))

    assert "\n" not in snap.payload
    assert json.loads(snap.payload) == json.loads(_GOOD)


@pytest.mark.asyncio
async def test_snapshot_over_the_size_limit_says_how_large(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = _ready_worker(monkeypatch)
    monkeypatch.setattr(alfa_worker, "MAX_SNAPSHOT_BYTES", 10)

    with pytest.raises(AlfaError, match="too large for Alfa"):
        await worker.snapshot(_Target(_GOOD))


def _reply(**extra: Any) -> bytes:
    payload = {
        "id": 7,
        "protocol_version": 1,
        "engine": "alfa",
        "url": "https://example.test/page",
        "status": 200,
        "outcome_counts": {"failed": 0, "cantTell": 0},
        "findings": [],
    }
    payload.update(extra)
    return json.dumps(payload).encode() + b"\n"


def test_parse_response_reads_a_result() -> None:
    result = _parse_response(_reply(), 7)

    assert result.failed_total == 0
    assert result.findings == ()


def test_parse_response_refuses_an_answer_to_another_request() -> None:
    with pytest.raises(AlfaError, match="different request"):
        _parse_response(_reply(id=8), 7)


def test_parse_response_passes_the_worker_error_on() -> None:
    line = json.dumps({"id": 7, "error": "TypeError: x is undefined"}).encode()

    with pytest.raises(AlfaError, match="TypeError: x is undefined"):
        _parse_response(line, 7)


def test_a_sign_in_scan_withholds_the_worker_error_text() -> None:
    """The worker's error text can quote the signed-in page."""
    line = json.dumps({"id": 7, "error": "TypeError: cannot read 'Jane Doe grade 42'"}).encode()

    with pytest.raises(AlfaError) as raised:
        _parse_response(line, 7, private=True)

    assert "Jane Doe" not in str(raised.value)
    assert "withheld in a sign-in scan" in str(raised.value)


def test_a_sign_in_scan_withholds_the_worker_error_output() -> None:
    worker = AlfaWorker(private=True)
    worker._stderr_tail.extend(b"at https://app.example.edu/records/123")

    assert worker._stderr_text() == "withheld in a sign-in scan"


def _lanes_that_record(worker: AlfaWorker, seconds: float = 0.05) -> dict[str, int]:
    """Replace each lane's check with one that sleeps and counts overlap."""
    seen = {"now": 0, "most": 0, "calls": 0}

    def fake_for(lane: AlfaWorker) -> Any:
        async def evaluate(snapshot: Any, *, level: str, version: str = "2.1") -> str:
            seen["now"] += 1
            seen["calls"] += 1
            seen["most"] = max(seen["most"], seen["now"])
            await asyncio.sleep(seconds)
            seen["now"] -= 1
            return f"checked by lane {worker._lanes.index(lane)}"

        return evaluate

    for lane in worker._lanes:
        lane.evaluate = fake_for(lane)  # type: ignore[method-assign]
    return seen


async def test_several_processes_check_page_states_at_once() -> None:
    """With processes=3, three snapshots are checked together, not in turn
    (report 96: 72 checks one after another set a 6-minute floor)."""
    worker = AlfaWorker(processes=3)
    seen = _lanes_that_record(worker)
    snap = AlfaSnapshot(url="https://example.test/", payload="{}")
    results = await asyncio.gather(*(worker.evaluate(snap, level="AA") for _ in range(6)))
    assert seen["most"] == 3
    assert seen["calls"] == 6
    assert len(set(results)) == 3  # every lane took a share


async def test_one_process_has_no_lanes() -> None:
    assert AlfaWorker()._lanes == []
    assert AlfaWorker(processes=1)._lanes == []


async def test_a_lane_that_gave_up_is_retired_but_never_the_last() -> None:
    worker = AlfaWorker(processes=2)
    _lanes_that_record(worker, seconds=0)
    snap = AlfaSnapshot(url="https://example.test/", payload="{}")
    first, second = worker._lanes
    first._gave_up = "stopped too often"
    # The free queue hands out the first lane first: it is retired after.
    await worker.evaluate(snap, level="AA")
    assert worker._live_lanes == 1
    # Every later check goes to the second, and it stays even if it gives up.
    second._gave_up = "stopped too often"
    for _ in range(3):
        assert await worker.evaluate(snap, level="AA") == "checked by lane 1"
    assert worker._live_lanes == 1
