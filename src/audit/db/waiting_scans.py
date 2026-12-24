"""Scans waiting to start, kept when Axcess quits (migration 0056).

The line itself, what it means and when a scan leaves it are in
``audit.web.scan_queue``. This module only stores it: one row per waiting
scan, first added first, after the scan that was running when Axcess quit
(``carries_on``). A row holds the person's choices, never a
password (the migration says why).
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel


class WaitingRow(BaseModel):
    """One waiting scan, as stored."""

    id: int
    added_at: str
    address: str
    continues_report: int | None
    start_address_sign_in: bool
    carries_on: bool = False
    choices: dict[str, Any]


def has_table(conn: sqlite3.Connection) -> bool:
    """Whether the database has migration 0056."""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'waiting_scans'"
    ).fetchone()
    return row is not None


def _row(row: sqlite3.Row) -> WaitingRow:
    return WaitingRow(
        id=int(row["id"]),
        added_at=str(row["added_at"]),
        address=str(row["address"]),
        continues_report=(
            int(row["continues_report"]) if row["continues_report"] is not None else None
        ),
        start_address_sign_in=bool(row["start_address_sign_in"]),
        carries_on=bool(row["carries_on"]),
        choices=json.loads(row["choices_json"]),
    )


def count(conn: sqlite3.Connection) -> int:
    if not has_table(conn):
        return 0
    return int(conn.execute("SELECT COUNT(*) FROM waiting_scans").fetchone()[0])


def rows(conn: sqlite3.Connection) -> list[WaitingRow]:
    """Every waiting scan, in the order they start."""
    if not has_table(conn):
        return []
    return [
        _row(row)
        for row in conn.execute("SELECT * FROM waiting_scans ORDER BY carries_on DESC, id")
    ]


def get(conn: sqlite3.Connection, waiting_id: int) -> WaitingRow | None:
    if not has_table(conn):
        return None
    row = conn.execute("SELECT * FROM waiting_scans WHERE id = ?", (waiting_id,)).fetchone()
    return _row(row) if row is not None else None


def for_report(conn: sqlite3.Connection, scan_id: int) -> WaitingRow | None:
    """The Continue scan waiting to add to report ``scan_id``, if any."""
    if not has_table(conn):
        return None
    row = conn.execute(
        "SELECT * FROM waiting_scans WHERE continues_report = ?", (scan_id,)
    ).fetchone()
    return _row(row) if row is not None else None


def add(
    conn: sqlite3.Connection,
    *,
    added_at: str,
    address: str,
    continues_report: int | None,
    start_address_sign_in: bool,
    choices: Mapping[str, Any],
    carries_on: bool = False,
) -> WaitingRow:
    """Put a scan at the end of the line, or first with ``carries_on``.
    ``choices`` must hold no password."""
    cursor = conn.execute(
        "INSERT INTO waiting_scans "
        "(added_at, address, continues_report, start_address_sign_in, carries_on, choices_json) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            added_at,
            address,
            continues_report,
            int(start_address_sign_in),
            int(carries_on),
            json.dumps(choices, sort_keys=True),
        ),
    )
    added = get(conn, int(cursor.lastrowid or 0))
    if added is None:  # pragma: no cover - the row was just written
        raise RuntimeError("the waiting scan was not saved")
    return added


def take(conn: sqlite3.Connection, waiting_id: int) -> bool:
    """Take a scan out of the line. False when it was not there (any more):
    another request, or another Axcess, took it first."""
    if not has_table(conn):
        return False
    cursor = conn.execute("DELETE FROM waiting_scans WHERE id = ?", (waiting_id,))
    return cursor.rowcount == 1


def forget_needing_sign_in(conn: sqlite3.Connection) -> int:
    """Delete the scans whose start address had a user name and password:
    the password was in memory only, so they cannot start once Axcess has
    quit. Returns how many."""
    if not has_table(conn):
        return 0
    cursor = conn.execute("DELETE FROM waiting_scans WHERE start_address_sign_in = 1")
    return cursor.rowcount
