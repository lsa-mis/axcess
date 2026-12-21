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
# An occurrence's review status.
# --------------------------------------------------------------------------

# Mirrors STATUS_LABEL in frontend/src/lib/terms.ts, so a file names a status
# as the report does. A status is a person's decision; Axcess checks none of
# them.
STATUS_LABELS: dict[str, str] = {
    "new": "New",
    "reviewing": "Reviewing",
    "in_progress": "In progress",
    "remediated": "Fixed",
    "accepted_risk": "Accepted risk",
    "false_positive": "Not a problem",
}

# --------------------------------------------------------------------------
# How a scan ended, and the pages it found but did not visit.
# --------------------------------------------------------------------------

# Mirrors SCAN_END_LABEL in frontend/src/lib/terms.ts. These say what the
# scan did, never "partial" or "full": a scan stopped after 100 pages covers
# more than one that completed at a 10-page limit (AGENTS.md, "Product and
# operating model"). The keys are ``audit.db.reports.EndReason``.
SCAN_END_LABELS: dict[str, str] = {
    "running": "Still scanning",
    "all_found": "Visited every page it was allowed to",
    "page_limit": "Stopped at its page limit",
    "stopped": "Stopped before the scan finished",
    "failed": "Failed before the scan finished",
}


def _pages(count: int) -> str:
    return f"{count:,} {'page' if count == 1 else 'pages'}"


def scan_end_text(ended: str, page_limit: int | None) -> str:
    """How the scan ended, with the page limit's number when it stopped there.

    "Stopped at its page limit of 10 pages". Mirrors ``endText`` in
    frontend/src/components/ReportSummary.tsx.
    """
    words = SCAN_END_LABELS.get(ended, ended)
    if ended == "page_limit" and page_limit is not None:
        return f"{words} of {_pages(page_limit)}"
    return words


def unvisited_pages_text(
    *, page_limit: int, depth_limit: int, blocked: int, stopped: int
) -> str | None:
    """Pages a scan found but did not visit, by reason; None when there are none.

    Mirrors ``unvisitedPagesText`` in frontend/src/lib/labels.ts, which
    records why the reasons are named and ordered as they are. The caller
    says "Not recorded" for a report from before these pages were counted: a
    missing count is a limitation, never zero.
    """
    total = page_limit + depth_limit + blocked + stopped
    if total == 0:
        return None
    reasons = [
        f"{page_limit:,} over the page limit" if page_limit > 0 else None,
        f"{depth_limit:,} beyond the link depth" if depth_limit > 0 else None,
        (
            f"{blocked:,} blocked by robots.txt or by links a scan never follows, such as Sign out"
            if blocked > 0
            else None
        ),
        f"{stopped:,} not reached before the scan ended" if stopped > 0 else None,
    ]
    named = [reason for reason in reasons if reason is not None]
    # One reason already carries the total.
    if len(named) == 1:
        return named[0]
    return f"{_pages(total)}: {', '.join(named)}"


# --------------------------------------------------------------------------
# The LSA audit report: the Excel download, and the sheets it holds.
# --------------------------------------------------------------------------

# The download's name in the Export panel. Mirrors EXPORT_FORMAT_LABEL.xlsx
# in frontend/src/lib/terms.ts. The sheet names live here, not in the
# renderer, so another export (the Written report) can point a reader at a
# sheet without importing the code that builds it.
LSA_REPORT = "LSA audit report (Excel)"
LSA_SHEET_COVER = "Cover Sheet"
LSA_SHEET_SUMMARY = "Summary"
LSA_SHEET_ISSUES = "Issues Overview"
LSA_SHEET_REFERENCE = "Reference"
LSA_SHEET_AGENT = "AI agent data"
LSA_SHEET_ABOUT = "About this file"
LSA_SHEET_CRITERIA = "Criterion details"
LSA_SHEET_CRITERION_LISTS = "Criterion lists"
