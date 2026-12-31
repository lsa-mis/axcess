"""The motion and reading-order check, as a scan runs it (``audit.analyzer.browser_check``)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Self

from audit.analyzer.browser_check import PAGES, BrowserCheck, CheckResult, Found, Setup, Visit
from audit.analyzer.visual.probe import VisualProbe

if TYPE_CHECKING:
    from playwright.async_api import Page

    from audit.analyzer.revealed import Needs

#: Counted apart from the motion part's pages (``PAGES``): the reading order needs a
#: vision model, which can be off or fail.
READING_ORDER_PAGES = "reading_order_pages"


@dataclass
class VisualCheck(BrowserCheck):
    key: ClassVar[str] = "visual"

    probe: VisualProbe = field(default_factory=VisualProbe)

    @classmethod
    def build(cls, setup: Setup) -> Self:
        return cls(VisualProbe(provider=setup.vision, suppress_diagnostics=setup.private))

    def needed(self, holds: Needs) -> bool:
        return holds.media

    async def before_any(self, page: Page) -> Any:
        return await self.probe.what_plays(page)

    async def run(self, page: Page, visit: Visit) -> CheckResult:
        if visit.in_state:
            found = await self.probe.run_after_click(page)
            return CheckResult(tuple(Found(item) for item in found))
        result = await self.probe.run(page, visit.noted)
        parts = (
            (PAGES, result.motion_checked),
            (READING_ORDER_PAGES, result.reading_order_checked),
        )
        return CheckResult(
            tuple(Found(item) for item in result.findings),
            answered=tuple(name for name, checked in parts if checked),
            # Without a model the reading order is not a part of it.
            unfinished=not result.motion_checked
            or (self.probe.provider is not None and not result.reading_order_checked),
        )
