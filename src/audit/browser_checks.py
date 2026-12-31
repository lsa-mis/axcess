"""What the rest of Axcess must know about each browser check, without running it.

A browser check is a folder in ``audit.analyzer``. How it runs is Python there
(``check.py``, in the form of ``audit.analyzer.browser_check``). What it is called
and what a person can choose about it (``audit.check_settings``) is data beside that,
in ``check.json``, which this module reads and so does the interface
(``web/frontend/src/lib/browserChecks.ts``).

So nothing here loads Playwright or a check's code. The lists of checks elsewhere
(the settings, the command's options, Compare reports, What was checked) are made
from this one.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Mapping
from functools import cache
from importlib import resources
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from audit.check_settings import CheckSetting, HasSettings, set_by

#: Each check's key: its folder, its stored ``pipeline``, its name in the log. In the
#: order that lists and reports show them. The order they run in is
#: ``audit.analyzer.page_checks``'s.
KEYS: tuple[str, ...] = ("keyboard", "responsive", "focus", "visual", "forms", "markup")

#: How sure Axcess is of an issue. ``audit.web.issues`` says what each level means.
ReviewLane = Literal["likely_barrier", "measured", "expert_review", "informational"]
EvidenceConfidence = Literal["high", "medium", "low"]


class CheckInfo(HasSettings):
    """One check's ``check.json``. A new check needs only a label and its settings."""

    #: Its interface name.
    label: str = Field(min_length=1)
    #: The stored setting that says the check's page count leaves out the pages where a
    #: time limit or an error ended it early. In a report without it, a full count does
    #: not show that a problem is gone. None: it never counted those.
    counted_tries_until: str | None = None
    #: Reports exist from before its setting was stored, and those may have run it. For
    #: the others, a report without the setting never did.
    older_than_its_setting: bool = False
    #: The stored setting that says a report kept the check's counts. Without it the
    #: count is zero or leaves pages out, and says nothing. None: always kept.
    counted_since: str | None = None
    #: Its problems are about how the page looks, so a fix suggestion is given the
    #: occurrence's picture.
    seen_in_a_picture: bool = False
    #: How many characters of an element's code each occurrence keeps, where the check
    #: cuts it short. The page inspector finds a longer element by this much of it.
    code_kept: int | None = None

    @property
    def setting(self) -> str:
        """Its on/off setting: ``CrawlConfig``'s field, stored with each report."""
        return self.turns_on.stored


@cache
def info(key: str) -> CheckInfo:
    text = resources.files("audit.analyzer").joinpath(key, "check.json").read_text("utf-8")
    return CheckInfo.model_validate(json.loads(text))


def every() -> dict[str, CheckInfo]:
    """Each check's facts by its key, in the order of ``KEYS``."""
    return {key: info(key) for key in KEYS}


def is_on(key: str, config: Any) -> bool:
    """Whether a scan with this ``CrawlConfig`` runs the check."""
    return bool(getattr(config, info(key).setting))


def every_setting() -> list[CheckSetting]:
    """All that can be chosen about the checks."""
    return [setting for check in every().values() for setting in check.settings.values()]


def defaults(*, signed_in: bool = False) -> dict[str, Any]:
    """What a scan does when nothing is chosen, by New scan's fields."""
    return {setting.field: setting.default_for(signed_in=signed_in) for setting in every_setting()}


def to_store(form: Mapping[str, Any]) -> dict[str, Any]:
    """``CrawlConfig``'s fields for the checks, from the choices made on New scan."""
    return {
        name: value for check in every().values() for name, value in check.to_store(form).items()
    }


def to_form(stored: Mapping[str, Any]) -> dict[str, Any]:
    """New scan's fields for the checks, from a report's stored settings."""
    return {
        name: value for check in every().values() for name, value in check.to_form(stored).items()
    }


def only(*keys: str) -> dict[str, Any]:
    """``CrawlConfig``'s fields for a scan that runs these checks and no others."""
    return to_store(
        {
            check.turns_on.field: check.turns_on.other_way(key in keys)
            for key, check in every().items()
        }
    )


def problem(form: Mapping[str, Any]) -> tuple[str, str] | None:
    """``(field, message)`` for a choice that a scan cannot have, else None. A choice that
    was left out or sent as null is none. On and off are read as before, by any value."""
    for check in every().values():
        for control in check.new_scan.controls:
            for field in set_by(control):
                value = form.get(field)
                if value is None or check.settings[field].kind is bool:
                    continue
                if wrong := check.settings[field].problem(value):
                    return field, f"{control.label}: {wrong}"
    return None


def request_fields(values: Mapping[str, Any]) -> dict[str, Any]:
    """A field for each setting, for ``pydantic.create_model``, with these defaults."""
    fields = {}
    for setting in every_setting():
        kind, limits = setting.typed()
        fields[setting.field] = (kind, Field(default=values[setting.field], **limits))
    return fields


def stored_fields() -> type:
    """The base of ``CrawlConfig``: a field for each setting, as it is stored. One that
    is left out means what it means in an older report."""
    return dataclasses.make_dataclass(
        "CheckSettings",
        [
            (name, type(value), dataclasses.field(default=value))
            for name, value in to_store({}).items()
        ],
        frozen=True,
        kw_only=True,
    )


def uses_vision_model(config: Any) -> bool:
    """Whether a check that this scan runs has a part that needs the vision model."""
    return any(check.new_scan.vision_model and is_on(key, config) for key, check in every().items())


class CheckedRow(BaseModel):
    """The check's row in a report's "What was checked" table."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: What it does, in one sentence.
    does: str
    #: What a stored setting adds to that, by the setting's name.
    does_with_setting: dict[str, str] = {}
    #: What it cannot tell, in one sentence.
    limit: str
    #: The same for a scan that did not run it in the page states that a click opens.
    limit_without_states: str | None = None


class AuditReportRow(BaseModel):
    """The check's row under "Coverage and method" in the audit report."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    checks: str
    #: Added to ``checks`` in a report on WCAG 2.1.
    checks_in_wcag21: str | None = None
    confidence: str


class CoveragePageRow(BaseModel):
    """The check's row on the coverage page (``/tracking``)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    engine: str
    #: The WCAG criteria it looks at, as text.
    scs: str
    needs_ai: bool = False
    note: str = ""


class RuleWords(BaseModel):
    """How sure Axcess is of one rule. A rule with no entry has these defaults, so a new
    or model-assisted rule is Not sure until someone decides otherwise."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    review_lane: ReviewLane = "expert_review"
    evidence_confidence: EvidenceConfidence = "medium"
    #: Why it is as sure as that, under "How sure". None: the check's own.
    evidence_summary: str | None = None
    #: Its title, for a rule whose card gives another rule's.
    title: str | None = None
    #: Words in every occurrence since the check measures the problem. An issue where no
    #: occurrence has them is an older record (``CheckWords.older_record``).
    measured_when_it_says: str | None = None
    #: The check no longer looks for it, and what it found is an older record.
    only_in_older_reports: bool = False


class OlderRecord(BaseModel):
    """What an issue says that an earlier version of the check could not have measured."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    title: str
    evidence_summary: str
    description: str
    why_matters: str
    fix_steps: tuple[str, ...]


class CheckWords(BaseModel):
    """One check's ``report.yaml``: every word a report shows for it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    checked: CheckedRow
    audit_report: AuditReportRow
    coverage_page: CoveragePageRow
    #: Why Axcess is as sure as it is, for a rule that does not say it itself.
    evidence_summary: str
    #: By rule id.
    rules: dict[str, RuleWords] = {}
    #: Needed when a rule can be an older record.
    older_record: OlderRecord | None = None
    #: What it writes of an occurrence is only what it measured, which the card's "check"
    #: step says already, so the LSA audit report leaves it out.
    measurement_only: bool = False
    #: The guidance for each issue, by the rule's id, or by the WCAG criterion that several
    #: rules share. In the form of the cards in ``audit/rules/audit_report.yaml``, and with
    #: the same in a few words (``audit/rules/lsa_report.yaml``) as ``in_short``.
    cards: dict[str, dict[str, Any]]

    @model_validator(mode="after")
    def _has_words_for_older_records(self) -> CheckWords:
        older = [
            r for r in self.rules.values() if r.measured_when_it_says or r.only_in_older_reports
        ]
        if older and self.older_record is None:
            raise ValueError("a rule can be an older record, and older_record is missing")
        return self

    def rule(self, rule_id: str) -> RuleWords:
        return self.rules.get(rule_id) or RuleWords()

    @property
    def depends_on_what_it_says(self) -> bool:
        """Whether the words of an occurrence decide how sure Axcess is of some rule."""
        return any(rule.measured_when_it_says for rule in self.rules.values())

    def title(self, rule_id: str, criterion: str | None) -> str | None:
        """The rule's title, or None for one that this version does not know."""
        return self.rule(rule_id).title or card_of(self.cards, rule_id, criterion).get("title")


@cache
def words(key: str) -> CheckWords:
    # Here, because the command reads the settings alone, and must start fast.
    import yaml

    text = resources.files("audit.analyzer").joinpath(key, "report.yaml").read_text("utf-8")
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)  # Ten times as fast, where it is.
    return CheckWords.model_validate(yaml.load(text, Loader=loader))  # noqa: S506, both are safe


def card_of(
    cards: Mapping[str, dict[str, Any]], rule_id: str, criterion: str | None
) -> dict[str, Any]:
    """One rule's card among a check's, or {}: its own, else the one of its criterion."""
    return cards.get(rule_id) or cards.get(criterion or "") or {}


def cards() -> dict[str, dict[str, dict[str, Any]]]:
    """Every check's cards, by the check's key."""
    return {
        key: {
            name: {field: value for field, value in card.items() if field != "in_short"}
            for name, card in words(key).cards.items()
        }
        for key in KEYS
    }


def cards_in_short() -> dict[str, dict[str, dict[str, Any]]]:
    """The same cards in a few words, for the LSA audit report."""
    return {
        key: {name: card["in_short"] for name, card in words(key).cards.items()} for key in KEYS
    }
