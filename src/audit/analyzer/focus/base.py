"""Data classes for the live-page focus probe.

Mirrors ``audit.analyzer.responsive.base`` so findings persist through the
same ``upsert_*`` path with a ``pipeline='focus'`` discriminator and no
per-pipeline branching elsewhere.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from audit.analyzer.browser_check_finding import BrowserCheckFinding

# Rule ids, grep-able + prefixed so issues.py routes the pipeline the same
# way it does for keyboard-trap-* / responsive-*.
RULE_FOCUS_OBSCURED = "focus-not-obscured"  # SC 2.4.11
RULE_POSITIVE_TABINDEX = "focus-order-positive-tabindex"  # SC 2.4.3 (WCAG F44)

# Canonical WCAG "Understanding" pages per criterion this pipeline covers.
HELP_URLS = {
    "2.4.3": "https://www.w3.org/WAI/WCAG22/Understanding/focus-order.html",
    "2.4.11": "https://www.w3.org/WAI/WCAG22/Understanding/focus-not-obscured-minimum.html",
}


@dataclass(frozen=True)
class FocusFinding(BrowserCheckFinding):
    """One focus-pipeline failure (SC 2.4.11 or 2.4.3) on one element.

    ``criterion_sc`` / ``wcag_level`` are per-finding because this pipeline
    now spans two criteria (2.4.11 Level AA, 2.4.3 Level A).
    """

    pipeline: ClassVar[str] = "focus"
    rule_id: str
    target_selector: str
    failure_summary: str
    html_snippet: str
    help: str
    criterion_sc: str = "2.4.11"
    wcag_level: str = "AA"
    impact: str = "serious"

    @property
    def help_url(self) -> str:
        return HELP_URLS.get(self.criterion_sc, HELP_URLS["2.4.11"])
