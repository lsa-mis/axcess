"""The keyboard check, as a scan runs it (``audit.analyzer.browser_check``)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar, Self

from audit.analyzer.browser_check import PAGES, BrowserCheck, CheckResult, Found, Setup, Visit
from audit.analyzer.keyboard.probe import KeyboardProbe

if TYPE_CHECKING:
    from playwright.async_api import Page

    from audit.analyzer.revealed import Needs


@dataclass
class KeyboardCheck(BrowserCheck):
    key: ClassVar[str] = "keyboard"

    probe: KeyboardProbe = field(default_factory=KeyboardProbe)

    @classmethod
    def build(cls, setup: Setup) -> Self:
        return cls(
            KeyboardProbe(
                max_focusable=setup.config.keyboard_probe_max_focusable,
                suppress_diagnostics=setup.private,
            )
        )

    def needed(self, holds: Needs) -> bool:
        return holds.focusable

    async def run(self, page: Page, visit: Visit) -> CheckResult:
        run = self.probe.run_after_click if visit.in_state else self.probe.run
        # Counted where it was tried, also when it failed there
        # (``comparison._COUNTS_ATTEMPTS`` says so in Compare reports).
        return CheckResult(tuple(Found(item) for item in await run(page)), answered=(PAGES,))
