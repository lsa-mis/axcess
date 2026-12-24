"""Stored times, in this computer's own time.

Axcess stores every time in UTC, and the screens show it in the reader's own
zone. A file, or an answer of the ``axcess`` command, must name the same day: a
scan that ends at 8 in the evening in Michigan is stored with the next day's
date.
"""

from __future__ import annotations

from datetime import UTC, datetime, tzinfo

#: Another time zone than this computer's own. Only the tests set one, so a
#: recorded file names the same day on every computer.
ZONE: tzinfo | None = None


def local_time(stored: str | None) -> datetime | None:
    """``stored`` in this computer's own time.

    None when there is no time, or one that cannot be read.
    """
    if not stored:
        return None
    try:
        moment = datetime.fromisoformat(stored)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(ZONE)
