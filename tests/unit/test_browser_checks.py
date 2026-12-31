"""Every browser check is the same in every place that must know it.

A check is a folder in ``audit.analyzer``: ``check.py`` runs it, ``check.json``
and ``report.yaml`` say everything else, and the other places read those. A place
that was forgotten failed without a word: the form error check was once missing
from the audit report, and a check left out of the command could not be turned off
there.
"""

from __future__ import annotations

import dataclasses
import importlib
import json
import re
from pathlib import Path
from typing import Any, ClassVar, Self

import pytest
from pydantic import ValidationError

import audit
from audit import browser_checks, check_log
from audit.actions.catalogue import ScanChoices, SignInOpen
from audit.analyzer import page_checks
from audit.analyzer.browser_check import PAGES, BrowserCheck, CheckResult, Setup, Visit
from audit.analyzer.browser_check_finding import ProbeResult
from audit.analyzer.focus.probe import MAX_FOCUSABLE
from audit.check_settings import CheckSetting
from audit.crawler.orchestrator import CrawlConfig, config_json_for_scan
from audit.scan_defaults import SCAN_DEFAULTS, SIGN_IN_DEFAULTS
from audit.web import server
from audit.web.scan_settings import ScanFormSettings

SRC = Path(audit.__file__).resolve().parent
ANALYZER = SRC / "analyzer"
FRONTEND = SRC / "web/frontend/src"

EVERY = browser_checks.every()


def _keys(order: page_checks.Order) -> list[str]:
    return [check.key for check in order]


def test_every_check_folder_is_listed_and_has_its_three_files() -> None:
    for name in ("check.py", "check.json", "report.yaml"):
        folders = {path.parent.name for path in ANALYZER.glob(f"*/{name}")}
        assert folders == set(browser_checks.KEYS), name


def test_every_check_runs_on_the_page_and_in_a_page_state() -> None:
    assert sorted(_keys(page_checks.CHECKS)) == sorted(browser_checks.KEYS)
    states = _keys(page_checks.WHILE_OPEN) + _keys(page_checks.OPENED_AGAIN)
    assert sorted(states) == sorted(browser_checks.KEYS)
    for check in page_checks.CHECKS:
        assert check.__module__ == f"audit.analyzer.{check.key}.check"


@pytest.mark.parametrize("setting", browser_checks.every_setting(), ids=lambda s: s.field)
def test_every_setting_can_be_chosen_everywhere(setting: CheckSetting) -> None:
    assert setting.stored in {field.name for field in dataclasses.fields(CrawlConfig)}
    assert setting.stored in json.loads(
        config_json_for_scan(CrawlConfig(seed_url="https://x.test/"))
    )
    assert setting.field in ScanFormSettings.model_fields
    request = server.LocalLoginScanRequest.model_fields[setting.field]
    assert request.default == SIGN_IN_DEFAULTS[setting.field]
    assert SCAN_DEFAULTS[setting.field] == setting.default
    for choices in (ScanChoices, SignInOpen):
        assert choices.model_fields[setting.in_command].serialization_alias == setting.field


def test_a_checks_settings_take_no_name_that_is_used() -> None:
    """A field of a class hides its base's in silence, and the checks' are the base."""
    settings = browser_checks.every_setting()
    for names, own in (
        ([s.stored for s in settings], CrawlConfig.__annotations__),
        ([s.field for s in settings], ScanFormSettings.__annotations__),
        ([s.field for s in settings], server.LocalLoginScanRequest.__annotations__),
        ([s.in_command for s in settings], ScanChoices.__annotations__),
        ([s.in_command for s in settings], ScanChoices.__mro__[2].__annotations__),
    ):
        assert len(set(names)) == len(names)
        assert not set(names) & set(own)


def test_the_app_has_every_check_in_the_same_order() -> None:
    source = (FRONTEND / "lib/browserChecks.ts").read_text("utf-8")
    match = re.search(r"const CHECKS = \{([^}]+)\}", source)
    assert match
    assert tuple(re.findall(r"\w+", match[1])) == browser_checks.KEYS


def test_what_was_checked_has_a_place_for_every_check() -> None:
    assert set(browser_checks.KEYS) <= set(server._CHECKED_ORDER)


@pytest.mark.parametrize("key", browser_checks.KEYS)
def test_a_checks_words_are_about_rules_it_has(key: str) -> None:
    base = vars(importlib.import_module(f"audit.analyzer.{key}.base"))
    rules = {value for name, value in base.items() if name.startswith("RULE_")}
    assert set(browser_checks.words(key).rules) <= rules


def test_an_older_record_needs_words() -> None:
    words = browser_checks.words("focus").model_dump()
    words["rules"] = {"focus-not-obscured": {"measured_when_it_says": "Measured:"}}
    with pytest.raises(ValidationError, match="older_record is missing"):
        browser_checks.CheckWords.model_validate(words)


def test_the_focus_checks_limit_is_the_one_it_has() -> None:
    assert f"up to {MAX_FOCUSABLE} controls" in browser_checks.words("focus").checked.limit


@pytest.mark.parametrize("key", [key for key, check in EVERY.items() if check.code_kept])
def test_the_length_of_code_kept_is_the_one_the_check_cuts_at(key: str) -> None:
    """The page inspector finds an element by as much of its code as the check kept."""
    probe = (ANALYZER / key / "probe.py").read_text("utf-8")
    cuts = re.findall(r"outerHTML(?: \|\| '')?\)?\.slice\(0, (\d+)\)", probe)
    assert {int(cut) for cut in cuts} == {EVERY[key].code_kept}


def test_the_packaged_app_takes_every_checks_files() -> None:
    spec = (SRC.parents[1] / "desktop/backend.spec").read_text("utf-8")
    assert 'for name in ("check.json", "report.yaml")' in spec


class _Page:
    url = "https://x.test/account"


class _Fails(BrowserCheck):
    key: ClassVar[str] = "keyboard"

    @classmethod
    def build(cls, setup: Setup) -> Self:
        return cls()

    async def run(self, page: Any, visit: Visit) -> CheckResult:
        raise RuntimeError("the page says: secret")


class _Works(_Fails):
    key: ClassVar[str] = "focus"

    async def run(self, page: Any, visit: Visit) -> CheckResult:
        return CheckResult(answered=(PAGES,))


@pytest.mark.parametrize("private", [False, True])
async def test_a_check_that_fails_costs_the_page_only_that_check(
    monkeypatch: pytest.MonkeyPatch, private: bool
) -> None:
    logged: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(check_log, "not_run", lambda key, **said: logged.append((key, said)))
    on_page = page_checks.ChecksOnPage(page_checks.by_key(_Fails(), _Works()), private=private)

    for check in on_page.checks.values():
        await on_page.run(_Page(), check)  # type: ignore[arg-type]

    assert set(on_page.results) == {"focus"}
    [(key, said)] = logged
    assert key == "keyboard"
    # A sign-in scan's log says nothing the page wrote, and not which page it was.
    assert (said["url"] is None) is private
    assert ("secret" in said["reason"]) is not private


def test_a_check_that_ended_early_keeps_what_it_found_and_does_not_count_the_page() -> None:
    result = CheckResult.of(ProbeResult(["a problem"], checked=False))
    assert [found.occurrence for found in result.found] == ["a problem"]
    assert result.answered == ()
    assert CheckResult.of(ProbeResult([])).answered == (PAGES,)


def test_a_mark_for_the_counts_is_one_that_a_new_scan_stores() -> None:
    stored = json.loads(config_json_for_scan(CrawlConfig(seed_url="https://x.test/")))
    marks = {info.counted_tries_until for info in EVERY.values()} - {None}
    assert marks and marks <= set(stored)
