"""Data classes for the responsive/zoom probe.

Mirrors the keyboard package (``audit.analyzer.keyboard.base``) so the
orchestrator persists responsive findings through the same
``upsert_axe_violation(**finding.to_repo_kwargs())`` path with zero
per-pipeline branching. Unlike the keyboard probe (one SC), this probe
spans three success criteria, so the SC/level/help fields are set per
finding by the probe rather than fixed at the class level.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

from audit.analyzer.browser_check_finding import UNDERSTANDING_INDEX, BrowserCheckFinding

# Rule ids, narrow, grep-able, and prefixed so `issues.py` can route
# the pipeline label the same way it does for `keyboard-trap-*`.
RULE_REFLOW = "responsive-reflow-overflow"  # SC 1.4.10 at 320px
RULE_TEXT_CLIPPED = "responsive-text-clipped"  # SC 1.4.4 zoom proxy
RULE_SPACING_CLIPPED = "responsive-text-spacing-clipped"  # SC 1.4.12

# Canonical WCAG "Understanding" pages per criterion.
HELP_URLS = {
    "1.4.4": "https://www.w3.org/WAI/WCAG21/Understanding/resize-text.html",
    "1.4.10": "https://www.w3.org/WAI/WCAG21/Understanding/reflow.html",
    "1.4.12": "https://www.w3.org/WAI/WCAG21/Understanding/text-spacing.html",
}


@dataclass(frozen=True)
class ResponsiveFinding(BrowserCheckFinding):
    """One responsive/zoom/spacing failure on one page element.

    Shape mirrors :class:`KeyboardTrap` so the persistence layer writes
    all dynamic-probe pipelines into ``page_a11y_findings`` uniformly.
    """

    pipeline: ClassVar[str] = "responsive"
    rule_id: str
    criterion_sc: str  # "1.4.4" | "1.4.10" | "1.4.12"
    impact: str  # serious for all three, barriers with partial workarounds
    target_selector: str
    failure_summary: str
    html_snippet: str
    help: str
    wcag_level: str = "AA"
    #: The element photographed while the failure held: at the 320px or
    #: 640px viewport, or with the spacing stylesheet applied. A picture
    #: taken after the probe restores the page shows the element whole,
    #: which is evidence against the finding. Not stored in the row; the
    #: fetcher files it as the occurrence's screenshot.
    screenshot: bytes | None = field(default=None, compare=False, repr=False)

    @property
    def help_url(self) -> str:
        return HELP_URLS.get(self.criterion_sc, UNDERSTANDING_INDEX)
