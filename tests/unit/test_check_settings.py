"""A browser check's description of its settings and controls (``audit.check_settings``)."""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest
from pydantic import ValidationError, create_model

from audit import browser_checks
from audit.browser_checks import CheckInfo

#: Every kind of setting and control, as a new check would have them.
DESCRIBED: dict[str, Any] = {
    "label": "Contrast check",
    "settings": {
        "contrast_check": {
            "default": False,
            "default_signed_in": True,
            "help": "Check that text stands out.",
        },
        "contrast_places": {"default": 20, "least": 1, "most": 500, "help": "How many."},
        "contrast_text": {"default": "all", "one_of": ["all", "large"], "help": "Which text."},
    },
    "new_scan": {
        "controls": [
            {"switch": "contrast_check", "label": "Check that text stands out"},
            {"number": "contrast_places", "label": "Places to measure"},
            {
                "label": "Text to measure",
                "answers": [
                    {"value": "all", "label": "All text", "sets": {"contrast_text": "all"}},
                    {"value": "large", "label": "Large text", "sets": {"contrast_text": "large"}},
                ],
            },
        ]
    },
}


def _changed(path: str, value: Any) -> dict[str, Any]:
    described = copy.deepcopy(DESCRIBED)
    *way, last = path.split(".")
    at: Any = described
    for step in way:
        at = at[int(step) if step.isdigit() else step]
    at[int(last) if last.isdigit() else last] = value
    return described


def test_what_was_not_said_is_the_default() -> None:
    check = CheckInfo.model_validate(DESCRIBED)
    assert check.setting == "contrast_check"
    assert (
        check.to_store({})
        == check.to_form({})
        == {
            "contrast_check": False,
            "contrast_places": 20,
            "contrast_text": "all",
        }
    )
    assert check.turns_on.default_for(signed_in=True) is True


def test_what_was_chosen_comes_back() -> None:
    check = CheckInfo.model_validate(DESCRIBED)
    chosen = {"contrast_check": True, "contrast_places": 7, "contrast_text": "large"}
    assert check.to_form(check.to_store(chosen)) == chosen


def test_a_check_that_is_off_keeps_none_of_its_other_choices() -> None:
    check = CheckInfo.model_validate(DESCRIBED)
    left = {"contrast_check": False, "contrast_places": 7, "contrast_text": "large"}
    assert check.to_store(left) == check.to_store({})
    assert check.to_form(left) == check.to_form({})


@pytest.mark.parametrize("stored", [None, "7", 7.5, 0, 501, True, [7]])
def test_a_stored_number_that_cannot_be_is_not_one(stored: Any) -> None:
    check = CheckInfo.model_validate(DESCRIBED)
    form = check.to_form({"contrast_check": True, "contrast_places": stored})
    assert form["contrast_places"] == 20


def test_the_form_check_stores_the_opposite_of_skip() -> None:
    forms = browser_checks.info("forms")
    sent = {"skip_forms": False, "send_empty_forms": True}
    stored = {"form_error_checks_enabled": True, "form_send_empty_forms": True}
    assert forms.to_store(sent) == stored
    assert forms.to_form(stored) == sent
    # It presses things, so an older report that says nothing did not ask for it.
    assert forms.to_store({}) == dict.fromkeys(stored, False)


def test_only_the_named_checks_run() -> None:
    stored = browser_checks.only("focus")
    on = {key for key, check in browser_checks.every().items() if stored[check.setting]}
    assert on == {"focus"}
    assert stored["form_send_empty_forms"] is False


@pytest.mark.parametrize(
    ("path", "value", "why"),
    [
        ("settings", {}, "at least 1"),
        ("settings.contrast_check.default", "yes", "one_of"),
        ("settings.contrast_places.default", 900, "from 1 to 500"),
        ("settings.contrast_places.least", None, "least and most"),
        ("settings.contrast_text.default", "small", "one of: all, large"),
        ("settings.contrast_text.one_of", [], "one_of"),
        ("settings.contrast_check.stored_as", "Contrast Check", "small letters"),
        ("settings.contrast_extra", {"default": True, "help": "x"}, "needs one control"),
        ("new_scan.controls.0.switch", "contrast_places", "wrong control"),
        ("new_scan.controls.1.number", "contrast_text", "wrong control"),
        ("new_scan.controls.1.number", "contrast_size", "no setting"),
        ("new_scan.controls.2.answers.0.sets", {"contrast_text": "small"}, "one of: all, large"),
        ("new_scan.controls.2.answers.0.sets", {"contrast_text": "large"}, "are the same"),
        ("new_scan.controls.2.answers.0.sets", {"contrast_places": 5}, "the same settings"),
        ("new_scan.controls.2.answers.0.value", "large", "are the same"),
        ("new_scan.html", "<b>", "Extra inputs"),
    ],
)
def test_a_description_that_is_not_whole_is_refused(path: str, value: Any, why: str) -> None:
    with pytest.raises(ValidationError, match=why):
        CheckInfo.model_validate(_changed(path, value))


def test_the_first_control_turns_the_check_on() -> None:
    described = copy.deepcopy(DESCRIBED)
    described["new_scan"]["controls"].reverse()
    with pytest.raises(ValidationError, match="first control"):
        CheckInfo.model_validate(described)


def test_a_question_has_an_answer_for_each_default() -> None:
    described = copy.deepcopy(json.loads(browser_checks.info("forms").model_dump_json()))
    described.pop("label")
    for setting in described["settings"].values():
        setting.pop("field")
    described["new_scan"]["controls"][0]["answers"].pop(0)  # Don't check: a sign-in scan's.
    with pytest.raises(ValidationError, match="no answer is the default"):
        CheckInfo.model_validate({**described, "label": "Form error check"})


def test_a_request_says_what_is_wrong_in_the_forms_words(monkeypatch: pytest.MonkeyPatch) -> None:
    check = CheckInfo.model_validate(DESCRIBED)
    monkeypatch.setattr(browser_checks, "every", lambda: {"contrast": check})
    assert browser_checks.problem({"contrast_places": 20, "contrast_text": None}) is None
    assert browser_checks.problem({"contrast_places": 501}) == (
        "contrast_places",
        "Places to measure: must be a whole number from 1 to 500.",
    )
    assert browser_checks.problem({"contrast_text": "small"}) == (
        "contrast_text",
        "Text to measure: must be one of: all, large.",
    )
    fields: Any = browser_checks.request_fields(browser_checks.defaults(signed_in=True))
    request = create_model("Request", **fields)
    assert request().model_dump() == {**check.to_form({}), "contrast_check": True}
    for wrong in (0, True, "20"):
        assert browser_checks.problem({"contrast_places": wrong}) is not None
        with pytest.raises(ValidationError):
            request(contrast_places=wrong)
