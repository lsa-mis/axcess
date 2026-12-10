"""The sign-in issue index names each rule as the Issues table does.

Round 4's questions, 2 (docs/internal/screen-reader-pass-findings.md): the
sign-in issues showed only code names such as "image-alt".
"""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace
from typing import Any

import pytest

from audit.protected.repository import PROTECTED_SAFE_HELP, PROTECTED_SAFE_SUMMARY
from audit.web import protected_api


def _row(**fields: Any) -> sqlite3.Row:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    defaults = {
        "pipeline": "axe", "rule_id": "image-alt", "wcag_sc": "1.1.1", "wcag_level": "A",
        "impact": "critical", "engine_outcome": "failed", "occurrence_count": 3, "page_count": 2,
    }  # fmt: skip
    defaults.update(fields)
    names = ", ".join(f":{k} AS {k}" for k in defaults)
    row: sqlite3.Row = conn.execute(f"SELECT {names}", defaults).fetchone()
    return row


@pytest.mark.parametrize(
    ("pipeline", "outcome", "key"),
    [
        ("axe", "failed", "axe:image-alt"),
        ("axe", "cant_tell", "axe:image-alt:cant_tell"),
        ("alfa", "failed", "alfa:image-alt:failed"),
        ("alfa", "", "alfa:image-alt:failed"),
        ("alfa", "cant_tell", "alfa:image-alt:cant_tell"),
        ("keyboard", "failed", "keyboard:image-alt"),
    ],
)
def test_a_group_has_the_issues_tables_key(pipeline: str, outcome: str, key: str) -> None:
    assert protected_api._protected_issue_key(pipeline, "image-alt", outcome) == key


def test_a_group_carries_its_plain_name() -> None:
    titles = {"axe:image-alt": "Images have no alt text for screen readers"}
    payload = protected_api._protected_issue_group_payload(_row(), titles)
    assert payload["title"] == "Images have no alt text for screen readers"
    assert payload["rule_id"] == "image-alt"


def test_a_group_with_no_known_name_or_an_unsafe_id_has_none() -> None:
    titles = {"axe:image-alt": "Images have no alt text for screen readers"}
    unknown = _row(rule_id="label")
    assert protected_api._protected_issue_group_payload(unknown, titles)["title"] is None
    bad = _row(rule_id="Not A Rule <b>")
    assert protected_api._protected_issue_group_payload(bad, titles)["title"] is None
    other = _row(pipeline="semantic")
    assert protected_api._protected_issue_group_payload(other, titles)["title"] is None


def test_a_title_made_of_the_saved_placeholder_words_is_left_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        SimpleNamespace(issue_key="axe:image-alt", title="Images have no alt text"),
        SimpleNamespace(issue_key="axe:made-up", title=PROTECTED_SAFE_HELP),
        SimpleNamespace(
            issue_key="alfa:sia-r1:failed",
            title=f"Rule check (Alfa), {PROTECTED_SAFE_SUMMARY} (Alfa sia-r1)",
        ),
    ]
    monkeypatch.setattr(protected_api.issues, "list_issues", lambda _conn, _scan_id: rows)
    titles = protected_api._plain_rule_titles(sqlite3.connect(":memory:"), 1)
    assert titles == {"axe:image-alt": "Images have no alt text"}
