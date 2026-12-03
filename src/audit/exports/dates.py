"""Dates as people read them in exports: "June 4, 2026"."""

from __future__ import annotations

from datetime import date


def long_date(when: date) -> str:
    """``when`` as "June 4, 2026", the same on every operating system.

    The day goes in as a number. The usual directive for a day with no
    leading zero (a percent sign, a hyphen, then d) is a glibc and macOS
    extension; on Windows it raises ``ValueError: Invalid format string``,
    which made the ITS export fail with a server error there.
    """
    return f"{when:%B} {when.day}, {when.year}"
