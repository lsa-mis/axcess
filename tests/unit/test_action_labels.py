"""The words the ``axcess`` command prints and takes are the app's own."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import get_args

import pytest

from audit import labels
from audit.actions.catalogue import (
    ALT_TEXT_BY_WORD,
    DECISION_BY_WORD,
    DOCUMENT_RESULT_BY_WORD,
    EXPERT_REVIEW_BY_WORD,
    FILE_BY_WORD,
    HOW_SURE_BY_WORD,
    IMAGE_GROUP_BY_WORD,
    KIND_BY_WORD,
    MANUAL_RESULT_BY_WORD,
    METHOD_BY_WORD,
    PAGE_SORT_BY_WORD,
    RATING_BY_WORD,
    STATUS_BY_WORD,
    WORD_BY_CHANGE,
    AiSizeWord,
    AltTextWord,
    ChangeWord,
    CheckedByWord,
    DecisionWord,
    DocumentResultWord,
    ExpertReviewWord,
    FileWord,
    HowSureWord,
    ImageGroupWord,
    KindWord,
    ManualResultWord,
    PageSortWord,
    RatingWord,
    StatusWord,
)
from audit.ai.catalog import load_catalog
from audit.evaluation import OUTCOMES
from audit.occurrence_reviews import DECISIONS
from audit.protected.models import CompanionEvent
from audit.suggest import models as suggest
from audit.web import pages_queries
from audit.web.export_options import PANEL_FORMATS

FRONTEND = Path(__file__).resolve().parents[2] / "src/audit/web/frontend/src"
TERMS = FRONTEND / "lib/terms.ts"
CHANGES = FRONTEND / "components/compare/ChangeTag.tsx"
HIDDEN = FRONTEND.parents[2] / "rules/hidden_at_load.js"
MANUAL_CHECKS = FRONTEND / "routes/ProtectedManualChecks.tsx"


@pytest.mark.parametrize(
    ("name", "in_app_as", "file"),
    [
        ("STATUS_LABEL", "STATUS_LABEL", TERMS),
        ("SCAN_STATUS_LABEL", "SCAN_STATUS_LABEL", TERMS),
        ("SCAN_END_LABEL", "SCAN_END_LABEL", TERMS),
        ("EXPORT_FORMAT_LABEL", "EXPORT_FORMAT_LABEL", TERMS),
        ("CHANGE_LABEL", "CHANGE_LABEL", CHANGES),
        ("MANUAL_RESULT_LABEL", "OUTCOME_LABELS", MANUAL_CHECKS),
        ("IMPACT_LABEL", "IMPACT_LABEL", TERMS),
        ("DOCUMENT_RESULT_LABEL", "LINKED_FILE_STATUS_LABEL", TERMS),
        ("DOCUMENT_RESULT_HELP", "LINKED_FILE_STATUS_HELP", TERMS),
        ("DOCUMENT_TYPE_LABEL", "LINKED_FILE_TYPE_LABEL", TERMS),
        ("DOCUMENT_REASON_TEXT", "LINKED_FILE_REASON_TEXT", TERMS),
        ("DOCUMENT_CHECK_PROBLEM", "LINKED_FILE_CHECK_PROBLEM", TERMS),
        ("DOCUMENT_CHECK_NAME", "LINKED_FILE_CHECK_NAME", TERMS),
        ("DOCUMENT_CHECK_WHY", "LINKED_FILE_CHECK_WHY", TERMS),
        ("DOCUMENT_REF_LABEL", "LINKED_FILE_REF_LABEL", TERMS),
        ("HIDDEN_CAUSE_TERMS", "HIDDEN_CAUSE_TERMS", HIDDEN),
        ("IMAGE_GROUP_LABEL", "IMAGE_GROUP_LABEL", TERMS),
        ("ALT_VERDICT_LABEL", "ALT_VERDICT_LABEL", TERMS),
        ("ALT_VERDICT_SOURCE_LABEL", "ALT_VERDICT_SOURCE_LABEL", TERMS),
        ("CHECK_METHOD_LABEL", "CHECK_METHOD_LABEL", TERMS),
        ("CHECK_METHOD_BLURB", "CHECK_METHOD_BLURB", TERMS),
        ("FOUND_LAYER_LABEL", "FOUND_LAYER_LABEL", TERMS),
        ("SUGGESTION_STATUS_LABEL", "SUGGESTION_STATUS_LABEL", TERMS),
        ("SUGGESTION_AUDIENCE_LABEL", "SUGGESTION_AUDIENCE_LABEL", TERMS),
        ("SUGGESTION_CHECK_LABEL", "SUGGESTION_CHECK_LABEL", TERMS),
        ("SUGGESTION_OPTION_LABEL", "SUGGESTION_OPTION_LABEL", TERMS),
        ("SUGGESTION_ERROR_LABEL", "SUGGESTION_ERROR_LABEL", TERMS),
        ("AI_STATE_LABEL", "AI_STATE_LABEL", TERMS),
        ("AI_INSTALL_STEP_LABEL", "AI_INSTALL_STEP_LABEL", TERMS),
        ("AI_INSTALL_STATE_LABEL", "AI_INSTALL_STATE_LABEL", TERMS),
        ("AI_TIER_LABEL", "AI_TIER_LABEL", TERMS),
        ("AI_TIER_DESCRIPTION", "AI_TIER_DESCRIPTION", TERMS),
        ("AI_RUNTIME_START_LABEL", "AI_RUNTIME_START_LABEL", TERMS),
        ("AI_ISOLATION_REASON_LABEL", "AI_ISOLATION_REASON_LABEL", TERMS),
        ("PAGE_LEFT_OUT_REASON", "PAGE_LEFT_OUT_REASON", TERMS),
        ("AI_OFF_REASON", "AI_OFF_REASON", TERMS),
    ],
)
def test_labels_match_the_apps(name: str, in_app_as: str, file: Path) -> None:
    assert getattr(labels, name) == _in_app(in_app_as, file)


def test_an_answer_is_said_as_the_inspector_says_it() -> None:
    said = {name: f"Checked: {words}" for name, words in _in_app("REVIEW_SAVED_AS", TERMS).items()}
    assert {"none": "Not checked yet", **said} == labels.REVIEW_DECISION_LABEL


def _in_app(name: str, file: Path) -> dict[str, str]:
    """The labels in one of the app's own lists."""
    source = file.read_text(encoding="utf-8")
    match = re.search(rf"const {name}(?:: [^=]+)? = \{{(.*?)\n\}};", source, re.DOTALL)
    assert match is not None
    entries = re.sub(r"^\s*//.*$", "", match.group(1), flags=re.MULTILINE)
    in_app = {
        key.strip('"'): _text(value)
        for key, value in re.findall(
            r"""^\s*("[^"]+"|\w+):\s*("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'),$""",
            entries,
            re.MULTILINE,
        )
    }
    assert in_app
    return in_app


def _text(literal: str) -> str:
    """The text of a JavaScript string in either kind of quote mark."""
    if literal.startswith("'"):
        literal = json.dumps(literal[1:-1].replace("\\'", "'"))
    return str(json.loads(literal))


def test_the_not_finished_label_matches_the_apps() -> None:
    assert f'SCAN_NOT_FINISHED_LABEL = "{labels.SCAN_NOT_FINISHED_LABEL}"' in TERMS.read_text(
        encoding="utf-8"
    )


def test_the_waiting_for_connection_label_matches_the_apps() -> None:
    assert f'SCAN_WAITING_LABEL = "{labels.SCAN_WAITING_LABEL}"' in TERMS.read_text(
        encoding="utf-8"
    )


def test_what_a_hosted_scan_left_out_is_said_as_the_app_says_it() -> None:
    assert f'LEFT_OUT_TITLE = "{labels.LEFT_OUT_TITLE}"' in TERMS.read_text(encoding="utf-8")
    # Every reason that the helper app can send has its words, and no other has.
    for event_type, words in (
        ("companion.page_skipped", labels.PAGE_LEFT_OUT_REASON),
        ("companion.local_ai_disabled", labels.AI_OFF_REASON),
    ):
        sent = {event.reason for event in CompanionEvent if event.event_type == event_type}
        assert set(words) == sent


def test_the_command_says_a_held_scan_is_waiting_for_its_connection() -> None:
    from audit.actions import plain

    held = {"status": "running", "waiting_for_connection": True}
    assert plain._scan_status(held) == labels.SCAN_WAITING_LABEL
    assert plain._scan_status({"status": "running"}) == labels.SCAN_STATUS_LABEL["running"]


def test_how_far_a_scan_is_can_be_shown_in_words() -> None:
    """``axcess scan status`` stopped with an error: its words name the
    report by an address that its result left out."""
    from audit.actions import catalogue, plain

    given = catalogue.ScanStatus(report=1)
    row = {"id": 1, "seed_url": "https://a.example/", "address": "https://*.a.example/"}
    row |= dict.fromkeys(("site_url", "finished_at", "blocked", "failure_reason", "scan_note"))
    row |= {"status": "running", "started_at": "2026-12-24T22:39:45", "progress": {}}
    row |= {"can_continue": False, "waiting_for_connection": False}
    row["waiting_for_bot_check"] = False
    row["coverage"] = {"pages_found": 20, "pages_visited": 2, "page_limit": 60, "ended": "running"}
    words = list(plain.report(given, catalogue._scan_status(given, row)))
    assert words[0] == "Report #1: https://*.a.example/"


def test_the_waiting_for_you_label_matches_the_apps() -> None:
    from audit.actions import plain

    assert f'SCAN_BOT_CHECK_LABEL = "{labels.SCAN_BOT_CHECK_LABEL}"' in TERMS.read_text(
        encoding="utf-8"
    )
    held = {"status": "running", "waiting_for_bot_check": True}
    assert plain._scan_status(held) == labels.SCAN_BOT_CHECK_LABEL


def test_every_label_can_be_typed() -> None:
    assert tuple(STATUS_BY_WORD) == get_args(StatusWord)
    assert tuple(HOW_SURE_BY_WORD) == get_args(HowSureWord)
    assert tuple(WORD_BY_CHANGE.values()) == get_args(ChangeWord)
    assert tuple(FILE_BY_WORD) == get_args(FileWord)
    assert tuple(MANUAL_RESULT_BY_WORD) == get_args(ManualResultWord)
    assert set(MANUAL_RESULT_BY_WORD.values()) == OUTCOMES == set(labels.MANUAL_RESULT_LABEL)
    assert tuple(EXPERT_REVIEW_BY_WORD) == get_args(ExpertReviewWord)
    assert set(EXPERT_REVIEW_BY_WORD.values()) == set(labels.EXPERT_REVIEW_LABEL)
    assert tuple(DECISION_BY_WORD) == get_args(DecisionWord)
    assert set(DECISION_BY_WORD.values()) == {*DECISIONS, None}
    assert tuple(DOCUMENT_RESULT_BY_WORD) == get_args(DocumentResultWord)
    assert tuple(PAGE_SORT_BY_WORD) == get_args(PageSortWord)
    assert set(PAGE_SORT_BY_WORD.values()) <= set(get_args(pages_queries.PageSort))
    assert tuple(IMAGE_GROUP_BY_WORD) == get_args(ImageGroupWord)
    assert tuple(IMAGE_GROUP_BY_WORD.values()) == tuple(labels.IMAGE_GROUP_LABEL)
    assert tuple(ALT_TEXT_BY_WORD) == get_args(AltTextWord)
    assert tuple(METHOD_BY_WORD) == get_args(CheckedByWord)
    assert set(METHOD_BY_WORD.values()) == set(labels.CHECK_METHOD_LABEL) - {"not_needed"}
    assert tuple(KIND_BY_WORD) == get_args(KindWord)
    assert set(KIND_BY_WORD.values()) == set(get_args(suggest.OccurrenceKind))
    assert tuple(RATING_BY_WORD) == get_args(RatingWord)
    assert set(RATING_BY_WORD.values()) == {*get_args(suggest.Feedback), None}
    assert get_args(AiSizeWord) == tuple(tier.id for tier in load_catalog().tiers)


def test_every_file_the_app_offers_can_be_saved() -> None:
    others = ("audit", "brief", "csv", "json", "jira")
    assert tuple(FILE_BY_WORD.values()) == (*PANEL_FORMATS, *others)
