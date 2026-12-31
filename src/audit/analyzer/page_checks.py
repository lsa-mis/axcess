"""The browser checks a scan runs on each page, and when each one runs.

The one place that lists them. To add a check, write its folder
(``audit.analyzer.browser_check`` is the form) and put its class in the orders
below: where on the page, and where in a page state that a click opened.

**The orders are part of the checks.** Each check leaves the page as the next one
needs it:

- On the page, the page code check comes first: it reads the page as it loaded.
  Then the checks that only move through it, then Click-Through, which leaves
  menus open. The zoom and layout check resizes the window and judges the page as
  it opens, so after Click-Through the page is loaded again for it. The form error
  check presses each form's submit control and loads the page between forms, so
  nothing may read the page after it.
- In a page state, the checks that only read run while Click-Through has it open.
  For the others it is opened again (``audit.analyzer.state_checks``), and the one
  that changes the page least comes first.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from audit import browser_checks, check_log
from audit.analyzer.browser_check import (
    PAGES,
    BrowserCheck,
    CheckResult,
    Found,
    Photograph,
    Setup,
    Visit,
)
from audit.analyzer.focus.check import FocusCheck
from audit.analyzer.forms.check import FormsCheck
from audit.analyzer.keyboard.check import KeyboardCheck
from audit.analyzer.markup.check import MarkupCheck
from audit.analyzer.responsive.check import ResponsiveCheck
from audit.analyzer.revealed import Needs, page_has_focusable
from audit.analyzer.visual.check import VisualCheck
from audit.crawler import live_progress
from audit.crawler.page_progress import PageProgress, Part
from audit.crawler.stuck_page import TabClosedError, require_tab

if TYPE_CHECKING:
    from playwright.async_api import Page

Order = tuple[type[BrowserCheck], ...]

# On the page, in the order they run.
AS_LOADED: Order = (MarkupCheck,)
BEFORE_CLICKS: Order = (KeyboardCheck, FocusCheck, VisualCheck)
AFTER_CLICKS: Order = (ResponsiveCheck,)
LAST: Order = (FormsCheck,)
CHECKS: Order = (*AS_LOADED, *BEFORE_CLICKS, *AFTER_CLICKS, *LAST)

# In a page state.
WHILE_OPEN: Order = (MarkupCheck, VisualCheck)
OPENED_AGAIN: Order = (FocusCheck, KeyboardCheck, ResponsiveCheck, FormsCheck)

#: Whose occurrences get a picture first, when a page has more than it keeps pictures
#: of. Not the form error check's: the page is another one after its press.
PICTURES: Order = (KeyboardCheck, FocusCheck, MarkupCheck, VisualCheck, ResponsiveCheck)

#: The checks a scan runs, by key.
Checks = Mapping[str, BrowserCheck]

#: What a page holds until someone looked: every check may find something.
_ANYTHING = Needs(focusable=True, media=True, text=True, fields=True)


def by_key(*checks: BrowserCheck) -> Checks:
    return {check.key: check for check in checks}


def build_checks(setup: Setup) -> Checks:
    """The checks that the scan's settings turn on, by key, built once for a scan."""
    return by_key(
        *(check.build(setup) for check in CHECKS if browser_checks.is_on(check.key, setup.config))
    )


def in_order(checks: Checks, order: Order) -> list[BrowserCheck]:
    """Those of ``order`` that the scan runs."""
    return [checks[check.key] for check in order if check.key in checks]


def _on_page(key: str) -> Part[CheckResult]:
    """What a check found on the page as it loaded, as it is written down."""
    return Part(key, CheckResult)


@dataclass
class ChecksOnPage:
    """The scan's checks on one page as it loaded. Built per page: it holds what they found."""

    checks: Checks
    photograph: Photograph | None = None
    #: A sign-in scan, whose log lines say nothing the page wrote.
    private: bool = False
    #: What an earlier visit to the page got done.
    progress: PageProgress = field(default_factory=PageProgress)
    #: What each check did. One that could not run here is not in it.
    results: dict[str, CheckResult] = field(default_factory=dict)
    _holds: Needs = _ANYTHING
    _noted: dict[str, Any] = field(default_factory=dict)

    async def before_any(self, page: Page) -> None:
        """Call before anything acts on the page: each check notes what it must know."""
        for key, check in self.checks.items():
            self._noted[key] = await check.before_any(page)
        if in_order(self.checks, (KeyboardCheck, FocusCheck)):
            # Neither can find anything on a page where Tab has nowhere to stop. The
            # other checks look for themselves, as fast as this could.
            self._holds = replace(_ANYTHING, focusable=await page_has_focusable(page))

    async def run(self, page: Page, check: BrowserCheck) -> None:
        """Run one check, unless an earlier visit to the page did. A check that fails
        costs the page that check. Raises only when the page's tab is lost."""
        done = self.progress.get(_on_page(check.key))
        if done is not None:
            with live_progress.check(check.key):
                self.results[check.key] = done
            return
        if self.progress.left_out(check.key):
            return
        if not check.needed(self._holds):
            # Nothing to check is an answer too.
            self.results[check.key] = CheckResult(answered=(PAGES,))
            return
        visit = Visit(photograph=self.photograph, noted=self._noted.get(check.key))
        try:
            self.progress.starting(check.key)
            with live_progress.check(check.key):
                result = await check.run(page, visit)
            await require_tab(page)
            self.results[check.key] = result
            if result.whole:
                self.progress.keep(_on_page(check.key), result)
        except TabClosedError:
            raise
        except Exception as exc:
            check_log.not_run(
                check.key,
                scope="page",
                url=None if self.private else page.url,
                protected=self.private,
                reason=check_log.failure("This check", exc, protected=self.private),
            )
            await require_tab(page)

    def found(self, order: Sequence[type[BrowserCheck]] = CHECKS) -> Iterator[Found]:
        for check in order:
            if check.key in self.results:
                yield from self.results[check.key].found

    def add_counts(self, counts: Mapping[str, Mapping[str, int]]) -> None:
        """Add what the checks counted in the page's states. The report counts them with
        the page's, so not for a check that did not run on the page."""
        for key, more in counts.items():
            if key in self.results:
                self.results[key] = self.results[key].with_counts(more)
