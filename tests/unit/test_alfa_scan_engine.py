"""Contracts for the optional Siteimprove Alfa scan engine.

These tests deliberately never launch Node/Chromium. The bridge has its own
bounded JSON protocol; testing its parser and persisted evidence shape keeps
the normal Python suite deterministic while a manual runner smoke test covers
the pinned Node packages.
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

from audit import installed_app
from audit.analyzer import alfa
from audit.analyzer.alfa import AlfaAvailability, AlfaError, AlfaFinding, _parse_result
from audit.crawler.orchestrator import CrawlSummary, _persist_alfa
from audit.db import repo
from audit.exports.audit_report import build_audit_cards, render_audit_report
from audit.exports.collector import collect_scan
from audit.exports.jira_export import render_jira_csv
from audit.exports.markdown_report import render_markdown
from audit.web import a11y_queries, issues


def _seed_scan_and_page(conn: sqlite3.Connection) -> tuple[int, int]:
    scan_id = int(
        conn.execute(
            "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'completed', ?)",
            ("https://example.test/", '{"alfa_enabled": true}'),
        ).lastrowid
    )
    page_id = int(
        conn.execute(
            "INSERT INTO pages (scan_id, url_normalized, status_code, render_mode) "
            "VALUES (?, ?, 200, 'js')",
            (scan_id, "https://example.test/"),
        ).lastrowid
    )
    return scan_id, page_id


def test_alfa_protocol_preserves_failed_and_cant_tell_evidence() -> None:
    payload = {
        "protocol_version": 1,
        "engine": "alfa",
        "url": "https://example.test/",
        "status": 200,
        "outcome_counts": {"failed": 1, "cantTell": 1},
        "findings": [
            {
                "rule_id": "sia-r2",
                "rule_uri": "https://alfa.siteimprove.com/rules/sia-r2",
                "outcome": "failed",
                "mode": "automatic",
                "wcag_sc": "1.1.1",
                "wcag_scs": ["1.1.1"],
                "wcag_level": "A",
                "help": "WCAG 1.1.1: Non-text Content",
                "failure_summary": "The image does not have an accessible name.",
                "target_hint": "<img src='logo.png'>",
                "evidence": '{"target":"img"}',
            },
            {
                "rule_id": "sia-r55",
                "rule_uri": "https://alfa.siteimprove.com/rules/sia-r55",
                "outcome": "cantTell",
                "mode": "semiAuto",
                "wcag_sc": "1.3.1",
                "wcag_scs": ["1.3.1"],
                "wcag_level": "A",
                "help": "WCAG 1.3.1: Info and Relationships",
                "failure_summary": "Expert answer required.",
                "target_hint": "<table>",
                "evidence": '{"question":"layout table?"}',
            },
        ],
    }

    result = _parse_result(json.dumps(payload).encode())

    assert result.failed_total == 1
    assert result.cant_tell_total == 1
    assert [finding.outcome for finding in result.findings] == ["failed", "cant_tell"]
    assert result.findings[1].impact is None


def test_alfa_protocol_rejects_unrecognized_outcomes() -> None:
    payload = {
        "protocol_version": 1,
        "engine": "alfa",
        "outcome_counts": {},
        "findings": [{"rule_id": "sia-r1", "outcome": "passed"}],
    }

    with pytest.raises(AlfaError, match="non-actionable"):
        _parse_result(json.dumps(payload).encode())


@pytest.mark.parametrize("in_the_app", [False, True])
def test_a_missing_part_comes_with_a_step_that_works_where_the_person_is(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, in_the_app: bool
) -> None:
    """New scan and the terminal show the reason as it is. The installed app
    ships every part Alfa needs, so there only installing it again helps; it
    used to tell people to run `make alfa-install`, which they cannot. Its own
    program is the Node.js it uses, so here that one is missing too, and
    ``installed_app.find`` finds no app."""
    monkeypatch.setattr(sys, "frozen", in_the_app, raising=False)
    assert installed_app.find() is None
    runner = tmp_path / "alfa_runner"
    runner.mkdir()
    monkeypatch.setattr(alfa, "_RUNNER_DIR", runner)
    monkeypatch.setattr(alfa, "_WORKER_PATH", runner / "worker.mjs")
    monkeypatch.setattr(alfa, "_PACKAGE_PATH", runner / "package.json")

    monkeypatch.setattr(alfa, "_node_executable", lambda: None)
    node = alfa.availability()
    monkeypatch.setattr(alfa, "_node_executable", lambda: "node")
    program = alfa.availability()
    (runner / "worker.mjs").touch()
    (runner / "package.json").touch()
    packages = alfa.availability()
    (runner / "node_modules" / "@siteimprove" / "alfa-act").mkdir(parents=True)
    assert alfa.availability() == AlfaAvailability(True)

    # Which part is missing is said in both places, for whoever looks into it.
    for state, part in (
        (node, "Node.js, "),
        (program, "Alfa's own program files "),
        (packages, "The code packages Alfa needs "),
    ):
        reason = state.reason or ""
        assert not state.available
        assert reason.startswith(part), reason
        assert reason.endswith(" Install Axcess again.") is in_the_app, reason
        # Whole sentences: whoever shows the reason adds nothing after it.
        assert re.search(r"[^.]\.$", reason), reason
    assert ("make alfa-install" in (packages.reason or "")) is not in_the_app


def test_alfa_worker_receives_only_bounded_runtime_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APPLICATION_SECRET", "must-not-leak")

    env = alfa.runner_environment()

    assert env["TEMP"] == tempfile.gettempdir()
    assert env["TMP"] == tempfile.gettempdir()
    assert env["TMPDIR"] == tempfile.gettempdir()
    assert "APPLICATION_SECRET" not in env


def test_alfa_runner_environment_keeps_windows_system_locations() -> None:
    """Without SystemRoot a Windows child cannot open a socket, so Alfa's
    Chromium loaded no page and every page's Alfa check failed."""
    source = {
        "PATH": r"C:\Windows\system32",
        "SystemRoot": r"C:\Windows",
        "windir": r"C:\Windows",
        "LOCALAPPDATA": r"C:\Users\a\AppData\Local",
        "AUDIT_ACCESS_TOKEN": "must-not-leak",
        "APPLICATION_SECRET": "must-not-leak",
    }

    env = alfa.runner_environment(source=source, windows=True)

    assert env["SYSTEMROOT"] == r"C:\Windows"
    assert env["WINDIR"] == r"C:\Windows"
    assert env["LOCALAPPDATA"] == r"C:\Users\a\AppData\Local"
    assert "AUDIT_ACCESS_TOKEN" not in env
    assert "APPLICATION_SECRET" not in env


def test_alfa_runner_environment_adds_no_windows_names_elsewhere() -> None:
    env = alfa.runner_environment(source={"PATH": "/usr/bin", "SystemRoot": "x"}, windows=False)

    assert "SYSTEMROOT" not in env
    assert env["PATH"] == "/usr/bin"


def test_each_alfa_package_is_installed_only_once() -> None:
    """With two copies of a package, Alfa goes wrong and does not say so.

    Alfa walks through a page's elements with ``instanceof`` checks. A list that
    another copy of the same package made fails the check, and the walk ends there.
    On 2026-12-24 an update left 12 packages in several folders each, all of one
    version. Alfa then reported every page as having no title, and missed images
    without alt text and buttons without a name.
    """
    lock_file = alfa._RUNNER_DIR / "package-lock.json"
    packages = json.loads(lock_file.read_text(encoding="utf-8"))["packages"]
    copies = Counter(place.rpartition("node_modules/")[2] for place in packages if place)

    repeated = sorted(name for name, count in copies.items() if count > 1)

    assert copies["@siteimprove/alfa-rules"] == 1
    assert not repeated, (
        "Run `npm dedupe --package-lock-only` in src/audit/alfa_runner. "
        f"Installed more than once: {', '.join(repeated)}"
    )


def test_alfa_findings_are_source_separated_and_keep_outcome(tmp_db: sqlite3.Connection) -> None:
    scan_id, page_id = _seed_scan_and_page(tmp_db)
    repo.upsert_alfa_finding(
        tmp_db,
        page_id=page_id,
        scan_id=scan_id,
        rule_id="sia-r2",
        wcag_sc="1.1.1",
        wcag_scs="1.1.1",
        wcag_level="A",
        help="WCAG 1.1.1: Non-text Content",
        help_url="https://alfa.siteimprove.com/rules/sia-r2",
        target_selector="<img src='logo.png'>",
        failure_summary="The image does not have an accessible name.",
        html_snippet="<img src='logo.png'>",
        target_hash="alfa-img",
        engine_outcome="cant_tell",
        engine_evidence_json='{"question":"decorative?"}',
    )
    # Same rule name in another engine is intentionally a separate group.
    repo.upsert_axe_violation(
        tmp_db,
        page_id=page_id,
        scan_id=scan_id,
        rule_id="sia-r2",
        wcag_sc="1.1.1",
        wcag_scs="1.1.1",
        wcag_level="A",
        impact="serious",
        help="Unrelated axe evidence",
        help_url="https://deque.example/rule",
        target_selector="img",
        failure_summary="axe evidence",
        html_snippet="<img>",
        target_hash="axe-img",
    )
    repo.increment_scan_alfa_counters(tmp_db, scan_id=scan_id, pages_delta=1, cant_tell_delta=1)

    stored = tmp_db.execute(
        "SELECT pipeline, engine_outcome, engine_evidence_json FROM page_a11y_findings "
        "WHERE target_hash = 'alfa-img'"
    ).fetchone()
    assert tuple(stored) == ("alfa", "cant_tell", '{"question":"decorative?"}')
    scan = tmp_db.execute(
        "SELECT alfa_pages_scanned, alfa_failed_total, alfa_cant_tell_total "
        "FROM scans WHERE id = ?",
        (scan_id,),
    ).fetchone()
    assert tuple(scan) == (1, 0, 1)

    rows = issues.list_issues(tmp_db, scan_id)
    assert {(row.pipeline, row.issue_key) for row in rows} == {
        ("alfa", "alfa:sia-r2:cant_tell"),
        ("axe", "axe:sia-r2"),
    }
    alfa_row = next(row for row in rows if row.pipeline == "alfa")
    assert alfa_row.title == "Non-text Content, a person must decide (Alfa sia-r2)"
    # The rule's card says what it checks; the outcome note after the card's
    # own words says how far the evidence goes: can't tell is not a failure.
    card = issues._load_rules()["alfa_rules"]["sia-r2"]
    assert alfa_row.description == card["what_happening"]
    assert "could not decide" in alfa_row.evidence_summary
    assert "not a failure" in alfa_row.evidence_summary
    assert alfa_row.why_matters is not None
    assert alfa_row.why_matters.startswith(card["why_matters"])
    assert "not a failure" in alfa_row.why_matters
    assert "record your decision" in alfa_row.why_matters
    shown = f"{alfa_row.description} {alfa_row.why_matters} {alfa_row.evidence_summary}"
    assert "cantTell" not in shown
    # Pre-subgroup links remain valid when one Alfa outcome is unambiguous.
    alfa_detail = issues.get_issue_detail(tmp_db, scan_id, "alfa:sia-r2")
    assert alfa_detail is not None
    assert alfa_detail.pages[0].occurrence_count == 1
    assert alfa_detail.verify_manual is not None


def test_mixed_alfa_rule_outcomes_are_isolated_end_to_end(
    tmp_db: sqlite3.Connection,
) -> None:
    """cantTell can never inherit a failed outcome's lane, ids, pages, or export card."""

    scan_id, failed_page_id = _seed_scan_and_page(tmp_db)
    cant_tell_page_id = int(
        tmp_db.execute(
            "INSERT INTO pages (scan_id, url_normalized, status_code, render_mode) "
            "VALUES (?, ?, 200, 'js')",
            (scan_id, "https://example.test/review"),
        ).lastrowid
    )
    common = {
        "scan_id": scan_id,
        "rule_id": "sia-r-mixed",
        "wcag_sc": "1.1.1",
        "wcag_scs": "1.1.1",
        "wcag_level": "A",
        "help": "WCAG 1.1.1: Non-text Content",
        "help_url": "https://alfa.siteimprove.com/rules/sia-r-mixed",
        "html_snippet": "<img>",
        "engine_evidence_json": "{}",
    }
    failed_id = repo.upsert_alfa_finding(
        tmp_db,
        page_id=failed_page_id,
        target_selector="img.failed",
        failure_summary="Alternative is missing.",
        target_hash="mixed-failed",
        engine_outcome="failed",
        **common,
    )
    cant_tell_id = repo.upsert_alfa_finding(
        tmp_db,
        page_id=cant_tell_page_id,
        target_selector="img.ambiguous",
        failure_summary="Expert must determine whether this image is decorative.",
        target_hash="mixed-cant-tell",
        engine_outcome="cant_tell",
        **common,
    )
    tmp_db.execute(
        "UPDATE page_a11y_findings SET status = 'reviewing' WHERE id = ?",
        (cant_tell_id,),
    )

    groups = [
        group
        for group in a11y_queries.grouped_by_rule(tmp_db, scan_id)
        if group["pipeline"] == "alfa" and group["rule_id"] == "sia-r-mixed"
    ]
    assert [group["outcome_group"] for group in groups] == ["failed", "cant_tell"]
    failed_group, cant_tell_group = groups
    assert failed_group["engine_outcomes"] == {"failed": 1, "cant_tell": 0}
    assert cant_tell_group["engine_outcomes"] == {"failed": 0, "cant_tell": 1}
    assert [finding["id"] for finding in failed_group["findings"]] == [failed_id]
    assert [finding["id"] for finding in cant_tell_group["findings"]] == [cant_tell_id]

    alfa_rows = {
        row.issue_key: row for row in issues.list_issues(tmp_db, scan_id) if row.pipeline == "alfa"
    }
    assert set(alfa_rows) == {
        "alfa:sia-r-mixed:failed",
        "alfa:sia-r-mixed:cant_tell",
    }
    failed_row = alfa_rows["alfa:sia-r-mixed:failed"]
    review_row = alfa_rows["alfa:sia-r-mixed:cant_tell"]
    assert (failed_row.review_lane, failed_row.evidence_confidence) == (
        "likely_barrier",
        "high",
    )
    assert failed_row.high_confidence_occurrence_count == 1
    assert failed_row.finding_ids == (failed_id,)
    assert (review_row.review_lane, review_row.evidence_confidence) == (
        "expert_review",
        "medium",
    )
    assert review_row.high_confidence_occurrence_count == 0
    assert review_row.finding_ids == (cant_tell_id,)

    failed_detail = issues.get_issue_detail(tmp_db, scan_id, "alfa:sia-r-mixed:failed")
    review_detail = issues.get_issue_detail(tmp_db, scan_id, "alfa:sia-r-mixed:cant_tell")
    assert failed_detail is not None and review_detail is not None
    assert [page.page_url for page in failed_detail.pages] == ["https://example.test/"]
    assert [page.page_url for page in review_detail.pages] == ["https://example.test/review"]
    assert failed_detail.pages[0].status_summary == {"new": 1}
    assert review_detail.pages[0].status_summary == {"reviewing": 1}
    # A legacy aggregate key is unsafe and intentionally ambiguous here.
    assert issues.get_issue_detail(tmp_db, scan_id, "alfa:sia-r-mixed") is None

    scan = collect_scan(tmp_db, scan_id, ui_base_url="http://127.0.0.1:8765")
    cards, _dropped, review_leads = build_audit_cards(tmp_db, scan)
    assert len([card for card in cards if card.pipeline == "alfa"]) == 1
    assert len([row for row in review_leads if row.pipeline == "alfa"]) == 1
    assert next(row for row in review_leads if row.pipeline == "alfa").finding_ids == (
        cant_tell_id,
    )


def test_alfa_only_exports_keep_review_outcomes_distinct(tmp_db: sqlite3.Connection) -> None:
    scan_id, page_id = _seed_scan_and_page(tmp_db)
    repo.upsert_alfa_finding(
        tmp_db,
        page_id=page_id,
        scan_id=scan_id,
        rule_id="sia-r55",
        wcag_sc="1.3.1",
        wcag_scs="1.3.1",
        wcag_level="A",
        help="WCAG 1.3.1: Info and Relationships",
        help_url="https://alfa.siteimprove.com/rules/sia-r55",
        target_selector="table",
        failure_summary="Expert answer required.",
        html_snippet="<table>",
        target_hash="alfa-table",
        engine_outcome="cant_tell",
        engine_evidence_json='{"question":"layout table?"}',
    )
    repo.increment_scan_alfa_counters(tmp_db, scan_id=scan_id, pages_delta=1, cant_tell_delta=1)

    scan = collect_scan(tmp_db, scan_id, ui_base_url="http://127.0.0.1:8765")
    markdown = render_markdown(scan)
    assert "## WCAG DOM-engine findings" in markdown
    assert "**Source:** Rule check (Alfa)" in markdown
    assert "Not sure: a person must decide; not a WCAG failure until then" in markdown

    structured_report = render_audit_report(scan, conn=tmp_db)
    assert "Alfa ACT evidence is a review lead" in structured_report

    jira = render_jira_csv(scan)
    assert "alfa-sia-r55" in jira
    assert "not a WCAG failure" in jira


def test_alfa_counters_keep_full_runner_outcome_counts_when_evidence_is_capped(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id, page_id = _seed_scan_and_page(tmp_db)
    finding = AlfaFinding(
        rule_id="sia-r2",
        rule_uri="https://alfa.siteimprove.com/rules/sia-r2",
        outcome="failed",
        mode="automatic",
        wcag_sc="1.1.1",
        wcag_scs="1.1.1",
        wcag_level="A",
        help="WCAG 1.1.1: Non-text Content",
        failure_summary="The image does not have an accessible name.",
        target_hint="img",
        evidence_json="{}",
    )
    summary = CrawlSummary(scan_id=scan_id, seed_url="https://example.test/")
    ctx = SimpleNamespace(conn=tmp_db, scan_id=scan_id, summary=summary)

    _persist_alfa(
        ctx,
        page_id=page_id,
        findings=(finding,),
        failed_total=201,
        cant_tell_total=3,
    )

    counters = tmp_db.execute(
        "SELECT alfa_pages_scanned, alfa_failed_total, alfa_cant_tell_total "
        "FROM scans WHERE id = ?",
        (scan_id,),
    ).fetchone()
    assert tuple(counters) == (1, 201, 3)
    assert summary.alfa_failed_total == 201
    assert summary.alfa_cant_tell_total == 3
