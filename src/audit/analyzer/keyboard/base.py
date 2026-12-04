"""Data classes for the keyboard-trap probe.

Mirrors the shape used by the semantic analyzers
(``audit.analyzer.semantic.base``) so the orchestrator can persist
keyboard findings into ``page_a11y_findings`` with the same
``to_repo_kwargs()`` contract, no per-pipeline branching in the
persistence layer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from audit.analyzer.browser_check_finding import BrowserCheckFinding

# Rule ids, kept narrow so the audit-report YAML can pin per-rule
# remediation copy without globbing.
RULE_STUCK = "keyboard-trap-stuck"  # focus glued to one element
RULE_NO_ESCAPE = "keyboard-trap-modal-no-escape"  # legacy; no longer emitted
RULE_IFRAME = "keyboard-trap-iframe"  # legacy; no longer emitted

# WCAG SC + level. We expose them as constants so callers don't
# hardcode them (they appear in IssueRow rendering, exports, etc.).
SC = "2.1.2"
LEVEL = "A"

# Documentation pointer. WCAG 2.2 publishes the canonical
# "Understanding" page per criterion; this one is stable across
# revisions and is what an editor / developer would search for.
HELP_URL = "https://www.w3.org/WAI/WCAG22/Understanding/no-keyboard-trap.html"


@dataclass(frozen=True)
class KeyboardTrap(BrowserCheckFinding):
    """One suspected keyboard trap on one page.

    Shape mirrors :class:`audit.analyzer.semantic.base.SemanticFinding`
    and :class:`audit.analyzer.axe.AxeViolation` so the persistence
    layer (``_persist_axe`` style) can write all three pipelines into
    the same ``page_a11y_findings`` table without branching.
    """

    pipeline: ClassVar[str] = "keyboard"
    rule_id: str
    impact: str  # always 'critical', keyboard traps fully block users
    target_selector: str
    failure_summary: str
    html_snippet: str
    # The three fields below are stable across every KeyboardTrap
    # because they're determined by the SC, not the per-finding data;
    # we still carry them on the row so the audit report can pull them
    # via the same accessor as semantic/axe findings.
    criterion_sc: str = SC
    wcag_level: str = LEVEL
    help: str = (
        "Keyboard users must be able to move focus away from any element using only the keyboard."
    )
    help_url: str = HELP_URL
