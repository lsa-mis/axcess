"""Whatever says how to see an occurrence names every click, in order.

Click-Through opens a menu, then what is in it. After two clicks or more the
last control is not on the page when it loads, so its name alone cannot be
followed. ``test_exports_dom_states.py`` covers a problem behind one click,
``test_exports_lsa_report.py`` the LSA audit report, and
``test_exports_its_review.py`` the ITS technical review.
"""

from __future__ import annotations

import csv
import gzip
import io
import sqlite3
from typing import Any

import pytest

from audit import click_paths, evaluation
from audit.actions import catalogue, plain
from audit.analyzer.interaction.base import StateCapture
from audit.db import repo
from audit.exports.audit_report import render_audit_report
from audit.exports.collector import collect_scan
from audit.exports.csv_export import render_csv
from audit.exports.jira_export import render_jira_csv
from audit.exports.json_export import to_payload
from audit.web import a11y_queries

# A name a page could give a control: a formula, a table's edge, a tag, quotes.
_HOSTILE = '=HYPERLINK("https://attacker.example") | <b>“More”</b>'
# 278 letters. The scan cuts a name at 300.
_LONG = " ".join(["Every course in the department"] * 9)

#: Each occurrence's element, and the controls clicked before the page showed
#: it. All break one rule on one page, each in a page state of its own.
_CLICKS: dict[str, tuple[str, ...]] = {
    "#at-load": (),
    "#one": ("Menu",),
    "#three": ("Menu", "Courses", "Filter"),
    "#hostile": ("Menu", _HOSTILE),
    "#long": (_LONG, "Filter"),
    "#not-saved": ("Menu", "Show more"),
    "#older-report": ("Menu", "Older button"),
}
#: The scan kept no page state for these two, so only the last click is known.
_NOT_SAVED = ("#not-saved", "#older-report")


@pytest.fixture
def scan_id(tmp_db: sqlite3.Connection) -> int:
    made = tmp_db.execute(
        "INSERT INTO scans (seed_url, status, page_count, config_json) "
        "VALUES ('https://example.test/', 'completed', 1, '{}')"
    ).lastrowid
    scan = int(made or 0)
    page = repo.upsert_page(
        tmp_db,
        scan_id=scan,
        url_normalized="https://example.test/",
        status_code=200,
        title="Home",
        render_mode="js",
        html_hash=None,
    )
    states = []
    for element, clicks in _CLICKS.items():
        # A report from before page states were saved has no key either.
        key = f"state {element}" if clicks and element != "#older-report" else None
        repo.upsert_axe_violation(
            tmp_db,
            page_id=page,
            scan_id=scan,
            rule_id="label",
            wcag_sc="4.1.2",
            wcag_scs="4.1.2",
            wcag_level="A",
            impact="critical",
            help="Form elements must have labels",
            help_url="https://example.test/rule",
            target_selector=element,
            failure_summary="Add a label.",
            html_snippet="<input>",
            target_hash=element,
            revealed_by=clicks[-1] if clicks else None,
            revealed_state_key=key,
        )
        if key and element not in _NOT_SAVED:
            page_code = gzip.compress(b"<html></html>")
            states.append(StateCapture(key, clicks[-1], clicks, page_code))
    repo.replace_page_dom_states(tmp_db, scan_id=scan, page_id=page, states=states)
    tmp_db.commit()
    return scan


@pytest.mark.parametrize(
    ("saved", "names"),
    [
        ('["Menu"]', ("Menu",)),
        ('["Menu","Courses","Filter"]', ("Menu", "Courses", "Filter")),
        # No page state, an empty path, and what is not one.
        (None, None),
        ("", None),
        ("[]", None),
        ("Menu", None),
        ('{"Menu": 1}', None),
    ],
)
def test_the_clicks_are_read_in_order_or_not_known(
    saved: str | None, names: tuple[str, ...] | None
) -> None:
    assert click_paths.read(saved) == names


def test_the_last_click_stands_alone_only_when_it_is_all_there_is() -> None:
    assert click_paths.known(("Menu", "Filter"), "Filter") == ("Menu", "Filter")
    assert click_paths.known(None, "Filter") == ("Filter",)
    assert click_paths.known(None, None) == ()


def test_a_name_is_one_line_and_cut_at_a_word_where_there_is_no_room() -> None:
    assert click_paths.chain(("Menu", "Show\n  more")) == "“Menu” → “Show more”"
    assert click_paths.short_name(_LONG) == "Every course in the department Every…"
    assert click_paths.chain([_LONG], limit=None) == f"“{_LONG}”"


def _csv_rows(rendered: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(rendered, newline="")))


def test_the_csv_and_the_json_give_every_click_and_keep_the_last_one(
    tmp_db: sqlite3.Connection, scan_id: int
) -> None:
    scan = collect_scan(tmp_db, scan_id)
    findings = {found["target_selector"]: found for found in to_payload(scan)["a11y_findings"]}
    rows = {row["target_selector"]: row for row in _csv_rows(render_csv(scan))}
    assert findings.keys() == rows.keys() == _CLICKS.keys()
    for element, clicks in _CLICKS.items():
        saved = clicks if element not in _NOT_SAVED and clicks else None
        assert findings[element]["click_path"] == saved
        assert findings[element]["revealed_by"] == (clicks[-1] if clicks else None)
        assert rows[element]["revealed_by"] == (clicks[-1] if clicks else "")
        # Never cut here, and never a formula: a name is inside its quotes.
        assert rows[element]["click_path"] == " → ".join(f"“{name}”" for name in saved or ())


@pytest.mark.parametrize(
    ("element", "step"),
    [
        ("#at-load", "Load the page."),
        ("#one", 'Load the page, then activate "Menu".'),
        ("#three", 'Load the page, then activate "Menu", then "Courses", then "Filter".'),
        ("#hostile", f'Load the page, then activate "Menu", then "{_HOSTILE}".'),
        ("#long", f'Load the page, then activate "{_LONG}", then "Filter".'),
        ("#not-saved", 'Load the page, then activate "Show more".'),
        ("#older-report", 'Load the page, then activate "Older button".'),
    ],
)
def test_a_ticket_names_every_click(
    tmp_db: sqlite3.Connection, scan_id: int, element: str, step: str
) -> None:
    tickets = _csv_rows(render_jira_csv(collect_scan(tmp_db, scan_id)))
    [about] = [t["Description"] for t in tickets if f"`{element}`" in t["Description"]]
    assert f"**To reproduce:** {step}\n" in about


def test_the_written_report_names_every_click(tmp_db: sqlite3.Connection, scan_id: int) -> None:
    # A page's locations are listed up to a number, so ask for one at a time.
    for element, words in {
        "#one": '"Menu"',
        "#three": '"Menu", then "Courses", then "Filter"',
        # The format's own escape for its tables.
        "#hostile": '"Menu", then "=HYPERLINK("https://attacker.example") \\| <b>“More”</b>"',
        "#not-saved": '"Show more"',
        "#older-report": '"Older button"',
    }.items():
        tmp_db.execute(
            "UPDATE page_a11y_findings SET status = CASE target_selector WHEN ? "
            "THEN 'new' ELSE 'remediated' END",
            (element,),
        )
        report = render_audit_report(collect_scan(tmp_db, scan_id), conn=tmp_db)
        [seen] = [line for line in report.splitlines() if "**Seen after:**" in line]
        assert f" **Seen after:** activating {words} on this page." in seen, element


def test_the_app_and_the_command_get_every_click(tmp_db: sqlite3.Connection, scan_id: int) -> None:
    [page] = tmp_db.execute("SELECT id FROM pages").fetchone()
    evidence = evaluation.get_page_evidence(tmp_db, scan_id=scan_id, page_id=page)
    assert evidence is not None
    listed = a11y_queries.findings_for_sc(tmp_db, scan_id, "4.1.2")
    said = {
        "#at-load": "",
        # One click, as it was said before.
        "#one": ", after clicking Menu",
        "#three": ", after clicking “Menu” then “Courses” then “Filter”",
        "#hostile": f", after clicking “Menu” then “{_HOSTILE}”",
        "#not-saved": ", after clicking Show more",
        "#older-report": ", after clicking Older button",
    }
    for rows in (evidence["a11y_findings"], listed):
        places: dict[str, Any] = {row["target_selector"]: row for row in rows}
        assert places.keys() == _CLICKS.keys()
        for element, clicks in _CLICKS.items():
            saved = clicks if element not in _NOT_SAVED and clicks else None
            assert places[element]["click_path"] == saved
        assert {place: plain._after_clicks(places[place]) for place in said} == said


def test_the_command_reads_an_older_axcess(tmp_db: sqlite3.Connection, scan_id: int) -> None:
    """``--server`` can reach one that sends the last control only."""
    [page] = tmp_db.execute("SELECT id FROM pages").fetchone()
    evidence = evaluation.get_page_evidence(tmp_db, scan_id=scan_id, page_id=page)
    assert evidence is not None
    listed = a11y_queries.findings_for_sc(tmp_db, scan_id, "4.1.2")
    for row in (*evidence["a11y_findings"], *listed):
        del row["click_path"]
    shown = catalogue._page(catalogue.PageShow(report=scan_id, page=page), evidence)
    assert {row["click_path"] for row in shown["occurrences"]} == {None}
    for rows in (shown["occurrences"], listed):
        said = {row["target_selector"]: plain._after_clicks(row) for row in rows}
        assert said["#three"] == ", after clicking Filter"
        assert said["#at-load"] == ""


def test_a_database_from_before_page_states_still_exports(
    tmp_db: sqlite3.Connection, scan_id: int
) -> None:
    """New code can run before the migrations are applied (``make run``)."""
    tmp_db.execute("ALTER TABLE page_a11y_findings DROP COLUMN revealed_state_key")
    tmp_db.execute("DROP TABLE page_dom_states")
    scan = collect_scan(tmp_db, scan_id)
    assert {found.click_path for found in scan.a11y_findings} == {None}
    assert 'then activate "Filter".' in render_jira_csv(scan).replace('""', '"')
