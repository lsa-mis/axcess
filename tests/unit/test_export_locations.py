"""Where an occurrence is, for the exports: the right table, and the right report.

``audit_report._locations_for_ids`` finds the places of an issue type's
occurrences, and the exports that name a place read it.
"""

from __future__ import annotations

import sqlite3

from support.rich_scan import dom_finding, seed_rich_scan

from audit.analyzer.forms import base as forms_base
from audit.db import repo
from audit.exports.audit_report import _locations_for_row
from audit.synthesizer.findings import synthesize_findings
from audit.web import issues


def seed_form_error(conn: sqlite3.Connection, scan_id: int) -> None:
    """One form error check occurrence, on the rich scan's contact page."""
    contact = conn.execute(
        "SELECT id FROM pages WHERE scan_id = ? AND url_normalized = 'https://example.org/contact'",
        (scan_id,),
    ).fetchone()[0]
    dom_finding(
        conn,
        scan_id=scan_id,
        page_id=int(contact),
        rule_id=forms_base.RULE_CLEAR,
        help_text="Form shows an error without describing it in text",
        target="form#signup",
        impact="serious",
        wcag_sc="3.3.1",
        wcag_level="A",
        pipeline="forms",
        help_url=None,
        html_snippet='<form id="signup"></form>',
    )


def seed_scan_with_shared_image(conn: sqlite3.Connection, path: str) -> int:
    """A report of example.org whose one page shows the image every report shares."""
    cur = conn.execute(
        "INSERT INTO scans (seed_url, status, page_count, config_json) "
        "VALUES ('https://example.org/', 'completed', 1, '{}')"
    )
    scan_id = int(cur.lastrowid or 0)
    page_id = repo.upsert_page(
        conn,
        scan_id=scan_id,
        url_normalized=f"https://example.org/{path}",
        status_code=200,
        title=f"Page {path}",
        render_mode="js",
        html_hash=path * 64,
    )
    # Images are stored once, by content, for every scan that sees them.
    image_id = repo.upsert_image(
        conn,
        content_hash="f" * 64,
        src_url="https://example.org/sale.png",
        mime="image/png",
        bytes_len=512,
        width=600,
        height=100,
        blob_path=f"ff/{'f' * 64}.png",
        has_svg_text=False,
        scan_id=scan_id,
    )
    repo.upsert_page_image(
        conn,
        page_id=page_id,
        image_id=image_id,
        alt_text=None,
        role=None,
        context_snippet="Sale",
        position=0,
    )
    repo.upsert_analysis(
        conn,
        image_id=image_id,
        ocr_text="SALE ENDS FRIDAY",
        ocr_confidence=90.0,
        vlm_classification="essential",
        vlm_rationale="Sale banner with text as image.",
        has_text=True,
        model_versions={"ocr": "tesseract-test", "vlm": "stub:1", "prompt": "v1-stub"},
    )
    synthesize_findings(conn, scan_id=scan_id)
    return scan_id


def test_form_error_check_places_come_from_its_own_table(tmp_db: sqlite3.Connection) -> None:
    """The lookup named its page-code checks one by one and missed ``forms``.

    A form error check occurrence was then looked up among the image check's
    records, where its number belongs to another record or to none.
    """
    scan_id = seed_rich_scan(tmp_db)
    seed_form_error(tmp_db, scan_id)
    row = next(row for row in issues.list_issues(tmp_db, scan_id) if row.pipeline == "forms")
    places, _more = _locations_for_row(tmp_db, row)
    assert [(place.page_url, place.selector) for place in places] == [
        ("https://example.org/contact", "form#signup")
    ]


def test_image_places_stay_in_their_own_report(tmp_db: sqlite3.Connection) -> None:
    """An image two reports share is listed on each report's own pages only.

    The lookup joined the image to every page that shows it, in any scan, so
    a report listed pages another report saved (found 2026-12-21 on two scans
    of one site).
    """
    first = seed_scan_with_shared_image(tmp_db, "a")
    second = seed_scan_with_shared_image(tmp_db, "b")
    for scan_id, own in ((first, "https://example.org/a"), (second, "https://example.org/b")):
        image_rows = [row for row in issues.list_issues(tmp_db, scan_id) if row.pipeline == "image"]
        assert image_rows
        for row in image_rows:
            places, _more = _locations_for_row(tmp_db, row, limit=None)
            assert {place.page_url for place in places} == {own}
