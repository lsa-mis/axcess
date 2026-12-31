"""Undo migrations in a test the way yoyo does: the newest first."""

from __future__ import annotations

import sqlite3
from pathlib import Path


def undo_after(conn: sqlite3.Connection, migration: Path, *, first: str = "0059") -> None:
    """Undo ``first`` and all after it, whose indexes and triggers name older columns.

    SQLite drops no column that an index or a trigger names. 0061 only fills
    tables that 0060 drops, so it has no SQL to undo.
    """
    for path in sorted(migration.parent.glob("*.rollback.sql"), reverse=True):
        if path.name >= first:
            conn.executescript(path.read_text(encoding="utf-8"))
