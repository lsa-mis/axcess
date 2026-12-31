"""What the keyboard, zoom and layout, focus, and motion and reading-order
checks share about one occurrence: its duplicate key and its saved row.

Each of the four had its own identical copy of both (until 2026-12-04). The
markup and form error checks keep their own: their keys are built
differently, and changing a key would stop an occurrence matching itself in
earlier reports (Compare reports, first seen).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, ClassVar, Final, Generic, TypeVar

#: Where a criterion's own Understanding page is not listed, the index of
#: the WCAG 2.2 ones. The zoom and layout check fell back to WCAG 2.1's.
UNDERSTANDING_INDEX = "https://www.w3.org/WAI/WCAG22/Understanding/"

#: How every picture hides the blinking text cursor. Playwright's own way writes
#: to each field's ``style``: an empty one is left behind, and ``color:red`` comes
#: back as ``color: red;``. The saved copy then differed from the code recorded for
#: the field, and the inspector called the field "No longer here". This adds a
#: stylesheet while the picture is taken, inside components (shadow DOM) too.
PICTURE_OPTIONS: Final[dict[str, Any]] = {
    "caret": "initial",
    "style": "*{caret-color:transparent !important}",
}


_Found = TypeVar("_Found")


@dataclass(frozen=True)
class ProbeResult(Generic[_Found]):
    """What a probe found on one page, and whether it gave an answer.

    ``checked`` is False when a part of it failed, or it ran out of time before the
    end of the page, so a report never counts that page as checked. What it did find
    there is still true, and is kept.
    """

    findings: list[_Found]
    checked: bool = True


class BrowserCheckFinding:
    """Mixed into each check's frozen finding dataclass, which supplies the
    fields these read. ``pipeline`` is the check's stored key."""

    pipeline: ClassVar[str]
    rule_id: str
    criterion_sc: str
    wcag_level: str
    impact: str
    help: str
    target_selector: str
    failure_summary: str
    html_snippet: str

    @property
    def target_hash(self) -> str:
        """Dedupe key for the (page, rule, target) tuple.

        Same approach as the axe pipeline, a sha256 over the rule id +
        selector + (a slice of) the HTML snippet. Stable across rescans of
        the same page; differs from one element to another on the same page
        (different selectors).
        """
        h = hashlib.sha256()
        h.update(self.rule_id.encode("utf-8", errors="replace"))
        h.update(b"\x00")
        h.update(self.target_selector.encode("utf-8", errors="replace"))
        h.update(b"\x00")
        h.update(self.html_snippet[:200].encode("utf-8", errors="replace"))
        return h.hexdigest()

    def to_repo_kwargs(self) -> dict[str, Any]:
        """The row ``repo.upsert_check_finding`` saves, the format every
        browser check and axe share (``page_a11y_findings``)."""
        return {
            "rule_id": self.rule_id,
            "wcag_sc": self.criterion_sc,
            "wcag_scs": self.criterion_sc,
            "wcag_level": self.wcag_level,
            "impact": self.impact,
            "help": self.help,
            "help_url": self.help_url,  # type: ignore[attr-defined]
            "target_selector": self.target_selector,
            "failure_summary": self.failure_summary,
            "html_snippet": self.html_snippet,
            "target_hash": self.target_hash,
            "pipeline": self.pipeline,
            "criterion_sc": self.criterion_sc,
        }
