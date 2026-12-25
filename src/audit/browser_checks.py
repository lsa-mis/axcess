"""What the rest of Axcess must know about each browser check, without running it.

A browser check is a folder in ``audit.analyzer``. How it runs is Python there
(``check.py``, in the form of ``audit.analyzer.browser_check``). What it is called
and which setting turns it on is data beside that, in ``check.json``, which this
module reads and so does the interface (``web/frontend/src/lib/browserChecks.ts``).

So nothing here loads Playwright or a check's code. The lists of checks elsewhere
(the settings, Compare reports, What was checked) are made from this one.
"""

from __future__ import annotations

import json
from functools import cache
from importlib import resources
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict

#: Each check's key: its folder, its stored ``pipeline``, its name in the log. In the
#: order that lists and reports show them. The order they run in is
#: ``audit.analyzer.page_checks``'s.
KEYS: tuple[str, ...] = ("keyboard", "responsive", "focus", "visual", "forms", "markup")


class CheckInfo(BaseModel):
    """One check's ``check.json``. A new check needs only the first three."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Its interface name.
    label: str
    #: Its on/off setting: ``CrawlConfig``'s field, stored with each report.
    setting: str
    #: The New scan field that turns it off.
    form_field: str
    #: It runs only when the scan asks for it.
    off_unless_chosen: bool = False
    #: Its page count includes pages where a time limit or an error ended it early, so
    #: a full count does not show that a problem is gone.
    counts_tries: bool = False
    #: Reports exist from before its setting was stored, and those may have run it. For
    #: the others, a report without the setting never did.
    older_than_its_setting: bool = False
    #: The stored setting that says a report kept the check's counts. Without it the
    #: count is zero or leaves pages out, and says nothing. None: always kept.
    counted_since: str | None = None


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


class CheckWords(BaseModel):
    """One check's ``report.yaml``: every word a report shows for it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    checked: CheckedRow


@cache
def words(key: str) -> CheckWords:
    text = resources.files("audit.analyzer").joinpath(key, "report.yaml").read_text("utf-8")
    return CheckWords.model_validate(yaml.safe_load(text))
