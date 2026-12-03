"""Export dates read the same on every operating system."""

from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path

import pytest

from audit.exports.dates import long_date

SRC = Path(__file__).resolve().parents[2] / "src" / "audit"


@pytest.mark.parametrize(
    ("when", "expected"),
    [
        (date(2026, 6, 4), "June 4, 2026"),
        (datetime(2026, 12, 25, 23, 59), "December 25, 2026"),
    ],
)
def test_long_date_has_no_leading_zero(when: date, expected: str) -> None:
    assert long_date(when) == expected


def test_no_code_uses_a_linux_only_date_directive() -> None:
    """``%-d`` and the like work on Linux and macOS but raise ValueError on Windows.

    The ITS export used ``strftime("%B %-d, %Y")`` and failed with a server
    error on Windows; use ``long_date`` instead.
    """
    directive = re.compile(r"%-[A-Za-z]")
    offenders = [
        f"{path.relative_to(SRC)}:{number}"
        for path in SRC.rglob("*.py")
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if "strftime" in line and directive.search(line)
    ]
    assert offenders == []
