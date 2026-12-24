"""What the exports say of one occurrence: how sure Axcess is, and how to fix it.

One set of words for the Jira tickets and the Markdown inventory. The group
and the steps are the ones Issues shows (``issues.IssueType``), so an export
cannot call "Not sure" what Issues calls "Mostly sure".
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache

from audit.exports.audit_report import card_markdown
from audit.exports.collector import ExportA11yFinding, ExportFinding
from audit.labels import REVIEW_LANE_LABELS, ReviewLane

# What a person decided. It wins over how sure Axcess is.
_DECIDED = {
    "in_progress": "Confirmed as a problem; fix planned",
    "remediated": "Confirmed as a problem; marked fixed",
    "accepted_risk": "Confirmed as a problem; risk accepted",
    "false_positive": "Checked, not a problem",
}

# What to do about each group, as on the issue page: what is Measured or Not
# sure is confirmed by a person before it is fixed or called a WCAG failure.
# Short, for a ticket and a table row. ``labels.REVIEW_LANE_HELP`` says it in full.
_NEXT: dict[ReviewLane, str] = {
    "likely_barrier": "look at it on the page, then fix it",
    "measured": "a person must confirm it on the page; not a WCAG failure until then",
    "expert_review": "a person must decide; not a WCAG failure until then",
    "informational": "not a problem to fix",
}


def outcome(finding: ExportFinding | ExportA11yFinding) -> str:
    """What a person decided, or how sure Axcess is and what to do next."""
    lane = finding.review_lane
    return _DECIDED.get(finding.status) or f"{REVIEW_LANE_LABELS[lane]}: {_NEXT[lane]}"


def how_to_fix(finding: ExportA11yFinding) -> tuple[str, ...]:
    """A heading and the steps, as lines of Markdown. () when there is nothing to do.

    Until a person confirms a result that needs it, the heading says so, in
    the issue page's words.
    """
    confirmed = finding.status == "in_progress"
    if not finding.how_to_fix or (finding.status in _DECIDED and not confirmed):
        return ()
    heading = "How to fix it"
    if not confirmed and finding.review_lane != "likely_barrier":
        heading += " if it is confirmed"
    return _under(heading, finding.how_to_fix)


# Kept, because a report has a few hundred of these and over 100,000 occurrences.
@lru_cache(maxsize=1024)
def _under(heading: str, steps: tuple[str, ...]) -> tuple[str, ...]:
    lines = numbered([card_markdown(step) for step in steps])
    if len(lines) == 1:
        return (f"**{heading}:** {lines[0]}",)
    return (f"**{heading}:**", *lines)


def numbered(steps: Sequence[str]) -> list[str]:
    """The steps, numbered when there is more than one."""
    if len(steps) == 1:
        return list(steps)
    return [f"{number}. {step}" for number, step in enumerate(steps, start=1)]
