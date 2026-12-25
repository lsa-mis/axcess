"""Data classes for the visual (VLM) analyzers.

Mirrors the focus/responsive probe shape so findings persist through the
same ``upsert_*`` path with a ``pipeline='visual'`` discriminator.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from audit.analyzer.browser_check_finding import UNDERSTANDING_INDEX, BrowserCheckFinding

RULE_MEANINGFUL_SEQUENCE = "visual-meaningful-sequence"  # SC 1.3.2
RULE_MOTION_NO_PAUSE = "visual-motion-no-pause"  # SC 2.2.2
RULE_AUTOPLAY_AUDIO_NO_CONTROL = "visual-autoplay-audio-no-control"  # SC 1.4.2
# The same two, where only a person can tell: something on the page may be the
# control (``pause_control``), or a check may have started the media (``probe``).
# Not sure, not Measured.
RULE_MOTION_UNCLEAR = "visual-motion-no-pause-unclear"
RULE_AUTOPLAY_AUDIO_UNCLEAR = "visual-autoplay-audio-no-control-unclear"
# Beside the titles their guidance cards give the rules above, "Moving content may
# have no way to pause it" and "Audio may play by itself with no stop control".
UNCLEAR_TITLES = {
    RULE_MOTION_UNCLEAR: "Moving content may have no pause button that works",
    RULE_AUTOPLAY_AUDIO_UNCLEAR: "Audio may play by itself with no stop button that works",
}

HELP_URLS = {
    "1.3.2": "https://www.w3.org/WAI/WCAG22/Understanding/meaningful-sequence.html",
    "1.4.2": "https://www.w3.org/WAI/WCAG22/Understanding/audio-control.html",
    "2.2.2": "https://www.w3.org/WAI/WCAG22/Understanding/pause-stop-hide.html",
}


@dataclass(frozen=True)
class VisualFinding(BrowserCheckFinding):
    """One VLM-detected visual failure on a page."""

    pipeline: ClassVar[str] = "visual"
    rule_id: str
    target_selector: str
    failure_summary: str
    html_snippet: str
    help: str
    criterion_sc: str = "1.3.2"
    wcag_level: str = "A"
    impact: str = "serious"

    @property
    def help_url(self) -> str:
        return HELP_URLS.get(self.criterion_sc, UNDERSTANDING_INDEX)
