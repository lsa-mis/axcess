"""What is recorded of changes, exports and refusals (plan step 7b, review A09)."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from support.app_routes import every_route
from support.reviews import to_put_back

from audit.db.schema import connect
from audit.web import security_log, server
from audit.web.launch import KEY_ENV
from audit.web.security_log import LOG_FILENAME, SecurityLog

pytestmark = pytest.mark.ui

LOCAL = "http://127.0.0.1:8765"
KEY = "launch-key-that-must-not-be-written"
PROGRAM = {"X-Access-Token": KEY}
WINDOW = {"Cookie": f"aa_access_8765={KEY}", "Origin": LOCAL}


class Record:
    def __init__(
        self, app: FastAPI, client: TestClient, folder: Path, scan_id: int, finding_id: int
    ) -> None:
        self.app = app
        self.client = client
        self.path = folder / LOG_FILENAME
        self.scan_id = scan_id
        self.finding_id = finding_id

    def ask(self, method: str, path: str, headers: dict[str, str], **options: Any) -> Any:
        self.client.cookies.clear()
        return self.client.request(method, path, headers=headers, **options)

    @property
    def text(self) -> str:
        return self.path.read_text(encoding="utf-8") if self.path.exists() else ""

    @property
    def events(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.text.splitlines()]


@pytest.fixture
def record(
    seeded_db: tuple[Path, Path, int],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    access_checks_on: None,
) -> Iterator[Record]:
    async def no_crawl(*_args: Any, **_options: Any) -> None:
        return None

    monkeypatch.setattr(server, "_run_background_crawl", no_crawl)
    monkeypatch.setenv("AUDIT_ACCESS_TOKEN", "")
    monkeypatch.setenv("AUDIT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv(KEY_ENV, KEY)
    db_path, blob_dir, scan_id = seeded_db
    with connect(db_path) as conn:
        finding = conn.execute(
            "SELECT id FROM findings WHERE scan_id = ? LIMIT 1", (scan_id,)
        ).fetchone()
    app = server.create_app(db_path=db_path, blob_dir=blob_dir)
    # One client for the whole test, as a server has one event loop.
    with TestClient(
        app,
        base_url=LOCAL,
        client=("127.0.0.1", 45000),
        raise_server_exceptions=False,
        follow_redirects=False,
    ) as client:
        yield Record(app, client, tmp_path / "logs", scan_id, int(finding["id"]))


def _brief(event: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in event.items() if name not in {"time", "status_code"}}


def test_a_scan_from_start_to_deletion_with_who_did_it(record: Record) -> None:
    command = {**PROGRAM, "X-Axcess-Client": "command-line"}
    agent = {**PROGRAM, "X-Axcess-Client": "mcp"}
    started = record.ask(
        "POST",
        "/api/scans",
        command,
        json={"url": "https://site.example/part/", "max_pages": 1},
    )
    number = started.json()["scan_id"]
    record.ask("POST", f"/api/scans/{number}/cancel", agent)
    record.ask("DELETE", f"/api/scans/{number}", WINDOW)
    record.ask("DELETE", f"/api/scans/{number}", PROGRAM)
    assert [_brief(event) for event in record.events] == [
        {
            "event": "scan.start",
            "client": "command-line",
            "done": True,
            "report": number,
            "address": "https://site.example/part/",
        },
        {"event": "scan.stop", "client": "mcp", "done": True, "report": number},
        {"event": "report.delete", "client": "window", "done": True, "report": number},
        {"event": "report.delete", "client": "program", "done": False, "report": number},
    ]


def test_a_start_address_is_kept_without_its_sign_in_and_query(record: Record) -> None:
    address = "https://anna:s3cret@site.example/part/?session=abcdef#x"
    started = record.ask("POST", "/api/scans", PROGRAM, json={"url": address, "max_pages": 1})
    (event,) = record.events
    assert (event["report"], event["address"]) == (
        started.json()["scan_id"],
        "https://site.example/part/",
    )
    for secret in ("s3cret", "anna", "session", "abcdef"):
        assert secret not in record.text


def test_statuses_and_exports(record: Record) -> None:
    number = record.finding_id
    change = {"status": "remediated", "rationale": "what-the-person-typed"}
    record.ask("POST", f"/api/findings/{number}/status", PROGRAM, json=change)
    many = {**change, "finding_ids": [number]}
    record.ask("POST", "/api/findings/bulk-status", PROGRAM, json=many)
    export = f"/api/scans/{record.scan_id}/export/json?draft=acknowledged"
    record.ask("GET", export, PROGRAM)
    record.ask("GET", f"/api/scans/{record.scan_id}/pages/export.csv", WINDOW)
    one, several, first, second = (_brief(event) for event in record.events)
    assert one == {
        "event": "status.change",
        "client": "program",
        "done": True,
        "image": number,
        "status": "remediated",
    }
    assert (several["many"], several["numbers"], several["count"]) == ("findings", [number], 1)
    assert (first["event"], first["report"], first["format"]) == (
        "report.export",
        record.scan_id,
        "json",
    )
    assert (second["client"], second["format"]) == ("window", "pages")
    assert "what-the-person-typed" not in record.text


def test_an_answer_is_recorded_because_it_can_change_a_status(record: Record) -> None:
    review = f"/api/scans/{record.scan_id}/pages/1/review"
    answer = {"decision": "not_a_problem", "a11y_finding_ids": [987654], "notes": "typed-notes"}
    record.ask("PUT", review, PROGRAM, json=answer)
    (event,) = record.events
    assert _brief(event) == {
        "event": "occurrence.review",
        "client": "program",
        "done": False,
        "report": record.scan_id,
        "page": 1,
        "decision": "not_a_problem",
        "occurrences": [987654],
        "images_on_page": [],
        "repeat_of": None,
        "repeats": [],
        "repeat_images_on_page": [],
        "repeat_count": 0,
    }
    assert "typed-notes" not in record.text


def test_an_answer_that_includes_repeats_says_which_and_how_many(record: Record) -> None:
    """One yes can include 500 others. Of a list, the record keeps the first 50 numbers."""
    review = f"/api/scans/{record.scan_id}/pages/1/review"
    others = list(range(987001, 987061))
    answer = {
        "decision": "repeat",
        "a11y_finding_ids": [987654],
        "repeat_of": 321,
        "repeat_elements": [
            {"a11y_finding_ids": others[:2], "page_image_ids": [987100]},
            *({"a11y_finding_ids": [one]} for one in others[2:]),
        ],
    }
    record.ask("PUT", review, PROGRAM, json=answer)
    title = {"a11y_finding_ids": [987654], "title": "typed-title"}
    record.ask("PUT", review, PROGRAM, json=title)
    repeat, _ = record.events
    assert (repeat["decision"], repeat["repeat_of"], repeat["repeat_count"]) == ("repeat", 321, 61)
    assert (repeat["repeats"], repeat["repeat_images_on_page"]) == (others[:50], [987100])
    assert "typed-title" not in record.text


def test_an_undo_is_recorded_with_what_it_put_back(
    record: Record, seeded_db: tuple[Path, Path, int]
) -> None:
    """It can change many answers, and a status with each."""
    db_path, _, scan_id = seeded_db
    with connect(db_path) as conn:
        page, image = conn.execute(
            "SELECT pi.page_id, pi.id FROM page_images pi JOIN pages p ON p.id = pi.page_id "
            "WHERE p.scan_id = ? ORDER BY pi.id LIMIT 1",
            (scan_id,),
        ).fetchone()
    report = f"/api/scans/{scan_id}"
    answer = {"decision": "not_a_problem", "page_image_ids": [image], "notes": "typed-notes"}
    saved = record.ask("PUT", f"{report}/pages/{page}/review", WINDOW, json=answer).json()
    back = {"changed": to_put_back(saved["changed"])}
    record.ask("POST", f"{report}/reviews/undo", WINDOW, json=back)
    _, undo = record.events
    assert _brief(undo) == {
        "event": "occurrence.undo_review",
        "client": "window",
        "done": True,
        "report": scan_id,
        "review_count": 1,
        "occurrences": [],
        "images_on_page": [image],
    }
    assert "typed-notes" not in record.text


def test_manual_checks_and_the_expert_review(record: Record) -> None:
    """Axcess keeps no name with a manual result, so this says who recorded it."""
    agent = {**PROGRAM, "X-Axcess-Client": "mcp"}
    scan = f"/api/scans/{record.scan_id}"
    result = {"outcome": "pass", "rationale": "what-the-person-typed"}
    note = {"note": "what-the-person-typed"}
    record.ask("PATCH", f"{scan}/manual-checks/1.4.3", agent, json=result)
    record.ask("POST", f"{scan}/manual-checks/1.4.3/evidence", agent, json=note)
    record.ask("PUT", f"{scan}/evaluation", agent, json={"status": "completed"})
    who = {"client": "mcp", "report": record.scan_id}
    assert [_brief(event) for event in record.events] == [
        {
            **who,
            "event": "manual_check.change",
            "done": True,
            "criterion": "1.4.3",
            "result": "pass",
        },
        {**who, "event": "manual_check.add_note", "done": True, "criterion": "1.4.3"},
        {**who, "event": "expert_review.change", "done": False, "status": "completed"},
    ]
    assert "what-the-person-typed" not in record.text


def test_a_refused_change_is_recorded_as_not_done(record: Record) -> None:
    own = {"sign_in_reports": True}
    assert record.ask("PUT", "/api/program-access", PROGRAM, json=own).status_code == 403
    assert record.ask("PUT", "/api/program-access", WINDOW, json=own).status_code == 200
    asked, allowed = (_brief(event) for event in record.events)
    assert asked == {"event": "setting.program_access", "client": "program", "done": False}
    assert (allowed["done"], allowed["sign_in_reports"]) == (True, True)


def test_links_are_recorded_without_their_code(record: Record) -> None:
    link = record.ask("POST", "/api/open-links", PROGRAM, json={"next": "/scans/1"}).json()["path"]
    record.ask("GET", link, {})
    record.ask("GET", link, {})
    assert [(event["event"], event["done"]) for event in record.events] == [
        ("link.make", True),
        ("link.use", True),
        ("link.use", False),
    ]
    assert parse_qs(urlsplit(link).query)["code"][0] not in record.text


def test_refusals_name_the_cause_and_do_not_flood(record: Record) -> None:
    for _ in range(5):
        record.ask("GET", "/api/scans", {})
    record.ask("GET", "/api/scans", {"X-Access-Token": "a-wrong-guess"})
    record.ask("DELETE", "/api/scans/1", {**PROGRAM, "Origin": "https://evil.example"})
    record.ask("GET", "/api/scans", {**PROGRAM, "Host": "evil.example"})
    assert [(event["event"], event["cause"]) for event in record.events] == [
        ("access.refused", "no_key"),
        ("access.refused", "wrong_key"),
        ("access.refused", "other_website"),
        ("access.refused", "other_computer"),
    ]
    assert "a-wrong-guess" not in record.text
    assert KEY not in record.text


def test_reading_is_not_recorded(record: Record) -> None:
    record.ask("GET", f"/api/scans/{record.scan_id}/issues", PROGRAM)
    record.ask("GET", "/app/", WINDOW)
    assert record.text == ""


def test_every_changing_route_is_an_event(record: Record, tmp_path: Path) -> None:
    """So a route added later is never missing. Known ones keep their names."""
    events = SecurityLog(tmp_path)
    names = set()
    for route in every_route(record.app):
        if not isinstance(route, APIRoute):
            continue
        for method in route.methods - {"GET"}:
            found = events.event_for(method, route.path.replace("{scan_id:int}", "7"))
            assert found is not None, (method, route.path)
            names.add(found[0])
    assert {"scan.start", "scan.stop", "scan.continue", "report.delete"} <= names


def test_only_the_owner_can_read_it(record: Record) -> None:
    record.ask("DELETE", "/api/scans/99999", PROGRAM)
    if os.name == "posix":
        assert record.path.stat().st_mode & 0o777 == 0o600


def test_the_time_between_refusals_counts_the_ones_left_out(tmp_path: Path) -> None:
    now = [0.0]
    events = SecurityLog(tmp_path, clock=lambda: now[0])
    for second in (0, 1, 2, 61):
        now[0] = second
        events.refusal("no_key", sender="127.0.0.1", method="GET", path="/api/" + "k" * 40)
    lines = [json.loads(line) for line in (tmp_path / LOG_FILENAME).read_text().splitlines()]
    assert [line["also_refused_before"] for line in lines] == [0, 2]
    assert lines[0]["path"] == "/api/…"


def test_work_goes_on_when_the_record_cannot_be_written(record: Record) -> None:
    record.path.mkdir(parents=True)
    assert record.ask("DELETE", f"/api/scans/{record.scan_id}", PROGRAM).status_code == 200


def test_an_address_is_kept_without_its_private_parts() -> None:
    assert security_log.site("https://a:b@x.test:8443/p/?q=1#f") == "https://x.test:8443/p/"
    assert security_log.site("http://[bad") == ""


def test_only_the_window_adds_the_terminal_command(
    record: Record, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A program may not add itself to the person's terminal (plan step 12)."""
    from audit import installed_app

    monkeypatch.setattr(installed_app, "find", lambda: None)
    shown = record.ask("GET", "/api/terminal-command", WINDOW).json()
    assert (shown["available"], shown["added"]) == (False, False)
    own = {"added": True}
    assert record.ask("PUT", "/api/terminal-command", PROGRAM, json=own).status_code == 403
    # From source there is no installed command to add: refused with why.
    refused = record.ask("PUT", "/api/terminal-command", WINDOW, json=own)
    assert refused.status_code == 409
    assert "installed Axcess app" in refused.json()["detail"]
    events = [_brief(event) for event in record.events]
    assert [(event["event"], event["client"], event["done"]) for event in events] == [
        ("setting.terminal_command", "program", False),
        ("setting.terminal_command", "window", False),
    ]
