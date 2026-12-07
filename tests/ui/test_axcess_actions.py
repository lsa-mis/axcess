"""The ``axcess`` actions against the app's real routes and a seeded report."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from audit.actions.catalogue import ACTIONS
from audit.actions.client import ActionError, Problem, Server, run_action
from audit.db import repo
from audit.db.schema import connect

from .conftest import through

pytestmark = pytest.mark.ui


@pytest.fixture
def occurrence(seeded_db: tuple[Path, Path, int]) -> int:
    db_path, _, scan_id = seeded_db
    conn = connect(db_path)
    try:
        page = conn.execute(
            "SELECT id FROM pages WHERE scan_id = ? ORDER BY id LIMIT 1", (scan_id,)
        ).fetchone()
        number = repo.upsert_axe_violation(
            conn,
            page_id=int(page["id"]),
            scan_id=scan_id,
            rule_id="label",
            wcag_sc="4.1.2",
            wcag_scs="4.1.2",
            wcag_level="A",
            impact="serious",
            help="Form elements must have labels",
            help_url="https://dequeuniversity.com/rules/axe/4.10/label",
            target_selector="#axcess-command",
            failure_summary="Add a label",
            html_snippet='<input id="axcess-command">',
            target_hash="a" * 64,
        )
        conn.commit()
    finally:
        conn.close()
    return number


def _do(client: TestClient, name: str, **given: Any) -> tuple[Any, list[str]]:
    action = next(action for action in ACTIONS if action.name == name)
    asked = action.input(**given)
    result = run_action(
        action,
        asked,
        Server("http://testserver", ""),
        client="command-line",
        transport=through(client),
    )
    return result, list(action.lines(asked, result))


def test_a_report_is_read_changed_and_deleted(
    client: TestClient, seeded_db: tuple[Path, Path, int], occurrence: int
) -> None:
    scan_id = seeded_db[2]
    listed, lines = _do(client, "report list")
    assert scan_id in [row["id"] for row in listed["reports"]]
    assert any(line.startswith(f"Report #{scan_id}: ") for line in lines)

    _, lines = _do(client, "report show", report=scan_id)
    assert f"In the app: /scans/{scan_id}" in lines

    issues, lines = _do(client, "issue list", report=scan_id)
    assert any(line.startswith("axe:label: ") for line in lines)
    for row in issues["issues"]:
        shown, lines = _do(client, "issue show", report=scan_id, issue=row["issue_key"])
        assert lines[0].startswith("Issue type: ")
        numbers = "image_numbers" if row["pipeline"] == "image" else "occurrence_numbers"
        assert len(shown[numbers]) == shown["total_numbers"] > 0

    _, lines = _do(client, "occurrence list", report=scan_id, criterion="4.1.2")
    assert any(line.startswith(f"Occurrence #{occurrence}: ") for line in lines)

    with pytest.raises(ActionError, match="Give a reason") as caught:
        _do(client, "occurrence set-status", occurrence=occurrence, status="fixed")
    assert caught.value.problem == Problem.WRONG_INPUT
    changed, lines = _do(
        client, "occurrence set-status", occurrence=occurrence, status="fixed", reason="Seen"
    )
    assert lines[0] == f"Occurrence #{occurrence} now has the status Fixed."
    assert changed["app_address"].endswith(f"#finding-{occurrence}")
    fixed, _ = _do(client, "issue list", report=scan_id, status="fixed")
    assert [row["issue_key"] for row in fixed["issues"]] == ["axe:label"]

    _do(client, "report delete", report=scan_id)
    with pytest.raises(ActionError, match=f"There is no report #{scan_id}") as caught:
        _do(client, "report show", report=scan_id)
    assert caught.value.problem == Problem.NOT_FOUND


def test_stopping_a_finished_scan_says_nothing_was_stopped(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    db_path, _, scan_id = seeded_db
    with pytest.raises(ActionError, match="nothing was stopped"):
        _do(client, "scan stop", report=scan_id)
    with connect(db_path) as conn:
        conn.execute("UPDATE scans SET status = 'running' WHERE id = ?", (scan_id,))
    _, lines = _do(client, "scan stop", report=scan_id)
    assert lines[0].startswith("The scan is stopped.")
