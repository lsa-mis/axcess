"""The focus check, as a scan runs it (``audit.analyzer.browser_check``)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar, Self

from audit.analyzer.browser_check import PAGES, BrowserCheck, CheckResult, Found, Setup, Visit
from audit.analyzer.focus.probe import FocusProbe

if TYPE_CHECKING:
    from playwright.async_api import Page

    from audit.analyzer.revealed import Needs


@dataclass
class FocusCheck(BrowserCheck):
    key: ClassVar[str] = "focus"

    probe: FocusProbe = field(default_factory=FocusProbe)

    @classmethod
    def build(cls, setup: Setup) -> Self:
        return cls(FocusProbe(suppress_diagnostics=setup.private))

    def needed(self, holds: Needs) -> bool:
        return holds.focusable

    async def run(self, page: Page, visit: Visit) -> CheckResult:
        result = await self.probe.run(page)
        return CheckResult(
            tuple(Found(item) for item in result.findings),
            answered=(PAGES,) if result.checked else (),
        )
