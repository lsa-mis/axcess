"""The ``axcess`` actions against the app's real routes and a seeded report."""

from __future__ import annotations

import asyncio
import gzip
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx
import pytest
from fastapi.testclient import TestClient
from support.gguf import gguf
from support.rich_scan import second_result
from typer.main import get_command

from audit.actions import command
from audit.actions.catalogue import ACTIONS, FILE_BY_WORD, ScanStart
from audit.actions.client import ActionError, Picture, Problem, Server, run_action
from audit.actions.files import chosen
from audit.ai import custom
from audit.db import repo
from audit.db.schema import connect
from audit.web import server

from . import test_fix_suggestions as suggestions
from ._fake_ai import FakeLlamaRuntime, use_fake_ai
from ._fake_google_sign_in import FakeGoogleSession
from ._fake_sign_in import SIGN_IN_BODY, FakeSignInSession, local_client
from ._inspector_case import seed
from ._seed_evidence import add_form_error_finding, add_screenshot_finding
from .conftest import through
from .test_documents_route import _seed_documents
from .test_report_images import _Stub as AltCheckStub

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
    client: TestClient,
    name: str,
    *,
    new_file: Any = None,
    transport: httpx.BaseTransport | None = None,
    **given: Any,
) -> tuple[Any, list[str]]:
    action = next(action for action in ACTIONS if action.name == name)
    asked = action.input(**given)
    result = run_action(
        action,
        asked,
        Server(str(client.base_url).rstrip("/"), ""),
        client="command-line",
        new_file=new_file,
        transport=transport or through(client),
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
    # Its lines need the address too: they failed without it (2026-12-25).
    for which in ({}, {"report": scan_id}):
        shown, lines = _do(client, "scan status", **which)
        assert lines[0] == f"Report #{scan_id}: {shown['address']}"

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
    offered = {file["file"]: file["filename"] for file in listed["files"]}
    assert list(offered) == ["lsa-report", "its-review"]
    assert lines[0].startswith("lsa-report: LSA audit report (Excel), about ")
    for file in FILE_BY_WORD:
        saved, lines = _do(
            client,
            "report export",
            new_file=chosen(str(folder)),
            report=scan_id,
            file=file,
        )
        if file in offered:
            assert Path(saved["file"]).name == offered[file]
        assert Path(saved["file"]).stat().st_size == saved["size_bytes"] > 0
        assert saved["draft"] is listed["draft"] is True
        assert saved["redacted"] is (file == "fix-brief")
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


def _on_its_element(scan_id: int, page: int, issue: str, occurrence: int) -> str:
    """The inspector's address for one occurrence, where Manual review is offered. That of
    the page alone, which each problem had, marks nothing (2026-12-24)."""
    chosen = urlencode({"issue": issue, "occurrence": occurrence})
    return f"/scans/{scan_id}/pages/{page}/inspect?{chosen}"


def test_pages_are_listed_shown_and_reviewed(
    client: TestClient, seeded_db: tuple[Path, Path, int], occurrence: int
) -> None:
    scan_id = seeded_db[2]
    listed, _ = _do(client, "page list", report=scan_id, sort="occurrences")
    assert listed["total"] == 2
    number = listed["pages"][0]["page_id"]
    shown, lines = _do(client, "page show", report=scan_id, page=number)
    assert occurrence in [row["occurrence"] for row in shown["occurrences"]]
    assert any(line.startswith(f"Occurrence #{occurrence}: Form elements") for line in lines)
    image = shown["images"][0]["image_on_page"]

    saved, lines = _do(
        client,
        "page review",
        report=scan_id,
        page=number,
        decision="problem",
        occurrence=[occurrence],
        image_on_page=[image],
        notes="Seen",
    )
    problem, another = (one["problem"] for one in saved["answers"])
    assert problem != another
    assert f"Occurrence #{occurrence}: Checked: confirmed, problem #{problem}" in lines
    assert f"Image on page #{image}: Checked: confirmed, problem #{another}" in lines
    key = shown["images"][0]["issue_key"]
    issue, _ = _do(client, "issue show", report=scan_id, issue=key)
    (confirmed,) = issue["confirmed"]
    assert confirmed["problem"] == another
    assert confirmed["app_address"] == _on_its_element(scan_id, number, key, image)
    shown, _ = _do(client, "page show", report=scan_id, page=number)
    (reviewed,) = [row for row in shown["occurrences"] if row["occurrence"] == occurrence]
    assert (reviewed["review"]["decision"], reviewed["review"]["notes"]) == ("report", "Seen")

    _, lines = _do(
        client,
        "page review",
        report=scan_id,
        page=number,
        decision="not-a-problem",
        occurrence=[occurrence],
    )
    assert f"Occurrence #{occurrence}: Checked: not a problem" in lines
    shown, _ = _do(client, "page show", report=scan_id, page=number)
    (reviewed,) = [row for row in shown["occurrences"] if row["occurrence"] == occurrence]
    # The answer and the status are one fact, and the notes stay.
    assert reviewed["status"] == "false_positive"
    assert reviewed["review"]["decision"] == "not_a_problem"
    assert reviewed["review"]["notes"] == "Seen"

    other = listed["pages"][1]["page_id"]
    with pytest.raises(ActionError, match="Nothing was changed") as caught:
        _do(
            client,
            "page review",
            report=scan_id,
            page=other,
            decision="repeat",
            occurrence=[occurrence],
        )
    assert caught.value.problem == Problem.NOT_FOUND


def test_an_alfa_issue_type_without_its_outcome_lists_its_problems(
    client: TestClient, seeded_db: tuple[Path, Path, int], occurrence: int
) -> None:
    """Its key from before it had one. "issue show" takes that key, and said that
    nothing was confirmed (2026-12-24)."""
    db_path, _, scan_id = seeded_db
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE page_a11y_findings SET pipeline = 'alfa', rule_id = 'sia-r8' WHERE id = ?",
            (occurrence,),
        )
        [page] = conn.execute(
            "SELECT page_id FROM page_a11y_findings WHERE id = ?", (occurrence,)
        ).fetchone()
    these = {"report": scan_id, "page": page, "occurrence": [occurrence]}
    _do(client, "page review", decision="problem", **these)
    for issue in ("alfa:sia-r8:failed", "alfa:sia-r8"):
        shown, _ = _do(client, "issue show", report=scan_id, issue=issue)
        assert shown["total_confirmed"] == 1, issue
        # The inspector knows only the whole key.
        there = _on_its_element(scan_id, page, "alfa:sia-r8:failed", occurrence)
        assert shown["confirmed"][0]["app_address"] == there, issue


def test_a_repeat_is_of_a_problem_that_the_issue_lists(
    client: TestClient, seeded_db: tuple[Path, Path, int], occurrence: int
) -> None:
    """The number to give for a repeat is where a person or an agent looks for it."""
    db_path, _, scan_id = seeded_db
    with connect(db_path) as conn:
        page = int(
            conn.execute(
                "SELECT page_id FROM page_a11y_findings WHERE id = ?", (occurrence,)
            ).fetchone()[0]
        )
        # The same kind of field again, further down the page.
        conn.execute(
            "INSERT INTO page_a11y_findings (page_id, scan_id, pipeline, rule_id, wcag_sc, "
            "wcag_scs, wcag_level, impact, help, help_url, target_selector, failure_summary, "
            "html_snippet, target_hash, status, engine_outcome) "
            "SELECT page_id, scan_id, pipeline, rule_id, wcag_sc, wcag_scs, wcag_level, impact, "
            "help, help_url, '#second', failure_summary, '<input id=\"second\">', 'second', "
            "status, engine_outcome FROM page_a11y_findings WHERE id = ?",
            (occurrence,),
        )
        second = int(conn.execute("SELECT MAX(id) FROM page_a11y_findings").fetchone()[0])
    shown, _ = _do(client, "page show", report=scan_id, page=page)
    kinds = {row["occurrence"]: (row["issue_key"], row["kind"]) for row in shown["occurrences"]}
    assert kinds[occurrence] == kinds[second]
    assert kinds[occurrence][0] == "axe:label"

    def review(number: int, decision: str, **more: Any) -> tuple[Any, list[str]]:
        return _do(
            client,
            "page review",
            report=scan_id,
            page=page,
            decision=decision,
            occurrence=[number],
            **more,
        )

    saved, _ = review(occurrence, "problem", title="Fields in the form")
    problem = saved["answers"][0]["problem"]
    _, lines = review(second, "repeat", repeat_of=problem)
    assert f"Occurrence #{second}: Checked: a repeat of problem #{problem}" in lines

    issue, lines = _do(client, "issue show", report=scan_id, issue="axe:label")
    (listed,) = issue["confirmed"]
    assert issue["total_confirmed"] == 1
    assert (listed["problem"], listed["title"], listed["repeats"]) == (
        problem,
        "Fields in the form",
        1,
    )
    assert listed["app_address"] == _on_its_element(scan_id, page, "axe:label", occurrence)
    assert any(
        line.startswith(f"Confirmed problem #{problem}: “Fields in the form”, 1 repeat, on ")
        for line in lines
    )
    (hint,) = [line for line in lines if line.startswith("To mark a repeat of one: ")]
    typed = hint.partition(": axcess page review ")[2]
    assert typed == f"{scan_id} PAGE repeat --repeat-of {problem} --occurrence NUMBER"
    # The command takes it as it is written, with the two numbers filled in.
    typed = typed.replace("PAGE", str(page)).replace("NUMBER", str(second))
    pages = get_command(command.app).commands["page"]
    pages.commands["review"].make_context("review", typed.split())
    _, lines = _do(client, "page show", report=scan_id, page=page)
    assert any(f"Checked: a repeat of problem #{problem}." in line for line in lines)

    # Not a problem after all, and the only one of its kind.
    _, lines = review(occurrence, "not-a-problem")
    assert "To check again: 1 repeat" in lines
    with pytest.raises(ActionError, match="confirmed problem in this report") as caught:
        review(second, "repeat", repeat_of=problem)
    assert caught.value.problem == Problem.WRONG_INPUT

    # Like the other lists, this one can start further on, so all of it is in reach.
    # The oldest of a very long one was not (2026-12-24).
    for number in (occurrence, second):
        review(number, "problem")
    these = {"report": scan_id, "issue": "axe:label", "limit": 1}
    first, lines = _do(client, "issue show", **these)
    more = "There are more confirmed problems: 2 in all. To see them, add --offset 1."
    assert more in lines
    rest, lines = _do(client, "issue show", **these, offset=1)
    assert [len(part["confirmed"]) for part in (first, rest)] == [1, 1]
    assert len({one["problem"] for part in (first, rest) for one in part["confirmed"]}) == 2
    assert not any("more confirmed problems" in line for line in lines)


def test_an_element_with_two_problems_is_listed_once_with_both_numbers(
    client: TestClient, seeded_db: tuple[Path, Path, int], occurrence: int
) -> None:
    """Either is what ``--repeat-of`` takes, and an answer can name either. Only the first
    was listed (2026-12-24)."""
    db_path, _, scan_id = seeded_db
    with connect(db_path) as conn:
        [page] = conn.execute(
            "SELECT page_id FROM page_a11y_findings WHERE id = ?", (occurrence,)
        ).fetchone()
        beside = second_result(conn, occurrence, failure_summary="Something else is wrong")
    these = {"report": scan_id, "page": page, "occurrence": [occurrence, beside]}
    saved, _ = _do(client, "page review", decision="problem", **these)
    first, second = (answer["problem"] for answer in saved["answers"])
    issue, lines = _do(client, "issue show", report=scan_id, issue="axe:label")
    (listed,) = issue["confirmed"]
    assert (listed["problem"], listed["other_numbers"]) == (first, [second])
    assert any(line.startswith(f"Confirmed problem #{first}, #{second}: ") for line in lines)


def test_the_command_works_with_a_server_that_is_older(
    client: TestClient, seeded_db: tuple[Path, Path, int], occurrence: int
) -> None:
    """``--server`` can name one from before a repeat named its problem. "page show"
    and "issue show" gave nothing, and "page review" saved the answer and then ended
    with an error (2026-12-24)."""
    scan_id, now = seeded_db[2], through(client)

    def review(stored: dict[str, Any] | None) -> dict[str, Any] | None:
        return stored and {name: stored[name] for name in ("decision", "notes", "updated_at")}

    def older(request: httpx.Request) -> httpx.Response:
        """The same answer, without what such a server does not send."""
        if request.url.path.endswith("/confirmed-problems"):
            return httpx.Response(404, json={"detail": "Not Found"})
        answer = now.handler(request)
        body = answer.json()
        if request.method == "PUT":
            body = review(body)
        found, images = body.get("a11y_findings", []), body.get("image_occurrences", [])
        for one in (*found, *images):
            one["review"] = review(one["review"])
            for name in ("kind", "colors", "words", "cant_tell"):
                del one[name]
        for one in found:
            del one["issue_key"]
        return httpx.Response(answer.status_code, json=body)

    def do(name: str, **given: Any) -> tuple[Any, list[str]]:
        given = {"report": scan_id, **given}
        return _do(client, name, transport=httpx.MockTransport(older), **given)

    page = _do(client, "page list", report=scan_id, sort="occurrences")[0]["pages"][0]["page_id"]
    image = do("page show", page=page)[0]["images"][0]["image_on_page"]
    these = {"page": page, "occurrence": [occurrence], "image_on_page": [image]}
    saved, lines = do("page review", decision="problem", notes="Seen", **these)
    assert lines[:3] == [
        f"Occurrence #{occurrence}: Checked: confirmed",
        f"Image on page #{image}: Checked: confirmed",
        "Notes: Seen",
    ]
    assert [(one["decision"], one["problem"]) for one in saved["answers"]] == [("report", None)] * 2
    shown, lines = do("page show", page=page)
    [reviewed] = [one for one in shown["occurrences"] if one["occurrence"] == occurrence]
    assert (reviewed["review"]["decision"], reviewed["review"]["repeat_of"]) == ("report", None)
    assert any(line.endswith("Checked: confirmed. Notes: Seen") for line in lines)
    # It does not say that nothing is confirmed, because it cannot know.
    issue, lines = do("issue show", issue="axe:label")
    assert (issue["confirmed"], issue["total_confirmed"]) == ([], None)
    assert issue["row"]["issue_key"] == "axe:label"
    assert not any("onfirmed problem" in line for line in lines)
    with pytest.raises(ActionError, match="no issue type") as caught:
        do("issue show", issue="axe:not-there")
    assert caught.value.problem == Problem.NOT_FOUND


def test_page_code_comes_from_the_saved_copy(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    db_path, _, scan_id = seeded_db
    with connect(db_path) as conn:
        number = conn.execute("SELECT id FROM pages WHERE scan_id = ?", (scan_id,)).fetchone()[0]
        conn.execute(
            "UPDATE pages SET rendered_html = ? WHERE id = ?",
            (gzip.compress(b"<html><body><h1>Saved</h1></body></html>"), number),
        )
        conn.execute(
            "INSERT INTO page_dom_states (page_id, scan_id, state_key, revealed_by, path_labels, "
            "encoding, dom) VALUES (?, ?, 'menu', 'Menu', '[\"Menu\"]', 'gzip', ?)",
            (number, scan_id, gzip.compress(b"<html><body><h1>Menu open</h1></body></html>")),
        )
    code, _ = _do(client, "page code", report=scan_id, page=number)
    assert (code["source"], "<h1>Saved</h1>" in code["code"]) == ("stored", True)
    states, lines = _do(client, "page states", report=scan_id, page=number)
    assert [state["state_key"] for state in states["states"]] == ["menu"]
    assert "After clicking “Menu”: menu" in lines
    code, _ = _do(client, "page code", report=scan_id, page=number, state="menu", find="Menu open")
    assert (code["source"], "Menu open" in code["code"]) == ("state", True)


def test_documents_are_listed_and_shown(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    db_path, _, scan_id = seeded_db
    _seed_documents(db_path, scan_id)
    everything, lines = _do(client, "document list", report=scan_id, limit=500)
    assert lines[0].startswith(f"Documents in report #{scan_id}: {everything['total']}. Mostly")
    some, _ = _do(client, "document list", report=scan_id, result="mostly-sure", search="permit")
    (form,) = some["documents"]
    number = form["document"]
    shown, lines = _do(client, "document show", report=scan_id, document=number)
    assert shown["total_pages"] == len(shown["pages"]) == form["referring_page_count"]
    assert any(
        line.endswith(check["why_it_matters"]) for check in shown["checks"] for line in lines
    )
    page = shown["pages"][0]["page_id"]
    for name in ("document links", "document link-states"):
        _, lines = _do(client, name, report=scan_id, document=number, page=page)
        assert lines
    hidden, _ = _do(
        client, "document hidden-links", report=scan_id, document=number, pages=[page, 99999]
    )
    assert hidden["not_on_pages"] == [99999]
    with pytest.raises(ActionError, match="no document #99999"):
        _do(client, "document show", report=scan_id, document=99999)


def test_occurrences_are_counted_and_changed_together(
    client: TestClient, seeded_db: tuple[Path, Path, int], occurrence: int
) -> None:
    scan_id = seeded_db[2]
    counted, lines = _do(client, "occurrence counts", report=scan_id)
    assert counted["by_level"]["A"] >= 1
    assert any(line.startswith("WCAG 4.1.2 (Level A): 1 occurrence") for line in lines)

    changed, lines = _do(
        client,
        "occurrence set-status-many",
        occurrences=[occurrence, 99999],
        status="fixed",
        reason="Seen in the new version",
    )
    assert (changed["updated"], changed["asked_for"]) == (1, 2)
    assert lines[1].startswith("Not changed: 1.")
    counted, _ = _do(client, "occurrence counts", report=scan_id)
    assert counted["by_status"]["remediated"] == 1


def test_a_long_list_is_read_a_part_at_a_time(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    """``--limit`` ends at 500, and "issue show" had no way to the ones after it."""
    db_path, _, scan_id = seeded_db
    seed(db_path, scan_id, "<p>Saved.</p>", "many-case", [(f"#n{n}", "<a></a>") for n in range(7)])
    parts = [
        _do(client, "issue show", report=scan_id, issue="axe:many-case", limit=3, offset=offset)[0]
        for offset in (0, 3, 6)
    ]
    assert [len(part["occurrence_numbers"]) for part in parts] == [3, 3, 1]
    assert len({number for part in parts for number in part["occurrence_numbers"]}) == 7
    # An image that is on two pages.
    banner = {"report": scan_id, "issue": "image:essential_missing", "limit": 1}
    first, lines = _do(client, "issue show", **banner)
    assert "There are more pages: 2 in all. To see them, add --offset 1." in lines
    second, lines = _do(client, "issue show", **banner, offset=1)
    assert first["pages"][0]["page_url"] != second["pages"][0]["page_url"]
    assert not [line for line in lines if line.startswith(("There are more", "Images:"))]

    these = {"report": scan_id, "criterion": "4.1.2", "limit": 3}
    listed, lines = _do(client, "occurrence list", **these)
    assert (len(listed["occurrences"]), listed["total"]) == (3, 7)
    assert "There are more occurrences: 7 in all. To see them, add --offset 3." in lines
    _, lines = _do(client, "occurrence list", **these, offset=4)
    assert not [line for line in lines if line.startswith("There ")]


def test_images_are_listed_shown_and_changed_together(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    scan_id = seeded_db[2]
    listed, _ = _do(client, "image list", report=scan_id, alt_text="needs-alt-text")
    assert listed["counts"]["without-alt-text"]["total"] == listed["total"] == 1
    (banner,) = listed["images"]
    shown, lines = _do(client, "image show", report=scan_id, image_id=banner["image_id"])
    assert shown["total_pages"] == len(shown["pages"]) == 2
    assert "No alt text" in lines

    # The other number: the one its status goes by.
    number = banner["image"]
    _, lines = _do(client, "image show-text", image=number)
    assert "BUY OUR WIDGETS TODAY" in " ".join(lines)
    statuses, _ = _do(client, "image statuses", report=scan_id, status="new")
    assert number in [row["image"] for row in statuses["images"]]
    with pytest.raises(ActionError, match="Give a reason"):
        _do(client, "image set-status-many", images=[number], status="in-progress")
    changed, _ = _do(
        client,
        "image set-status-many",
        images=[number],
        status="in-progress",
        reason="Asked the designer",
    )
    assert changed["updated"] == 1
    statuses, _ = _do(client, "image statuses", report=scan_id, status="in-progress")
    assert [row["image"] for row in statuses["images"]] == [number]

    with pytest.raises(ActionError, match="image_id 99999") as caught:
        _do(client, "image show", report=scan_id, image_id=99999)
    assert caught.value.problem == Problem.NOT_FOUND


def test_an_image_without_an_address_is_said_to_have_none(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    """The address is empty where the page's saved code does not have the image."""
    db_path, _, scan_id = seeded_db
    listed, _ = _do(client, "image list", report=scan_id, alt_text="needs-alt-text")
    (banner,) = listed["images"]
    of_banner = (banner["image_id"],)
    with connect(db_path) as conn:
        conn.execute("UPDATE page_images SET src_url = '' WHERE image_id = ?", of_banner)
        page = conn.execute("SELECT page_id FROM page_images WHERE image_id = ?", of_banner)
        page_id = page.fetchone()["page_id"]
    for name, given in (
        ("image list", {"report": scan_id, "alt_text": "needs-alt-text"}),
        ("image show", {"report": scan_id, "image_id": banner["image_id"]}),
        ("image statuses", {"report": scan_id, "status": "new"}),
        ("image show-text", {"image": banner["image"]}),
        ("page show", {"report": scan_id, "page": page_id}),
    ):
        _, lines = _do(client, name, **given)
        assert any("address not saved" in line for line in lines), name


def test_alt_text_is_checked_by_the_model_on_this_computer(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    scan_id = seeded_db[2]
    listed, _ = _do(client, "image list", report=scan_id, group="without-alt-text")
    image_id = listed["images"][0]["image_id"]
    with pytest.raises(ActionError, match="No local model"):
        _do(client, "image check-alt", report=scan_id, image_id=image_id)

    client.app.state.alt_checker_factory = lambda _client: AltCheckStub()  # type: ignore[attr-defined]
    _, lines = _do(client, "image check-alt", report=scan_id, image_id=image_id)
    assert any("check before you use it" in line for line in lines)


def test_alt_text_for_every_image_starts_reports_and_stops(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    """The Images tab's "Suggest alt text for all images", as three actions."""
    scan_id = seeded_db[2]
    with pytest.raises(ActionError, match="No local model"):
        _do(client, "image check-all-alt", report=scan_id)
    off, lines = _do(client, "image check-all-alt-status", report=scan_id)
    assert off["cannot_start_because"] == "check_off"
    assert any("check is off" in line for line in lines)

    client.app.state.alt_checker_factory = lambda _client: AltCheckStub()  # type: ignore[attr-defined]
    ready, lines = _do(client, "image check-all-alt-status", report=scan_id)
    assert ready["can_start"] and ready["images_to_ask_about"] >= 1
    assert f"To start: axcess image check-all-alt {scan_id}" in lines
    # Nothing is running, so there is nothing to stop, and that is not an error.
    stopped, _ = _do(client, "image check-all-alt-stop", report=scan_id)
    assert stopped["state"] == "idle"
    with pytest.raises(ActionError) as caught:
        _do(client, "image check-all-alt", report=99999)
    assert caught.value.problem == Problem.NOT_FOUND


def test_an_ai_suggestion_is_asked_for_read_and_rated(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, _, scan_id = seeded_db
    monkeypatch.setenv("AUDIT_SUGGESTIONS_ENABLED", "true")
    monkeypatch.setenv("AUDIT_ACCESS_TOKEN", "")
    client = suggestions._client(seeded_db)
    number = suggestions._add_finding(db_path, scan_id)

    assert _do(client, "suggestion status")[1][0] == "AI suggestions can be used now."
    asked, lines = _do(client, "suggestion start", report=scan_id, number=number)
    assert lines[0].endswith("Waiting to start")
    asyncio.run(suggestions._worker(seeded_db, suggestions.FakeProvider()).process_one())

    given = {"report": scan_id, "suggestion": asked["suggestion"]}
    shown, lines = _do(client, "suggestion show", **given)
    assert "Written by AI on this computer. It can be wrong. Check it before you use it." in lines
    assert '| <label for="q">Search</label><input id="q">' in lines
    assert any("does not show that the page meets WCAG" in line for line in lines)
    assert _do(client, "suggestion latest", report=scan_id, number=number)[0] == shown

    rated, _ = _do(client, "suggestion rate", **given, rating="not-helpful")
    assert rated["rating"] == "not_helpful"
    assert _do(client, "suggestion rate", **given, rating="none")[0]["rating"] is None

    again, _ = _do(client, "suggestion start", report=scan_id, number=number)
    stopped, _ = _do(client, "suggestion stop", report=scan_id, suggestion=again["suggestion"])
    assert stopped["status"] == "cancelled"
    with pytest.raises(ActionError, match="to suggest a fix for"):
        _do(client, "suggestion start", report=scan_id, number=99999)


def test_new_scan_says_what_it_would_cover_and_can_use(client: TestClient) -> None:
    _, lines = _do(client, "scan check-address", address="example.edu/docs/")
    assert "It would cover only pages under example.edu/docs/" in lines
    _, lines = _do(client, "scan check-address", address="example.edu/docs/", whole_site=True)
    assert "It would cover all of example.edu." in lines
    with pytest.raises(ActionError, match="must start with http"):
        _do(client, "scan check-address", address="ftp://example.edu/")
    for name in ("scan alfa-ready", "scan ai-ready", "scan sign-in-ready"):
        _, lines = _do(client, name)
        assert all("can be used" in line or "cannot be used" in line for line in lines)


@pytest.fixture
def sign_in_client(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    """The app on this computer, with stand-ins for the windows and the scans."""

    async def no_scan(*_args: Any, **_options: Any) -> None:
        pass

    db_path, blob_dir, _ = seeded_db
    for fake in (FakeSignInSession, FakeGoogleSession):
        monkeypatch.setattr(fake, "instances", [])
    monkeypatch.setattr(FakeGoogleSession, "signed_in", False)
    monkeypatch.setattr(server, "ManualAuthenticationSession", FakeSignInSession)
    monkeypatch.setattr(server, "GoogleBrowserSession", FakeGoogleSession)
    monkeypatch.setattr(server, "_run_local_login_background", no_scan)
    monkeypatch.setattr(server, "_run_background_crawl", no_scan)
    with local_client(server.create_app(db_path=db_path, blob_dir=blob_dir)) as client:
        yield client


def _waiting(client: TestClient, group: str) -> Any:
    """The sign-in once its window, which opens in a task, is open."""
    for _ in range(100):
        waiting = _do(client, f"{group} status")[0]["sign_in"]
        google = waiting.get("google") or {"status": "awaiting_authentication"}
        if waiting["status"] == google["status"] == "awaiting_authentication":
            break
        time.sleep(0.02)
    return waiting


def test_a_person_signs_in_and_the_scan_starts(sign_in_client: TestClient) -> None:
    assert _do(sign_in_client, "sign-in status")[1] == ["No sign-in is waiting."]
    with pytest.raises(ActionError, match="must start with https://"):
        _do(sign_in_client, "sign-in open", address="http://app.example.test/")

    opened, _ = _do(sign_in_client, "sign-in open", address="app.example.test/a/", max_pages=5)
    assert _waiting(sign_in_client, "sign-in")["window_open"] is True
    FakeSignInSession.instances[0].close_window()
    _, lines = _do(sign_in_client, "sign-in status")
    assert any("axcess sign-in reopen-window" in line for line in lines)
    _do(sign_in_client, "sign-in reopen-window")
    started, lines = _do(sign_in_client, "sign-in start-scan")
    assert "Settings, Command and AI agents" in lines[-1]
    _do(sign_in_client, "sign-in scan-status", report=started["scan_id"])
    with pytest.raises(ActionError, match="has ended"):
        _do(sign_in_client, "sign-in show", sign_in=opened["sign_in_id"])
    # The report itself stays the person's until they allow it.
    with pytest.raises(ActionError, match="made with a sign-in"):
        _do(sign_in_client, "report show", report=started["scan_id"])


def test_a_sign_in_scan_can_sign_in_to_google_next(
    sign_in_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _do(sign_in_client, "sign-in open", address="app.example.test", google_sign_in=True)
    _waiting(sign_in_client, "sign-in")
    with pytest.raises(ActionError, match="Sign in to Google first"):
        _do(sign_in_client, "sign-in start-scan")
    _, lines = _do(sign_in_client, "sign-in status")
    assert any("axcess sign-in open-google" in line for line in lines)
    _do(sign_in_client, "sign-in open-google")
    _waiting(sign_in_client, "sign-in")
    FakeGoogleSession.instances[0].close_window()
    _do(sign_in_client, "sign-in reopen-google")
    with pytest.raises(ActionError, match="not signed in yet"):
        _do(sign_in_client, "sign-in start-scan")
    cancelled, _ = _do(sign_in_client, "sign-in cancel")
    assert cancelled["status"] == "cancelled"
    ended, _ = _do(sign_in_client, "sign-in show", sign_in=cancelled["sign_in_id"])
    assert ended["status"] == "cancelled"


def test_a_public_scan_can_wait_for_a_google_sign_in(
    sign_in_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    given = {"address": "example.test", "google_sign_in": True}
    asked, lines = _do(sign_in_client, "scan start", **given)
    assert asked["scan_id"] is None
    assert "has not started yet" in lines[0]
    _waiting(sign_in_client, "google-sign-in")
    FakeGoogleSession.instances[0].close_window()
    _do(sign_in_client, "google-sign-in reopen-window")
    _do(sign_in_client, "google-sign-in cancel")
    ended, _ = _do(
        sign_in_client, "google-sign-in show", sign_in=asked["google_sign_in"]["sign_in_id"]
    )
    assert ended["status"] == "cancelled"

    _do(sign_in_client, "scan start", **given)
    _waiting(sign_in_client, "google-sign-in")
    monkeypatch.setattr(FakeGoogleSession, "signed_in", True)
    started, _ = _do(sign_in_client, "google-sign-in start-scan")
    assert started["scan_id"]


def test_a_page_on_another_website_opens_no_sign_in(sign_in_client: TestClient) -> None:
    """A program needs no Origin. A page has one, and cannot mark itself as a
    program without the browser asking the server first."""
    for headers in (
        {},
        {"origin": "https://evil.example"},
        {"origin": "https://evil.example", "x-axcess-client": "mcp"},
    ):
        answer = sign_in_client.post("/api/local-login-scans", headers=headers, json=SIGN_IN_BODY)
        assert answer.status_code == 403, headers
    assert FakeSignInSession.instances == []


def test_what_axcess_checks_and_found(
    client: TestClient, seeded_db: tuple[Path, Path, int], occurrence: int
) -> None:
    listed, lines = _do(client, "coverage list", wcag_version="2.2", checked_by="you-check")
    assert listed["counts"]["you-check"] == len(listed["criteria"]) > 0
    assert lines[-1] == "An automatic check never proves that a page meets a criterion."
    shown, lines = _do(client, "coverage show", criterion="1.4.3")
    assert [rule["id"] for rule in shown["rules"]] == ["color-contrast"]
    with pytest.raises(ActionError, match=r"no criterion 9\.9\.9") as caught:
        _do(client, "coverage show", criterion="9.9.9")
    assert caught.value.problem == Problem.NOT_FOUND

    found, _ = _do(client, "coverage found", report=seeded_db[2])
    assert found["layers"]["total"] >= 1
    assert _do(client, "coverage found")[0]["report"] is None
    roadmap, lines = _do(client, "coverage roadmap")
    assert len(lines) == len(roadmap["shipped"]) + roadmap["counts"]["planned"] + 1


@pytest.fixture
def desktop(
    seeded_db: tuple[Path, Path, int], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, FakeLlamaRuntime]]:
    """The desktop app, with a stand-in for the AI program and its downloads."""
    monkeypatch.setenv("AUDIT_DESKTOP", "1")
    monkeypatch.setenv("AUDIT_DATA_DIR", str(tmp_path / "ai-data"))
    monkeypatch.setattr(custom, "DISK_MARGIN", 0)
    made = use_fake_ai(monkeypatch.setattr)
    db_path, blob_dir, _ = seeded_db
    with TestClient(server.create_app(db_path=db_path, blob_dir=blob_dir)) as client:
        yield client, made[0]


def _ai_state(client: TestClient, wanted: str) -> Any:
    """The AI state once it is ``wanted``: a download ends in a thread."""
    for _ in range(100):
        status, _ = _do(client, "ai status")
        if status["state"] == wanted:
            break
        time.sleep(0.02)
    assert status["state"] == wanted
    return status


def test_ai_is_downloaded_paused_used_and_removed(
    desktop: tuple[TestClient, FakeLlamaRuntime],
) -> None:
    client, runtime = desktop
    listed, _ = _do(client, "ai models")
    assert [size["size"] for size in listed["sizes"]] == ["small", "standard", "large"]
    assert _ai_state(client, "not_set_up")["in_use"] is None
    with pytest.raises(ActionError, match="Turn them on"):
        _do(client, "ai start")

    _do(client, "ai download", size="small")
    with pytest.raises(ActionError, match="Pause it first") as caught:
        _do(client, "ai download", size="standard")
    assert caught.value.problem == Problem.REFUSED
    paused, lines = _do(client, "ai pause-download")
    assert paused["state"] == "paused"
    assert "To go on with it: axcess ai download small" in lines
    runtime.let_through.set()
    _do(client, "ai download", size="small")
    assert _ai_state(client, "on")["in_use"]["size"] == "small"

    runtime.stop()
    assert "To start it again: axcess ai start" in _do(client, "ai status")[1]
    runtime.refuses = "runtime_failed"
    with pytest.raises(ActionError, match="could not start") as caught:
        _do(client, "ai start")
    assert caught.value.problem == Problem.REFUSED
    runtime.refuses = None
    assert _do(client, "ai start")[0]["state"] == "started"
    _do(client, "ai graphics-card-only", state="on")
    assert _ai_state(client, "on")["graphics_card_only"] is True
    _do(client, "ai turn", state="off")
    assert _ai_state(client, "off")["in_use"]["size"] == "small"

    assert _do(client, "ai remove")[0]["removed"] is True
    assert _ai_state(client, "not_set_up")["in_use"] is None
    assert runtime.downloaded == set()


def test_a_model_file_a_person_added_is_used(
    desktop: tuple[TestClient, FakeLlamaRuntime],
) -> None:
    client, runtime = desktop
    runtime.downloaded.add("the program")
    added = client.put(
        "/api/ai/my-models",
        params={"kind": "model", "name": "a.gguf"},
        content=gguf(name="Tiny\x1b[2J", body=b"weights"),
    )
    assert added.status_code == 200
    used, lines = _do(client, "ai use-my-model", model="a.gguf", temperature=0.6)
    assert used["in_use"]["own_model"] == used["own_models"][0]["name"]
    assert "text only" in lines[0]
    assert "\x1b" not in "".join(lines)
    assert _ai_state(client, "on")["in_use"]["size"] is None


def test_ai_features_are_only_in_the_desktop_app(client: TestClient) -> None:
    for name, given in (("ai status", {}), ("ai turn", {"state": "off"}), ("ai remove", {})):
        with pytest.raises(ActionError, match="only in the Axcess desktop app") as caught:
            _do(client, name, **given)
        assert caught.value.problem == Problem.NOT_FOUND


def _see(client: TestClient, name: str, **given: Any) -> Picture:
    """What an agent's program gets: the picture, not a file."""
    action = next(action for action in ACTIONS if action.name == name)
    seen = run_action(
        action,
        action.input(**given),
        Server(str(client.base_url).rstrip("/"), ""),
        client="mcp",
        transport=through(client),
    )
    assert isinstance(seen, Picture)
    return seen


def test_pictures_are_seen_and_saved(
    client: TestClient, seeded_db: tuple[Path, Path, int], tmp_path: Path
) -> None:
    db_path, blob_dir, scan_id = seeded_db
    _seed_documents(db_path, scan_id, blob_dir)
    images, _ = _do(client, "image list", report=scan_id, group="with-text")
    image = next(row for row in images["images"] if row["has_picture"])["image_id"]
    documents, _ = _do(client, "document list", report=scan_id, limit=500)
    (pdf,) = [row["document"] for row in documents["documents"] if row["has_picture"]]
    for name, given, ending in (
        ("image picture", {"image_id": image}, f"image-{image}.png"),
        ("document picture", {"document": pdf}, f"document-{pdf}.jpg"),
    ):
        saved, lines = _do(client, name, new_file=chosen(str(tmp_path)), report=scan_id, **given)
        assert Path(saved["file"]).name == f"report-{scan_id}-{ending}"
        seen = _see(client, name, report=scan_id, **given)
        assert Path(saved["file"]).read_bytes() == seen.data
        assert lines[-1] == seen.shows == saved["shows"]

    other = next(r["document"] for r in documents["documents"] if not r["has_picture"])
    for name, given in (
        ("document picture", {"document": other}),
        ("image picture", {"image_id": 99999}),
    ):
        with pytest.raises(ActionError) as caught:
            _see(client, name, report=scan_id, **given)
        assert caught.value.problem == Problem.NOT_FOUND


def test_an_occurrences_screenshots_are_seen(
    client: TestClient, seeded_db: tuple[Path, Path, int], occurrence: int
) -> None:
    db_path, blob_dir, scan_id = seeded_db
    page = add_screenshot_finding(db_path, blob_dir, scan_id)
    assert add_form_error_finding(db_path, blob_dir, scan_id)[0] == page
    rows = _do(client, "page show", report=scan_id, page=page)[0]["occurrences"]
    by_rule = {row["rule_id"]: row for row in rows}
    place = {"report": scan_id, "page": page}

    form = by_rule["form-error-not-described"]
    assert form["has_screenshot"] and form["has_screenshot_before"]
    after = _see(client, "occurrence screenshot", **place, occurrence=form["occurrence"])
    before = _see(
        client, "occurrence screenshot", **place, occurrence=form["occurrence"], before=True
    )
    assert before.data != after.data
    assert "before its button was pressed" in before.shows
    assert "after its button was pressed" in after.shows

    plain = by_rule["color-contrast"]["occurrence"]
    shown = _see(client, "occurrence screenshot", **place, occurrence=plain)
    assert "outline" in shown.shows
    assert "button" not in shown.shows
    for given, why in (
        ({"occurrence": plain, "before": True}, "from before a button"),
        ({"occurrence": occurrence}, "has no screenshot"),
        ({"occurrence": 99999}, "has no occurrence #99999"),
    ):
        with pytest.raises(ActionError, match=why) as caught:
            _see(client, "occurrence screenshot", **place, **given)
        assert caught.value.problem == Problem.NOT_FOUND
