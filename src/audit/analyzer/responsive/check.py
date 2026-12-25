"""The zoom and layout check, as a scan runs it (``audit.analyzer.browser_check``)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar, Self

from audit.analyzer.browser_check import PAGES, BrowserCheck, CheckResult, Found, Setup, Visit
from audit.analyzer.responsive.probe import ResponsiveProbe

if TYPE_CHECKING:
    from playwright.async_api import Page

    from audit.analyzer.revealed import Needs


@dataclass
class ResponsiveCheck(BrowserCheck):
    key: ClassVar[str] = "responsive"
    # Afterwards the window has its size back, and the element shows whole.
    takes_own_pictures: ClassVar[bool] = True

    probe: ResponsiveProbe = field(default_factory=ResponsiveProbe)

    @classmethod
    def build(cls, setup: Setup) -> Self:
        return cls(ResponsiveProbe(suppress_diagnostics=setup.private))

    def needed(self, holds: Needs) -> bool:
        return holds.text

    async def run(self, page: Page, visit: Visit) -> CheckResult:
        photograph = visit.photograph

        async def shot(page: Page, selector: str) -> bytes | None:
            assert photograph is not None  # noqa: S101, only passed on when there is one
            # Not in a state: many menus close when the page scrolls.
            return await photograph(page, selector, center=not visit.in_state)

        found = await self.probe.run(page, shot=shot if photograph else None)
        # Counted where it was tried, as the keyboard check is.
        return CheckResult(
            tuple(Found(item, picture=item.screenshot) for item in found), answered=(PAGES,)
        )
