"""The page code check, as a scan runs it (``audit.analyzer.browser_check``)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar, Self

from audit.analyzer.browser_check import PAGES, BrowserCheck, CheckResult, Found, Setup, Visit
from audit.analyzer.markup.probe import MarkupProbe

if TYPE_CHECKING:
    from playwright.async_api import Page


@dataclass
class MarkupCheck(BrowserCheck):
    key: ClassVar[str] = "markup"

    probe: MarkupProbe = field(default_factory=MarkupProbe)

    @classmethod
    def build(cls, setup: Setup) -> Self:
        return cls(MarkupProbe(suppress_diagnostics=setup.private))

    async def run(self, page: Page, visit: Visit) -> CheckResult:
        found = await self.probe.run(page)
        return CheckResult(tuple(Found(item) for item in found), answered=(PAGES,))
