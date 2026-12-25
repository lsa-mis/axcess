"""``?redact=true`` on the export routes: a redacted copy, for download only.

Private details seeded into the scan's stored evidence must be gone from
every downloaded format, and still be in the report the app shows: the
redaction applies to exports only.
"""

from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from support.xlsx_pictures import pictures_in

from audit.exports.redaction import REDACTION_NOTICE
from audit.occurrence_reviews import save_review

from ._seed_evidence import add_screenshot_finding

_EMAIL = "jane.doe@example.com"
_PHONE = "555-123-4567"
_FIELD_VALUE = "4111 1111 1111 1111"
_SELECTOR = "form#pay input[name=card]"
_FORMATS = ("xlsx", "audit", "csv", "json", "markdown", "jira")


def _report_seeded(db_path: Path, scan_id: int) -> None:
    """Confirm each seeded occurrence as a problem.

    The LSA audit report lists nothing else, so without this its checks below
    would pass on an empty form.
    """
    with sqlite3.connect(db_path) as conn:
        for finding_id, page_id in conn.execute(
            "SELECT id, page_id FROM page_a11y_findings "
            "WHERE scan_id = ? AND target_hash LIKE 'seeded-%'",
            (scan_id,),
        ).fetchall():
            save_review(
                conn,
                scan_id=scan_id,
                page_id=page_id,
                a11y_finding_ids=[finding_id],
                page_image_ids=[],
                decision="report",
                notes="",
            )


def _seed_private_details(db_path: Path, scan_id: int) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE analyses SET ocr_text = ? WHERE image_id IN "
            "(SELECT image_id FROM findings WHERE scan_id = ?)",
            (f"Welcome back {_EMAIL}, call {_PHONE}", scan_id),
        )
        (page_id,) = conn.execute(
            "SELECT id FROM pages WHERE scan_id = ? ORDER BY id LIMIT 1", (scan_id,)
        ).fetchone()
        conn.execute(
            """
            INSERT INTO page_a11y_findings (
                page_id, scan_id, rule_id, help, target_selector, target_hash,
                html_snippet, failure_summary, status, created_at, updated_at,
                engine_outcome, pipeline, wcag_sc, wcag_level, impact
            ) VALUES (?, ?, 'label', 'Form elements must have labels', ?,
                      'seeded-private', ?, ?, 'new', CURRENT_TIMESTAMP,
                      CURRENT_TIMESTAMP, 'failed', 'axe', '4.1.2', 'A', 'critical')
            """,
            (
                page_id,
                scan_id,
                _SELECTOR,
                f'<input name="card" value="{_FIELD_VALUE}" data-owner="{_EMAIL}">',
                f"Fix any of the following: Form element for {_EMAIL} has no label",
            ),
        )
    _report_seeded(db_path, scan_id)


def _text_of(fmt: str, content: bytes) -> str:
    if fmt != "xlsx":
        return content.decode("utf-8")
    workbook = load_workbook(io.BytesIO(content))
    return "\n".join(
        str(cell.value)
        for sheet in workbook.worksheets
        for row in sheet.iter_rows()
        for cell in row
        if cell.value is not None
    )


@pytest.mark.parametrize("fmt", _FORMATS)
def test_redacted_download_removes_private_details_and_keeps_what_a_fix_needs(
    client: TestClient, seeded_db: tuple[Path, Path, int], fmt: str
) -> None:
    db_path, _, scan_id = seeded_db
    _seed_private_details(db_path, scan_id)

    full = client.get(f"/api/scans/{scan_id}/export/{fmt}", params={"draft": "acknowledged"})
    redacted = client.get(
        f"/api/scans/{scan_id}/export/{fmt}",
        params={"draft": "acknowledged", "redact": "true"},
    )

    assert full.status_code == 200, full.text
    assert redacted.status_code == 200, redacted.text
    full_text = _text_of(fmt, full.content)
    text = _text_of(fmt, redacted.content)
    # Without the option the export is unchanged, private details included,
    # so the test would notice if the seed never reached this format.
    assert "X-Axcess-Export-Redaction" not in full.headers
    if _EMAIL in full_text:
        assert _EMAIL not in text
    if fmt == "xlsx":
        assert _EMAIL in full_text and _SELECTOR in full_text
    assert _FIELD_VALUE not in text
    assert _PHONE not in text
    assert "[redacted" in text or _EMAIL not in full_text
    assert REDACTION_NOTICE in text
    assert redacted.headers["X-Axcess-Export-Redaction"] == "best-effort"
    disposition = redacted.headers["content-disposition"]
    assert f'filename="scan_{scan_id}_DRAFT_REDACTED.' in disposition
    # Check names and element locators survive for the developer.
    if "label" in full_text and _SELECTOR in full_text:
        assert _SELECTOR in text


def test_redacted_json_is_still_valid_and_marked(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    db_path, _, scan_id = seeded_db
    _seed_private_details(db_path, scan_id)

    response = client.get(
        f"/api/scans/{scan_id}/export/json", params={"draft": "acknowledged", "redact": "true"}
    )

    payload = json.loads(response.content)
    assert payload["redaction_notice"]["best_effort"] is True
    assert payload["export_notice"]["draft"] is True
    finding = next(f for f in payload["a11y_findings"] if f["rule_id"] == "label")
    assert finding["target_selector"] == _SELECTOR
    assert finding["html_snippet"] == (
        '<input name="card" value="[redacted]" data-owner="[redacted email]">'
    )


def test_lsa_audit_report_holds_no_screenshots(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    """Text in a screenshot cannot be redacted, and the LSA audit report has none.

    The issue workbook it replaced (December 2026) embedded screenshots and
    left them out of a redacted copy. The LSA audit report never embeds one,
    even when the scan saved screenshot evidence. Its pictures are the images
    with a confirmed problem (the next test), and there is none here.
    """
    db_path, blob_dir, scan_id = seeded_db
    add_screenshot_finding(db_path, blob_dir, scan_id)

    def picture_count(redact: bool) -> int:
        params = {"draft": "acknowledged"} | ({"redact": "true"} if redact else {})
        response = client.get(f"/api/scans/{scan_id}/export/xlsx", params=params)
        assert response.status_code == 200, response.text
        workbook = load_workbook(io.BytesIO(response.content))
        return sum(len(sheet._images) for sheet in workbook.worksheets)

    assert picture_count(redact=False) == 0
    assert picture_count(redact=True) == 0


def test_an_image_with_a_confirmed_problem_is_shown_except_in_a_redacted_copy(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    """The image's own saved file, which the route has to pass to the report."""
    db_path, _blob_dir, scan_id = seeded_db
    with sqlite3.connect(db_path) as conn:
        placement, page_id = conn.execute(
            "SELECT pi.id, pi.page_id FROM page_images pi "
            "JOIN pages p ON p.id = pi.page_id JOIN images i ON i.id = pi.image_id "
            "WHERE p.scan_id = ? AND i.src_url_canonical = 'http://example.com/banner.png' "
            "ORDER BY pi.id LIMIT 1",
            (scan_id,),
        ).fetchone()
        save_review(
            conn,
            scan_id=scan_id,
            page_id=page_id,
            a11y_finding_ids=[],
            page_image_ids=[placement],
            decision="report",
            notes="",
        )

    def links(**redact: str) -> list[str | None]:
        response = client.get(
            f"/api/scans/{scan_id}/export/xlsx", params={"draft": "acknowledged", **redact}
        )
        assert response.status_code == 200, response.text
        return [picture.link for picture in pictures_in(response.content)]

    # On Issues Overview, and on the issue type's own sheet.
    assert links() == ["http://example.com/banner.png"] * 2
    assert links(redact="true") == []


def test_redaction_does_not_change_the_report_in_the_app(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    db_path, _, scan_id = seeded_db
    _seed_private_details(db_path, scan_id)

    # The issue page shows each occurrence's element code (HTML).
    issue_url = f"/api/scans/{scan_id}/issues/axe:label"
    before = client.get(issue_url).json()
    client.get(
        f"/api/scans/{scan_id}/export/csv", params={"draft": "acknowledged", "redact": "true"}
    )
    after = client.get(issue_url).json()

    assert before == after
    assert _FIELD_VALUE in json.dumps(after)
    with sqlite3.connect(db_path) as conn:
        (snippet,) = conn.execute(
            "SELECT html_snippet FROM page_a11y_findings WHERE target_hash = 'seeded-private'"
        ).fetchone()
    assert _FIELD_VALUE in snippet


def test_export_options_describe_the_redacted_files(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    _, _, scan_id = seeded_db

    plain = client.get(f"/api/scans/{scan_id}/exports").json()
    redacted = client.get(f"/api/scans/{scan_id}/exports", params={"redact": "true"}).json()

    assert plain["redacted"] is False
    assert redacted["redacted"] is True
    for option in redacted["formats"]:
        assert option["filename"].endswith(".xlsx")
        assert "_REDACTED." in option["filename"]
        response = client.get(
            f"/api/scans/{scan_id}/export/{option['format']}",
            params={"draft": "acknowledged", "redact": "true"},
        )
        filename = response.headers["content-disposition"].split('filename="', 1)[1].rstrip('"')
        assert option["filename"] == filename
        # Both workbooks are re-saved by the redaction pass, which stamps the
        # time, so their sizes can differ by a few bytes between renders.
        assert abs(option["size_bytes"] - len(response.content)) <= 64


def test_an_unknown_report_is_still_refused_when_redacting(client: TestClient) -> None:
    """``redact=true`` does not bypass the route's existing refusals."""
    response = client.get("/api/scans/99999/export/csv", params={"redact": "true"})
    assert response.status_code == 404


# --- PR #58 review -------------------------------------------------------------

_TYPED = "My loan was declined"
_OWNER = "owner@example.org"
_QUOTING_LOCATOR = f'input[data-owner="{_OWNER}"]'


def _seed_finding(
    db_path: Path, scan_id: int, *, rule_id: str, selector: str, html_snippet: str
) -> None:
    with sqlite3.connect(db_path) as conn:
        (page_id,) = conn.execute(
            "SELECT id FROM pages WHERE scan_id = ? ORDER BY id LIMIT 1", (scan_id,)
        ).fetchone()
        conn.execute(
            """
            INSERT INTO page_a11y_findings (
                page_id, scan_id, rule_id, help, target_selector, target_hash,
                html_snippet, failure_summary, status, created_at, updated_at,
                engine_outcome, pipeline, wcag_sc, wcag_level, impact
            ) VALUES (?, ?, ?, 'Form elements must have labels', ?, ?, ?,
                      'Fix any of the following: the element has no label', 'new',
                      CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 'failed', 'axe', '4.1.2',
                      'A', 'critical')
            """,
            (page_id, scan_id, rule_id, selector, f"seeded-{rule_id}", html_snippet),
        )
    _report_seeded(db_path, scan_id)


@pytest.mark.parametrize("fmt", _FORMATS)
def test_text_typed_into_a_text_box_does_not_reach_a_written_description(
    client: TestClient, seeded_db: tuple[Path, Path, int], fmt: str
) -> None:
    # The written report and the LSA audit report describe an element in a
    # sentence ("text area containing ..."). The sentence must be made from
    # redacted evidence: once written, nothing marks its words as a form value.
    db_path, _, scan_id = seeded_db
    _seed_finding(
        db_path,
        scan_id,
        rule_id="label",
        selector="#notes",
        html_snippet=f'<textarea id="notes">{_TYPED}</textarea>',
    )

    full = client.get(f"/api/scans/{scan_id}/export/{fmt}", params={"draft": "acknowledged"})
    redacted = client.get(
        f"/api/scans/{scan_id}/export/{fmt}",
        params={"draft": "acknowledged", "redact": "true"},
    )

    assert redacted.status_code == 200, redacted.text
    full_text = _text_of(fmt, full.content)
    assert _TYPED not in _text_of(fmt, redacted.content)
    if fmt in {"audit", "xlsx"}:
        # The seed reaches the sentence, so the check above means something.
        assert f"containing “{_TYPED}”" in full_text
        assert "containing “[redacted]”" in _text_of(fmt, redacted.content)


@pytest.mark.parametrize("fmt", _FORMATS)
def test_a_recorded_locator_is_kept_whole_and_its_value_redacted_elsewhere(
    client: TestClient, seeded_db: tuple[Path, Path, int], fmt: str
) -> None:
    db_path, _, scan_id = seeded_db
    _seed_finding(
        db_path,
        scan_id,
        rule_id="label",
        selector=_QUOTING_LOCATOR,
        html_snippet=f'<input data-owner="{_OWNER}" value="{_OWNER}">',
    )

    full = client.get(f"/api/scans/{scan_id}/export/{fmt}", params={"draft": "acknowledged"})
    redacted = client.get(
        f"/api/scans/{scan_id}/export/{fmt}",
        params={"draft": "acknowledged", "redact": "true"},
    )

    assert redacted.status_code == 200, redacted.text
    full_text = _text_of(fmt, full.content)
    text = _text_of(fmt, redacted.content)
    if fmt == "json":
        full_text = json.dumps(json.loads(full_text), ensure_ascii=False)
        text = json.dumps(json.loads(text), ensure_ascii=False)
        locator = json.dumps(_QUOTING_LOCATOR)[1:-1]
    else:
        locator = (
            _QUOTING_LOCATOR.replace('"', '""') if fmt in {"csv", "jira"} else _QUOTING_LOCATOR
        )
    # Every whole locator the full file shows is still there, unchanged ...
    assert full_text.count(locator) > 0 or fmt == "markdown"
    assert text.count(locator) == full_text.count(locator)
    # ... and the address appears nowhere else: not in the element code.
    assert text.count(_OWNER) == text.count(locator)
    if fmt in {"json", "jira"}:
        # These two print the element code, so the check above means something.
        assert full_text.count(_OWNER) > full_text.count(locator)


def test_the_its_review_redacts_before_it_makes_a_test_name(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    """A Test name cuts a control's name, and half an address no longer looks like one.

    Two Test names can also be the same once an address is taken out of them,
    and a row would not say which page it is on.
    """
    db_path, _, scan_id = seeded_db
    control = "Email jane.doe@literature-science-and-arts.example.com"
    for rule_id in ("at-load", "after-clicks", "other-page"):
        _seed_finding(
            db_path, scan_id, rule_id=rule_id, selector=f"#{rule_id}", html_snippet="<input>"
        )
    with sqlite3.connect(db_path) as conn:
        [home], [about] = conn.execute(
            "SELECT id FROM pages WHERE scan_id = ? ORDER BY id", (scan_id,)
        ).fetchall()
        conn.execute("UPDATE pages SET title = 'jane.doe@example.com' WHERE id = ?", (home,))
        conn.execute("UPDATE pages SET title = 'bob@example.com' WHERE id = ?", (about,))
        conn.execute(
            "UPDATE page_a11y_findings SET page_id = ? WHERE rule_id = 'other-page'", (about,)
        )
        conn.execute(
            "UPDATE page_a11y_findings SET revealed_by = ?, revealed_state_key = 'opened' "
            "WHERE rule_id = 'after-clicks'",
            (control,),
        )
        conn.execute(
            "INSERT INTO page_dom_states (page_id, scan_id, state_key, revealed_by, path_labels, "
            "dom) VALUES (?, ?, 'opened', ?, ?, ?)",
            (home, scan_id, control, json.dumps(["Menu", control]), b"x"),
        )

    def download(**redact: str) -> tuple[str, list[str]]:
        response = client.get(
            f"/api/scans/{scan_id}/export/its", params={"draft": "acknowledged", **redact}
        )
        assert response.status_code == 200, response.text
        plan = load_workbook(io.BytesIO(response.content))["Test Plan"]
        return _text_of("xlsx", response.content), [plan[f"A{row}"].value for row in range(5, 8)]

    # The seed reaches the name that is cut, so the checks below mean something.
    assert "jane.doe@literature" in download()[0]
    text, names = download(redact="true")
    assert "jane.doe" not in text
    assert names == [
        "[redacted email]",
        "[redacted email], after clicking “Menu” → “Email [redacted email]”",
        "[redacted email] (/about)",
    ]
