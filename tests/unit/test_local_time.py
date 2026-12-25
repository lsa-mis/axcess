"""A file, and the ``axcess`` command, name the day it was on this computer."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta, timezone

import pytest

from audit.actions import plain
from audit.exports.collector import collect_scan
from audit.exports.its_review import _scan_date
from audit.local_time import local_time


@pytest.mark.parametrize(
    ("hours_from_utc", "stored", "day", "said"),
    [
        # Half past eight in the evening in Michigan: the next day in UTC.
        (-5, "2026-12-24 01:30:00", datetime(2026, 12, 23), "2026-12-23 20:30"),
        (-5, "2026-12-24 17:00:00", datetime(2026, 12, 24), "2026-12-24 12:00"),
        (12, "2026-12-23 13:00:00", datetime(2026, 12, 24), "2026-12-24 01:00"),
        (0, "2026-12-24 01:30:00", datetime(2026, 12, 24), "2026-12-24 01:30"),
    ],
)
def test_a_scan_has_the_date_of_the_day_it_ended_here(
    tmp_db: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
    hours_from_utc: int,
    stored: str,
    day: datetime,
    said: str,
) -> None:
    monkeypatch.setattr("audit.local_time.ZONE", timezone(timedelta(hours=hours_from_utc)))
    tmp_db.execute(
        "INSERT INTO scans (id, seed_url, status, config_json, started_at, finished_at) "
        "VALUES (1, 'https://example.org/', 'completed', '{}', '2026-12-20 12:00:00', ?)",
        (stored,),
    )

    assert _scan_date(collect_scan(tmp_db, 1)) == day
    # The axcess command reads the same stored time, in the same zone.
    assert plain._when(stored) == said


def test_a_time_that_names_its_own_zone_is_read_in_that_zone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("audit.local_time.ZONE", timezone(timedelta(hours=-5)))

    assert plain._when("2026-12-24T01:30:00Z") == "2026-12-23 20:30"
    assert plain._when("2026-12-24T01:30:00+01:00") == "2026-12-23 19:30"


def test_outside_the_tests_it_is_the_zone_of_this_computer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("audit.local_time.ZONE", None)
    here = datetime(2026, 12, 24, 1, 30, tzinfo=UTC).astimezone()

    found = local_time("2026-12-24 01:30:00")

    assert found is not None
    assert found.isoformat() == here.isoformat()


@pytest.mark.parametrize("stored", [None, "", "yesterday"])
def test_a_time_that_cannot_be_read_is_no_time(stored: str | None) -> None:
    assert local_time(stored) is None
