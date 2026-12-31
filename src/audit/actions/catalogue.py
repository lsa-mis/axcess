"""Every action of the ``axcess`` command and the MCP server, described once.

An :class:`Action` names the server route it calls exactly as the server
declares it, so a test can compare the two lists (plan, step 5). Its input is a
Pydantic model: a field without a default becomes a plain argument of the
command, one with a default becomes an option, and the model's JSON schema is
the MCP tool's. Words follow ``docs/plain-language.md``: what the server calls
a scan's row is a "report" here, and a finding is an "occurrence" or an
"image".

The choices a person types are the interface's own words ("not-a-problem"),
turned into the stored values (``false_positive``) by each input's ``wire``.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, ClassVar, Generic, Literal, Self, TypeVar
from urllib.parse import quote, urlencode

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, create_model, model_validator

from audit import browser_checks
from audit.actions import plain
from audit.actions.web_address import with_scheme
from audit.db.schema import MAX_STATUS_CHANGES
from audit.element_words import MAX_TITLE_LENGTH
from audit.labels import (
    AI_ISOLATION_REASON_LABEL,
    AI_RUNTIME_START_LABEL,
    AI_TIER_DESCRIPTION,
    ALT_VERDICT_LABEL,
    CHANGE_LABEL,
    DOCUMENT_CHECK_NAME,
    DOCUMENT_CHECK_WHY,
    DOCUMENT_RESULT_LABEL,
    EXPERT_REVIEW_LABEL,
    EXPORT_FORMAT_LABEL,
    MANUAL_RESULT_LABEL,
    REVIEW_LANE_LABELS,
    STATUS_LABEL,
    SUGGESTION_ERROR_LABEL,
    document_reason,
)
from audit.scan_defaults import SCAN_DEFAULTS, SIGN_IN_DEFAULTS
from audit.wcag_version import DEFAULT_WCAG_VERSION, WcagVersion

_PATH_FIELD = re.compile(r"\{(\w+)(?::\w+)?\}")


class RefusedError(Exception):
    """The server answered, but the answer says the action was not done."""


class NotThereError(RefusedError):
    """What was asked for is not in the server's answer."""


class ActionInput(BaseModel):
    """What an action is given. Unknown names are an error, not ignored."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    def wire(self) -> dict[str, Any]:
        """The server's own names and values; what was left out is not sent."""
        return self.model_dump(by_alias=True, exclude_none=True)


Given = TypeVar("Given", bound=ActionInput)


def _as_answered(_given: Any, answer: Any) -> Any:
    return answer


@dataclass(frozen=True)
class Action(Generic[Given]):
    #: The words after ``axcess``: "report list". The MCP tool is ``report_list``.
    name: str
    #: One line, a full sentence.
    summary: str
    input: type[Given]
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    #: The route as the server declares it.
    path: str
    #: The result as lines for a person.
    lines: Callable[[Given, Any], Iterable[str]]
    #: Turns the server's answer into the result: adds in-app addresses, keeps
    #: a list to its limit, or raises :class:`RefusedError`.
    result: Callable[[Given, Any], Any] = _as_answered
    #: The fields of the result whose text comes from scanned pages. A page can
    #: hold text written to steer an agent, so each result names them as data.
    page_text: tuple[str, ...] = ()
    #: What is said when the server does not find it.
    missing: str = "This Axcess does not have this action. It may be an older version."
    #: The question to ask first, for an action the app asks about too. Only
    #: the command asks: an MCP client asks before each tool call itself.
    confirm: Callable[[Given], str] | None = None
    #: It ends or removes something for good. An MCP client is told.
    for_good: bool = False
    #: The server answers with a file, which is saved on this computer. The
    #: result is :class:`audit.actions.client.SavedFile`. Where it goes is not an
    #: input: a person at a terminal chooses (``--to``), an agent does not
    #: (``audit.actions.files``).
    saves_file: bool = False
    #: The server answers with a picture: the name of its file, without the
    #: ending, and what it shows. A person at a terminal gets the file
    #: (``--to``), an agent sees the picture in the answer.
    picture: Callable[[Given], tuple[str, str]] | None = None
    #: It sends a file from this computer. Only a person at a terminal may name
    #: one, so it is not an agent's tool (the developer, 2026-12-08).
    sends_file: bool = False
    #: It visits a website, so it reaches beyond this computer.
    visits_site: bool = False
    #: It loads an AI model before it answers, which can take minutes.
    slow: bool = False
    #: A route to read first, and how its answer completes the input. Not read
    #: when its address needs an input that was left out.
    fill: tuple[str, Callable[[Given, Any], Given]] | None = None
    #: It can do without that route. An Axcess older than this command
    #: (``--server``) may not have it, and the result then leaves out what it gives.
    fill_may_be_missing: bool = False

    def as_data(self, result: Any) -> dict[str, Any]:
        """The result for a program: ``--json`` and the MCP tool's answer.

        What comes from scanned pages is named first, before the text itself.
        """
        if not self.page_text:
            return {"result": result}
        marked = {"notice": plain.PAGE_TEXT_NOTICE, "fields": list(self.page_text)}
        return {"untrusted": marked, "result": result}

    def fill_path(self, given: Given) -> str | None:
        if self.fill is None:
            return None
        # Also those that ``wire`` leaves out, such as the limit.
        inputs = {
            field.serialization_alias or name: getattr(given, name)
            for name, field in type(given).model_fields.items()
        }
        if any(inputs[name] is None for name in _PATH_FIELD.findall(self.fill[0])):
            return None
        return _PATH_FIELD.sub(lambda m: quote(str(inputs[m.group(1)]), safe=""), self.fill[0])

    def request(self, given: Given) -> tuple[str, dict[str, Any]]:
        """The route's address, and what is left for its query or body."""
        rest = given.wire()
        path = _PATH_FIELD.sub(lambda m: quote(str(rest.pop(m.group(1))), safe=""), self.path)
        return path, rest


# --------------------------------------------------------------------------
# In-app addresses, as ``axcess open`` takes them.
# --------------------------------------------------------------------------


def report_address(scan_id: int) -> str:
    return f"/scans/{scan_id}"


def comparison_address(scan_id: int, earlier: int | None) -> str:
    chosen = f"?compare_to={earlier}" if earlier else ""
    return f"{report_address(scan_id)}/compare/changes{chosen}"


def issue_address(scan_id: int, issue_key: str) -> str:
    return f"/scans/{scan_id}/issues/{quote(issue_key, safe='')}"


def page_address(scan_id: int, page_id: int) -> str:
    return f"/scans/{scan_id}/pages/{page_id}"


def document_address(scan_id: int, file_id: int) -> str:
    return f"/scans/{scan_id}/documents/{file_id}"


def inspector_address(scan_id: int, page_id: int, state: str | None = None) -> str:
    """The page inspector: the page, or one of its page states."""
    chosen = f"?state={quote(state, safe='')}" if state else ""
    return f"{page_address(scan_id, page_id)}/inspect{chosen}"


def problem_address(scan_id: int, issue_key: str, problem: dict[str, Any]) -> str:
    """The page inspector, open on the element of a confirmed problem, with its review."""
    (occurrence, *_) = problem["a11y_finding_ids"] or problem["page_image_ids"]
    chosen = urlencode({"issue": issue_key, "occurrence": occurrence})
    return f"{inspector_address(scan_id, problem['page_id'])}?{chosen}"


def occurrence_address(scan_id: int, page_id: int, occurrence: int) -> str:
    """The occurrence itself, on its page's screen."""
    return f"{page_address(scan_id, page_id)}#finding-{occurrence}"


def _with_address(item: dict[str, Any], address: str) -> dict[str, Any]:
    return {**item, "app_address": address}


# --------------------------------------------------------------------------
# Inputs.
# --------------------------------------------------------------------------

ReportNumber = Field(serialization_alias="scan_id", ge=1, description="The report's number.")
#: Applied here, not by the server, so these two are never sent.
Limit = Field(default=50, ge=1, le=500, exclude=True, description="The most to show.")
Offset = Field(default=0, ge=0, exclude=True, description="How many to pass over first.")

StatusWord = Literal["new", "reviewing", "in-progress", "fixed", "accepted-risk", "not-a-problem"]
HowSureWord = Literal["mostly-sure", "measured", "not-sure", "for-information"]
ManualResultWord = Literal["not-started", "pass", "fail", "not-tested", "needs-follow-up"]
ExpertReviewWord = Literal["draft", "in-progress", "complete"]
#: The answers to "Is this a real problem?" (``REVIEW_DECISION_LABEL``), and none.
DecisionWord = Literal["problem", "repeat", "not-a-problem", "not-checked"]
PageSortWord = Literal["load-problems", "address", "occurrences", "images", "page-states"]
ImageGroupWord = Literal["with-text", "without-alt-text", "with-alt-text"]
AltTextWord = Literal[
    "needs-alt-text", "needs-better-alt-text", "needs-a-person-to-check", "good-alt-text"
]
CheckedByWord = Literal["checks", "partly-checks", "ai-hints", "you-check"]
KindWord = Literal["occurrence", "image-on-page"]
RatingWord = Literal["helpful", "not-helpful", "none"]
#: The sizes offered (``audit.ai.catalog``).
AiSizeWord = Literal["small", "standard", "large"]
OnOffWord = Literal["on", "off"]
DocumentResultWord = Literal["mostly-sure", "not-sure", "could-not-check"]
ChangeWord = Literal["new", "still-found", "no-longer-found"]
FileWord = Literal[
    "lsa-report",
    "its-review",
    "written-report",
    "fix-brief",
    "occurrence-list",
    "all-data",
    "jira",
]


def word(label: str) -> str:
    """A label as it is typed: "Not a problem" is ``not-a-problem``."""
    return label.lower().replace(" ", "-")


STATUS_BY_WORD = {word(label): stored for stored, label in STATUS_LABEL.items()}
HOW_SURE_BY_WORD = {word(label): stored for stored, label in REVIEW_LANE_LABELS.items()}
MANUAL_RESULT_BY_WORD = {word(label): stored for stored, label in MANUAL_RESULT_LABEL.items()}
EXPERT_REVIEW_BY_WORD = {word(label): stored for stored, label in EXPERT_REVIEW_LABEL.items()}
DECISION_BY_WORD: dict[DecisionWord, str | None] = {
    "problem": "report",
    "repeat": "repeat",
    "not-a-problem": "not_a_problem",
    "not-checked": None,
}
IMAGE_GROUP_BY_WORD: dict[ImageGroupWord, str] = {
    "with-text": "with_text",
    "without-alt-text": "missing_alt",
    "with-alt-text": "with_alt",
}
ALT_TEXT_BY_WORD = {word(label): stored for stored, label in ALT_VERDICT_LABEL.items()}
METHOD_BY_WORD: dict[CheckedByWord, str] = {
    "checks": "automated",
    "partly-checks": "partial",
    "ai-hints": "ai-assisted",
    "you-check": "manual",
}
KIND_BY_WORD: dict[KindWord, str] = {"occurrence": "a11y", "image-on-page": "image"}
RATING_BY_WORD: dict[RatingWord, str | None] = {
    "helpful": "helpful",
    "not-helpful": "not_helpful",
    "none": None,
}
DOCUMENT_RESULT_BY_WORD = {word(label): stored for stored, label in DOCUMENT_RESULT_LABEL.items()}
#: The list's columns, each the way round that puts what to look at first.
PAGE_SORT_BY_WORD: dict[PageSortWord, str] = {
    "load-problems": "load_desc",
    "address": "url_asc",
    "occurrences": "occurrences_desc",
    "images": "images_desc",
    "page-states": "states_desc",
}
WORD_BY_CHANGE = {stored: word(label) for stored, label in CHANGE_LABEL.items()}

#: The files a report can be saved as, by the word typed for each: the two the
#: app's Export panel offers, in its order, and the others the server makes. The
#: panel offered those too until 2026-12-21. They left it because they hold
#: results no person has checked (``audit.web.export_options``), and stay here
#: for a script and an AI agent, which can read every result anyway.
FILE_BY_WORD: dict[FileWord, str] = {
    "lsa-report": "xlsx",
    "its-review": "its",
    "written-report": "audit",
    "fix-brief": "brief",
    "occurrence-list": "csv",
    "all-data": "json",
    "jira": "jira",
}
_WORD_BY_FILE = {stored: typed for typed, stored in FILE_BY_WORD.items()}


class ReportList(ActionInput):
    limit: int = Limit


class SiteList(ActionInput):
    limit: int = Limit


class OneReport(ActionInput):
    report: int = ReportNumber


class ContinueScan(ActionInput):
    report: int = ReportNumber
    pages: bool = Field(
        default=True,
        serialization_alias="visit_pages",
        description="Visit the pages the report found and did not visit, "
        "and finish those the scan stopped in the middle of.",
    )
    documents: bool = Field(
        default=True,
        serialization_alias="check_documents",
        description="Check the documents the report did not get to.",
    )
    # The limits for this run, under New scan's names; the server checks
    # them, as for ``scan start``. Left out: the report's own.
    max_pages: int | None = Field(
        default=None,
        description="Stop after this run adds this many pages. Default: the report's own, "
        "raised to the number of pages waiting.",
    )
    every_page: bool = Field(
        default=False,
        serialization_alias="all_pages",
        description="No page limit for this run.",
    )
    max_depth: int | None = Field(
        default=None,
        description="How many clicks from the start page to follow. A deeper one adds the pages "
        "the report found beyond its link depth. Default: the report's own.",
    )
    max_documents: int | None = Field(
        default=None,
        description="Stop after this run downloads this many documents. Default: the report's own.",
    )
    every_document: bool = Field(
        default=False,
        serialization_alias="all_documents",
        description="No document limit for this run.",
    )
    google_sign_in: bool = Field(
        default=False,
        description="Sign in to Google first, to check the Google files that need a sign-in. A "
        "person signs in, in a window on this computer, and the run starts once they have said "
        "that they are signed in.",
    )
    browser_window: Literal["hidden", "shown", "minimized"] | None = Field(
        default=None,
        description="Where the browser that loads the pages is for this run: hidden, shown, or "
        "minimized. With a shown or minimized window, the scan waits at a bot check for a person "
        "to pass it in that window. Default: the report's own.",
    )

    @model_validator(mode="after")
    def _no_two_answers(self) -> Self:
        if self.every_page and self.max_pages is not None:
            raise ValueError("Choose a page limit or every page, not both.")
        if self.every_document and self.max_documents is not None:
            raise ValueError("Choose a document limit or every document, not both.")
        if self.google_sign_in and not self.documents:
            raise ValueError("The Google sign-in is for documents: leave out --no-documents.")
        if self.browser_window is not None and not self.pages:
            raise ValueError("The browser window is for pages: leave out --no-pages.")
        return self

    def wire(self) -> dict[str, Any]:
        # Only what the person changed: the server's defaults are these
        # fields' defaults, and a report that needs its sign-in again gets
        # nothing else beside it.
        return self.model_dump(by_alias=True, exclude_none=True, exclude_defaults=True)


class ReportCompare(ActionInput):
    report: int = ReportNumber
    earlier: int | None = Field(
        default=None,
        serialization_alias="compare_to",
        ge=1,
        description="The number of an earlier report of the same site. Left out: the one before.",
    )
    change: ChangeWord | None = Field(
        default=None, exclude=True, description="Only issue types with this change."
    )
    limit: int = Limit

    def wire(self) -> dict[str, Any]:
        # Every issue type at once (``comparison.MAX_PAGE_SIZE``), as the app
        # asks for them: ``change`` is chosen from them here.
        return {**super().wire(), "page_size": 500}


Redact = Field(
    default=False,
    description="Replace likely private details, such as email addresses and text typed in "
    "forms, with “[redacted]”. Best effort: it can miss some.",
)


class ReportFiles(ActionInput):
    report: int = ReportNumber
    redact: bool = Redact


class ReportExport(ActionInput):
    report: int = ReportNumber
    file: FileWord = Field(
        serialization_alias="fmt",
        description=(
            "The file to save. lsa-report: Excel, the University of Michigan College of LSA's "
            "audit report form, one row for each issue type, with how to fix it. its-review: "
            "Excel, the University of Michigan ITS Accessibility Team's form. Both have only the "
            "problems a person confirmed. The files below also have results no person has "
            "checked. written-report: "
            "Markdown, the whole report as text. fix-brief: Markdown, open issue types with where "
            "and how to fix them, for a coding agent; not the whole report, and always redacted. "
            "occurrence-list: CSV, one row for each occurrence. all-data: JSON, every detail the "
            "scan saved. jira: CSV to import in Jira, only what is still open."
        ),
    )
    redact: bool = Redact

    def wire(self) -> dict[str, Any]:
        # The app's downloads accept a draft too. The result says when it is one.
        return {**super().wire(), "fmt": FILE_BY_WORD[self.file], "draft": "acknowledged"}


class ScanStatus(ActionInput):
    report: int | None = Field(
        default=None,
        serialization_alias="scan_id",
        ge=1,
        description="The report's number. Left out: the scan that is running, or the newest one.",
    )


class WaitingScan(ActionInput):
    waiting: int = Field(
        serialization_alias="waiting_id",
        ge=1,
        description="The waiting scan's number, from the list of scans waiting. It is not a "
        "report number: a waiting scan gets its report when it starts.",
    )


class IssueList(ActionInput):
    report: int = ReportNumber
    search: str | None = Field(
        default=None,
        serialization_alias="q",
        description="Only issue types with these words in the title or in the WCAG criterion's "
        "name, or with this criterion number: 1.4.3.",
    )
    status: StatusWord | None = Field(
        default=None, description="Only issue types with an occurrence that has this status."
    )
    how_sure: HowSureWord | None = Field(
        default=None,
        serialization_alias="review_lane",
        description="Only issue types with this “How sure” value.",
    )
    limit: int = Limit

    def wire(self) -> dict[str, Any]:
        sent = super().wire()
        if self.status:
            sent["status"] = STATUS_BY_WORD[self.status]
        if self.how_sure:
            sent["review_lane"] = HOW_SURE_BY_WORD[self.how_sure]
        return sent


class IssueShow(ActionInput):
    report: int = ReportNumber
    issue: str = Field(
        serialization_alias="issue_key",
        min_length=1,
        description="The issue type's key (issue_key), from the list: axe:color-contrast.",
    )
    limit: int = Limit
    offset: int = Offset
    #: Its confirmed problems, which its details do not have (``_with_confirmed``).
    _confirmed: dict[str, Any] = PrivateAttr(default_factory=dict)


class OccurrenceList(ActionInput):
    report: int = ReportNumber
    criterion: str | None = Field(
        default=None,
        serialization_alias="wcag_sc",
        description=(
            "The WCAG criterion, such as 1.4.3. Left out: Best practice occurrences, "
            "which have no criterion."
        ),
    )
    status: StatusWord | None = Field(
        default=None, description="Only occurrences with this status."
    )
    limit: int = Field(default=50, ge=1, le=500, description="The most to show.")
    offset: int = Field(default=0, ge=0, description="How many to pass over first.")

    def wire(self) -> dict[str, Any]:
        sent = super().wire()
        if self.status:
            sent["status"] = STATUS_BY_WORD[self.status]
        return sent


NewStatus = Field(description="The new status.")
Reason = Field(
    default=None,
    serialization_alias="rationale",
    max_length=2000,
    description=(
        "Why. Needed for in-progress, fixed, accepted-risk and not-a-problem. "
        "Kept in the report's history."
    ),
)


class OccurrenceSetStatus(ActionInput):
    occurrence: int = Field(
        serialization_alias="finding_id",
        ge=1,
        description="The occurrence's number, from the list of occurrences.",
    )
    status: StatusWord = NewStatus
    reason: str | None = Reason

    def wire(self) -> dict[str, Any]:
        return {**super().wire(), "status": STATUS_BY_WORD[self.status]}


class OccurrenceSetStatusMany(ActionInput):
    status: StatusWord = NewStatus
    occurrences: list[int] = Field(
        serialization_alias="finding_ids",
        min_length=1,
        max_length=MAX_STATUS_CHANGES,
        description="The occurrences' numbers (occurrence_numbers), from an issue type.",
    )
    reason: str | None = Reason

    def wire(self) -> dict[str, Any]:
        return {**super().wire(), "status": STATUS_BY_WORD[self.status]}


ImageId = Field(
    serialization_alias="image_id",
    ge=1,
    description="The image's image_id, from the list of images. It is not the number that "
    "set-status takes.",
)


class NoInput(ActionInput):
    pass


class AiStatus(ActionInput):
    #: The setup, which the running service does not know (``_with_ai_setup``).
    _setup: dict[str, Any] = PrivateAttr(default_factory=dict)


class AiStart(ActionInput):
    def wire(self) -> dict[str, Any]:
        return {"confirm": True}


class AiTurn(ActionInput):
    state: OnOffWord = Field(
        description="Turning it off keeps the models, stops only Axcess's own AI service, and "
        "needs current AI work to be finished first."
    )

    def wire(self) -> dict[str, Any]:
        return {"enabled": self.state == "on"}


class AiGraphicsCardOnly(ActionInput):
    state: OnOffWord = Field(
        description="On: faster when the models fit in the graphics card's memory, and AI does "
        "not start when they do not. Off: what does not fit there uses the computer's memory."
    )

    def wire(self) -> dict[str, Any]:
        return {"gpu_only": self.state == "on"}


class AiDownload(ActionInput):
    size: AiSizeWord = Field(serialization_alias="tier", description="The size of the AI models.")


class AiAddMyModel(ActionInput):
    image_addon_for: str | None = Field(
        default=None,
        exclude=True,
        description="The file is an image add-on (mmproj), which lets a model look at images. The "
        "name or model_id of the model it is for, which was added before.",
    )
    _for_model: str | None = PrivateAttr(default=None)

    def wire(self) -> dict[str, Any]:
        if self._for_model is None:
            return {"kind": "model"}
        return {"kind": "image_addon", "for_model": self._for_model}


def _answer_setting(low: float, high: float, what: str) -> Any:
    """One of the model maker's settings. The ranges are the server's
    (``SAMPLING_RANGES``)."""
    return Field(
        default=None, exclude=True, ge=low, le=high, description=f"{what}, {low:g} to {high:g}."
    )


class AiUseMyModel(ActionInput):
    model: str = Field(
        min_length=1,
        description="The name or model_id of a model file that was added to Axcess before.",
    )
    temperature: float | None = _answer_setting(0, 2, "Randomness")
    top_p: float | None = _answer_setting(0, 1, "Word choice by share")
    top_k: int | None = _answer_setting(0, 1000, "Word choice by count")
    min_p: float | None = _answer_setting(0, 1, "Least likely word kept")
    presence_penalty: float | None = _answer_setting(
        -2, 2, "How much to avoid words it has used (presence penalty)"
    )
    repeat_penalty: float | None = _answer_setting(
        0, 2, "How much to avoid repeating itself (repeat penalty)"
    )
    #: The file that lets this model look at images, if one was added with it.
    _image_addon: str | None = PrivateAttr(default=None)

    def wire(self) -> dict[str, Any]:
        settings = {
            "temp": self.temperature,
            "top-p": self.top_p,
            "top-k": self.top_k,
            "min-p": self.min_p,
            "presence-penalty": self.presence_penalty,
            "repeat-penalty": self.repeat_penalty,
        }
        chosen = {name: value for name, value in settings.items() if value is not None}
        return {
            "model": self.model,
            "image_addon": self._image_addon,
            "sampling": chosen or None,
            "confirm": True,
        }


SuggestionNumber = Field(
    serialization_alias="suggestion_id",
    ge=1,
    description="The suggestion's number, from when it was asked for.",
)


class SuggestionFor(ActionInput):
    report: int = ReportNumber
    number: int = Field(
        serialization_alias="occurrence_id",
        ge=1,
        description="The number of the occurrence, or of the image on a page.",
    )
    kind: KindWord = Field(
        default="occurrence",
        serialization_alias="occurrence_kind",
        description="What the number is for: an occurrence, or an image on a page "
        "(image_on_page, from the page).",
    )

    def wire(self) -> dict[str, Any]:
        return {**super().wire(), "occurrence_kind": KIND_BY_WORD[self.kind]}


class OneSuggestion(ActionInput):
    report: int = ReportNumber
    suggestion: int = SuggestionNumber


class SuggestionRate(ActionInput):
    report: int = ReportNumber
    suggestion: int = SuggestionNumber
    rating: RatingWord = Field(
        serialization_alias="feedback",
        description="What the person says. none takes a rating back.",
    )

    def wire(self) -> dict[str, Any]:
        return {**super().wire(), "feedback": RATING_BY_WORD[self.rating]}


class ImageList(ActionInput):
    report: int = ReportNumber
    group: ImageGroupWord = Field(
        default="without-alt-text",
        description="Which images. An image with text in it can be in two groups.",
    )
    alt_text: AltTextWord | None = Field(
        default=None,
        serialization_alias="verdict",
        description="Only images with this result for their alt text.",
    )
    search: str | None = Field(
        default=None,
        serialization_alias="q",
        max_length=200,
        description="Only images with this in the address, the alt text or the text in the image.",
    )
    limit: int = Field(default=25, ge=1, le=50, description="The most to show.")
    offset: int = Field(default=0, ge=0, le=1_000_000, description="How many to pass over first.")

    def wire(self) -> dict[str, Any]:
        sent = {**super().wire(), "group": IMAGE_GROUP_BY_WORD[self.group]}
        if self.alt_text:
            sent["verdict"] = ALT_TEXT_BY_WORD[self.alt_text]
        return sent


class ImageShow(ActionInput):
    report: int = ReportNumber
    image_id: int = ImageId
    limit: int = Limit


class ImageCheckAlt(ActionInput):
    report: int = ReportNumber
    image_id: int = ImageId


class ImageCheckAllAlt(ActionInput):
    report: int = ReportNumber


class _StoredPicture(ActionInput):
    """A picture the server knows by its content hash, which is read first."""

    _content_hash: str = PrivateAttr(default="")
    #: What to know about how it was taken.
    _taken: str = PrivateAttr(default="")

    def wire(self) -> dict[str, Any]:
        return {"content_hash": self._content_hash}


class ImagePicture(_StoredPicture):
    report: int = ReportNumber
    image_id: int = ImageId


class ImageStatuses(ActionInput):
    report: int = ReportNumber
    status: StatusWord | None = Field(default=None, description="Only images with this status.")
    search: str | None = Field(
        default=None,
        serialization_alias="q",
        description="Only images with this in the address or in the text in the image.",
    )
    limit: int = Field(
        default=50, ge=1, le=500, serialization_alias="page_size", description="The most to show."
    )

    def wire(self) -> dict[str, Any]:
        sent = super().wire()
        if self.status:
            sent["status"] = STATUS_BY_WORD[self.status]
        return sent


ImageNumber = Field(
    serialization_alias="finding_id",
    ge=1,
    description="The image's number (image_numbers), from an image issue type.",
)


class ImageShowText(ActionInput):
    image: int = ImageNumber


class ImageSetStatusMany(ActionInput):
    status: StatusWord = NewStatus
    images: list[int] = Field(
        serialization_alias="finding_ids",
        min_length=1,
        max_length=MAX_STATUS_CHANGES,
        description="The images' numbers (image_numbers), from an image issue type.",
    )
    reason: str | None = Reason

    def wire(self) -> dict[str, Any]:
        return {**super().wire(), "status": STATUS_BY_WORD[self.status]}


class ImageSetStatus(ActionInput):
    image: int = ImageNumber
    status: StatusWord = NewStatus
    reason: str | None = Reason

    def wire(self) -> dict[str, Any]:
        return {**super().wire(), "status": STATUS_BY_WORD[self.status]}


PageNumber = Field(
    serialization_alias="page_id", ge=1, description="The page's number, from the list of pages."
)


class PageList(ActionInput):
    report: int = ReportNumber
    sort: PageSortWord = Field(
        default="load-problems",
        description="What comes first. load-problems: pages that did not load. The others: the "
        "address from A to Z, or the pages with the most.",
    )
    limit: int = Field(default=50, ge=1, le=200, description="The most to show.")
    offset: int = Field(default=0, ge=0, description="How many to pass over first.")

    def wire(self) -> dict[str, Any]:
        return {**super().wire(), "sort": PAGE_SORT_BY_WORD[self.sort]}


class PageShow(ActionInput):
    report: int = ReportNumber
    page: int = PageNumber
    limit: int = Limit


class OccurrenceScreenshot(_StoredPicture):
    report: int = ReportNumber
    page: int = PageNumber
    occurrence: int = Field(ge=1, description="The occurrence's number, from that page.")
    before: bool = Field(
        default=False,
        description="The form before its button was pressed. Only for the form error check.",
    )


class PageStates(ActionInput):
    report: int = ReportNumber
    page: int = PageNumber
    limit: int = Limit

    def wire(self) -> dict[str, Any]:
        # A page state that no page has: the answer still lists them all, and
        # the server never loads the page again, as it does for a page without
        # a saved copy.
        return {**super().wire(), "state": "-"}


class PageCode(ActionInput):
    report: int = ReportNumber
    page: int = PageNumber
    # No longest length: the key holds the page's address and the control's
    # locator, and the server takes it whole.
    state: str | None = Field(
        default=None,
        description="The key of a page state (state_key): the page after something was clicked. "
        "Left out: the page as it loaded.",
    )
    find: str | None = Field(
        default=None,
        exclude=True,
        min_length=1,
        max_length=2000,
        description="Begin just before the first place with this exact text, such as an "
        "occurrence's element code.",
    )
    start: int = Field(
        default=0, ge=0, exclude=True, description="How many characters to pass over first."
    )
    characters: int = Field(
        default=10_000, ge=1, le=40_000, exclude=True, description="The most to show."
    )


class PageReview(ActionInput):
    report: int = ReportNumber
    page: int = PageNumber
    decision: DecisionWord = Field(
        description="What a person answered after they looked. problem: a real problem, so the "
        "Excel files list it. repeat: a real problem, but the same as one already confirmed, such "
        "as a menu on another page. not-a-problem: it is fine; its status becomes Not a problem. "
        "not-checked: take an answer back. When a confirmed problem is taken back, or is not one, "
        "each of its repeats goes to another problem of its own kind, or back to not-checked.",
    )
    occurrence: list[int] | None = Field(
        default=None,
        serialization_alias="a11y_finding_ids",
        max_length=50,
        description="An occurrence's number. Can be given more than once.",
    )
    image_on_page: list[int] | None = Field(
        default=None,
        serialization_alias="page_image_ids",
        max_length=50,
        description="The number of an image's place on this page (image_on_page). Can be given "
        "more than once.",
    )
    notes: str | None = Field(
        default=None,
        max_length=2000,
        description="Issue notes, for the people who fix it. The Excel files show them with a "
        "confirmed problem. Left out: the notes stay as they are.",
    )
    repeat_of: int | None = Field(
        default=None,
        ge=1,
        description="With repeat: the number of the confirmed problem it is the same as, from "
        "this action's answer or from issue show. When that one has two numbers, either will do. "
        "The LSA audit report counts the repeats of each problem. Left out: a repeat of no "
        "problem in particular.",
    )
    title: str | None = Field(
        default=None,
        max_length=MAX_TITLE_LENGTH,
        description="With problem: what to call it in the LSA audit report. Empty: the element's "
        "own words. Left out: the title stays as it is.",
    )

    @model_validator(mode="after")
    def _something_to_review(self) -> PageReview:
        if not self.occurrence and not self.image_on_page:
            raise ValueError("Give at least one occurrence or image-on-page.")
        if self.repeat_of is not None and self.decision != "repeat":
            raise ValueError("Give repeat-of only with the decision repeat.")
        if self.title is not None and self.decision != "problem":
            raise ValueError("Give a title only with the decision problem.")
        return self

    def wire(self) -> dict[str, Any]:
        # Sent when it is nothing too: that takes a decision back.
        return {**super().wire(), "decision": DECISION_BY_WORD[self.decision]}


DocumentNumber = Field(
    serialization_alias="file_id",
    ge=1,
    description="The document's number, from the list of documents.",
)


class DocumentList(ActionInput):
    report: int = ReportNumber
    result: DocumentResultWord | None = Field(
        default=None,
        exclude=True,
        description="Only documents with this answer to “Accessibility problems?”.",
    )
    search: str | None = Field(
        default=None, exclude=True, description="Only documents with this in the name or address."
    )
    limit: int = Limit

    def wire(self) -> dict[str, Any]:
        # Every document at once (``linked_files_queries.MAX_LIMIT``), as the
        # app asks for them: they are chosen from here.
        return {**super().wire(), "limit": 5000}


class DocumentShow(ActionInput):
    report: int = ReportNumber
    document: int = DocumentNumber
    limit: int = Limit


class OneDocument(ActionInput):
    report: int = ReportNumber
    document: int = DocumentNumber


class DocumentOnPage(ActionInput):
    report: int = ReportNumber
    document: int = DocumentNumber
    page: int = PageNumber


class DocumentHiddenLinks(ActionInput):
    report: int = ReportNumber
    document: int = DocumentNumber
    pages: list[int] = Field(
        serialization_alias="page",
        min_length=1,
        max_length=50,
        description="The numbers of pages the document is on.",
    )


class ManualCheckList(ActionInput):
    report: int = ReportNumber
    result: ManualResultWord | None = Field(
        default=None, exclude=True, description="Only criteria with this result."
    )


_A_CRITERION = "The WCAG criterion's number, such as 1.4.3."


class ManualCheckShow(ActionInput):
    report: int = ReportNumber
    #: Chosen from the list here: the server has no route for one.
    criterion: str = Field(exclude=True, min_length=1, description=_A_CRITERION)


Criterion = Field(serialization_alias="criterion_sc", min_length=1, description=_A_CRITERION)


class ManualCheckSetResult(ActionInput):
    report: int = ReportNumber
    criterion: str = Criterion
    result: ManualResultWord = Field(
        serialization_alias="outcome",
        description="What a person found when they tested it. Never a guess from the scan's "
        "results.",
    )
    reason: str | None = Field(
        default=None,
        serialization_alias="rationale",
        max_length=12_000,
        description="What was tested and why it has this result. Needed for every result but "
        "not-started. Replaces the reason given before.",
    )

    def wire(self) -> dict[str, Any]:
        return {**super().wire(), "outcome": MANUAL_RESULT_BY_WORD[self.result]}


class ManualCheckAddNote(ActionInput):
    report: int = ReportNumber
    criterion: str = Criterion
    note: str = Field(
        min_length=1,
        max_length=12_000,
        description="What the person saw. It is kept: a note cannot be changed or removed.",
    )
    page: int | None = Field(
        default=None,
        serialization_alias="page_id",
        ge=1,
        description="The number of the report's page it is about (page_id).",
    )
    web_address: str | None = Field(
        default=None,
        serialization_alias="evidence_url",
        max_length=4096,
        description="The web address it is about, or where the evidence is.",
    )


def _review_text(setting: str, text: str, most: int = 12_000) -> Any:
    return Field(default=None, serialization_alias=setting, max_length=most, description=text)


class ExpertReviewUpdate(ActionInput):
    report: int = ReportNumber
    status: ExpertReviewWord | None = Field(
        default=None,
        description="How far the review is. complete: only when a person says they finished it. "
        "It needs a result for every manual check, and a reviewer, purpose, included scope, "
        "methods used and limitations.",
    )
    reviewer: str | None = _review_text("reviewer", "The person who does the review.", 256)
    purpose: str | None = _review_text("purpose", "Why the site is reviewed.", 4000)
    included_scope: str | None = _review_text("scope_included", "What the review covers.")
    excluded_scope: str | None = _review_text("scope_excluded", "What it does not cover.")
    sample: str | None = _review_text(
        "sample_description", "Which pages were tested, and how they were chosen."
    )
    methods_used: str | None = _review_text(
        "methods_note", "How it was tested: browsers, screen readers and other tools."
    )
    limitations: str | None = _review_text("limitations", "What could not be tested or is unsure.")
    standard: str | None = _review_text(
        "target_standard", "The standard it is reviewed against, such as WCAG 2.2.", 64
    )
    level: Literal["A", "AA", "AAA"] | None = Field(
        default=None, serialization_alias="target_level", description="The WCAG level."
    )

    @model_validator(mode="after")
    def _something_to_change(self) -> ExpertReviewUpdate:
        if not self.model_dump(exclude={"report"}, exclude_none=True):
            raise ValueError("Give at least one thing to change.")
        return self

    def wire(self) -> dict[str, Any]:
        sent = super().wire()
        if self.status:
            sent["status"] = EXPERT_REVIEW_BY_WORD[self.status]
        return sent


def _default(setting: str, defaults: Mapping[str, Any]) -> str:
    """The default, in words, for a choice's help: from the one set of them."""
    value = defaults[setting]
    if isinstance(value, bool):
        # A ``skip_*`` setting that is on means the check is off.
        return "On" if value != setting.startswith("skip_") else "Off"
    return f"{value:,}" if isinstance(value, int) else str(value)


def _choice(
    setting: str, text: str, defaults: Mapping[str, Any] = SCAN_DEFAULTS, **limits: Any
) -> Any:
    """An optional choice of New scan. Left out, the server's default applies."""
    return Field(
        default=None,
        serialization_alias=setting,
        description=f"{text} Default: {_default(setting, defaults)}.",
        **limits,
    )


_sign_in_choice = partial(_choice, defaults=SIGN_IN_DEFAULTS)


def _check_choices(base: type[ActionInput], *, signed_in: bool = False) -> type[ActionInput]:
    """``base`` with a choice for each setting of each browser check, in the check's own
    words (``audit.check_settings``). For a sign-in scan, those that differ there."""
    fields: dict[str, Any] = {}
    for setting in browser_checks.every_setting():
        words = setting.help
        if signed_in:
            if setting.default_signed_in is None and setting.help_signed_in is None:
                continue
            words = setting.help_signed_in or words
        kind, limits = setting.typed()
        defaults = SIGN_IN_DEFAULTS if signed_in else SCAN_DEFAULTS
        fields[setting.in_command] = (
            kind | None,
            _choice(setting.field, words, defaults, **limits),
        )
    return create_model("CheckChoices", __base__=base, **fields)


# A comment, not a docstring: a model's docstring is in its JSON schema, where an
# agent reads it.
#
# New scan's choices, under the same words, for both kinds of scan.
#
# The checks are named for what they do, so each can be turned on or off
# (``--keyboard-check``, ``--no-keyboard-check``); ``wire`` turns them into
# the server's ``skip_*`` settings.
#
# In three classes, because a class's own fields come after its base's: what is
# scanned, then the browser checks, then the rest, as the help lists them.
class _WhereAndHowDeep(ActionInput):
    settings_of: int | None = Field(
        default=None,
        serialization_alias="scan_id",
        ge=1,
        description="A report's number. Its settings are then used for everything you do not "
        "choose, instead of the defaults.",
    )
    max_pages: int | None = _choice("max_pages", "Stop after this many pages.")
    every_page: bool | None = _choice(
        "all_pages",
        "Scan every page it finds, with no page limit. A large site can take many hours "
        "and gigabytes of disk space.",
    )
    max_link_depth: int | None = _choice(
        "max_depth", "How many clicks from the start page to follow."
    )
    whole_site: bool | None = _choice(
        "whole_host", "Scan the whole website, not only the part under the address's path."
    )
    start_at: str | None = Field(
        default=None,
        serialization_alias="start_at",
        description="Only for an address with a wildcard that names no one site, such as "
        "bus*.umich.edu: the site to start at, such as business.umich.edu.",
    )
    subdomains: bool | None = _choice(
        "include_subdomain",
        "Follow links to subdomains: addresses under the start address's host. Starting at "
        "bus.umich.edu also scans rossweb.bus.umich.edu, but not lsa.umich.edu.",
    )
    ignore_robots: bool | None = _choice(
        "ignore_robots",
        "Visit pages the site's robots.txt asks scanners to skip. Only with permission to test.",
    )
    rule_check: Literal["axe", "alfa", "both"] | None = _choice(
        "scan_engine", "The rule check tool."
    )
    level: Literal["A", "AA", "AAA"] | None = _choice("axe_level", "The WCAG level to check.")
    wcag_version: Literal["2.1", "2.2"] | None = _choice("wcag_version", "The WCAG version.")
    click_through: bool | None = _choice(
        "skip_interaction",
        "Open menus, tabs and pop-up windows, and check what they show (Click-Through).",
    )
    let_buttons_send: bool | None = _choice(
        "let_buttons_send",
        "Let the buttons Click-Through presses send anything, to reach pages that open only that "
        "way. A press can start, change or delete things. Only on a site you own or a test site.",
    )


if TYPE_CHECKING:

    class _CheckChoices(_WhereAndHowDeep):
        """The browser checks' choices."""

else:
    _CheckChoices = _check_choices(_WhereAndHowDeep)


class ScanChoices(_CheckChoices):
    document_check: bool | None = _choice(
        "skip_documents",
        "Check the documents the pages link to: PDF, Word (.docx) and PowerPoint (.pptx) files, "
        "Google Docs and Google Slides. Other kinds are only listed. Downloads each one once, "
        "also from other sites, and keeps the result, not the file.",
    )
    google_sign_in: bool | None = _choice(
        "google_sign_in",
        "A person first signs in to Google, in a window on this computer, so that the document "
        "check can also open Google files that need it. It changes nothing in them. When the scan "
        "ends, Axcess signs out and deletes that browser's data.",
    )
    max_documents: int | None = _choice(
        "max_documents",
        "The most documents the document check downloads. Every document found is still listed.",
    )
    every_document: bool | None = _choice(
        "all_documents",
        "Download every document the pages link to, with no limit. A site with a large document "
        "library can take many hours.",
    )
    image_text_check: bool | None = _choice(
        "skip_ocr", "Read text inside images (OCR), and compare it with the alt text."
    )
    ai_image_check: bool | None = _choice(
        "skip_vlm",
        "Let a local AI model (vision model) sort the images with text by what the text is for. "
        "The image text check compares it with the alt text even without this. Slower.",
    )
    ai_review: bool | None = _choice(
        "skip_semantic",
        "Review the wording of links, headings and form labels with a local AI model, and look "
        "for a transcript near each audio player. A person must confirm each result.",
    )
    fast: bool | None = _choice(
        "static_only",
        "Fast scan: read page code without the browser. Most pages then miss the checks that "
        "need one, the rule check included.",
    )
    save_pages: bool | None = _choice(
        "skip_rendered_storage",
        "Keep a saved copy of each page. Without one, the page inspector cannot show an "
        "occurrence found after a click.",
    )
    show_browser: bool | None = _choice(
        "show_browser",
        "Show the scanning browser window. The scan then waits at a bot check for a person to "
        "pass it in that window. In a public scan, pages share cookies and stored data.",
    )
    minimize_browser: bool | None = _choice(
        "minimize_browser",
        "Open the scanning browser but keep its window minimized; turns on show_browser. The "
        "window comes up when a person has to pass a bot check. A "
        "sign-in scan then stays in the browser you signed in to.",
    )
    requests_per_second: float | None = _choice(
        "rps", "Page requests per second. Raise it only if the site owner agrees.", ge=0.1, le=50
    )
    workers: int | None = _choice("workers", "How many pages to work on at once.", ge=1, le=32)
    browser_name: str | None = _choice(
        "user_agent_choice",
        "The browser name (user agent) the site sees: chrome, axcess, or the exact text to send.",
    )
    search_for: list[str] | None = Field(
        default=None,
        max_length=6,
        description="Use the site's search to find more pages: the search box's label and the "
        "words to type, as Search=parking. Axcess types them and opens the results. Use harmless "
        "words, in a search that changes nothing. They are saved with the report. For an element "
        "locator (CSS selector) in place of a label, here and in the choices below, write css: "
        "first, as css:#q=parking.",
    )
    search_choose: list[str] | None = Field(
        default=None,
        max_length=6,
        description="A drop-down list to set before the search: its label and the option's name, "
        "as Campus=Ann Arbor.",
    )
    search_button: str | None = Field(
        default=None,
        description="The label of the search button to press. Left out: results appear as you "
        "type.",
    )
    search_page: str | None = Field(
        default=None, description="The address of the page with the search. Left out: the start."
    )
    search_results: str | None = Field(
        default=None,
        description="An element locator (CSS selector) for the results: .results a. Left out: "
        "every link and list option.",
    )
    search_next: str | None = Field(
        default=None, description="The label of the button that shows more results."
    )
    search_max_results: int | None = Field(
        default=None, ge=1, le=50, description="The most results to open. Left out: 20."
    )
    search_max_result_pages: int | None = Field(
        default=None, ge=1, le=5, description="The most pages of results. Left out: 3."
    )
    #: The settings of the report that ``settings_of`` names.
    _stored: dict[str, Any] = PrivateAttr(default_factory=dict)
    #: What a scan does with what is left out.
    _defaults: ClassVar[Mapping[str, Any]] = SCAN_DEFAULTS

    @model_validator(mode="after")
    def _a_whole_search(self) -> Self:
        for typed in (*(self.search_for or ()), *(self.search_choose or ())):
            if not all(_search_words(typed)):
                raise ValueError(f"Write a label, =, and the words: Search=parking, not {typed}.")
        chosen = (self.search_button, self.search_page, self.search_results, self.search_next)
        limits = (self.search_max_results, self.search_max_result_pages)
        if any((*chosen, *limits)) and not (self.search_for or self.search_choose):
            raise ValueError("The site search needs words to search for (search_for).")
        return self

    @model_validator(mode="after")
    def _no_two_answers(self) -> Self:
        if self.every_page and self.max_pages is not None:
            raise ValueError("Choose a page limit or every page, not both.")
        self._refuse_choices_of_a_check_that_is_off()
        if self.let_buttons_send and self.click_through is False:
            raise ValueError("Letting buttons send needs Click-Through (click_through).")
        if self.google_sign_in and self.document_check is False:
            raise ValueError("The Google sign-in is for the document check. Keep that check on.")
        if self.every_document and self.max_documents is not None:
            raise ValueError("Choose a document limit or every document, not both.")
        if self.document_check is False and (self.every_document or self.max_documents):
            raise ValueError("The document limit is for the document check. Keep that check on.")
        if self.minimize_browser and self.show_browser is False:
            raise ValueError("A minimized browser window is a shown one. Keep show_browser on.")
        return self

    def _refuse_choices_of_a_check_that_is_off(self) -> None:
        """A choice that would count for nothing is a mistake, and not made in silence."""
        for check in browser_checks.every().values():
            runs = getattr(self, check.turns_on.in_command)
            if runs is None and (self.settings_of is None or self._stored):
                start = {**self._defaults, **self._stored}[check.turns_on.field]
                runs = check.turns_on.other_way(start)
            if runs is not False:
                continue
            for setting in check.others:
                chosen = getattr(self, setting.in_command)
                if chosen is not None and chosen is not False:
                    raise ValueError(
                        f"{setting.in_command} is only for the {check.label.lower()}, which "
                        f"is off. Turn it on too ({check.turns_on.in_command})."
                    )

    def wire(self) -> dict[str, Any]:
        sent = {
            setting: not value if setting.startswith("skip_") else value
            for setting, value in super().wire().items()
            if setting != "scan_id" and setting not in _SEARCH_WORDS
        }
        name = sent.get("user_agent_choice")
        if name is not None and name not in _BROWSER_CHOICES:
            sent.update(user_agent_choice="custom", user_agent=name)
        if self.search_for or self.search_choose:
            sent["search"] = self._search()
        stored = dict(self._stored)
        # A choice that a stored one would go against.
        if self.max_pages is not None:
            stored.pop("all_pages", None)
        if self.max_documents is not None:
            stored.pop("all_documents", None)
        for check in browser_checks.every().values():
            if getattr(self, check.turns_on.in_command) is False:
                for setting in check.others:
                    stored.pop(setting.field, None)
        if self.click_through is False:
            stored.pop("let_buttons_send", None)
        if self.document_check is False:
            stored.pop("google_sign_in", None)
        if self.show_browser is False:
            stored.pop("minimize_browser", None)
        if self.minimize_browser:
            sent["show_browser"] = True
        return {**stored, **sent}

    def _search(self) -> dict[str, Any]:
        fields = []
        for kind, typed in (("text", self.search_for), ("select", self.search_choose)):
            for one in typed or ():
                label, words = _search_words(one)
                fields.append({**_search_target(label), "value": words, "kind": kind})
        chosen = {
            "page_url": self.search_page and with_scheme(self.search_page),
            "submit": self.search_button and _search_target(self.search_button),
            "results_selector": self.search_results,
            "next_button": self.search_next and _search_target(self.search_next),
            "max_results": self.search_max_results,
            "max_result_pages": self.search_max_result_pages,
        }
        # New scan asks for a yes to typing and clicking; choosing the words, with
        # what they do written beside them, is that yes.
        return {
            "confirmed": True,
            "fields": fields,
            **{name: value for name, value in chosen.items() if value is not None},
        }


class ScanStart(ScanChoices):
    address: str = Field(
        serialization_alias="url",
        min_length=1,
        description="The website address to start from, such as https://www.example.edu/. "
        "Wildcards name several sites, as in a file name: *.bus.umich.edu (the site and every "
        "subdomain), bus*.umich.edu (needs start_at), or *.bus.umich.* (any ending, such as "
        ".com, which other organizations may run). Write out the organization's name.",
    )

    def wire(self) -> dict[str, Any]:
        return {**super().wire(), "url": with_scheme(self.address)}


if TYPE_CHECKING:

    class _SignInCheckChoices(ScanChoices):
        """The browser checks' choices that differ in a sign-in scan."""

else:
    _SignInCheckChoices = _check_choices(ScanChoices, signed_in=True)


# The choices with another default, or that mean more behind a sign-in, are
# written again (``SIGN_IN_DEFAULTS``, and ``SIGN_IN_NOTES`` in the form).
class SignInOpen(_SignInCheckChoices):
    _defaults: ClassVar[Mapping[str, Any]] = SIGN_IN_DEFAULTS
    address: str = Field(
        serialization_alias="seed_url",
        min_length=1,
        description="The https:// address to start from. The sign-in window opens there. "
        "Wildcards work as for a scan without a sign-in, such as *.bus.umich.edu.",
    )
    ignore_robots: bool | None = _sign_in_choice(
        "ignore_robots", "Visit pages the site's robots.txt asks scanners to skip."
    )
    let_buttons_send: bool | None = _sign_in_choice(
        "let_buttons_send",
        "Let the buttons Click-Through presses send anything, from the account of the person "
        "signed in, to reach pages that open only that way. A press can start, change or delete "
        "things. Only on a site you own or a test account.",
    )
    image_text_check: bool | None = _sign_in_choice(
        "skip_ocr",
        "Read text inside images (OCR), and compare it with the alt text. Choosing it allows "
        "Axcess to save images from signed-in pages, and their text, on this computer.",
    )
    requests_per_second: float | None = _sign_in_choice(
        "rps", "Page requests per second.", ge=0.1, le=5
    )
    workers: int | None = _sign_in_choice(
        "workers", "How many pages to work on at once.", ge=1, le=8
    )

    @model_validator(mode="after")
    def _images_first(self) -> Self:
        if self.ai_image_check and not self.image_text_check:
            raise ValueError("The AI image check needs the image text check. Choose both.")
        return self

    def wire(self) -> dict[str, Any]:
        sent = {**super().wire(), "seed_url": with_scheme(self.address)}
        # The form's two boxes. The first is the question that the command asks
        # and that an agent's program puts to the person (``confirm``). The
        # second is choosing the check that saves the images.
        return {
            **sent,
            "authorization_acknowledged": True,
            "image_analysis_acknowledged": bool(self.image_text_check),
        }


class WaitingSignIn(ActionInput):
    sign_in: str | None = Field(
        default=None,
        serialization_alias="sign_in_id",
        description="The sign-in's ID. Left out: the one that is waiting.",
    )


class OneSignIn(ActionInput):
    sign_in: str = Field(
        serialization_alias="sign_in_id",
        min_length=1,
        description="The sign-in's ID (sign_in_id), from when it was opened.",
    )


def _the_waiting_one(given: WaitingSignIn, answer: Any) -> WaitingSignIn:
    if given.sign_in is not None:
        return given
    if answer["sign_in"] is None:
        raise NotThereError("No sign-in is waiting.")
    return given.model_copy(update={"sign_in": answer["sign_in"]["sign_in_id"]})


#: The choices that came with a name the person picked or typed for the browser.
#: The server never gives that name back (``audit.web.scan_settings``).
_BROWSER_CHOICES = {"chrome", "axcess"}

#: The choices that ``ScanChoices._search`` puts together.
_SEARCH_WORDS = {name for name in ScanChoices.model_fields if name.startswith("search_")}


def _search_words(typed: str) -> tuple[str, str]:
    """At the last "=": a locator can have one of its own (``input[name=q]``)."""
    label, _, words = typed.rpartition("=")
    return label.strip(), words.strip()


def _search_target(typed: str) -> dict[str, str]:
    selector = typed.startswith("css:")
    return {
        "by": "selector" if selector else "label",
        "target": typed.removeprefix("css:").strip(),
    }


def _with_settings_of(given: ScanChoices, answer: Any) -> ScanChoices:
    stored = answer["settings"]
    signed_in = isinstance(given, SignInOpen)
    if (answer["mode"] == "login") != signed_in:
        raise RefusedError(
            f"The scan of report #{given.settings_of} was made "
            f"{'without' if signed_in else 'with'} a sign-in to the site, so its settings are for "
            "the other kind of scan."
        )
    if signed_in and not stored["skip_ocr"] and given.image_text_check is None:
        raise RefusedError(
            f"The scan of report #{given.settings_of} saved images from signed-in pages, and "
            "their text. Say again whether this one may: choose the image text check, or no "
            "image text check."
        )
    if stored["user_agent_choice"] not in _BROWSER_CHOICES and given.browser_name is None:
        raise RefusedError(
            f"The scan of report #{given.settings_of} sent a browser name that Axcess does not "
            "repeat. Choose one (browser name)."
        )
    given._stored = {
        # Start at goes with the report's address, which is not taken.
        name: value
        for name, value in stored.items()
        if name not in {"url", "start_at", "user_agent"}
    }
    try:
        given._refuse_choices_of_a_check_that_is_off()
    except ValueError as exc:
        raise RefusedError(str(exc)) from exc
    return given


CheckedBy = Field(
    default=None,
    exclude=True,
    description="Only criteria that Axcess checks this way: checks, partly-checks, ai-hints "
    "(possible problems for you to decide), or you-check (no check of its own yet).",
)
Version = Field(
    default=DEFAULT_WCAG_VERSION, serialization_alias="version", description="The WCAG version."
)


class CoverageList(ActionInput):
    wcag_version: WcagVersion = Version
    checked_by: CheckedByWord | None = CheckedBy


class CoverageShow(ActionInput):
    #: Chosen from the list here: the server has no route for one.
    criterion: str = Field(exclude=True, min_length=1, description=_A_CRITERION)
    wcag_version: WcagVersion = Version


class CoverageFound(ActionInput):
    report: int | None = Field(
        default=None,
        serialization_alias="scan_id",
        ge=1,
        description="Only this report. Left out: the newest complete reports on this computer.",
    )


class AddressCheck(ActionInput):
    address: str = Field(
        serialization_alias="url", min_length=1, description="The website address to start from."
    )
    whole_site: bool = Field(
        default=False,
        serialization_alias="whole_host",
        description="As for a scan of the whole website.",
    )

    def wire(self) -> dict[str, Any]:
        # The server reads any text as a yes.
        whole = {"whole_host": "1"} if self.whole_site else {}
        return {"url": with_scheme(self.address), **whole}


# --------------------------------------------------------------------------
# Results.
# --------------------------------------------------------------------------


def _report_list(given: ReportList, answer: Any) -> Any:
    return {
        "total": len(answer),
        "reports": [_report(given, report) for report in answer[: given.limit]],
    }


def _report_settings(given: OneReport, answer: Any) -> Any:
    """The settings as ``scan start`` takes them, so a scan can be repeated."""
    stored = answer["settings"]
    choices = {"address": stored["url"]}
    for name, field in ScanChoices.model_fields.items():
        setting = field.serialization_alias or name
        if setting not in stored:
            continue
        value = stored[setting]
        choices[name] = not value if setting.startswith("skip_") else value
    if not choices.get("start_at"):
        choices["start_at"] = None
    if choices["every_page"]:
        # The form's hidden value, not a limit.
        choices["max_pages"] = None
    if choices.get("every_document"):
        choices["max_documents"] = None
    if choices["browser_name"] not in _BROWSER_CHOICES:
        choices["browser_name"] = None
    return {
        "report": given.report,
        "sign_in_scan": answer["mode"] == "login",
        "site_search": stored["search"],
        "choices": choices,
        "app_address": report_address(given.report),
    }


def _site_list(given: SiteList, answer: Any) -> Any:
    def row(scan: Any) -> Any:
        return scan and _report(given, scan)

    return {
        "total": len(answer),
        "sites": [
            {
                "site_url": site["site_url"],
                "scan_count": site["scan_count"],
                "report_count": site["report_count"],
                "report_numbers": [scan["id"] for scan in site["scans"]],
                "most_recent": row(site["most_recent"]),
                "most_recent_report": row(site["most_recent_report"]),
                "most_recent_report_issue_types": site["most_recent_report_issue_count"],
                "most_recent_report_occurrences": site["most_recent_report_occurrence_count"],
            }
            for site in answer[: given.limit]
        ],
    }


def _report_history(_given: OneReport, answer: Any) -> Any:
    return {
        "site_url": answer["site_url"],
        "total": answer["total"],
        "reports": [
            {
                "id": point["id"],
                "started_at": point["started_at"],
                "finished_at": point["finished_at"],
                "issue_types": point["groups"],
                "occurrences": point["occurrences"],
                "app_address": report_address(point["id"]),
            }
            for point in answer["scans"]
        ],
    }


def _comparison(given: ReportCompare, answer: Any) -> Any:
    def side(snapshot: Any) -> Any:
        # As the report itself counts them, each element once.
        return snapshot and {
            "occurrences": snapshot["issue_occurrences"],
            "pages": snapshot["pages"],
            "status_summary": snapshot["statuses"],
        }

    def totals(counted: Any) -> Any:
        return counted and {
            "issue_types": counted["groups"],
            "occurrences": counted["occurrences"],
        }

    baseline = answer["baseline"]
    if baseline is None:
        raise RefusedError(
            f"Report #{given.report} has no earlier report of the same site to compare with. "
            "Scan the site again to make a later report, and compare that one."
        )
    # New first, then still found, then no longer found: the app's order. The
    # stored word for the last is "resolved", which says more than is known.
    order = list(WORD_BY_CHANGE.values())
    rows = [
        {
            "title": row["title"],
            "change": WORD_BY_CHANGE[row["change"]],
            "pipeline": row["pipeline"],
            "wcag_sc": row["wcag_sc"],
            "wcag_name": row["wcag_name"],
            "conformance": row["conformance"],
            "before": side(row["before"]),
            "after": side(row["after"]),
            # One compared issue type can be two in a report (Alfa's "failed"
            # and "cannot tell").
            "app_addresses": [link["url"] for link in (row["after"] or row["before"])["issues"]],
        }
        for row in answer["rows"]
        if given.change in {None, WORD_BY_CHANGE[row["change"]]}
    ]
    rows.sort(key=lambda row: order.index(row["change"]))
    return {
        "report": given.report,
        "earlier_report": baseline["id"],
        "note": plain.NOT_PROOF_OF_A_FIX,
        "changes": {WORD_BY_CHANGE[name]: number for name, number in answer["changes"].items()},
        "before": totals(answer["before_totals"]),
        "after": totals(answer["after_totals"]),
        "settings_that_differ": answer["settings_changed"],
        "checks_that_differ": [
            pair
            for pair in answer["coverage"]
            if any(pair["before"][part] != pair["after"][part] for part in ("state", "checked"))
        ],
        "notes": answer["notes"],
        "total": len(rows),
        "issues": rows[: given.limit],
        "app_address": comparison_address(given.report, baseline["id"]),
    }


def _report_files(given: ReportFiles, answer: Any) -> Any:
    return {
        "report": given.report,
        "draft": answer["draft"],
        "redacted": answer["redacted"],
        "files": [
            {
                "file": _WORD_BY_FILE[option["format"]],
                "label": EXPORT_FORMAT_LABEL[option["format"]],
                "filename": option["filename"],
                "size_bytes": option["size_bytes"],
            }
            for option in answer["formats"]
        ],
    }


def _page_list(given: PageList, answer: Any) -> Any:
    return {
        "report": given.report,
        "total": answer["total"],
        "not_loaded_count": answer["not_loaded_count"],
        "error_status_count": answer["error_status_count"],
        "pages": [
            _with_address(page, page_address(given.report, page["page_id"]))
            for page in answer["pages"]
        ],
    }


#: What a page says about an occurrence. Its element code and the rule's own
#: evidence are in ``occurrence list``.
_PAGE_OCCURRENCE_FIELDS = (
    "pipeline",
    "rule_id",
    "wcag_sc",
    "impact",
    "help",
    "target_selector",
    "failure_summary",
    "status",
    "revealed_by",
    "revealed_state_key",
    "can_suggest",
)
#: The same, but an Axcess older than this command (``--server``) does not send
#: them. Occurrences of one ``kind`` are often repeats of one problem.
_NEWER_PAGE_OCCURRENCE_FIELDS = ("issue_key", "kind", "click_path")
_PAGE_IMAGE_FIELDS = ("issue_key", "src_url_canonical", "alt_text", "ocr_text", "can_suggest")


def _review(stored: dict[str, Any]) -> dict[str, Any]:
    """A review as the server sends it. An older one sends only the answer and the notes."""
    return {"id": None, "title": "", "repeat_of": None, **stored}


def _page(given: PageShow, answer: Any) -> Any:
    page, found = answer["page"], answer["a11y_findings"]
    # One row for each time an image was analyzed; the newest is first.
    images = {image["occurrence_id"]: image for image in reversed(answer["image_occurrences"])}
    places = sorted(images.values(), key=lambda image: image["position"])
    return {
        "report": given.report,
        "page_id": page["id"],
        "url": page["url_normalized"],
        "title": page["title"],
        "status_code": page["status_code"],
        "fetched_at": page["fetched_at"],
        "total_occurrences": len(found),
        "occurrences": [
            {
                "occurrence": row["id"],
                **{name: row[name] for name in _PAGE_OCCURRENCE_FIELDS},
                **{name: row.get(name) for name in _NEWER_PAGE_OCCURRENCE_FIELDS},
                "review": row["review"] and _review(row["review"]),
                "has_screenshot": row["screenshot_hash"] is not None,
                "has_screenshot_before": row["before_screenshot_hash"] is not None,
                "app_address": occurrence_address(given.report, given.page, row["id"]),
            }
            for row in found[: given.limit]
        ],
        "total_images": len(places),
        "images": [
            {
                "image_on_page": image["occurrence_id"],
                **{name: image[name] for name in _PAGE_IMAGE_FIELDS},
                "kind": image.get("kind"),
                "review": image["review"] and _review(image["review"]),
            }
            for image in places[: given.limit]
        ],
        "app_address": page_address(given.report, given.page),
    }


def _page_states(given: PageStates, answer: Any) -> Any:
    states = answer["states"]
    return {
        "report": given.report,
        "page_id": given.page,
        "url": answer["page"]["url"],
        "kept_copies": answer["store_rendered_html"],
        "total": len(states),
        "states": [
            {
                "state_key": state["state_key"],
                "revealed_by": state["revealed_by"],
                "path_labels": state["path_labels"],
                "app_address": inspector_address(given.report, given.page, state["state_key"]),
            }
            for state in states[: given.limit]
        ],
        "app_address": inspector_address(given.report, given.page),
    }


#: How much comes before what ``find`` found, so that the element around it shows.
_CODE_BEFORE = 300


def _page_code(given: PageCode, answer: Any) -> Any:
    render = answer["render"]
    if not render["ok"]:
        raise RefusedError(render["error"])
    code = render["dom_html"]
    start = given.start
    if given.find:
        place = code.find(given.find, start)
        if place < 0:
            raise NotThereError(
                "This text is not in the page code. Its spaces, quote marks and order must be "
                "exactly the same: try a shorter part."
            )
        start = max(start, place - _CODE_BEFORE)
    end = start + given.characters
    return {
        "report": given.report,
        "page_id": given.page,
        "url": answer["page"]["url"],
        "state": given.state,
        # "live": the scan kept no copy, so the page was loaded again just now.
        "source": render["source"],
        "saved_at": answer["page"]["captured_at"],
        "total_characters": len(code),
        "start": start,
        "next_start": end if end < len(code) else None,
        "code": code[start:end],
        "app_address": inspector_address(given.report, given.page, given.state),
    }


def _named(given: PageReview, answer: Any) -> list[dict[str, Any]]:
    """The review of each occurrence given. An older server sends one, for them all."""
    if "named" in answer:
        return list(answer["named"])
    occurrences = [(one, None) for one in given.occurrence or []]
    images = [(None, one) for one in given.image_on_page or []]
    return [
        {**_review(answer), "a11y_finding_id": occurrence, "page_image_id": image}
        for occurrence, image in (*occurrences, *images)
    ]


def _page_review(given: PageReview, answer: Any) -> Any:
    went: Counter[tuple[str | None, bool]] = Counter()
    for repeats in answer.get("moved", ()):
        went[repeats["decision"], repeats["repeat_of"] is not None] += repeats["elements"]
    return {
        "report": given.report,
        "page_id": given.page,
        "occurrences": given.occurrence or [],
        "images_on_page": given.image_on_page or [],
        **{name: answer[name] for name in ("decision", "notes", "updated_at")},
        # One for each of them, because each confirmed problem has a number of
        # its own, named for the input that takes it.
        "answers": [
            {
                "occurrence": review["a11y_finding_id"],
                "image_on_page": review["page_image_id"],
                "problem": review["id"] if review["decision"] == "report" else None,
                **{name: review[name] for name in ("decision", "notes", "title", "repeat_of")},
            }
            for review in _named(given, answer)
        ],
        # What became of the repeats of a problem that is no longer one. Those of
        # one that became a repeat without a problem (no --repeat-of) have none.
        "repeats_moved": went["repeat", True],
        "repeats_without_problem": went["repeat", False],
        "repeats_to_check_again": went[None, False],
        "app_address": inspector_address(given.report, given.page),
    }


_DOCUMENT_LIST_FIELDS = (
    "name",
    "url",
    "file_type",
    "status",
    "failed_checks",
    "possible_problems",
    "is_form",
    "off_site",
    "created_at",
    "referring_page_count",
    "same_as",
)


def _document_list(given: DocumentList, answer: Any) -> Any:
    if not answer["recorded"]:
        raise RefusedError(
            f"The scan of report #{given.report} did not look for documents. It may have had the "
            "document check turned off. To look for them, scan the site again."
        )
    result = DOCUMENT_RESULT_BY_WORD.get(given.result or "")
    words = (given.search or "").lower()
    files = [
        file
        for file in answer["files"]
        if result in {None, file["status"]}
        and (words in file["name"].lower() or words in file["url"].lower())
    ]
    return {
        "report": given.report,
        "counts": answer["counts"],
        "total_unfiltered": answer["total"],
        "total": len(files),
        "documents": [
            {
                "document": file["file_id"],
                **{name: file[name] for name in _DOCUMENT_LIST_FIELDS},
                "has_picture": file["has_thumbnail"],
                "why_not_checked": document_reason(file),
                "app_address": document_address(given.report, file["file_id"]),
            }
            for file in files[: given.limit]
        ],
    }


def _document(given: DocumentShow, answer: Any) -> Any:
    file, pages = answer["file"], answer["pages"]

    def found(check: str) -> str:
        if check in file["failed_checks"]:
            return "problem"
        return "possible_problem" if check in file["possible_problems"] else "no_problem_found"

    return {
        "report": given.report,
        "document": file["file_id"],
        **{
            name: file[name]
            for name in (*_DOCUMENT_LIST_FIELDS, "modified_at", "page_count", "checked_as")
            if name not in {"failed_checks", "possible_problems"}
        },
        "has_picture": file["has_thumbnail"],
        "why_not_checked": document_reason(file),
        "checks": [
            {
                "check": check,
                "name": DOCUMENT_CHECK_NAME[check],
                "result": found(check),
                "why_it_matters": DOCUMENT_CHECK_WHY[check],
            }
            for check in file["checks_run"]
        ],
        "total_pages": file["referring_page_count"],
        "pages": [
            _with_address(page, page_address(given.report, page["page_id"]))
            for page in pages[: given.limit]
        ],
        "app_address": document_address(given.report, given.document),
    }


def _about_document(given: DocumentOnPage | DocumentHiddenLinks, answer: Any) -> Any:
    kept = {name: value for name, value in answer.items() if name not in {"scan_id", "file_id"}}
    return {
        "report": given.report,
        "document": given.document,
        **kept,
        "app_address": document_address(given.report, given.document),
    }


def _hidden_links(given: DocumentHiddenLinks, answer: Any) -> Any:
    # The server answers only for pages of this report with the document.
    if not answer["pages"]:
        raise NotThereError(f"Document #{given.document} is not on these pages.")
    answered = {page["page_id"] for page in answer["pages"]}
    left_out = [number for number in given.pages if number not in answered]
    return {**_about_document(given, answer), "not_on_pages": left_out}


def _manual_check_list(given: ManualCheckList, answer: Any) -> Any:
    wanted = MANUAL_RESULT_BY_WORD.get(given.result or "")
    checks = answer["checks"]
    counts = dict.fromkeys(MANUAL_RESULT_LABEL, 0)
    for check in checks:
        counts[check["outcome"]] += 1
    return {
        "report": given.report,
        "expert_review_status": answer["evaluation"]["status"],
        "total": len(checks),
        "counts": counts,
        # What to test is most of the size, and is in ``manual-check show``.
        "checks": [
            {
                "criterion": check["criterion"]["sc"],
                "name": check["criterion"]["name"],
                "level": check["criterion"]["level"],
                "outcome": check["outcome"],
                "tested_at": check["tested_at"],
                "note_count": len(check["evidence"]),
            }
            for check in checks
            if wanted in {None, check["outcome"]}
        ],
        "app_address": report_address(given.report),
    }


def _one_manual_check(
    given: ManualCheckShow | ManualCheckSetResult | ManualCheckAddNote, check: Any
) -> Any:
    return {
        "report": given.report,
        **check,
        "evidence": [
            _with_address(note, page_address(given.report, note["page_id"]))
            if note["page_id"]
            else note
            for note in check["evidence"]
        ],
        "app_address": report_address(given.report),
    }


def _manual_check(given: ManualCheckShow, answer: Any) -> Any:
    for check in answer["checks"]:
        if check["criterion"]["sc"] == given.criterion:
            return _one_manual_check(given, check)
    raise NotThereError(
        f"There is no manual check for “{given.criterion}”. They are for the WCAG 2.2 criteria "
        "of Level A and AA."
    )


def _manual_note(given: ManualCheckAddNote, answer: Any) -> Any:
    address = page_address(given.report, given.page) if given.page else report_address(given.report)
    return {"report": given.report, "criterion": given.criterion, **_with_address(answer, address)}


def _expert_review(given: OneReport | ExpertReviewUpdate, answer: Any) -> Any:
    kept = {name: value for name, value in answer.items() if name not in {"id", "scan_id"}}
    return {"report": given.report, **_with_address(kept, report_address(given.report))}


#: Counts of images with text only. Beside a whole report they read as "nothing
#: was found" (an agent trying the tools, 2026-12-07); ``issue list`` has both.
_IMAGE_ONLY_COUNTS = {"finding_count", "by_severity"}
#: How far a scan is, without the rest of the report.
_SCAN_STATUS_FIELDS = (
    "id",
    "seed_url",
    "address",
    "status",
    "can_continue",
    "waiting_for_connection",
    "waiting_for_bot_check",
    "started_at",
    "finished_at",
    "coverage",
    "blocked",
    "failure_reason",
    "scan_note",
    "progress",
)


def _report(_given: ActionInput, answer: Any) -> Any:
    kept = {name: value for name, value in answer.items() if name not in _IMAGE_ONLY_COUNTS}
    return _with_address(kept, report_address(answer["id"]))


def _scan_status(_given: ScanStatus, answer: Any) -> Any:
    kept = {name: answer[name] for name in _SCAN_STATUS_FIELDS}
    return _with_address(kept, report_address(answer["id"]))


#: What a list says about an issue type. The rest (the guidance, the places it
#: was found, every occurrence's number) is most of its size and is in
#: ``issue show``: 10 issue types were 46 kB, too much for an agent to read.
_ISSUE_LIST_FIELDS = (
    "issue_key",
    "title",
    "pipeline",
    "review_lane",
    "conformance",
    "wcag_sc",
    "wcag_name",
    "impact",
    "priority",
    "responsibility",
    "occurrence_count",
    "page_count",
    "status_summary",
    "finding_types",
)
#: In an issue type's row and beside it: said once.
_SAID_BESIDE_THE_ROW = {
    "description",
    "why_matters",
    "fix_steps",
    "acceptance",
    "help_url",
    "finding_ids",
    "repeat_finding_ids",
}


def _issue_list(given: IssueList, answer: Any) -> Any:
    rows = answer["rows"]
    return {
        "report": given.report,
        "total": len(rows),
        "total_unfiltered": answer["total_unfiltered"],
        "occurrence_counts": answer["occurrence_counts"],
        "issues": [
            _with_address(
                {name: row[name] for name in _ISSUE_LIST_FIELDS},
                issue_address(given.report, row["issue_key"]),
            )
            for row in rows[: given.limit]
        ],
    }


#: A confirmed problem, for choosing which one a repeat is the same as.
_CONFIRMED_FIELDS = (
    "title",
    "words",
    "kind",
    "colors",
    "page_id",
    "page_url",
    "page_title",
    "a11y_finding_ids",
    "page_image_ids",
)


def _with_confirmed(given: IssueShow, confirmed: Any) -> IssueShow:
    given._confirmed = confirmed
    return given


def _issue(given: IssueShow, answer: Any) -> Any:
    pages = answer["pages"]
    row = {name: value for name, value in answer["row"].items() if name not in _SAID_BESIDE_THE_ROW}
    numbers = answer["row"]["finding_ids"]
    # Named for the action that takes them: the two have numbers of their own.
    kind = "image_numbers" if row["pipeline"] == "image" else "occurrence_numbers"
    shown = slice(given.offset, given.offset + given.limit)
    return {
        **answer,
        "row": row,
        kind: numbers[shown],
        "total_numbers": len(numbers),
        "total_pages": len(pages),
        "pages": [
            _with_address(page, page_address(given.report, page["page_id"]))
            for page in pages[shown]
        ],
        "confirmed": [
            {
                # Named for the input of "page review" that takes it.
                "problem": problem["review_id"],
                # When its element has two of this issue type. An answer can name either.
                "other_numbers": problem["review_ids"][1:],
                **{name: problem[name] for name in _CONFIRMED_FIELDS},
                "repeats": sum(problem["repeats"].values()),
                # Not ``given.issue``: an Alfa one can be short, without its outcome.
                "app_address": problem_address(given.report, answer["row"]["issue_key"], problem),
            }
            for problem in given._confirmed.get("confirmed", ())
        ],
        # None where it is not known (``fill_may_be_missing``).
        "total_confirmed": given._confirmed.get("total_confirmed"),
        "app_address": issue_address(given.report, given.issue),
    }


def _occurrence_list(given: OccurrenceList, answer: Any) -> Any:
    return {
        "report": given.report,
        # Not sent by an Axcess older than this command (``--server``).
        "total": answer.get("total"),
        "occurrences": [
            _with_address(row, occurrence_address(given.report, row["page_id"], row["id"]))
            for row in answer["findings"]
        ],
    }


def _occurrence_status(given: OccurrenceSetStatus, answer: Any) -> Any:
    address = occurrence_address(answer["scan_id"], answer["page_id"], given.occurrence)
    return {"occurrence": given.occurrence, **_with_address(answer, address)}


def _image_status(given: ImageSetStatus, answer: Any) -> Any:
    return {"image": given.image, **_with_address(answer, _finding_address(given.image))}


def _occurrence_counts(given: OneReport, answer: Any) -> Any:
    counted = answer["coverage"]
    return {
        "report": given.report,
        "pages": counted["pages_total"],
        "by_level": answer["by_level"],
        "by_impact": answer["by_impact"],
        "by_status": answer["by_status"],
        "criteria": [
            {
                "wcag_sc": group["wcag_sc"],
                "wcag_level": group["wcag_level"],
                "occurrences": group["violation_count"],
                "pages": group["page_count"],
                "worst_impact": group["worst_impact"],
                "rules": [
                    {
                        "rule_id": rule["rule_id"],
                        "pipeline": rule["pipeline"],
                        "help": rule["help"],
                        "occurrences": rule["violation_count"],
                    }
                    for rule in group["rules"]
                ],
            }
            for group in answer["groups"]
        ],
        "app_address": f"{report_address(given.report)}/a11y",
    }


def _changed_many(given: OccurrenceSetStatusMany | ImageSetStatusMany, answer: Any) -> Any:
    numbers = given.occurrences if isinstance(given, OccurrenceSetStatusMany) else given.images
    return {"asked_for": len(set(numbers)), **answer}


def _image_address(scan_id: int, image_id: int) -> str:
    return f"/scans/{scan_id}/images/{image_id}"


def _has_picture(image: Any) -> bool:
    # Text drawn in the page code (SVG) has no picture of its own.
    return bool(image["content_hash"]) and not image["has_svg_text"]


def _picture_of_image(given: ImagePicture, answer: Any) -> ImagePicture:
    image = answer["image"]
    if not _has_picture(image):
        raise NotThereError(
            f"The image with image_id {given.image_id} has no picture: it is drawn in the page "
            "code (SVG), or Axcess could not save it."
        )
    given._content_hash = image["content_hash"]
    return given


def _screenshot(given: OccurrenceScreenshot, page: Any) -> OccurrenceScreenshot:
    found = next((row for row in page["a11y_findings"] if row["id"] == given.occurrence), None)
    if found is None:
        raise NotThereError(f"Page #{given.page} has no occurrence #{given.occurrence}.")
    chosen = found["before_screenshot_hash" if given.before else "screenshot_hash"]
    if chosen is None:
        when = " from before a button was pressed" if given.before else ""
        raise NotThereError(f"Occurrence #{given.occurrence} has no screenshot{when}.")
    given._content_hash = chosen
    # As the app says it beside the screenshot (``IssuePageScreenshots.tsx``).
    if found["before_screenshot_hash"] is not None:
        moment = "before" if given.before else "after"
        given._taken = (
            f" The form {moment} its button was pressed once, with nothing typed. Axcess stopped "
            "it from being sent."
        )
    elif found["screenshot_focused"]:
        given._taken = " It was taken with keyboard focus on the element."
    return given


def _screenshot_words(given: OccurrenceScreenshot) -> tuple[str, str]:
    before = "-before" if given.before else ""
    return (
        f"report-{given.report}-occurrence-{given.occurrence}{before}",
        f"Occurrence #{given.occurrence} on page #{given.page}, as the scan saw it. The outline "
        f"marks where it was found, and is not part of the page.{given._taken}",
    )


def _image_row(given: ImageList | ImageShow | ImageCheckAlt, image: Any) -> Any:
    kept = {
        name: value for name, value in image.items() if name not in {"finding_id", "content_hash"}
    }
    return {
        **kept,
        # The number its status has, for an image with text in it.
        "image": image["finding_id"],
        "has_picture": _has_picture(image),
        "app_address": _image_address(given.report, image["image_id"]),
    }


def _image_list(given: ImageList, answer: Any) -> Any:
    return {
        "report": given.report,
        "counts": {
            typed: answer["counts"][stored] for typed, stored in IMAGE_GROUP_BY_WORD.items()
        },
        "total": answer["total"],
        "ai_check_available": answer["check_available"],
        "images": [_image_row(given, image) for image in answer["rows"]],
        "app_address": f"{report_address(given.report)}/images",
    }


def _image(given: ImageShow, answer: Any) -> Any:
    return {
        "report": given.report,
        **_image_row(given, answer["image"]),
        "ai_check_available": answer["check_available"],
        "total_pages": answer["image"]["page_count"],
        "pages": [
            _with_address(page, page_address(given.report, page["page_id"]))
            for page in answer["pages"][: given.limit]
        ],
    }


def _image_checked(given: ImageCheckAlt, answer: Any) -> Any:
    return {"report": given.report, **_image_row(given, answer)}


def _all_alt_checked(given: ImageCheckAllAlt, answer: Any) -> Any:
    return {
        "report": given.report,
        "state": answer["state"],
        "ended_because": answer["end_reason"],
        "can_start": answer["can_start"],
        "cannot_start_because": answer["blocked"],
        "images_to_ask_about": answer["remaining"],
        "images_left_out": answer["left_out"],
        "images_in_this_run": answer["total"],
        "suggestions_written": answer["written"],
        "images_not_answered": answer["failed"],
        "image_ids_not_answered": answer["failed_image_ids"],
        "seconds_left": answer["seconds_left"],
        "app_address": f"{report_address(given.report)}/images",
    }


def _finding_address(number: int) -> str:
    return f"/findings/{number}"


def _image_statuses(given: ImageStatuses, answer: Any) -> Any:
    return {
        "report": given.report,
        "total": answer["total"],
        "images": [
            {
                "image": row["id"],
                "image_id": row["image_id"],
                "status": row["status"],
                "severity": row["severity"],
                "image_url": row["src_url_canonical"],
                "image_text": row["ocr_text"],
                "alt_text": row["sample_alt"],
                "page_url": row["sample_page"],
                "app_address": _finding_address(row["id"]),
            }
            for row in answer["findings"]
        ],
    }


def _image_text(given: ImageShowText, answer: Any) -> Any:
    return {
        "image": given.image,
        "report": answer["scan_id"],
        "image_id": answer["image_id"],
        "image_url": answer["src_url_canonical"],
        "wcag_sc": answer["wcag_criterion"],
        "status": answer["status"],
        "severity": answer["severity"],
        "image_text": answer["ocr_text"],
        "image_text_confidence": answer["ocr_confidence"],
        "ai_image_type": answer["vlm_classification"],
        "ai_reason": answer["vlm_rationale"],
        "how_to_fix": answer["remediation_hint"],
        "total_pages": len(answer["occurrences"]),
        "pages": [
            _with_address(place, page_address(answer["scan_id"], place["page_id"]))
            for place in answer["occurrences"][:_MOST_PLACES]
        ],
        "app_address": _finding_address(given.image),
    }


#: An image in a page's header is on every page.
_MOST_PLACES = 50


def _suggestion(given: Any, answer: Any) -> Any:
    """One AI suggestion. ``answer`` is what the model wrote, next to the element
    code the scan saved."""
    words = {stored: typed for typed, stored in KIND_BY_WORD.items()}
    error = answer["error_code"]
    return {
        "report": given.report,
        "suggestion": answer["id"],
        "kind": words[answer["occurrence_kind"]],
        "number": answer["occurrence_id"],
        "page_id": answer["page_id"],
        "status": answer["status"],
        "queue_position": answer["queue_position"],
        "problem": SUGGESTION_ERROR_LABEL[error] if error else None,
        "rating": answer["feedback"],
        "text_model": answer["text_model"],
        "vision_model": answer["vision_model"],
        "created_at": answer["created_at"],
        "finished_at": answer["finished_at"],
        "check_outcome": answer["check_outcome"],
        "audience_default": answer["audience_default"],
        "answer": answer["result"],
        "app_address": page_address(given.report, answer["page_id"]),
    }


def _latest_suggestion(given: SuggestionFor, answer: Any) -> Any:
    if answer is None:
        # An occurrence that does not exist gets the same answer from the server.
        raise NotThereError(
            f"There is no AI suggestion for {given.kind.replace('-', ' ')} #{given.number} in "
            f"report #{given.report}."
        )
    return _suggestion(given, answer)


def _coverage_list(given: CoverageList, answer: Any) -> Any:
    method = given.checked_by and METHOD_BY_WORD[given.checked_by]
    return {
        "wcag_version": answer["wcag_version"],
        "counts": {
            typed: sum(row["method"] == stored for row in answer["criteria"])
            for typed, stored in METHOD_BY_WORD.items()
        },
        # The rules of each are most of the size, and are in ``coverage show``.
        "criteria": [
            {name: row[name] for name in ("sc", "name", "level", "method", "checks", "does", "you")}
            for row in answer["criteria"]
            if method is None or row["method"] == method
        ],
        "app_address": "/coverage",
    }


def _coverage(given: CoverageShow, answer: Any) -> Any:
    for row in answer["criteria"]:
        if row["sc"] == given.criterion:
            return {"wcag_version": answer["wcag_version"], **row, "app_address": "/coverage"}
    raise NotThereError(
        f"WCAG {answer['wcag_version']} has no criterion {given.criterion} at Level A or AA."
    )


def _coverage_found(given: CoverageFound, answer: Any) -> Any:
    # Every report that could be chosen: ``report list`` has them.
    kept = {name: value for name, value in answer.items() if name not in {"scan_id", "scans"}}
    return {"report": given.report, **kept, "app_address": "/coverage/found"}


def _roadmap(_given: NoInput, answer: Any) -> Any:
    # The criteria, and what is checked now, are in ``coverage list``.
    return {
        "counts": answer["counts"],
        "shipped": answer["shipped"],
        "roadmap": answer["roadmap"],
        "app_address": "/tracking",
    }


AI_FEATURES = "/settings/ai"


def _with_ai_setup(given: AiStatus, setup: Any) -> AiStatus:
    given._setup = setup
    return given


def _ai_in_use(setup: Any) -> dict[str, Any] | None:
    """The models AI is set up with, without the service's own addresses."""
    current = setup["current"]
    if current is None:
        return None
    own = current["custom_model"]
    files = {file["sha256"]: file["name"] for file in setup["my_models"]}
    return {
        "own_ollama": current["source"] == "system",
        "size": None if current["tier"] == "custom" else current["tier"],
        "own_model": files.get(own["gguf"]["sha256"], own["tag"]) if own else None,
        "text_model": current["text_model"],
        "image_model": current["vision_model"] or None,
    }


def _ai_status(given: AiStatus, running: Any) -> Any:
    """The one state the app shows (``AiStatus.tsx``), from the setup and the service."""
    setup = given._setup
    in_use = _ai_in_use(setup)
    ready = in_use is not None and (
        in_use["own_ollama"]
        or in_use["own_model"] is not None
        or any(size["id"] == in_use["size"] and size["installed"] for size in setup["tiers"])
    )
    if in_use is None or not ready:
        state = "not_set_up"
    elif not setup["preferences"]["enabled"]:
        state = "off"
    elif in_use["own_ollama"] or (running["running"] and running["isolated"]):
        state = "on"
    else:
        state = "starting" if running["starting"] else "stopped"
    reason = running["reason"] if state == "stopped" else None
    return {
        "state": state,
        "reason": reason and AI_ISOLATION_REASON_LABEL.get(reason, reason),
        "memory_warning": running["memory_warning"],
        "in_use": in_use,
        "graphics_card_only": setup["preferences"]["gpu_only"],
        "download": setup["install"],
        "app_address": AI_FEATURES,
    }


def _ai_models(_given: ActionInput, setup: Any) -> Any:
    addons = {file["for_model"] for file in setup["my_models"] if file["kind"] == "image_addon"}
    return {
        "computer": setup["hardware"],
        "can_run_ai": setup["program"]["available_for_this_computer"],
        "recommended": setup["recommended"],
        "sizes": [
            {
                "size": size["id"],
                "about": AI_TIER_DESCRIPTION[size["id"]],
                "for_memory_gb": size["min_memory_gb"],
                "download_bytes": size["download_bytes"],
                "fits": size["fits"],
                "refused": size["refused"],
                "downloaded": size["installed"],
                "text_model": size["text"],
                "image_model": size["vision"],
            }
            for size in setup["tiers"]
        ],
        "in_use": _ai_in_use(setup),
        "own_models": [
            {
                "model_id": file["sha256"],
                "name": file["name"],
                "file": file["file"],
                "size_bytes": file["size"],
                "reads_images": file["sha256"] in addons,
            }
            for file in setup["my_models"]
            if file["kind"] == "model"
        ],
        "app_address": AI_FEATURES,
    }


def _ai_started(_given: AiStart, answer: Any) -> Any:
    state = answer["state"]
    if state not in {"started", "already_running"}:
        # The app's words for this one point at its own screen ("below").
        why = (
            "The AI program or models are missing. Choose a size and download it."
            if state == "model_missing"
            else AI_ISOLATION_REASON_LABEL.get(answer["reason"]) or AI_RUNTIME_START_LABEL[state]
        )
        raise RefusedError(why)
    return {"state": state, "app_address": AI_FEATURES}


def _ai_turned(_given: AiTurn, answer: Any) -> Any:
    return {"on": answer["enabled"], "app_address": AI_FEATURES}


def _ai_graphics(_given: AiGraphicsCardOnly, answer: Any) -> Any:
    # Not whether AI is on: the server starts it again, and says nothing here
    # when that fails. ``ai status`` does.
    return {"graphics_card_only": answer["gpu_only"], "app_address": AI_FEATURES}


def _ai_download(_given: ActionInput, answer: Any) -> Any:
    return _with_address(answer, AI_FEATURES)


def _ai_removed(_given: NoInput, _answer: None) -> Any:
    return {"removed": True, "app_address": AI_FEATURES}


def _added_model(wanted: str, files: Any) -> str:
    """The ID of the model file that was added and that ``wanted`` names."""
    models = [file for file in files if file["kind"] == "model"]
    if not models:
        raise NotThereError(
            "No model file has been added to Axcess. A person adds one in the app (Settings, AI "
            "features, Your own model) or in a terminal, with “axcess ai add-my-model”."
        )
    meant = [file for file in models if wanted in (file["sha256"], file["name"], file["file"])]
    if not meant:
        raise NotThereError(
            f"No model file that was added is called “{wanted}”. There are: "
            f"{', '.join(file['name'] for file in models)}."
        )
    if len(meant) > 1:
        raise RefusedError(
            f"{len(meant)} model files are called “{wanted}”. Use the model_id of the one you mean."
        )
    return str(meant[0]["sha256"])


def _model_of_addon(given: AiAddMyModel, setup: Any) -> AiAddMyModel:
    if given.image_addon_for is not None:
        given._for_model = _added_model(given.image_addon_for, setup["my_models"])
    return given


def _my_model_added(_given: AiAddMyModel, file: Any) -> Any:
    return {
        "model_id": file["sha256"],
        "name": file["name"],
        "file": file["file"],
        "size_bytes": file["size"],
        "image_addon_for": file["for_model"],
        "app_address": AI_FEATURES,
    }


def _my_model(given: AiUseMyModel, setup: Any) -> AiUseMyModel:
    """The file that was meant, and the image add-on that was added with it."""
    files = setup["my_models"]
    chosen = _added_model(given.model, files)
    found = given.model_copy(update={"model": chosen})
    found._image_addon = next(
        (f["sha256"] for f in files if f["kind"] == "image_addon" and f["for_model"] == chosen),
        None,
    )
    return found


def _address_checked(given: AddressCheck, answer: Any) -> Any:
    if answer["error"]:
        raise RefusedError(answer["error"])
    return {
        "address": answer["normalized_url"],
        "site": answer["host"],
        "only_under": None if answer["whole_host"] else answer["path_prefix"],
        "whole_site": answer["whole_host"],
    }


def _sign_in_ready(_given: NoInput, answer: Any) -> Any:
    # The rest is about hosted sign-in scans, which are not here.
    return {"available": answer["local_available"], "reason": answer["local_reason"]}


def _started(_given: ActionInput, answer: Any) -> Any:
    waiting = answer.get("google_sign_in")
    if waiting:
        return {"scan_id": None, "google_sign_in": _sign_in(_given, waiting)}
    site = answer.get("local_sign_in")
    if site:
        # Continue scan of a sign-in scan's report: the person signs in first.
        return {"scan_id": None, "local_sign_in": _sign_in(_given, site)}
    in_line = answer.get("waiting")
    if in_line:
        # Another scan runs: this one waits, with no report yet
        # (``audit.web.scan_queue``). Reports shows the line in the app.
        return {"scan_id": None, "waiting": in_line, "app_address": REPORTS}
    return _with_address(answer, report_address(answer["scan_id"]))


#: The Reports page, where the app shows the scan running now and the scans
#: waiting to start.
REPORTS = "/scans"


def _cancelled_waiting(given: WaitingScan, _answer: Any) -> Any:
    return {"waiting": given.waiting, "cancelled": True, "app_address": REPORTS}


def _scan_line(_given: NoInput, answer: Any) -> Any:
    running = answer["running_scan_id"]
    return {
        **answer,
        "running_app_address": report_address(running) if running else None,
        "app_address": REPORTS,
    }


NEW_SCAN = "/scans/new"


def _sign_in(_given: ActionInput, answer: Any) -> Any:
    """A sign-in as a program needs it: no scan settings, only the address.

    A Google sign-in that continues a report (``continues_report``) waits in
    that report's Continue scan dialog, not on New scan.
    """
    settings = answer.get("settings")
    kept = {name: value for name, value in answer.items() if name != "settings"}
    continues = answer.get("continues_report")
    return {
        **kept,
        "address": settings and settings["url"],
        "needs_google": bool(settings and settings["google_sign_in"]),
        "app_address": report_address(continues) if continues else NEW_SCAN,
    }


def _current_sign_in(given: NoInput, answer: Any) -> Any:
    return {"sign_in": answer["sign_in"] and _sign_in(given, answer["sign_in"])}


def _sign_in_scan(given: OneReport, answer: Any) -> Any:
    return _with_address(answer, report_address(given.report))


def _stopped(given: OneReport, answer: Any) -> Any:
    if not answer["stopped"]:
        raise RefusedError(f"Report #{given.report} is not being scanned, so nothing was stopped.")
    return {
        "report": given.report,
        "stopped": True,
        "app_address": report_address(given.report),
    }


def _skipped_bot_checks(given: OneReport, answer: Any) -> Any:
    if not answer["skipped"]:
        raise RefusedError(
            f"Report #{given.report} is not waiting at a bot check, so nothing changed."
        )
    return {
        "report": given.report,
        "skipped": True,
        "app_address": report_address(given.report),
    }


def _running_or_newest(given: ScanStatus, reports: Any) -> ScanStatus:
    if given.report is not None:
        return given
    if not reports:
        raise NotThereError("There is no report to show.")
    # Newest first, as the server lists them.
    running = [r for r in reports if r["status"] == "running"]
    return given.model_copy(update={"report": (running or reports)[0]["id"]})


# --------------------------------------------------------------------------
# The catalogue.
# --------------------------------------------------------------------------

#: The first word of each action's name, and what it is about.
GROUPS = {
    "report": "List, show, compare, save and delete reports.",
    "site": "List the sites that have reports.",
    "issue": "List and show the issue types in a report.",
    "occurrence": "List occurrences and change their status. An occurrence is one place a "
    "problem appears.",
    "manual-check": "List and record what a person found for each WCAG criterion.",
    "expert-review": "Show and change the expert review of a report: who tested what, and how.",
    "page": "List and show a report's pages, their code and page states, and record what a person "
    "decided about what is on them.",
    "document": "List and show the documents a report's pages link to.",
    "image": "List, show and save a report's images, check their alt text, and change the status "
    "of those with text in them.",
    "suggestion": "Ask the AI model on this computer how to fix one occurrence, and read its "
    "answer.",
    "ai": "See, download, start and remove the AI models that run on this computer. Only in the "
    "desktop app.",
    "coverage": "Show which WCAG criteria Axcess checks, and what a person must check.",
    "sign-in": "Scan a site that needs a sign-in. A person signs in, in a window on this computer.",
    "google-sign-in": "The Google sign-in that a scan can ask for first, to check Google files.",
    "scan": "Start, continue and stop a scan, and see how far it is.",
}

_NO_REPORT = "There is no report #{report}."
_NO_PAGE = "Report #{report} has no page #{page}, or there is no such report."
_NO_IMAGE = "Report #{report} has no image with image_id {image_id}, or there is no such report."
_NO_IMAGE_NUMBER = "There is no image #{image}."
_NO_SUGGESTION = "Report #{report} has no AI suggestion #{suggestion}, or there is no such report."
_SIGN_IN_ENDED = (
    "This sign-in has ended. Axcess keeps a sign-in only while it runs, and for 30 minutes after "
    "its window was closed."
)
_NO_AI_HERE = (
    "AI features are set up this way only in the Axcess desktop app. On a shared server, the "
    "administrator sets them up."
)
_FILL_SIGN_IN = ("/api/local-sign-ins/current", _the_waiting_one)
_FILL_GOOGLE_SIGN_IN = ("/api/google-sign-ins/current", _the_waiting_one)
_SUGGESTION_PAGE_TEXT = ("answer",)
#: What a person saves in a review. Both boxes start with the element's own words.
_QUOTES_THE_PAGE = ("notes", "title")
_NO_DOCUMENT = "Report #{report} has no document #{document}, or there is no such report."
_NOT_ON_PAGE = "Report #{report} has no document #{document} on page #{page}."
_REPORT_PAGE_TEXT = ("seed_url", "address", "site_url", "failure_reason", "blocked", "progress")
#: What a saved file holds is from the scanned site, and an agent may read it.
_FILE_PAGE_TEXT = ("what is in the file",)
_PICTURE_PAGE_TEXT = ("the picture, and any words in it",)

ACTIONS: tuple[Action[Any], ...] = (
    Action(
        name="report list",
        summary="List the reports, newest first.",
        input=ReportList,
        method="GET",
        path="/api/scans",
        result=_report_list,
        lines=plain.report_list,
        page_text=("reports[].seed_url", "reports[].address", "reports[].site_url"),
    ),
    Action(
        name="report show",
        summary="Show how one scan ran: its pages, limits and how it ended.",
        input=OneReport,
        method="GET",
        path="/api/scans/{scan_id:int}",
        missing=_NO_REPORT,
        result=_report,
        lines=plain.report,
        page_text=_REPORT_PAGE_TEXT,
    ),
    Action(
        name="report delete",
        summary="Delete a report for good, with its pages, issues and history.",
        input=OneReport,
        method="DELETE",
        path="/api/scans/{scan_id:int}",
        missing=_NO_REPORT,
        lines=plain.report_deleted,
        confirm=lambda given: (
            f"Delete report #{given.report} for good, with its pages, issues and history? "
            "You cannot undo this."
        ),
        for_good=True,
    ),
    Action(
        name="report settings",
        summary="Show the settings a report's scan ran with, as a new scan takes them.",
        input=OneReport,
        method="GET",
        path="/api/scans/{scan_id:int}/settings",
        missing=_NO_REPORT,
        result=_report_settings,
        lines=plain.report_settings,
        page_text=("choices.address",),
    ),
    Action(
        name="report compare",
        summary="Show what changed since an earlier report of the same site: issue types that "
        "are new, still found or no longer found.",
        input=ReportCompare,
        method="GET",
        path="/api/scans/{scan_id:int}/comparison",
        missing="One of these reports does not exist.",
        result=_comparison,
        lines=plain.comparison,
        page_text=("issues[].title",),
    ),
    Action(
        name="report history",
        summary="Count the issue types and occurrences in each report of one report's site, "
        "oldest first.",
        input=OneReport,
        method="GET",
        path="/api/scans/{scan_id:int}/history",
        missing=_NO_REPORT,
        result=_report_history,
        lines=plain.report_history,
        page_text=("site_url",),
    ),
    Action(
        name="report files",
        summary="List the Excel files the app offers for a report, with their sizes. A large "
        "report takes some seconds.",
        input=ReportFiles,
        method="GET",
        path="/api/scans/{scan_id:int}/exports",
        missing=_NO_REPORT,
        result=_report_files,
        lines=plain.report_files,
    ),
    Action(
        name="report export",
        summary="Save a report as a file on this computer. The answer says where it is.",
        input=ReportExport,
        method="GET",
        path="/api/scans/{scan_id:int}/export/{fmt}",
        missing=_NO_REPORT,
        lines=plain.saved_file,
        page_text=_FILE_PAGE_TEXT,
        saves_file=True,
    ),
    Action(
        name="site list",
        summary="List the sites that have reports, with the newest report of each.",
        input=SiteList,
        method="GET",
        path="/api/sites",
        result=_site_list,
        lines=plain.site_list,
        page_text=(
            "sites[].site_url",
            "sites[].most_recent.seed_url",
            "sites[].most_recent.address",
            "sites[].most_recent.site_url",
            "sites[].most_recent_report.seed_url",
            "sites[].most_recent_report.address",
            "sites[].most_recent_report.site_url",
        ),
    ),
    Action(
        name="issue list",
        summary="List a report's issue types, most important first.",
        input=IssueList,
        method="GET",
        path="/api/scans/{scan_id:int}/issues",
        missing=_NO_REPORT,
        result=_issue_list,
        lines=plain.issue_list,
        page_text=("issues[].title",),
    ),
    Action(
        name="issue show",
        summary="Show one issue type: what is wrong, how to fix it, and its pages.",
        input=IssueShow,
        method="GET",
        path="/api/scans/{scan_id:int}/issues/{issue_key:path}",
        fill=(
            "/api/scans/{scan_id:int}/confirmed-problems"
            "?issue_key={issue_key}&limit={limit}&offset={offset}",
            _with_confirmed,
        ),
        fill_may_be_missing=True,
        result=_issue,
        lines=plain.issue,
        page_text=(
            "row.title",
            "row.evidence_summary",
            "row.locations",
            "pages[].page_url",
            "pages[].page_title",
            "confirmed[].title",
            "confirmed[].words",
            "confirmed[].page_url",
            "confirmed[].page_title",
        ),
        missing="Report #{report} has no issue type “{issue}”, or there is no such report.",
    ),
    Action(
        name="occurrence list",
        summary="List a report's occurrences of one WCAG criterion, with their numbers.",
        input=OccurrenceList,
        method="GET",
        path="/api/scans/{scan_id:int}/a11y/findings",
        missing=_NO_REPORT,
        result=_occurrence_list,
        lines=plain.occurrence_list,
        page_text=(
            "occurrences[].help",
            "occurrences[].target_selector",
            "occurrences[].failure_summary",
            "occurrences[].html_snippet",
            "occurrences[].engine_evidence_json",
            "occurrences[].revealed_by",
            "occurrences[].click_path",
            "occurrences[].page_url",
            "occurrences[].page_title",
        ),
    ),
    Action(
        name="occurrence screenshot",
        summary="See the screenshot the scan took of one occurrence. Not every occurrence has one.",
        input=OccurrenceScreenshot,
        method="GET",
        path="/blobs/{content_hash}",
        missing=_NO_PAGE,
        fill=("/api/scans/{scan_id:int}/pages/{page_id:int}", _screenshot),
        lines=plain.saved_file,
        page_text=_PICTURE_PAGE_TEXT,
        picture=_screenshot_words,
    ),
    Action(
        name="occurrence set-status",
        summary="Change the status of one occurrence.",
        input=OccurrenceSetStatus,
        method="POST",
        path="/api/a11y-findings/{finding_id:int}/status",
        result=_occurrence_status,
        lines=plain.occurrence_status,
        missing="There is no occurrence #{occurrence}.",
    ),
    Action(
        name="occurrence set-status-many",
        summary="Change the status of several occurrences at once, such as all of one issue type.",
        input=OccurrenceSetStatusMany,
        method="POST",
        path="/api/a11y-findings/bulk-status",
        result=_changed_many,
        lines=plain.occurrences_changed,
    ),
    Action(
        name="occurrence counts",
        summary="Count a report's occurrences by WCAG criterion, level, impact and status. Images "
        "with text are not counted here.",
        input=OneReport,
        method="GET",
        path="/api/scans/{scan_id:int}/a11y",
        missing=_NO_REPORT,
        result=_occurrence_counts,
        lines=plain.occurrence_counts,
        page_text=("criteria[].rules[].help",),
    ),
    Action(
        name="manual-check list",
        summary="List the WCAG criteria a person must test in a report, with the results so far.",
        input=ManualCheckList,
        method="GET",
        path="/api/scans/{scan_id:int}/manual-checks",
        missing=_NO_REPORT,
        result=_manual_check_list,
        lines=plain.manual_check_list,
    ),
    Action(
        name="manual-check show",
        summary="Show what a person must check for one WCAG criterion, with its result and notes.",
        input=ManualCheckShow,
        method="GET",
        path="/api/scans/{scan_id:int}/manual-checks",
        missing=_NO_REPORT,
        result=_manual_check,
        lines=plain.manual_check,
        page_text=("evidence[].page_url",),
    ),
    Action(
        name="manual-check set-result",
        summary="Record what a person found when they tested one WCAG criterion.",
        input=ManualCheckSetResult,
        method="PATCH",
        path="/api/scans/{scan_id:int}/manual-checks/{criterion_sc}",
        missing=_NO_REPORT,
        result=_one_manual_check,
        lines=plain.manual_result,
        page_text=("evidence[].page_url",),
    ),
    Action(
        name="manual-check add-note",
        summary="Add a note about one WCAG criterion. It does not change the result.",
        input=ManualCheckAddNote,
        method="POST",
        path="/api/scans/{scan_id:int}/manual-checks/{criterion_sc}/evidence",
        missing=_NO_REPORT,
        result=_manual_note,
        lines=plain.manual_note,
    ),
    Action(
        name="expert-review show",
        summary="Show the expert review of a report: who tested what, how, and how far it is.",
        input=OneReport,
        method="GET",
        path="/api/scans/{scan_id:int}/evaluation",
        missing=_NO_REPORT,
        result=_expert_review,
        lines=plain.expert_review,
    ),
    Action(
        name="expert-review update",
        summary="Change the expert review of a report. What is left out stays as it is.",
        input=ExpertReviewUpdate,
        method="PUT",
        path="/api/scans/{scan_id:int}/evaluation",
        missing=_NO_REPORT,
        result=_expert_review,
        lines=plain.expert_review,
    ),
    Action(
        name="page list",
        summary="List the pages a scan visited, with how each loaded and what was found on it.",
        input=PageList,
        method="GET",
        path="/api/scans/{scan_id:int}/pages",
        missing=_NO_REPORT,
        result=_page_list,
        lines=plain.page_list,
        page_text=("pages[].url", "pages[].title"),
    ),
    Action(
        name="page show",
        summary="Show one page: its occurrences, its images, and what a person decided about them.",
        input=PageShow,
        method="GET",
        path="/api/scans/{scan_id:int}/pages/{page_id:int}",
        missing=_NO_PAGE,
        result=_page,
        lines=plain.page,
        page_text=(
            "url",
            "title",
            "occurrences[].help",
            "occurrences[].target_selector",
            "occurrences[].failure_summary",
            "occurrences[].revealed_by",
            "occurrences[].click_path",
            "occurrences[].revealed_state_key",
            *(f"occurrences[].review.{name}" for name in _QUOTES_THE_PAGE),
            "images[].src_url_canonical",
            "images[].alt_text",
            "images[].ocr_text",
            *(f"images[].review.{name}" for name in _QUOTES_THE_PAGE),
        ),
    ),
    Action(
        name="page states",
        summary="List a page's states: how it looked after the scan clicked something, such as a "
        "menu.",
        input=PageStates,
        method="GET",
        path="/api/scans/{scan_id:int}/pages/{page_id:int}/inspect",
        missing=_NO_PAGE,
        result=_page_states,
        lines=plain.page_states,
        page_text=("url", "states[].state_key", "states[].revealed_by", "states[].path_labels"),
    ),
    Action(
        name="page code",
        summary="Show a part of a page's code (DOM) as the scan saved it. If the scan kept no "
        "copy, Axcess loads the page again.",
        input=PageCode,
        method="GET",
        path="/api/scans/{scan_id:int}/pages/{page_id:int}/inspect",
        missing=_NO_PAGE,
        result=_page_code,
        lines=plain.page_code,
        page_text=("url", "state", "code"),
        visits_site=True,
    ),
    Action(
        name="page review",
        summary="Record what a person decided about occurrences on one page: a real problem, a "
        "repeat of one, or not a problem.",
        input=PageReview,
        method="PUT",
        path="/api/scans/{scan_id:int}/pages/{page_id:int}/review",
        missing="Report #{report} has no page #{page}, or one of these is not on that page. "
        "Nothing was changed.",
        result=_page_review,
        lines=plain.page_review,
        page_text=("notes", *(f"answers[].{name}" for name in _QUOTES_THE_PAGE)),
    ),
    Action(
        name="page export",
        summary="Save the list of a report's pages as a CSV file on this computer. The answer "
        "says where it is.",
        input=OneReport,
        method="GET",
        path="/api/scans/{scan_id:int}/pages/export.csv",
        missing=_NO_REPORT,
        lines=plain.saved_file,
        page_text=_FILE_PAGE_TEXT,
        saves_file=True,
    ),
    Action(
        name="document list",
        summary="List the documents a report's pages link to, such as PDF and Word files, with "
        "what Axcess found. The ones to fix first are at the top.",
        input=DocumentList,
        method="GET",
        path="/api/scans/{scan_id:int}/documents",
        missing=_NO_REPORT,
        result=_document_list,
        lines=plain.document_list,
        page_text=("documents[].name", "documents[].url", "documents[].same_as.name"),
    ),
    Action(
        name="document show",
        summary="Show one document: the result of each check, and the pages it is on.",
        input=DocumentShow,
        method="GET",
        path="/api/scans/{scan_id:int}/documents/{file_id:int}",
        missing=_NO_DOCUMENT,
        result=_document,
        lines=plain.document,
        page_text=(
            "name",
            "url",
            "same_as.name",
            "pages[].page_url",
            "pages[].page_title",
            "pages[].ways",
        ),
    ),
    Action(
        name="document picture",
        summary="See the first page of a PDF that a page links to.",
        input=OneDocument,
        method="GET",
        path="/api/scans/{scan_id:int}/documents/{file_id:int}/thumbnail",
        missing="Document #{document} has no picture in report #{report}. Axcess makes one only of "
        "a PDF that it could read.",
        lines=plain.saved_file,
        page_text=_PICTURE_PAGE_TEXT,
        picture=lambda given: (
            f"report-{given.report}-document-{given.document}",
            f"The first page of document #{given.document}.",
        ),
    ),
    Action(
        name="document links",
        summary="Show where one page links to a document: the link's text and its place in the "
        "page code.",
        input=DocumentOnPage,
        method="GET",
        path="/api/scans/{scan_id:int}/documents/{file_id:int}/pages/{page_id:int}",
        missing=_NOT_ON_PAGE,
        result=_about_document,
        lines=plain.document_links,
        page_text=("name", "refs"),
    ),
    Action(
        name="document hidden-links",
        summary="Count the links to a document that its pages hide when they load, and say if a "
        "screen reader can still read them.",
        input=DocumentHiddenLinks,
        method="GET",
        path="/api/scans/{scan_id:int}/documents/{file_id:int}/hidden-links",
        missing=_NO_DOCUMENT,
        result=_hidden_links,
        lines=plain.document_hidden_links,
    ),
    Action(
        name="document link-states",
        summary="Show which page states of one page show links to a document that the page hid "
        "when it loaded.",
        input=DocumentOnPage,
        method="GET",
        path="/api/scans/{scan_id:int}/documents/{file_id:int}/pages/{page_id:int}/states",
        missing=_NOT_ON_PAGE,
        result=_about_document,
        lines=plain.document_link_states,
        page_text=("states[].state_key",),
    ),
    Action(
        name="image list",
        summary="List a report's images with their alt text and what Axcess found about it. The "
        "ones to fix first are at the top.",
        input=ImageList,
        method="GET",
        path="/api/scans/{scan_id:int}/images",
        missing=_NO_REPORT,
        result=_image_list,
        lines=plain.image_list,
        page_text=(
            "images[].image_url",
            "images[].sample_page_url",
            "images[].alt_text",
            "images[].image_text",
            "images[].verdict_reason",
            "images[].suggestion",
        ),
    ),
    Action(
        name="image show",
        summary="Show one image: its alt text, the text in it, and the pages it is on.",
        input=ImageShow,
        method="GET",
        path="/api/scans/{scan_id:int}/images/{image_id:int}",
        missing=_NO_IMAGE,
        result=_image,
        lines=plain.image,
        page_text=(
            "image_url",
            "sample_page_url",
            "alt_text",
            "image_text",
            "verdict_reason",
            "suggestion",
            "pages[].page_url",
            "pages[].page_title",
            "pages[].alt_texts",
        ),
    ),
    Action(
        name="image picture",
        summary="See one image of a report, such as to judge its alt text.",
        input=ImagePicture,
        method="GET",
        path="/blobs/{content_hash}",
        missing=_NO_IMAGE,
        fill=("/api/scans/{scan_id:int}/images/{image_id:int}", _picture_of_image),
        lines=plain.saved_file,
        page_text=_PICTURE_PAGE_TEXT,
        picture=lambda given: (
            f"report-{given.report}-image-{given.image_id}",
            f"The image with image_id {given.image_id}, as the scan saved it.",
        ),
    ),
    Action(
        name="image check-alt",
        summary="Ask the AI model on this computer about one image's alt text, and keep its "
        "answer. It can take a minute. A person must check the answer.",
        input=ImageCheckAlt,
        method="POST",
        path="/api/scans/{scan_id:int}/images/{image_id:int}/alt-check",
        missing=_NO_IMAGE,
        result=_image_checked,
        lines=plain.image_checked,
        page_text=(
            "image_url",
            "sample_page_url",
            "alt_text",
            "image_text",
            "verdict_reason",
            "suggestion",
        ),
    ),
    Action(
        name="image check-all-alt",
        summary="Ask the AI model on this computer to suggest alt text for every image of a report "
        "that has no suggestion yet, one at a time. It can take hours and goes on after this "
        "answer. A person must check each suggestion.",
        input=ImageCheckAllAlt,
        method="POST",
        path="/api/scans/{scan_id:int}/images/alt-check-all",
        missing=_NO_REPORT,
        result=_all_alt_checked,
        lines=plain.all_alt_checked,
    ),
    Action(
        name="image check-all-alt-status",
        summary="Say how far the AI model is with suggesting alt text for a report's images, or "
        "whether it can start.",
        input=ImageCheckAllAlt,
        method="GET",
        path="/api/scans/{scan_id:int}/images/alt-check-all",
        missing=_NO_REPORT,
        result=_all_alt_checked,
        lines=plain.all_alt_checked,
    ),
    Action(
        name="image check-all-alt-stop",
        summary="Stop suggesting alt text for a report's images. The suggestions written so far "
        "are kept.",
        input=ImageCheckAllAlt,
        method="POST",
        path="/api/scans/{scan_id:int}/images/alt-check-all/cancel",
        missing=_NO_REPORT,
        result=_all_alt_checked,
        lines=plain.all_alt_checked,
    ),
    Action(
        name="image statuses",
        summary="List the images with text in them, with the numbers and statuses they have.",
        input=ImageStatuses,
        method="GET",
        path="/api/scans/{scan_id:int}/findings",
        missing=_NO_REPORT,
        result=_image_statuses,
        lines=plain.image_statuses,
        page_text=(
            "images[].image_url",
            "images[].image_text",
            "images[].alt_text",
            "images[].page_url",
        ),
    ),
    Action(
        name="image show-text",
        summary="Show what the image text check found in one image: the text, its status, how to "
        "fix it, and its pages.",
        input=ImageShowText,
        method="GET",
        path="/api/findings/{finding_id:int}",
        missing=_NO_IMAGE_NUMBER,
        result=_image_text,
        lines=plain.image_text,
        page_text=(
            "image_url",
            "image_text",
            "ai_reason",
            "pages[].page_url",
            "pages[].alt_text",
        ),
    ),
    Action(
        name="image set-status-many",
        summary="Change the status of several images at once, such as all of one issue type.",
        input=ImageSetStatusMany,
        method="POST",
        path="/api/findings/bulk-status",
        result=_changed_many,
        lines=plain.images_changed,
    ),
    Action(
        name="image export",
        summary="Save a report's images as a ZIP file on this computer, in folders by their alt "
        "text, with a list. The answer says where it is.",
        input=OneReport,
        method="GET",
        path="/api/scans/{scan_id:int}/images/export.zip",
        missing=_NO_REPORT,
        lines=plain.saved_file,
        page_text=_FILE_PAGE_TEXT,
        saves_file=True,
    ),
    Action(
        name="image set-status",
        summary="Change the status of one image.",
        input=ImageSetStatus,
        method="POST",
        path="/api/findings/{finding_id:int}/status",
        result=_image_status,
        lines=plain.image_status,
        missing=_NO_IMAGE_NUMBER,
    ),
    Action(
        name="suggestion status",
        summary="Say whether the AI model on this computer can suggest fixes now, and why not if "
        "it cannot.",
        input=NoInput,
        method="GET",
        path="/api/suggestions/status",
        lines=plain.suggestion_status,
    ),
    Action(
        name="suggestion start",
        summary="Ask the AI model on this computer how to fix one occurrence. It can take a few "
        "minutes: the answer comes later, under the suggestion's number.",
        input=SuggestionFor,
        method="POST",
        path="/api/scans/{scan_id:int}/suggestions",
        missing="Report #{report} has no {kind} #{number} to suggest a fix for. For an image, "
        "the scan must have found a problem (can_suggest, from the page).",
        result=_suggestion,
        lines=plain.suggestion,
        page_text=_SUGGESTION_PAGE_TEXT,
    ),
    Action(
        name="suggestion show",
        summary="Show an AI suggestion: how far it is, or the fix it wrote. It can be wrong, and "
        "a person must check it.",
        input=OneSuggestion,
        method="GET",
        path="/api/scans/{scan_id:int}/suggestions/{suggestion_id:int}",
        missing=_NO_SUGGESTION,
        result=_suggestion,
        lines=plain.suggestion,
        page_text=_SUGGESTION_PAGE_TEXT,
    ),
    Action(
        name="suggestion latest",
        summary="Show the newest AI suggestion for one occurrence, when you do not know the "
        "suggestion's number.",
        input=SuggestionFor,
        method="GET",
        path="/api/scans/{scan_id:int}/occurrences/{occurrence_kind}/{occurrence_id:int}/suggestion",
        missing="Report #{report} has no AI suggestion, or there is no such report.",
        result=_latest_suggestion,
        lines=plain.suggestion,
        page_text=_SUGGESTION_PAGE_TEXT,
    ),
    Action(
        name="suggestion stop",
        summary="Stop an AI suggestion that is waiting or being written.",
        input=OneSuggestion,
        method="POST",
        path="/api/scans/{scan_id:int}/suggestions/{suggestion_id:int}/cancel",
        missing=_NO_SUGGESTION,
        result=_suggestion,
        lines=plain.suggestion,
        page_text=_SUGGESTION_PAGE_TEXT,
    ),
    Action(
        name="suggestion rate",
        summary="Record whether a person found a finished AI suggestion helpful.",
        input=SuggestionRate,
        method="POST",
        path="/api/scans/{scan_id:int}/suggestions/{suggestion_id:int}/feedback",
        missing="Report #{report} has no finished AI suggestion #{suggestion}.",
        result=_suggestion,
        lines=plain.suggestion_rated,
        page_text=_SUGGESTION_PAGE_TEXT,
    ),
    Action(
        name="ai status",
        summary="Say whether AI is on, which models it uses, and how far a download is.",
        input=AiStatus,
        method="GET",
        path="/api/ai/runtime",
        missing=_NO_AI_HERE,
        fill=("/api/ai/plan", _with_ai_setup),
        result=_ai_status,
        lines=plain.ai_status,
    ),
    Action(
        name="ai models",
        summary="List the sizes of AI models with their download size, the one that suits this "
        "computer, and the model files a person added.",
        input=NoInput,
        method="GET",
        path="/api/ai/plan",
        missing=_NO_AI_HERE,
        result=_ai_models,
        lines=plain.ai_models,
    ),
    Action(
        name="ai download",
        summary="Download the AI models of one size, a few gigabytes, then turn AI on with them. "
        "It also goes on with a download that was paused. It answers at once, and the download "
        "goes on.",
        input=AiDownload,
        method="POST",
        path="/api/ai/install",
        missing=_NO_AI_HERE,
        result=_ai_download,
        lines=plain.ai_download,
        visits_site=True,
    ),
    Action(
        name="ai pause-download",
        summary="Pause the download of AI models. What is already downloaded is kept.",
        input=NoInput,
        method="DELETE",
        path="/api/ai/install",
        missing=_NO_AI_HERE,
        result=_ai_download,
        lines=plain.ai_download,
    ),
    Action(
        name="ai turn",
        summary="Turn AI on or off. It downloads nothing and deletes nothing.",
        input=AiTurn,
        method="PUT",
        path="/api/ai/preferences",
        missing=_NO_AI_HERE,
        result=_ai_turned,
        lines=plain.ai_turned,
        slow=True,
    ),
    Action(
        name="ai start",
        summary="Start the AI service again when AI is on and the service has stopped.",
        input=AiStart,
        method="POST",
        path="/api/ai/runtime/start",
        missing=_NO_AI_HERE,
        result=_ai_started,
        lines=plain.ai_started,
        slow=True,
    ),
    Action(
        name="ai graphics-card-only",
        summary="Choose whether AI runs on the graphics card only. AI that is running starts "
        "again, so look at its status afterwards.",
        input=AiGraphicsCardOnly,
        method="PUT",
        path="/api/ai/preferences",
        missing=_NO_AI_HERE,
        result=_ai_graphics,
        lines=plain.ai_graphics,
        slow=True,
    ),
    Action(
        name="ai add-my-model",
        summary="Copy a model file (GGUF) that you have into Axcess. Nothing uses it yet.",
        input=AiAddMyModel,
        method="PUT",
        path="/api/ai/my-models",
        missing=_NO_AI_HERE,
        fill=("/api/ai/plan", _model_of_addon),
        result=_my_model_added,
        lines=plain.ai_model_added,
        sends_file=True,
        slow=True,
    ),
    Action(
        name="ai use-my-model",
        summary="Use a model file that a person added to Axcess, instead of a size. Leave its "
        "answer settings out for the most predictable answers, or copy them from the model's own "
        "page.",
        input=AiUseMyModel,
        method="POST",
        path="/api/ai/my-models/use",
        missing=_NO_AI_HERE,
        fill=("/api/ai/plan", _my_model),
        result=_ai_models,
        lines=plain.ai_own_model_used,
        slow=True,
    ),
    Action(
        name="ai remove",
        summary="Turn AI off and delete the AI program, models and model files that Axcess keeps. "
        "Reports are not changed.",
        input=NoInput,
        method="DELETE",
        path="/api/ai",
        missing=_NO_AI_HERE,
        result=_ai_removed,
        lines=plain.ai_removed,
        confirm=lambda _given: (
            "Remove AI features? This turns AI off and deletes the AI files Axcess keeps: what it "
            "downloaded, and its copies of your own model files. Reports are not changed."
        ),
        for_good=True,
    ),
    Action(
        name="coverage list",
        summary="List the WCAG criteria, Level A and AA, with what Axcess checks for each and what "
        "a person must check.",
        input=CoverageList,
        method="GET",
        path="/api/coverage/checks",
        result=_coverage_list,
        lines=plain.coverage_list,
    ),
    Action(
        name="coverage show",
        summary="Show how Axcess checks one WCAG criterion: its rules, and what is left for a "
        "person.",
        input=CoverageShow,
        method="GET",
        path="/api/coverage/checks",
        result=_coverage,
        lines=plain.coverage,
    ),
    Action(
        name="coverage found",
        summary="Count which checks found the occurrences in this computer's complete reports, "
        "and estimate how many problems they missed.",
        input=CoverageFound,
        method="GET",
        path="/api/coverage/found",
        missing=_NO_REPORT,
        result=_coverage_found,
        lines=plain.coverage_found,
        page_text=("axe_rules[].help", "manual_review.scans[].seed_url"),
    ),
    Action(
        name="coverage roadmap",
        summary="Show the checks Axcess has and the ones still to be built.",
        input=NoInput,
        method="GET",
        path="/api/tracking",
        result=_roadmap,
        lines=plain.roadmap,
    ),
    Action(
        name="sign-in open",
        summary="Open a browser window on this computer, where a person signs in to the site to "
        "scan. The scan starts later, when they say they are signed in. Only when the site owner "
        "allows it, with a test account that has only the access it needs.",
        input=SignInOpen,
        method="POST",
        path="/api/local-login-scans",
        missing="There is no report #{settings_of} to take settings from.",
        fill=("/api/scans/{scan_id:int}/settings", _with_settings_of),
        confirm=lambda _given: (
            "Does the site owner allow this scan, and will you sign in with a test account that "
            "has only the access it needs? You type your password into the website, never into "
            "Axcess."
        ),
        result=_sign_in,
        lines=plain.sign_in,
        visits_site=True,
    ),
    Action(
        name="sign-in status",
        summary="Show the sign-in that is waiting on this computer, if there is one.",
        input=NoInput,
        method="GET",
        path="/api/local-sign-ins/current",
        result=_current_sign_in,
        lines=plain.current_sign_in,
    ),
    Action(
        name="sign-in show",
        summary="Show one sign-in by its ID, also when it has ended, with the reason.",
        input=OneSignIn,
        method="GET",
        path="/api/local-sign-ins/{sign_in_id}",
        missing=_SIGN_IN_ENDED,
        result=_sign_in,
        lines=plain.sign_in,
    ),
    Action(
        name="sign-in start-scan",
        summary="Start the scan, once the person has said that they are signed in. It makes a new "
        "report, or adds to the one that scan continue opened this sign-in for.",
        input=WaitingSignIn,
        method="POST",
        path="/api/local-sign-ins/{sign_in_id}/start",
        missing=_SIGN_IN_ENDED,
        fill=_FILL_SIGN_IN,
        result=_started,
        lines=plain.signed_in_scan_started,
        visits_site=True,
    ),
    Action(
        name="sign-in reopen-window",
        summary="Open the sign-in window again after it was closed. Axcess has kept the sign-in.",
        input=WaitingSignIn,
        method="POST",
        path="/api/local-sign-ins/{sign_in_id}/reopen",
        missing=_SIGN_IN_ENDED,
        fill=_FILL_SIGN_IN,
        result=_sign_in,
        lines=plain.sign_in,
        visits_site=True,
    ),
    Action(
        name="sign-in open-google",
        summary="Open the second window, where the person signs in to Google, for a scan that "
        "asked for it. Do this when they are signed in to the site.",
        input=WaitingSignIn,
        method="POST",
        path="/api/local-sign-ins/{sign_in_id}/google",
        missing=_SIGN_IN_ENDED,
        fill=_FILL_SIGN_IN,
        result=_sign_in,
        lines=plain.sign_in,
        visits_site=True,
    ),
    Action(
        name="sign-in reopen-google",
        summary="Open the second window, for Google, again after it was closed.",
        input=WaitingSignIn,
        method="POST",
        path="/api/local-sign-ins/{sign_in_id}/google/reopen",
        missing=_SIGN_IN_ENDED,
        fill=_FILL_SIGN_IN,
        result=_sign_in,
        lines=plain.sign_in,
        visits_site=True,
    ),
    Action(
        name="sign-in cancel",
        summary="Cancel a sign-in. Axcess closes its windows and forgets it. No scan is made.",
        input=WaitingSignIn,
        method="POST",
        path="/api/local-sign-ins/{sign_in_id}/cancel",
        missing=_SIGN_IN_ENDED,
        fill=_FILL_SIGN_IN,
        result=_sign_in,
        lines=plain.sign_in,
        for_good=True,
    ),
    Action(
        name="sign-in scan-status",
        summary="Say whether a scan that started from a sign-in is still signed in, and what went "
        "wrong if it ended.",
        input=OneReport,
        method="GET",
        path="/api/local-login-scans/{scan_id:int}",
        missing="There is no report #{report}, or the person does not let programs use reports "
        "made with a sign-in (in the app: Settings, Command and AI agents).",
        result=_sign_in_scan,
        lines=plain.sign_in_scan,
    ),
    Action(
        name="google-sign-in status",
        summary="Show the Google sign-in that is waiting on this computer, if there is one.",
        input=NoInput,
        method="GET",
        path="/api/google-sign-ins/current",
        result=_current_sign_in,
        lines=plain.current_sign_in,
    ),
    Action(
        name="google-sign-in show",
        summary="Show one Google sign-in by its ID, also when it has ended, with the reason.",
        input=OneSignIn,
        method="GET",
        path="/api/google-sign-ins/{sign_in_id}",
        missing=_SIGN_IN_ENDED,
        result=_sign_in,
        lines=plain.google_sign_in,
    ),
    Action(
        name="google-sign-in start-scan",
        summary="Start the scan, once the person has said that they are signed in to Google. It "
        "makes a new report, or continues the report the sign-in was opened for.",
        input=WaitingSignIn,
        method="POST",
        path="/api/google-sign-ins/{sign_in_id}/start",
        missing=_SIGN_IN_ENDED,
        fill=_FILL_GOOGLE_SIGN_IN,
        result=_started,
        lines=plain.signed_in_scan_started,
        visits_site=True,
    ),
    Action(
        name="google-sign-in reopen-window",
        summary="Open the Google window again after it was closed. Axcess has kept the sign-in.",
        input=WaitingSignIn,
        method="POST",
        path="/api/google-sign-ins/{sign_in_id}/reopen",
        missing=_SIGN_IN_ENDED,
        fill=_FILL_GOOGLE_SIGN_IN,
        result=_sign_in,
        lines=plain.google_sign_in,
        visits_site=True,
    ),
    Action(
        name="google-sign-in cancel",
        summary="Cancel a Google sign-in. Axcess signs out of Google and deletes that browser's "
        "data. No scan is made.",
        input=WaitingSignIn,
        method="POST",
        path="/api/google-sign-ins/{sign_in_id}/cancel",
        missing=_SIGN_IN_ENDED,
        fill=_FILL_GOOGLE_SIGN_IN,
        result=_sign_in,
        lines=plain.google_sign_in,
        for_good=True,
    ),
    Action(
        name="scan start",
        summary="Start a scan of a website that needs no sign-in. It makes a new report. "
        "While another scan runs, it waits in line and starts when the scans before it end.",
        input=ScanStart,
        method="POST",
        path="/api/scans",
        result=_started,
        lines=plain.scan_started,
        missing="There is no report #{settings_of} to take settings from.",
        fill=("/api/scans/{scan_id:int}/settings", _with_settings_of),
        visits_site=True,
    ),
    Action(
        name="scan check-address",
        summary="Say which part of a website a scan from this address would cover. It does not "
        "visit the site.",
        input=AddressCheck,
        method="GET",
        path="/api/scope-preview",
        result=_address_checked,
        lines=plain.address_checked,
    ),
    Action(
        name="scan alfa-ready",
        summary="Say whether the second rule check tool, Alfa, can be used in a scan.",
        input=NoInput,
        method="GET",
        path="/api/capabilities/alfa",
        lines=plain.alfa_ready,
    ),
    Action(
        name="scan ai-ready",
        summary="Say whether a scan can read text in images (OCR), and use an AI model on this "
        "computer for images and for wording.",
        input=NoInput,
        method="GET",
        path="/api/capabilities/local-analysis",
        lines=plain.scan_ai_ready,
    ),
    Action(
        name="scan sign-in-ready",
        summary="Say whether a scan of a site that needs a sign-in can be made here.",
        input=NoInput,
        method="GET",
        path="/api/capabilities/protected-scans",
        result=_sign_in_ready,
        lines=plain.sign_in_ready,
    ),
    Action(
        name="scan continue",
        summary="Continue a scan: visit the pages a report found but did not visit, and check the "
        "documents it did not check (over its limits, or not reached before it ended), and add "
        "them to the same report. While another scan runs, it waits in line. For a report made "
        "with a sign-in to the site, it opens the sign-in window again first, and the scan goes on "
        "once the person has said that they are signed in.",
        input=ContinueScan,
        method="POST",
        path="/api/scans/{scan_id:int}/continue",
        missing=_NO_REPORT,
        result=_started,
        lines=plain.scan_continued,
        confirm=lambda given: (
            f"Continue report #{given.report}? Axcess "
            + {
                (True, True): "visits the pages this report found but did not visit and "
                "checks the documents it did not check",
                (True, False): "visits the pages this report found but did not visit",
                (False, True): "checks the documents this report did not check",
                (False, False): "has nothing to do: choose pages, documents or both",
            }[(given.pages, given.documents)]
            + ", with the settings it started with and the limits you gave, and adds them to "
            "the same report."
            + (
                " First a Google window opens on this computer for a person to sign in. The "
                "report then counts as made with a sign-in."
                if given.google_sign_in
                else ""
            )
        ),
        visits_site=True,
    ),
    Action(
        name="scan status",
        summary="Show how far a scan is.",
        input=ScanStatus,
        method="GET",
        path="/api/scans/{scan_id:int}",
        missing=_NO_REPORT,
        result=_scan_status,
        lines=plain.report,
        page_text=_REPORT_PAGE_TEXT,
        fill=("/api/scans", _running_or_newest),
    ),
    Action(
        name="scan waiting",
        summary="Show the scan running now and the scans waiting to start after it, in order.",
        input=NoInput,
        method="GET",
        path="/api/scan-queue",
        result=_scan_line,
        lines=plain.scan_line,
        page_text=("running_address", "waiting"),
    ),
    Action(
        name="scan cancel-waiting",
        summary="Cancel a scan that is waiting to start, before it starts. Nothing was "
        "saved for it, so no report changes.",
        input=WaitingScan,
        method="POST",
        path="/api/scan-queue/{waiting_id:int}/cancel",
        missing="This scan is not waiting any more. It may have started: axcess scan waiting",
        result=_cancelled_waiting,
        lines=plain.waiting_cancelled,
        confirm=lambda given: (
            f"Cancel waiting scan {given.waiting}? It will not start, and its settings are "
            "not kept."
        ),
        for_good=True,
    ),
    Action(
        name="scan skip-bot-checks",
        summary="Skip bot checks: a scan that waits at one goes on without passing it, "
        "and does not wait at another. A person passes a bot check in the scan's browser window, "
        "and the scan goes on by itself, so use this only when it cannot be passed.",
        input=OneReport,
        method="POST",
        path="/api/scans/{scan_id:int}/bot-check/skip",
        missing=_NO_REPORT,
        result=_skipped_bot_checks,
        lines=plain.bot_checks_skipped,
    ),
    Action(
        name="scan stop",
        summary="Stop a scan. The report keeps the pages already saved.",
        input=OneReport,
        method="POST",
        path="/api/scans/{scan_id:int}/cancel",
        missing=_NO_REPORT,
        result=_stopped,
        lines=plain.scan_stopped,
        confirm=lambda given: (
            f"Stop the scan of report #{given.report}? Axcess will not check the pages that "
            "are still waiting."
        ),
        for_good=True,
    ),
)
