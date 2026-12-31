"""Every check type is known to every part of the report, from one list.

The list of check types (``pipeline`` values) was written out by hand in
the issue list, the audit report export, the comparison and the hosted
service. The form error check (``forms``) was added to the issue list on
2026-10-20 and not to the export, so the exported audit report looked a
form error issue's occurrences up in the image table: it showed no page
for them, and left the form error check out of "methods used".
"""

from __future__ import annotations

import sqlite3

from audit import browser_checks
from audit.db import repo
from audit.exports import audit_report
from audit.labels import CHECK_TYPES, PAGE_CHECK_TYPES
from audit.web import issues


def _form_error_issue(conn: sqlite3.Connection) -> issues.IssueRow:
    scan_id = int(
        conn.execute(
            "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'completed', ?)",
            ("https://x.test/", '{"form_error_checks_enabled": true}'),
        ).lastrowid
        or 0
    )
    page_id = repo.upsert_page(
        conn,
        scan_id=scan_id,
        url_normalized="https://x.test/contact",
        status_code=200,
        title="Contact",
        render_mode="js",
        html_hash="0" * 64,
    )
    repo.upsert_check_finding(
        conn,
        page_id=page_id,
        scan_id=scan_id,
        rule_id="form-error-not-described",
        wcag_sc="3.3.1",
        wcag_scs="3.3.1",
        wcag_level="A",
        impact="serious",
        help="The error is not described in words",
        help_url="https://www.w3.org/WAI/WCAG22/Understanding/error-identification",
        target_selector="#contact-form",
        failure_summary="The form only turned its fields red.",
        html_snippet='<form id="contact-form"></form>',
        target_hash="f" * 64,
        pipeline="forms",
        criterion_sc="3.3.1",
        revealed_by="Send",
    )
    conn.commit()
    (row,) = [r for r in issues.list_issues(conn, scan_id) if r.pipeline == "forms"]
    return row


def test_a_form_error_issue_lists_its_page_in_the_export(tmp_db: sqlite3.Connection) -> None:
    row = _form_error_issue(tmp_db)
    locations, overflow = audit_report._locations_for_row(tmp_db, row)
    assert overflow == 0
    assert [location.page_url for location in locations] == ["https://x.test/contact"]
    assert locations[0].selector == "#contact-form"


def test_methods_used_names_the_form_error_check(tmp_db: sqlite3.Connection) -> None:
    row = _form_error_issue(tmp_db)
    assert "form error check" in audit_report._methods_line([row]).lower()


def test_every_page_check_is_a_check_type() -> None:
    assert set(PAGE_CHECK_TYPES) < set(CHECK_TYPES)
    assert "forms" in PAGE_CHECK_TYPES
    assert "image" not in PAGE_CHECK_TYPES


def test_check_names_match_the_app() -> None:
    """The exports name each check as the app does (lib/terms.ts)."""
    import re
    from pathlib import Path

    from audit.labels import CHECK_LABEL

    terms = Path(__file__).resolve().parents[2] / "src/audit/web/frontend/src/lib/terms.ts"
    text = terms.read_text()
    block = text[text.index("export const CHECK_LABEL") :]
    block = block[: block.index("};")]
    app = dict(re.findall(r'^\s*(\w+): "([^"]+)",', block, re.M))
    # The browser checks' names are one file for both (test_browser_checks.py).
    assert "...eachBrowserCheck((check) => check.label)," in block
    names = {key: check.label for key, check in browser_checks.every().items()}
    assert app | names == CHECK_LABEL
