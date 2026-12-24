"""An export in Markdown shows whole in a viewer that passes HTML through."""

from __future__ import annotations

import re
import sqlite3

import pytest
from support.rich_scan import seed_rich_scan

from audit.exports.audit_report import render_audit_report
from audit.exports.collector import collect_scan
from audit.exports.markdown_report import render_markdown
from audit.markdown_text import tags_as_text


@pytest.mark.parametrize(
    ("line", "shown"),
    [
        ("A page has no <title> element", r"A page has no \<title> element"),
        ("Using </b>, <!-- and <?php", r"Using \</b>, \<!-- and \<?php"),
        # What opens no tag, and what already is text, stay as they are.
        ("5 < 6, a <3 and I\u2009<\u2009you", "5 < 6, a <3 and I\u2009<\u2009you"),
        (r"Done already: \<b>", r"Done already: \<b>"),
        ("Code: `<b>` and ``a ` <b>``", "Code: `<b>` and ``a ` <b>``"),
        ("[Home](<https://example.org/a_(b)>)", "[Home](<https://example.org/a_(b)>)"),
        ("See <https://example.org/>", "See <https://example.org/>"),
        # A backtick on its own starts no code.
        ("It`s <b>", r"It`s \<b>"),
        # Nor does one whose pair is in the next cell of a table.
        ("| It`s <b> | `code` |", r"| It`s \<b> | `code` |"),
        (r"| `a \| <b>` |", r"| `a \| <b>` |"),
        ("1. Write `<title>Home | Axcess</title>`", "1. Write `<title>Home | Axcess</title>`"),
        # The end of a link, without its start.
        ("Use ](<title>) here", r"Use ](\<title>) here"),
        # No export writes a block of code: one in a page's text hides nothing.
        ("```one line```\n<title>", "```one line```\n\\<title>"),
        ("````\n```\n````\n<title>", "````\n```\n````\n\\<title>"),
    ],
)
def test_a_tag_outside_code_is_shown_as_text(line: str, shown: str) -> None:
    assert tags_as_text(line) == shown


@pytest.mark.parametrize("export", ["written report", "evidence inventory"])
def test_no_page_or_rule_can_hide_the_rest_of_the_file(
    tmp_db: sqlite3.Connection, export: str
) -> None:
    """A bare ``<title>`` in the coverage table hid every part after it, the issues too."""
    scan_id = seed_rich_scan(tmp_db)
    tmp_db.executescript("""
        UPDATE pages SET title = 'The <title> of ' || title;
        UPDATE page_images SET alt_text = 'The <title> of ' || alt_text;
        UPDATE page_a11y_findings SET help = 'The <title> of ' || help,
            failure_summary = 'The <title> of ' || failure_summary;
    """)
    scan = collect_scan(tmp_db, scan_id)
    report = (
        render_audit_report(scan, conn=tmp_db)
        if export == "written report"
        else render_markdown(scan)
    )

    assert r"The \<title> of " in report
    prose = re.sub(r"^```.*?^```", "", report, flags=re.DOTALL | re.MULTILINE)
    prose = re.sub(r"(`+).+?\1|\]\(<[^>]*>\)|\\<", "", prose)
    assert re.findall(r"</?[a-zA-Z][^>]*>", prose) == []


def test_the_words_of_an_expert_stay_as_typed(tmp_db: sqlite3.Connection) -> None:
    scan_id = seed_rich_scan(tmp_db)
    tmp_db.execute("UPDATE manual_check_results SET rationale = 'Use <strong>, not <b>'")

    report = render_audit_report(collect_scan(tmp_db, scan_id), conn=tmp_db)

    assert r"| Use \<strong>, not \<b> |" in report
