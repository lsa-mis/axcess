"""Rules and data classes for the page code check (``pipeline='markup'``).

The page code check reads the rendered page code (DOM) after the rule check
(axe) and reports patterns axe-core does not: each rule is one question about
the page code with a yes-or-no answer, asked in the browser
(``audit.analyzer.markup.probe``). Findings persist through the same
``upsert_*`` path as the focus and keyboard checks, with a
``pipeline='markup'`` discriminator.

Each rule's facts are in :data:`RULES`. How sure Axcess is of it, its title and
its guidance card are in ``report.yaml`` beside this file.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Literal

from audit.browser_checks import words

PIPELINE = "markup"

# Results kept per rule per page. A page with more is a template problem; the
# first 50 show it, and the rest are the same fix.
MAX_RESULTS_PER_RULE = 50
# Element code (HTML) kept per occurrence, the same cap as the rule check's.
MAX_SNIPPET_CHARS = 4000


@dataclass(frozen=True)
class MarkupRule:
    """One question the page code check asks.

    ``criterion_sc`` is None for a best practice that no WCAG criterion
    requires; the issue then shows Best practice.
    """

    rule_id: str
    criterion_sc: str | None
    wcag_scs: str | None
    wcag_level: Literal["A", "AA", "AAA"] | None
    impact: Literal["critical", "serious", "moderate", "minor"]
    help_url: str
    max_results: int = MAX_RESULTS_PER_RULE


RULE_PLACEHOLDER_ONLY = "markup-placeholder-only"
RULE_LABEL_FOR_MISSING = "markup-label-for-missing"
RULE_TITLE_REPEATS_TEXT = "markup-title-repeats-text"
RULE_STYLED_AS_HEADING = "markup-styled-as-heading"
# Results kept per page for the heading guess, fewer than the other rules':
# it is a guess, and a page with more is one template to look at.
MAX_STYLED_HEADINGS = 20

# Each rule, by id; ``probe._RULE_JS`` holds the code that asks each rule's
# question, under the same id.
RULES: dict[str, MarkupRule] = {
    # WCAG 3.3.2, and 1.3.1: a field whose only name is its placeholder. axe's
    # ``label`` rule accepts a placeholder as the field's name, so axe never
    # reports it. W3C WAI forms tutorial, "Instructions"
    # (https://www.w3.org/WAI/tutorials/forms/instructions/), paraphrased:
    # placeholder text is not a replacement for a label.
    RULE_PLACEHOLDER_ONLY: MarkupRule(
        rule_id=RULE_PLACEHOLDER_ONLY,
        criterion_sc="3.3.2",
        wcag_scs="3.3.2,1.3.1",
        wcag_level="A",
        impact="serious",
        help_url="https://www.w3.org/WAI/WCAG22/Understanding/labels-or-instructions.html",
    ),
    # WCAG 1.3.1: a <label for> whose for value names no element, or one a
    # label cannot name, so the label is tied to nothing. axe reports the
    # field the label leaves unnamed (its ``label`` rule), never the label, so
    # this is the label's own occurrence and the fix points at it.
    RULE_LABEL_FOR_MISSING: MarkupRule(
        rule_id=RULE_LABEL_FOR_MISSING,
        criterion_sc="1.3.1",
        wcag_scs="1.3.1",
        wcag_level="A",
        impact="moderate",
        help_url="https://www.w3.org/WAI/WCAG22/Understanding/info-and-relationships.html",
    ),
    # Best practice, no WCAG criterion: a title that says exactly what the
    # control's own visible text says. Some screen readers read both, so the
    # name is heard twice.
    RULE_TITLE_REPEATS_TEXT: MarkupRule(
        rule_id=RULE_TITLE_REPEATS_TEXT,
        criterion_sc=None,
        wcag_scs=None,
        wcag_level=None,
        impact="minor",
        help_url="https://www.w3.org/TR/html-aam-1.0/",
    ),
    # WCAG 1.3.1, failure F2 (using changes in text presentation to convey
    # information without using the appropriate markup): a short line that is
    # bold or large and comes before more content, but is not a heading.
    RULE_STYLED_AS_HEADING: MarkupRule(
        rule_id=RULE_STYLED_AS_HEADING,
        criterion_sc="1.3.1",
        wcag_scs="1.3.1",
        wcag_level="A",
        impact="moderate",
        help_url="https://www.w3.org/WAI/WCAG22/Techniques/failures/F2",
        max_results=MAX_STYLED_HEADINGS,
    ),
}


@dataclass(frozen=True)
class MarkupFinding:
    """One element the page code check flagged, as an occurrence.

    ``target_selector`` is stored for the page inspector, which outlines the
    element with it; the interface shows the element code (HTML) instead.
    """

    rule_id: str
    target_selector: str
    html_snippet: str
    failure_summary: str

    @property
    def rule(self) -> MarkupRule:
        return RULES[self.rule_id]

    @property
    def target_hash(self) -> str:
        """Dedupe key, stable across rescans of the same page and element."""
        h = hashlib.sha256()
        for part in (self.rule_id, self.target_selector, self.html_snippet[:200]):
            h.update(part.encode("utf-8", errors="replace"))
            h.update(b"\x00")
        return h.hexdigest()

    def to_repo_kwargs(self) -> dict[str, Any]:
        """Kwargs for ``repo.upsert_check_finding``, the row format the other
        browser checks use."""
        rule = self.rule
        return {
            "rule_id": self.rule_id,
            "wcag_sc": rule.criterion_sc,
            "wcag_scs": rule.wcag_scs,
            "wcag_level": rule.wcag_level,
            "impact": rule.impact,
            "help": words(PIPELINE).title(self.rule_id, rule.criterion_sc),
            "help_url": rule.help_url,
            "target_selector": self.target_selector,
            "failure_summary": self.failure_summary,
            "html_snippet": self.html_snippet[:MAX_SNIPPET_CHARS],
            "target_hash": self.target_hash,
            "pipeline": PIPELINE,
            "criterion_sc": rule.criterion_sc,
        }
