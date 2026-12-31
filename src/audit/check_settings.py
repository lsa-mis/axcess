"""What a person can choose about a browser check, as data in its ``check.json``.

``settings`` says what is stored, and ``new_scan`` which controls New scan has for
it. Axcess draws those controls itself (``components/newScan/CheckControls.tsx``),
and makes the command's options, the agent tools' inputs, the API's fields and a
scan's stored settings from the same description. So a check never holds interface
code: each control looks and works as the others do, with the keyboard and a screen
reader too, and what can be chosen in one place can be chosen in all.

The form of the description is here. ``audit.browser_checks`` reads the files.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

#: On or off, a whole number, or one of a list of words.
Value = bool | int | str

_NAME = re.compile(r"[a-z][a-z0-9_]*")


class Described(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Why it is as it is, for the next person to change it: JSON has no comments.
    #: Nothing shows it.
    why: str | tuple[str, ...] = ()


class CheckSetting(Described):
    """One thing that a scan stores about a check.

    A new setting needs a name, a default and ``help``. The checks from before
    2026-12-31 have other names in a report and in the command than in the API, and
    a name in the API that begins with ``skip_`` says the opposite of what is stored.
    """

    #: Its name in the API and in New scan: its key under ``settings``.
    field: str
    #: Its name in a report's stored settings and in ``CrawlConfig``. None: ``field``.
    stored_as: str | None = None
    #: Its name in the command and the agent tools. None: ``field``.
    option: str | None = None
    #: What a scan does when nothing is chosen.
    default: Value
    #: The same in a sign-in scan. None: ``default``.
    default_signed_in: Value | None = None
    #: What it means when an older report, or an older program that starts a scan,
    #: says nothing of it. None: ``default``.
    when_not_said: Value | None = None
    #: What it does, in the command's help and for an agent.
    help: str = Field(min_length=1)
    #: The same for a sign-in scan, in place of ``help``.
    help_signed_in: str | None = None
    #: A number's limits.
    least: int | None = None
    most: int | None = None
    #: The words to choose from.
    one_of: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _is_of_one_kind(self) -> Self:
        for name in (self.field, self.stored, self.in_command):
            if not _NAME.fullmatch(name):
                raise ValueError(f"{name}: use small letters, digits and _")
        number = self.kind is int
        if number is (self.least is None) or number is (self.most is None):
            raise ValueError("a number needs least and most, and nothing else has them")
        if (self.kind is str) is not bool(self.one_of):
            raise ValueError("a word needs one_of, and nothing else has it")
        if self.turns_off and self.kind is not bool:
            raise ValueError("a name that begins with skip_ is for on or off")
        for value in (self.default, self.default_signed_in, self.when_not_said):
            if value is not None and (problem := self.problem(value)):
                raise ValueError(f"{value!r} {problem}")
        return self

    @property
    def stored(self) -> str:
        return self.stored_as or self.field

    @property
    def in_command(self) -> str:
        return self.option or self.field

    @property
    def kind(self) -> type[Value]:
        return type(self.default)

    @property
    def turns_off(self) -> bool:
        """On in the API means off in a report."""
        return self.field.startswith("skip_")

    @property
    def silent(self) -> Value:
        return self.default if self.when_not_said is None else self.when_not_said

    def default_for(self, *, signed_in: bool) -> Value:
        other = self.default_signed_in if signed_in else None
        return self.default if other is None else other

    def other_way(self, value: Value) -> Value:
        """The API's value as it is stored, and a stored one as the API has it."""
        return not value if self.turns_off else value

    def problem(self, value: Any) -> str | None:
        """What is wrong with a value, to follow the setting's name. None: nothing."""
        if self.kind is str:
            return None if value in self.one_of else f"must be one of: {', '.join(self.one_of)}."
        if self.kind is bool:
            return None if isinstance(value, bool) else "must be true or false."
        assert self.least is not None and self.most is not None  # noqa: S101, _is_of_one_kind
        if type(value) is int and self.least <= value <= self.most:
            return None
        return f"must be a whole number from {self.least:,} to {self.most:,}."

    def typed(self) -> tuple[Any, dict[str, Any]]:
        """Its type in a Pydantic model, and the limits for ``Field``."""
        if self.kind is int:
            # Strict, as ``problem`` is: else ``true`` would be the number 1.
            return int, {"ge": self.least, "le": self.most, "strict": True}
        return (Literal[self.one_of] if self.kind is str else bool), {}


class _Words(Described):
    label: str = Field(min_length=1)
    hint: str | None = None
    #: Added to ``hint`` in a sign-in scan: what more it means there. Never leave out
    #: a risk that only a sign-in brings.
    hint_signed_in: str | None = None


class SwitchControl(_Words):
    """A switch. On is what ``label`` says."""

    switch: str


class NumberControl(_Words):
    """A box for a whole number. Its limits are the setting's."""

    number: str


class Answer(_Words):
    #: Its name among the answers.
    value: str
    #: What choosing it stores, in the API's names. Every answer sets the same ones.
    sets: dict[str, Value]


class QuestionControl(_Words):
    """A question with one answer, for a choice that a switch cannot make."""

    answers: tuple[Answer, ...] = Field(min_length=2)


Control = SwitchControl | NumberControl | QuestionControl


def set_by(control: Control) -> set[str]:
    """The settings that a control changes."""
    if isinstance(control, SwitchControl):
        return {control.switch}
    if isinstance(control, NumberControl):
        return {control.number}
    return set(control.answers[0].sets)


class VisionModelPart(Described):
    """A part of the check that needs the vision model, which has a switch of its own."""

    #: Added to the first control's hint while the model is on: what the part costs.
    hint: str
    #: What the summary lists as left out while the check is on and the model is off.
    left_out: str


class NewScan(Described):
    """The check on New scan."""

    #: Under which heading: the page checks, or Local AI checks.
    group: Literal["checks", "local_ai"] = "checks"
    #: In the order they show. The first has the setting that turns the check on. The
    #: others show only while it is on.
    controls: tuple[Control, ...] = Field(min_length=1)
    vision_model: VisionModelPart | None = None
    #: Off in a quick retry, which only shows whether a site can be scanned at all.
    in_quick_retry: bool = True


class HasSettings(BaseModel):
    """What a check's ``check.json`` says of its settings, and that it is whole."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: By its name in the API. The first one turns the check on or off. The others
    #: count only while it is on.
    settings: dict[str, CheckSetting] = Field(min_length=1)
    new_scan: NewScan

    @model_validator(mode="before")
    @classmethod
    def _named(cls, data: Any) -> Any:
        if not isinstance(data, Mapping) or not isinstance(data.get("settings"), Mapping):
            return data
        settings = {
            field: {**said, "field": field} if isinstance(said, Mapping) else said
            for field, said in data["settings"].items()
        }
        return {**data, "settings": settings}

    @model_validator(mode="after")
    def _is_whole(self) -> Self:
        if self.turns_on.kind is not bool:
            raise ValueError("the first setting turns the check on, so it is on or off")
        asked: list[str] = []
        for control in self.new_scan.controls:
            fields = set_by(control)
            if unknown := fields - set(self.settings):
                raise ValueError(f"{control.label}: no setting {sorted(unknown)}")
            asked += fields
            self._can_set(control)
        # One control for one job: two would each change what the other shows.
        if sorted(asked) != sorted(self.settings):
            raise ValueError("each setting needs one control, and only one")
        if self.turns_on.field not in set_by(self.new_scan.controls[0]):
            raise ValueError("the first control must be the one that turns the check on")
        return self

    def _can_set(self, control: Control) -> None:
        if isinstance(control, QuestionControl):
            self._can_answer(control)
            return
        [field] = set_by(control)
        wanted = bool if isinstance(control, SwitchControl) else int
        if self.settings[field].kind is not wanted:
            raise ValueError(f"{control.label}: the wrong control for {field}")

    def _can_answer(self, question: QuestionControl) -> None:
        fields = set_by(question)
        answers = question.answers
        for answer in answers:
            if set(answer.sets) != fields:
                raise ValueError(f"{answer.label}: every answer must set the same settings")
            for field, value in answer.sets.items():
                if problem := self.settings[field].problem(value):
                    raise ValueError(f"{answer.label}: {field} {problem}")
        names = {answer.value for answer in answers}
        meanings = {tuple(answer.sets[field] for field in sorted(fields)) for answer in answers}
        if len(names) < len(answers) or len(meanings) < len(answers):
            raise ValueError(f"{question.label}: two answers are the same")
        for signed_in in (False, True):
            start = {name: self.settings[name].default_for(signed_in=signed_in) for name in fields}
            if start not in [answer.sets for answer in answers]:
                raise ValueError(f"{question.label}: no answer is the default")

    @property
    def turns_on(self) -> CheckSetting:
        return next(iter(self.settings.values()))

    @property
    def others(self) -> list[CheckSetting]:
        return list(self.settings.values())[1:]

    def to_store(self, form: Mapping[str, Any]) -> dict[str, Any]:
        """A scan's stored settings, from the choices made for it (New scan's fields)."""
        return {setting.stored: setting.other_way(value) for setting, value in self._settled(form)}

    def to_form(self, stored: Mapping[str, Any]) -> dict[str, Any]:
        """New scan's fields, from a report's stored settings. What this version does not
        understand counts as not said."""
        said: dict[str, Any] = {}
        for name, setting in self.settings.items():
            value = stored.get(setting.stored)
            if value is not None and setting.problem(value) is None:
                said[name] = setting.other_way(value)
        return {setting.field: value for setting, value in self._settled(said)}

    def _settled(self, given: Mapping[str, Any]) -> list[tuple[CheckSetting, Value]]:
        """Each setting with the value that counts, in the API's way."""
        settled: list[tuple[CheckSetting, Value]] = []
        on = True
        for setting in self.settings.values():
            value = given.get(setting.field)
            if value is None:
                value = setting.silent
            elif setting.kind is bool:
                value = bool(value)
            if setting is self.turns_on:
                on = bool(setting.other_way(value))
            elif not on:
                value = setting.default
            settled.append((setting, value))
        return settled
