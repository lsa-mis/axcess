"""The LSA audit report's short text for each rule (``rules/lsa_report.yaml``, and
``in_short`` in a browser check's cards).

The tester's sheet shows these in place of the full guidance cards. A rule
with a card and no entry here would fall back to the card's long text, and an
entry with no card would never be shown, so the two files must name the same
rules. The limits keep the texts short: that is what the file is for.
"""

from __future__ import annotations

import re
from typing import Any

import pytest

from audit import browser_checks
from audit.exports.audit_report import load_report_rules
from audit.exports.its_review import reference_sheet
from audit.web.issues import _short_texts

_GROUPS = ("axe_rules", "image_findings", "semantic_criteria", "alfa_rules", *browser_checks.KEYS)
_LIMITS = {"name": 60, "fix": 120, "check": 120, "impact": 110}


def _entries() -> list[tuple[str, str, dict[str, Any]]]:
    return [
        (group, str(key), entry)
        for group, entries in _short_texts().items()
        for key, entry in entries.items()
    ]


def test_every_card_has_a_short_text_and_no_other() -> None:
    cards, texts = load_report_rules(), _short_texts()
    assert tuple(texts) == _GROUPS
    for group in _GROUPS:
        assert {str(key) for key in texts[group]} == {str(key) for key in cards[group]}, group


@pytest.mark.parametrize(
    ("group", "key", "entry"), _entries(), ids=[f"{group}-{key}" for group, key, _ in _entries()]
)
def test_a_short_text_keeps_to_its_limits(group: str, key: str, entry: dict[str, Any]) -> None:
    assert set(entry) <= {"name", "fix", "check", "impact"}
    assert 1 <= len(entry["fix"]) <= 3
    texts = [("fix", step) for step in entry["fix"]]
    texts += [(field, entry[field]) for field in ("name", "check", "impact") if field in entry]
    for field, text in texts:
        assert 0 < len(text) <= _LIMITS[field], (field, text)
        # A cell holds plain text: no markup of ours, and one paragraph.
        assert not re.search(r"</?code>|&lt;|&gt;|\\n", text), text
        assert "\n" not in text and text == text.strip()
        if field != "name":
            assert text[-1] in ".?", text


@pytest.mark.parametrize(
    ("group", "key", "field", "words"),
    [
        # With part of the control in view, 2.4.11 passes.
        ("focus", "2.4.11", "check", "all of it, not just part"),
        # Tab skips a custom control that has no tabindex at all.
        ("focus", "2.4.3", "fix", "custom control? Change it to 0"),
        # The name can come from either, and removing the wrong one changes nothing.
        ("alfa_rules", "sia-r14", "fix", "aria-label or aria-labelledby"),
        # rem is sized from <html>, so a size in px there undoes the fix.
        ("alfa_rules", "sia-r74", "fix", "Do not set the font size of <html> in px"),
    ],
)
def test_a_short_text_keeps_what_makes_its_advice_right(
    group: str, key: str, field: str, words: str
) -> None:
    """Each was lost when the text was cut down from its card (PR #89 review)."""
    said = _short_texts()[group][key][field]
    assert words in (said if field == "check" else " ".join(said))


@pytest.mark.parametrize(
    ("group", "key"), [("axe_rules", "aria-hidden-focus"), ("alfa_rules", "sia-r17")]
)
def test_inert_is_not_offered_as_a_way_to_hide_content(group: str, key: str) -> None:
    """``inert`` keeps focus out and leaves the content in view (PR #89 review)."""
    hide, _show, keep = _short_texts()[group][key]["fix"]
    assert "from everyone" in hide and "inert" not in hide
    assert "stay in view" in keep and "inert" in keep


def test_impact_is_written_where_the_its_form_has_no_words() -> None:
    """The ITS form's Impact is used wherever it has the criterion."""
    its_words = reference_sheet().index.impact
    cards = load_report_rules()
    for group, key, entry in _entries():
        criterion = cards[group][key].get("wcag_sc")
        # An Alfa rule's criterion, and whether an image's is a best practice,
        # are known only in a report.
        needed = group in {"image_findings", "alfa_rules"} or criterion not in its_words
        assert ("impact" in entry) == needed, (group, key)


def test_only_alfa_rules_have_a_name() -> None:
    """Every other rule's name is its card's title, the one the app shows."""
    names = [entry["name"] for group, _key, entry in _entries() if group == "alfa_rules"]
    assert len(names) == len(_short_texts()["alfa_rules"]) == len(set(names))
    assert not any("name" in entry for group, _key, entry in _entries() if group != "alfa_rules")
