""" "Revealed by" keeps the first write, for every check (2026-12-04).

An occurrence first seen as the page loads has no "revealed by" (the report
says "At page load"). A later page state that merely still shows it must not
relabel it as needing a click. The rule check's save kept the column as it
was; the other checks' save filled an empty one (COALESCE), so their
occurrence could be relabelled. Both now keep the first write.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from audit.db import repo


def _page(conn: sqlite3.Connection) -> tuple[int, int]:
    scan_id = int(
        conn.execute(
            "INSERT INTO scans (seed_url, status, config_json) "
            "VALUES ('https://x.test/', 'completed', '{}')"
        ).lastrowid
        or 0
    )
    page_id = repo.upsert_page(
        conn,
        scan_id=scan_id,
        url_normalized="https://x.test/",
        status_code=200,
        title="Home",
        render_mode="js",
        html_hash="0" * 64,
    )
    return scan_id, page_id


def _probe_finding(scan_id: int, page_id: int, revealed_by: str | None) -> dict[str, Any]:
    return {
        "page_id": page_id,
        "scan_id": scan_id,
        "rule_id": "focus-obscured",
        "wcag_sc": "2.4.11",
        "wcag_scs": "2.4.11",
        "wcag_level": "AA",
        "impact": "serious",
        "help": "Focus is hidden",
        "help_url": "https://www.w3.org/WAI/WCAG22/Understanding/focus-not-obscured-minimum",
        "target_selector": "#menu",
        "failure_summary": "Covered by the header.",
        "html_snippet": '<a id="menu">Menu</a>',
        "target_hash": "a" * 64,
        "pipeline": "focus",
        "criterion_sc": "2.4.11",
        "revealed_by": revealed_by,
    }


def test_a_later_state_does_not_relabel_a_page_load_occurrence(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id, page_id = _page(tmp_db)
    repo.upsert_keyboard_finding(tmp_db, **_probe_finding(scan_id, page_id, None))
    repo.upsert_keyboard_finding(tmp_db, **_probe_finding(scan_id, page_id, "Open menu"))
    (revealed,) = tmp_db.execute("SELECT revealed_by FROM page_a11y_findings").fetchone()
    assert revealed is None
