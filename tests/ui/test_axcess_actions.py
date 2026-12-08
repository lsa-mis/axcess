"""The ``axcess`` actions against the app's real routes and a seeded report."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from audit.actions.catalogue import ACTIONS, ScanStart
from audit.actions.client import ActionError, Problem, Server, run_action
from audit.actions.files import chosen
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


def _do(
    client: TestClient, name: str, *, new_file: Any = None, **given: Any
) -> tuple[Any, list[str]]:
    action = next(action for action in ACTIONS if action.name == name)
    asked = action.input(**given)
    result = run_action(
        action,
        asked,
        Server("http://testserver", ""),
        client="command-line",
        new_file=new_file,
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


def test_a_report_is_saved_as_every_file(
    client: TestClient, seeded_db: tuple[Path, Path, int], tmp_path: Path
) -> None:
    scan_id = seeded_db[2]
    folder = tmp_path / "saved"
    folder.mkdir()
    listed, lines = _do(client, "report files", report=scan_id)
    assert lines[0].startswith("issue-types: Issue types with fixes (Excel), about ")
    for file in listed["files"]:
        saved, lines = _do(
            client,
            "report export",
            new_file=chosen(str(folder)),
            report=scan_id,
            file=file["file"],
        )
        assert Path(saved["file"]).name == file["filename"]
        assert Path(saved["file"]).stat().st_size == saved["size_bytes"] > 0
        assert saved["draft"] is listed["draft"] is True
        assert saved["redacted"] is (file["file"] == "fix-brief")
        assert lines[0] == f"Saved: {saved['file']}"
    for name in ("page export", "image export"):
        saved, _ = _do(client, name, new_file=chosen(str(folder)), report=scan_id)
        assert Path(saved["file"]).stat().st_size > 0


def test_a_reports_settings_are_what_a_new_scan_takes(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    scan_id = seeded_db[2]
    shown, lines = _do(client, "report settings", report=scan_id)
    again = ScanStart(**shown["choices"])
    stored = client.get(f"/api/scans/{scan_id}/settings").json()["settings"]
    sent = again.wire()
    assert {name: stored[name] for name in sent} == sent
    assert any(line.startswith("AI image check: ") for line in lines)


def test_two_reports_of_a_site_are_compared(
    client: TestClient, seeded_db: tuple[Path, Path, int], occurrence: int
) -> None:
    db_path, _, scan_id = seeded_db
    with pytest.raises(ActionError, match="no earlier report") as caught:
        _do(client, "report compare", report=scan_id)
    assert caught.value.problem == Problem.REFUSED
    with connect(db_path) as conn:
        earlier = conn.execute(
            "INSERT INTO scans (seed_url, started_at, status, page_count, config_json) "
            "SELECT seed_url, '2001-01-01 00:00:00', 'completed', 1, config_json "
            "FROM scans WHERE id = ?",
            (scan_id,),
        ).lastrowid
    compared, lines = _do(client, "report compare", report=scan_id, change="new")
    assert compared["earlier_report"] == earlier
    assert compared["changes"]["no-longer-found"] == 0
    assert {row["change"] for row in compared["issues"]} == {"new"}
    assert any("not proof of a fix" in line for line in lines)
    with pytest.raises(ActionError, match="earlier report") as caught:
        _do(client, "report compare", report=earlier, earlier=scan_id)
    assert caught.value.problem == Problem.WRONG_INPUT

    history, _ = _do(client, "report history", report=scan_id)
    assert [point["id"] for point in history["reports"]] == [earlier, scan_id]
    sites, _ = _do(client, "site list")
    assert sites["sites"][0]["scan_count"] == 2


def test_a_finished_report_has_nothing_to_continue(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    with pytest.raises(ActionError, match="nothing left to scan") as caught:
        _do(client, "scan continue", report=seeded_db[2])
    assert caught.value.problem == Problem.REFUSED


def test_a_person_records_the_manual_checks_and_finishes_the_review(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    scan_id = seeded_db[2]
    with pytest.raises(ActionError, match="Still to write") as caught:
        _do(client, "expert-review update", report=scan_id, status="complete")
    assert caught.value.problem == Problem.REFUSED

    with pytest.raises(ActionError, match="Give a reason") as caught:
        _do(client, "manual-check set-result", report=scan_id, criterion="1.4.3", result="pass")
    assert caught.value.problem == Problem.WRONG_INPUT
    with pytest.raises(ActionError, match=r"no manual check for “9\.9\.9”"):
        _do(
            client,
            "manual-check set-result",
            report=scan_id,
            criterion="9.9.9",
            result="pass",
            reason="Seen",
        )

    listed, _ = _do(client, "manual-check list", report=scan_id, result="not-started")
    assert len(listed["checks"]) == listed["total"] > 0
    for check in listed["checks"]:
        _, lines = _do(
            client,
            "manual-check set-result",
            report=scan_id,
            criterion=check["criterion"],
            result="pass",
            reason="Tested by hand",
        )
        assert "Result: Pass" in lines
    left, _ = _do(client, "manual-check list", report=scan_id, result="not-started")
    assert left["checks"] == []

    _do(client, "manual-check add-note", report=scan_id, criterion="1.4.3", note="Read by NVDA")
    _, lines = _do(client, "manual-check show", report=scan_id, criterion="1.4.3")
    assert any("Read by NVDA" in line for line in lines)

    _do(client, "expert-review update", report=scan_id, reviewer="Ann", purpose="Yearly check")
    review, lines = _do(
        client,
        "expert-review update",
        report=scan_id,
        included_scope="All pages",
        methods_used="NVDA",
        limitations="None known",
        status="complete",
    )
    # What an update leaves out stays.
    assert (review["reviewer"], review["status"]) == ("Ann", "completed")
    assert lines[0] == f"Expert review of report #{scan_id}: Complete"
    assert any("does not show that the site meets WCAG" in line for line in lines)

    with pytest.raises(ActionError, match="back to In progress") as caught:
        _do(
            client,
            "manual-check set-result",
            report=scan_id,
            criterion="1.4.3",
            result="needs-follow-up",
            reason="Look again",
        )
    assert caught.value.problem == Problem.REFUSED
