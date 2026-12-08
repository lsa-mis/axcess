"""User-facing names for features and issue categories, in one place.

Stored data, API fields, and code keep their stable internal keys
(``interaction``, ``dom_state_count``, ``page_dom_states``,
``likely_barrier``, ...). What a reader sees is looked up here, so the web
API, the exports, and the CLI cannot drift into different names for the same
thing. The React client mirrors these in ``frontend/src/lib/labels.ts``; keep
the two in step.

"Click-Through" is the one name for the feature that operates a page's
controls (menus, tabs, dialogs, disclosures) and re-checks the content they
reveal. What it reaches is a "page state opened by clicking", in the term
docs/plain-language.md sets for how a page looked at one moment. Earlier copy
called these "DOM states", "interaction states", "click-through DOM state
discovery", "Click-Through states" and "views opened by clicking"; none of
those should reach a reader. src/audit/web/frontend/src/lib/labels.ts mirrors
these words.
"""

from __future__ import annotations

from typing import Literal

# --------------------------------------------------------------------------
# Click-Through.
# --------------------------------------------------------------------------

CLICK_THROUGH = "Click-Through"
# A page state reached by operating a control, in words that need no
# glossary. Lower case, for use mid-sentence; a heading or a table column
# uses CLICK_THROUGH_STATES_LABEL.
CLICK_THROUGH_STATE = "page state opened by clicking"
CLICK_THROUGH_STATES = "page states opened by clicking"
CLICK_THROUGH_STATES_LABEL = "Page states opened by clicking"


def click_through_states(count: int) -> str:
    """``"1 page state opened by clicking"`` / ``"3 page states opened by clicking"``."""
    return f"{count} {CLICK_THROUGH_STATE if count == 1 else CLICK_THROUGH_STATES}"


# --------------------------------------------------------------------------
# Finding types: which family of checks produced an issue's evidence.
# --------------------------------------------------------------------------

FindingType = Literal["wcag", "click_through", "alt_text"]
FINDING_TYPES: tuple[FindingType, ...] = ("wcag", "click_through", "alt_text")

FINDING_TYPE_LABELS: dict[FindingType, str] = {
    "wcag": "At page load",
    "click_through": "After clicking",
    "alt_text": "In an image",
}

FINDING_TYPE_HELP: dict[FindingType, str] = {
    "wcag": (
        "Found when the page first loads. It can come from a rule check, a browser check "
        "(such as the keyboard check), or the AI review."
    ),
    "click_through": (
        "Found only after Axcess clicked something that opens more of the page, such as a "
        "menu, a tab, or a pop-up window (dialog). To see the problem yourself, click the "
        "same thing. Axcess never clicks links."
    ),
    "alt_text": (
        "Found by the image text check. It looks at words inside an image and compares them "
        "to the image's text description (alt text), which a screen reader reads aloud."
    ),
}

# --------------------------------------------------------------------------
# Review lanes: how much confidence an issue's evidence carries.
# --------------------------------------------------------------------------

ReviewLane = Literal["likely_barrier", "measured", "expert_review", "informational"]
REVIEW_LANES: tuple[ReviewLane, ...] = (
    "likely_barrier",
    "measured",
    "expert_review",
    "informational",
)
# What the Issues page shows when it opens: every level. From 2026-11-10 the
# page opened on Mostly sure and Measured only; on 2026-11-13 the developer
# asked for every issue type in the table, with a note over it that says what
# Not sure and For information mean (routes/Issues.tsx, ``AllIssuesNote``).
# The counts beside "Issue types" follow this, so they are the whole report.
DEFAULT_REVIEW_LANES: tuple[ReviewLane, ...] = REVIEW_LANES

REVIEW_LANE_LABELS: dict[ReviewLane, str] = {
    "likely_barrier": "Mostly sure",
    "measured": "Measured",
    "expert_review": "Not sure",
    "informational": "For information",
}

REVIEW_LANE_HELP: dict[ReviewLane, str] = {
    "likely_barrier": (
        "A rule check (axe or Alfa) failed. These checks follow fixed rules, so they give "
        "the same result every time. Look at each occurrence on the page, fix it, test the fix, "
        "then scan again to see if it is still found."
    ),
    "measured": (
        "The browser measured this on the page. No AI was used. A measurement can still "
        "miss how a person uses the page, so check each occurrence before you report it."
    ),
    "expert_review": (
        "Axcess found a possible problem, but it cannot be certain. This happens with "
        "checks such as the AI review, the image text check, or a rule check that cannot "
        "decide. A person must decide whether it is a real problem before you report it."
    ),
    "informational": (
        "Recorded for context. This is not a problem to fix. For example, an image whose "
        "text description (alt text) already matches the words in the image."
    ),
}


# --------------------------------------------------------------------------
# Check types.
# --------------------------------------------------------------------------

#: Each check that stores occurrences, by its stored key (``pipeline``).
#: ``image`` is the image text check, stored in ``findings``; every other
#: check stores its occurrences in ``page_a11y_findings``.
#: ``protected_image`` is the hosted sign-in service's image text check.
CheckType = Literal[
    "axe",
    "alfa",
    "keyboard",
    "responsive",
    "focus",
    "visual",
    "forms",
    "markup",
    "semantic",
    "image",
    "protected_image",
]

#: Every check type, in the order a report lists them. The one list: the
#: issue list, the exports and Compare reports read it, so a new check
#: cannot be known to one and missing from another. The form error check
#: was once added to the issue list only, and the exported audit report then
#: looked its occurrences up in the image table and showed no page for them.
CHECK_TYPES: tuple[CheckType, ...] = (
    "axe",
    "alfa",
    "keyboard",
    "responsive",
    "focus",
    "visual",
    "forms",
    "markup",
    "semantic",
    "image",
    "protected_image",
)

#: The check types whose occurrences are stored per page, in
#: ``page_a11y_findings``: every type but the image text check.
PAGE_CHECK_TYPES: tuple[CheckType, ...] = tuple(t for t in CHECK_TYPES if t != "image")

#: Each check by its interface name, with the tool in parentheses where it
#: helps (docs/plain-language.md). Mirrors ``CHECK_LABEL`` in
#: ``web/frontend/src/lib/terms.ts`` (``tests/unit/test_check_types.py``
#: keeps them in step), so the app, the exports and the hosted service's
#: export name a check the same way. The exports used to keep their own
#: names ("Semantic analyzer", "Keyboard probe", "per-criterion LLM
#: analyzer") long after the app had changed them.
CHECK_LABEL: dict[str, str] = {
    "axe": "Rule check (axe)",
    "alfa": "Rule check (Alfa)",
    "keyboard": "Keyboard check",
    "responsive": "Zoom and layout check",
    "focus": "Focus check",
    "visual": "Motion and reading-order check",
    "forms": "Form error check",
    "markup": "Page code check",
    "semantic": "AI review",
    "image": "Image text check",
    "protected_image": "Image text check",
}


# --------------------------------------------------------------------------
# Statuses, for the ``axcess`` command's plain output.
# --------------------------------------------------------------------------

#: An occurrence's review status. Mirrors ``STATUS_LABEL`` in
#: ``web/frontend/src/lib/terms.ts``, as do the two below with
#: ``SCAN_STATUS_LABEL`` and ``SCAN_END_LABEL``
#: (``tests/unit/test_action_labels.py`` keeps them in step).
STATUS_LABEL: dict[str, str] = {
    "new": "New",
    "reviewing": "Reviewing",
    "in_progress": "In progress",
    "remediated": "Fixed",
    "accepted_risk": "Accepted risk",
    "false_positive": "Not a problem",
}

SCAN_STATUS_LABEL: dict[str, str] = {
    "running": "Scanning",
    "completed": "Complete",
    "failed": "Failed",
    "interrupted": "Stopped",
}

#: An interrupted scan that Continue scan can carry on.
SCAN_NOT_FINISHED_LABEL = "Not finished"

SCAN_END_LABEL: dict[str, str] = {
    "running": "Still scanning",
    "all_found": "Visited every page it was allowed to",
    "page_limit": "Stopped at its page limit",
    "stopped": "Stopped before the scan finished",
    "failed": "Failed before the scan finished",
}


# --------------------------------------------------------------------------
# Files and comparisons, for the ``axcess`` command's plain output.
# --------------------------------------------------------------------------

#: The files the Export panel offers. Mirrors ``EXPORT_FORMAT_LABEL`` in
#: ``web/frontend/src/lib/terms.ts``.
EXPORT_FORMAT_LABEL: dict[str, str] = {
    "xlsx": "Issue types with fixes (Excel)",
    "its": "ITS technical review (Excel)",
    "audit": "Written report (Markdown)",
    "brief": "Fix brief for a coding agent (Markdown)",
    "csv": "Occurrence list (CSV)",
    "json": "All report data (JSON)",
}

#: What happened to an issue type between two reports, in the order What
#: changed lists them. Mirrors ``CHANGE_LABEL`` in
#: ``web/frontend/src/components/compare/ChangeTag.tsx``.
CHANGE_LABEL: dict[str, str] = {
    "new": "New",
    "remaining": "Still found",
    "resolved": "No longer found",
}


# --------------------------------------------------------------------------
# Manual checks and the expert review, for the ``axcess`` command.
# --------------------------------------------------------------------------

#: What a person found for one WCAG criterion. Mirrors ``OUTCOME_LABELS`` in
#: ``web/frontend/src/routes/ProtectedManualChecks.tsx``, the one screen with
#: manual checks.
MANUAL_RESULT_LABEL: dict[str, str] = {
    "not_started": "Not started",
    "pass": "Pass",
    "fail": "Fail",
    "not_tested": "Not tested",
    "needs_follow_up": "Needs follow-up",
}

#: How far the expert review of a report is. No screen shows it yet.
EXPERT_REVIEW_LABEL: dict[str, str] = {
    "draft": "Draft",
    "in_progress": "In progress",
    "completed": "Complete",
}
