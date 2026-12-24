"""Programs get reports made with a sign-in only if the person allows it.

Plan step 8, ``audit.web.program_access``. The main test asks every route that
reads, so a route added later is covered without a change here.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from support.app_routes import every_route

from audit.actions.catalogue import ACTIONS
from audit.actions.client import ActionError, Problem, Server, run_action
from audit.blob_store import BlobStore
from audit.db import repo
from audit.db.schema import connect
from audit.synthesizer.findings import synthesize_findings
from audit.web.launch import KEY_ENV
from audit.web.program_access import ACCESS_FILE
from audit.web.server import create_app

from .conftest import _pixel_png, through

pytestmark = pytest.mark.ui

LOCAL = "http://127.0.0.1:8765"
KEY = "launch-key"
#: In every text of the sign-in report, and its number: neither may leave.
MARK = "zebramark"
HIDDEN_ID = 987_654

SIGN_INS = {
    "a sign-in scan": {"browser_only": True, "resumable": False},
    "a sign-in scan without scripts": {"browser_only": False, "resumable": False},
    "an old sign-in scan": {"browser_only": True},
    "Google": {"google_sign_in": True},
    "a user name in the address": {"start_address_sign_in": True},
}


class Case:
    """The app, its public report, and a sign-in report of the same site."""

    def __init__(self, app: FastAPI, db_path: Path, public_id: int, ids: dict[str, int]) -> None:
        self.app = app
        self.db_path = db_path
        self.public_id = public_id
        self.ids = ids
        self.picture = ""
        self.program = self._client({"X-Access-Token": KEY})
        self.window = self._client({"Cookie": f"aa_access_8765={KEY}"})

    def _client(self, headers: dict[str, str]) -> TestClient:
        return TestClient(
            self.app,
            base_url=LOCAL,
            client=("127.0.0.1", 45000),
            headers=headers,
            raise_server_exceptions=False,
        )

    def configure(self, config: dict[str, Any] | str) -> None:
        text = config if isinstance(config, str) else json.dumps(config)
        with connect(self.db_path) as conn:
            conn.execute("UPDATE scans SET config_json = ? WHERE id = ?", (text, HIDDEN_ID))

    def allow(self, allowed: bool) -> None:
        answer = self.window.put(
            "/api/program-access",
            json={"sign_in_reports": allowed},
            headers={"Origin": LOCAL},
        )
        assert answer.status_code == 200, answer.text


def _seed_sign_in_report(db_path: Path, blob_dir: Path) -> tuple[dict[str, int], str]:
    conn = connect(db_path)
    try:
        conn.execute(
            "INSERT INTO scans (id, seed_url, status, page_count, finding_count, config_json, "
            "finished_at) VALUES (?, 'http://example.com/', 'completed', 1, 0, ?, "
            "CURRENT_TIMESTAMP)",
            (HIDDEN_ID, json.dumps(SIGN_INS["a sign-in scan"])),
        )
        page_id = repo.upsert_page(
            conn,
            scan_id=HIDDEN_ID,
            url_normalized=f"http://example.com/{MARK}",
            status_code=200,
            title=MARK,
            render_mode="js",
            html_hash="2" * 64,
            rendered_html=f"<h1>{MARK}</h1>".encode(),
        )
        occurrence_id = repo.upsert_axe_violation(
            conn,
            page_id=page_id,
            scan_id=HIDDEN_ID,
            rule_id="label",
            wcag_sc="4.1.2",
            wcag_scs="4.1.2",
            wcag_level="A",
            impact="serious",
            help=f"Form elements must have labels {MARK}",
            help_url="https://example.com/label",
            target_selector=f"#{MARK}",
            failure_summary=MARK,
            html_snippet=f'<input id="{MARK}">',
            target_hash="b" * 64,
        )
        png = _pixel_png(color=(1, 2, 3))
        content_hash, blob_path = BlobStore(blob_dir).store(png, "image/png")
        image_id = repo.upsert_image(
            conn,
            content_hash=content_hash,
            src_url=f"http://example.com/{MARK}.png",
            mime="image/png",
            bytes_len=len(png),
            width=40,
            height=40,
            blob_path=blob_path,
            has_svg_text=False,
            scan_id=HIDDEN_ID,
        )
        repo.upsert_page_image(
            conn,
            page_id=page_id,
            image_id=image_id,
            alt_text=None,
            role=None,
            context_snippet=MARK,
            position=0,
        )
        repo.upsert_analysis(
            conn,
            image_id=image_id,
            ocr_text=MARK,
            ocr_confidence=92.5,
            vlm_classification="essential",
            vlm_rationale=MARK,
            has_text=True,
            model_versions={"ocr": "t", "vlm": "s", "prompt": "v"},
        )
        synthesize_findings(conn, scan_id=HIDDEN_ID)
        conn.commit()
        finding = conn.execute("SELECT id FROM findings WHERE scan_id = ?", (HIDDEN_ID,)).fetchone()
    finally:
        conn.close()
    return {
        "page_id": page_id,
        "a11y_finding": occurrence_id,
        "finding": int(finding["id"]),
        "image_id": image_id,
    }, content_hash


@pytest.fixture
def case(
    seeded_db: tuple[Path, Path, int],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    access_checks_on: None,
) -> Case:
    monkeypatch.setenv("AUDIT_ACCESS_TOKEN", "")
    monkeypatch.setenv("AUDIT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv(KEY_ENV, KEY)
    db_path, blob_dir, public_id = seeded_db
    ids, picture = _seed_sign_in_report(db_path, blob_dir)
    app = create_app(db_path=db_path, blob_dir=blob_dir)
    made = Case(app, db_path, public_id, ids)
    made.picture = picture
    return made


def _reads(case: Case) -> list[tuple[str, dict[str, Any], bool]]:
    """Every reading route: address, query, and whether it names the report."""
    asked = []
    for route in every_route(case.app):
        if not isinstance(route, APIRoute) or "GET" not in route.methods:
            continue
        if not route.path.startswith(("/api/", "/blobs/")):
            continue
        values = {
            "image_id": case.ids["image_id"],
            "page_id": case.ids["page_id"],
            "finding_id": case.ids["finding"],
            "occurrence_id": case.ids["a11y_finding"],
            "occurrence_kind": "a11y",
            "issue_key": "axe:label",
            "fmt": "json",
            "content_hash": case.picture,
        }

        def fill(scan_id: int, path: str = route.path, values: dict[str, Any] = values) -> str:
            found = {**values, "scan_id": scan_id}
            return re.sub(r"\{(\w+)(?::\w+)?\}", lambda m: str(found.get(m.group(1), 1)), path)

        # A route that reads occurrences by number is asked for the hidden one.
        draft = {"ids": case.ids["a11y_finding"]}
        if "/export" in route.path:
            draft["draft"] = "acknowledged"
        for scan_id in (case.public_id, HIDDEN_ID) if "{scan_id" in route.path else (0,):
            # A finding's number names its report too.
            names = scan_id == HIDDEN_ID or route.path.startswith("/api/findings/")
            asked.append((fill(scan_id), draft, names))
            taken = {item.alias for item in route.dependant.query_params}
            for other in taken & {"compare_to", "scan_id"}:
                asked.append((fill(scan_id), {**draft, other: HIDDEN_ID}, True))
    return asked


def test_no_route_shows_a_program_a_report_made_with_a_sign_in(case: Case) -> None:
    reads = _reads(case)
    shown_to_window = 0
    for address, query, names_it in reads:
        answer = case.program.get(address, params=query)
        assert MARK.encode() not in answer.content, (address, query)
        if not names_it:
            assert str(HIDDEN_ID).encode() not in answer.content, (address, query)
        assert answer.status_code != 500, (address, query, answer.text)
        shown_to_window += MARK.encode() in case.window.get(address, params=query).content
    # The window does see it, so the marks really are where the routes look.
    assert shown_to_window >= 10, shown_to_window


@pytest.mark.parametrize("config", SIGN_INS.values(), ids=SIGN_INS.keys())
def test_each_kind_of_sign_in_counts(case: Case, config: dict[str, Any]) -> None:
    case.configure(config)
    refused = case.program.get(f"/api/scans/{HIDDEN_ID}")
    assert refused.status_code == 403
    assert "Settings, Command and AI agents" in refused.json()["error"]
    case.configure({"browser_only": False, "resumable": True, "google_sign_in": False})
    assert case.program.get(f"/api/scans/{HIDDEN_ID}").status_code == 200


def test_settings_that_cannot_be_read_count_as_a_sign_in(case: Case) -> None:
    case.configure("{not json")
    assert case.program.get(f"/api/scans/{HIDDEN_ID}").status_code == 403
    assert case.window.get(f"/api/scans/{HIDDEN_ID}").status_code == 200


def test_its_pictures_are_not_shown_unless_a_public_report_has_them(case: Case) -> None:
    address = f"/blobs/{case.picture}"
    assert case.window.get(address).status_code == 200
    assert case.program.get(address).status_code == 404
    with connect(case.db_path) as conn:
        page = conn.execute(
            "SELECT id FROM pages WHERE scan_id = ? LIMIT 1", (case.public_id,)
        ).fetchone()
        repo.upsert_page_image(
            conn,
            page_id=int(page["id"]),
            image_id=case.ids["image_id"],
            alt_text=None,
            role=None,
            context_snippet=None,
            position=9,
        )
    assert case.program.get(address).status_code == 200


def test_the_list_says_how_many_are_left_out(case: Case) -> None:
    listed = case.program.get("/api/scans")
    assert [row["id"] for row in listed.json()] == [case.public_id]
    assert listed.headers["x-axcess-hidden-reports"] == "1"
    seen = case.window.get("/api/scans")
    assert {row["id"] for row in seen.json()} == {case.public_id, HIDDEN_ID}
    assert "x-axcess-hidden-reports" not in seen.headers


def test_a_program_cannot_change_one_either(case: Case) -> None:
    occurrence, image = case.ids["a11y_finding"], case.ids["finding"]
    new = {"status": "reviewing"}
    many = range(10**9, 10**9 + 40_000)
    for method, address, body in [
        ("POST", f"/api/a11y-findings/{occurrence}/status", new),
        ("POST", f"/api/findings/{image}/status", new),
        ("POST", "/api/a11y-findings/bulk-status", {**new, "finding_ids": [occurrence]}),
        ("POST", "/api/findings/bulk-status", {**new, "finding_ids": [image]}),
        # More than SQLite takes as values of one statement.
        ("POST", "/api/a11y-findings/bulk-status", {**new, "finding_ids": [*many, occurrence]}),
        ("POST", "/api/findings/bulk-status", {**new, "finding_ids": [*many, image]}),
        ("POST", f"/api/scans/{HIDDEN_ID}/cancel", None),
        ("POST", f"/api/scans/{HIDDEN_ID}/continue", None),
        ("DELETE", f"/api/scans/{HIDDEN_ID}", None),
    ]:
        assert case.program.request(method, address, json=body).status_code == 403, address
    with connect(case.db_path) as conn:
        statuses = conn.execute(
            "SELECT status FROM findings WHERE scan_id = ? UNION "
            "SELECT status FROM page_a11y_findings WHERE scan_id = ?",
            (HIDDEN_ID, HIDDEN_ID),
        ).fetchall()
    assert [row["status"] for row in statuses] == ["new"]
    # Public reports can be changed as before: the view is for reads only.
    assert case.program.delete(f"/api/scans/{case.public_id}").status_code == 200


def test_the_person_allows_it_and_a_program_cannot(case: Case) -> None:
    own = case.program.put("/api/program-access", json={"sign_in_reports": True})
    assert own.status_code == 403
    assert case.program.get("/api/program-access").json() == {"sign_in_reports": False}
    case.allow(True)
    assert case.program.get(f"/api/scans/{HIDDEN_ID}").status_code == 200
    assert len(case.program.get("/api/scans").json()) == 2
    assert case.program.get(f"/blobs/{case.picture}").status_code == 200
    case.allow(False)
    assert case.program.get(f"/api/scans/{HIDDEN_ID}").status_code == 403


def test_a_damaged_choice_is_a_no(case: Case, tmp_path: Path) -> None:
    case.allow(True)
    (tmp_path / "data" / ACCESS_FILE).write_text('{"sign_in_reports": "yes"}')
    assert case.program.get(f"/api/scans/{HIDDEN_ID}").status_code == 403


def test_the_mark_alone_makes_a_program(case: Case) -> None:
    marked = {"X-Axcess-Client": "mcp"}
    assert case.window.get(f"/api/scans/{HIDDEN_ID}", headers=marked).status_code == 403


def test_the_command_says_why_and_what_is_left_out(case: Case) -> None:
    def do(name: str, **given: Any) -> Any:
        action = next(action for action in ACTIONS if action.name == name)
        return run_action(
            action,
            action.input(**given),
            Server(LOCAL, KEY),
            client="command-line",
            transport=through(case.program),
        )

    with pytest.raises(ActionError, match="made with a sign-in") as caught:
        do("report show", report=HIDDEN_ID)
    assert caught.value.problem == Problem.REFUSED
    listed = do("report list")
    assert (listed["total"], listed["hidden_reports"]) == (1, 1)
    # The newest report is the hidden one; the one shown is the public one.
    assert do("scan status")["id"] == case.public_id
    do("report delete", report=case.public_id)
    with pytest.raises(ActionError, match="Not shown: 1 report made with a sign-in"):
        do("scan status")
