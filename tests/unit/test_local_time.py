"""A file, and the ``axcess`` command, name the day it was on this computer."""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import datetime

import pytest

from audit.actions import plain
from audit.exports.collector import ExportScan
from audit.exports.its_review import _scan_date
from audit.local_time import local_time


@pytest.fixture
def zone(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """This computer's time zone, as hours west (EST5) or east (NZST-12) of UTC."""
    if not hasattr(time, "tzset"):
        pytest.skip("Windows cannot change the time zone of one program")
    with monkeypatch.context() as patched:
        patched.setenv("TZ", request.param)
        time.tzset()
        yield
    time.tzset()


@pytest.mark.parametrize(
    ("zone", "stored", "day", "said"),
    [
        # Half past eight in the evening in Michigan: the next day in UTC.
        ("EST5", "2026-12-24 01:30:00", datetime(2026, 12, 23), "2026-12-23 20:30"),
        ("EST5", "2026-12-24T01:30:00Z", datetime(2026, 12, 23), "2026-12-23 20:30"),
        ("EST5", "2026-12-24 17:00:00", datetime(2026, 12, 24), "2026-12-24 12:00"),
        ("NZST-12", "2026-12-23 13:00:00", datetime(2026, 12, 24), "2026-12-24 01:00"),
        ("UTC0", "2026-12-24 01:30:00", datetime(2026, 12, 24), "2026-12-24 01:30"),
    ],
    indirect=["zone"],
)
@pytest.mark.usefixtures("zone")
def test_a_scan_has_the_date_of_the_day_it_ended_here(
    stored: str, day: datetime, said: str
) -> None:
    scan = ExportScan(
        id=1,
        seed_url="https://example.org/",
        status="completed",
        started_at="2026-12-20 12:00:00",
        finished_at=stored,
        page_count=1,
        finding_count=0,
        error_count=0,
        findings=[],
        by_severity={},
    )

    assert _scan_date(scan) == day
    # The axcess command reads the same stored time, in the same zone.
    assert plain._when(stored) == said


@pytest.mark.parametrize("stored", [None, "", "yesterday"])
def test_a_time_that_cannot_be_read_is_no_time(stored: str | None) -> None:
    assert local_time(stored) is None
