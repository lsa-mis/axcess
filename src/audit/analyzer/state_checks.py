"""The page's other checks, in the page states that Click-Through opens.

axe and Alfa run in every state themselves (``interaction.probe``). This runs
the rest, in two rounds:

1. **While the state is open**, right after axe: the checks that only read
   (``page_checks.WHILE_OPEN``, run by ``in_open_state``).
2. **Once Click-Through is done with the page**: the checks that use it
   (``page_checks.OPENED_AGAIN``, run by ``revisit``). The focus and keyboard
   checks move focus, which closes many menus. The zoom and layout check resizes
   the window. The form error check presses the submit control. In the middle of
   Click-Through each of them would leave another page behind than the one the
   next click expects. So each state they are needed in is opened again: the page
   is loaded, and the clicks that led to the state are made again.

``audit.analyzer.revealed`` says what a click opened, and which checks could find
something there. A check with nothing to look at is not run, and no state is
opened again for it.

A reopened state costs a page load and a few seconds, so there are bounds. A page
has at most ``MAX_REVISITS`` states, ``MAX_ALIKE`` of them built alike, and
``REVISIT_TIME_S``; past those the page's Click-Through row says so (``LIMIT``).
And a state in which these checks
found nothing is not opened again on another page that holds the same state, such
as the menu in a site's header (``CleanStates``). One in which they did is, so
that every page it is on is in the report.

Opening a state again never sends the site anything, also when the person lets
the buttons Click-Through presses send (``safety.Sends``): it was sent once, and
that is enough. So a state that needs the site's answer does not open again, and
neither does a page that a press opened in the same tab. They get the first round
only, and the row says so.

Not in frames: these checks read the page alone at load, too.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from audit import check_log
from audit.analyzer.browser_check import (
    BrowserCheck,
    CheckResult,
    Found,
    Occurrence,
    Photograph,
    Visit,
)
from audit.analyzer.interaction.safety import exploration_guard
from audit.analyzer.page_checks import OPENED_AGAIN, WHILE_OPEN, Checks, in_order
from audit.analyzer.revealed import (
    Needs,
    look_at_revealed,
    note_nothing_shown,
    note_shown,
    only_revealed,
    still_open,
)
from audit.crawler import live_progress
from audit.crawler.page_progress import PageProgress, Part
from audit.crawler.stuck_page import TabClosedError, require_tab
from audit.logging import get_logger

if TYPE_CHECKING:
    from playwright.async_api import Page

    from audit.analyzer.interaction.probe import InteractionProbe

log = get_logger(__name__)

#: States opened again on one page, at most, and the time for all of them.
MAX_REVISITS = 10
REVISIT_TIME_S = 90.0
#: States built alike (``Needs.shape``) opened again on one page, at most. More
#: than one, because the words differ and long ones are what gets cut off.
MAX_ALIKE = 3
#: What ``scan_interaction_runs.limits`` says when either was reached.
LIMIT = "state_checks"

#: Fingerprints (``Needs``) of the states in which every check that uses the page
#: ran and found nothing, for one scan.
CleanStates = set[str]


def _key(finding: Occurrence) -> tuple[str, str, str]:
    """The same for one problem on one element, in whichever state it shows."""
    row = finding.to_repo_kwargs()
    return str(row["rule_id"]), str(row["target_selector"]), str(row["html_snippet"])


@dataclass(frozen=True)
class WaitingState:
    """A state to open again."""

    state_key: str
    label: str
    path: tuple[dict[str, Any], ...]
    needs: Needs


@dataclass(frozen=True)
class StatesDone:
    """What the first round found, to write down with Click-Through's own results."""

    found: tuple[Found, ...] = ()
    counts: dict[str, dict[str, int]] = field(default_factory=dict)
    waiting: tuple[WaitingState, ...] = ()
    left_out: bool = False


@dataclass
class StateChecks:
    """These checks for one page. Built per page: it holds what they found there."""

    checks: Checks = field(default_factory=dict)
    photograph: Photograph | None = None
    #: A sign-in scan, whose log lines say nothing the page wrote.
    private: bool = False
    clean: CleanStates = field(default_factory=set)
    #: What an earlier visit to the page got done.
    progress: PageProgress = field(default_factory=PageProgress)
    found: list[Found] = field(default_factory=list)
    #: What each check counted in the states (``CheckResult.counts``), by its key.
    counts: dict[str, Counter[str]] = field(default_factory=dict)
    #: What is in the report for this page already (``_key``).
    _reported: set[tuple[str, str, str]] = field(default_factory=set)
    _waiting: list[WaitingState] = field(default_factory=list)
    #: Whether a state that needed the second round cannot be opened again.
    _left_out: bool = False

    @property
    def wants_revisits(self) -> bool:
        """Whether a state is waiting to be opened again, or could not be."""
        return bool(self._waiting) or self._left_out

    def already_reported(self, found: Iterable[Found]) -> None:
        """Leave these out: the same checks found them on the page as it loaded."""
        self._reported.update(_key(item.occurrence) for item in found)

    def first_round(self) -> StatesDone:
        """What to write down. Call before ``revisit``, whose checks are kept one by one."""
        counts = {key: dict(counted) for key, counted in self.counts.items()}
        return StatesDone(tuple(self.found), counts, tuple(self._waiting), self._left_out)

    def take_back(self, done: StatesDone) -> None:
        """Go on from the first round of an earlier visit to the page."""
        for key, counted in done.counts.items():
            self._add(key, CheckResult(counts=counted))
        self._add_found(done.found)
        self._waiting.extend(done.waiting)
        self._left_out = self._left_out or done.left_out

    async def before_click(self, page: Page) -> None:
        """Call right before each click."""
        await note_shown(page)

    async def in_open_state(
        self,
        page: Page,
        *,
        state_key: str,
        label: str,
        path: Sequence[dict[str, Any]] | None,
        new_page: bool = False,
    ) -> str | None:
        """Run the checks that only read, and note whether the others are needed.

        ``path`` is the clicks that open the state on the page as loaded, None when
        clicks alone cannot. ``new_page`` says that the click opened another page in
        the tab, all of which is new.

        "found" when one of them found something, "later" when the state will be
        opened again, else None. Never raises.
        """
        if new_page:
            await note_nothing_shown(page)
        needs = await look_at_revealed(page)
        if needs is None:
            return None
        before = len(self.found)
        name = "browser_checks"
        try:
            async with only_revealed(page):
                results: list[tuple[BrowserCheck, CheckResult]] = []
                for check in in_order(self.checks, WHILE_OPEN):
                    if check.needed(needs):
                        name = check.key
                        results.append((check, await check.run(page, Visit(opened_by=label))))
            for check, result in results:
                name = check.key
                await self._keep(page, check, result, label, state_key)
        except Exception as exc:
            self._not_run(name, "The checks of an opened page state", exc)
        if self._checks_for(needs) and needs.fingerprint not in self.clean:
            if path is None:
                self._left_out = True
            else:
                self._waiting.append(WaitingState(state_key, label, tuple(path), needs))
        if len(self.found) > before:
            return "found"
        return "later" if self._waiting and self._waiting[-1].state_key == state_key else None

    async def revisit(
        self, page: Page, probe: InteractionProbe, load_again: Callable[[], Awaitable[bool]]
    ) -> bool:
        """Open each waiting state again and run the checks that use the page there.

        ``load_again`` loads the page anew and says whether it is the same page.
        False when a state was not opened: a bound was reached before it, or it does
        not open again. Raises only when the page's tab is lost.
        """
        started = time.monotonic()
        opened = 0
        all_opened = not self._left_out
        shapes: Counter[str] = Counter()
        # The same state behind several controls is one state: "Edit" in every row.
        fingerprints: set[str] = set()
        for state in self._waiting:
            if state.needs.fingerprint in self.clean or state.needs.fingerprint in fingerprints:
                continue
            fingerprints.add(state.needs.fingerprint)
            if opened >= MAX_REVISITS or time.monotonic() - started > REVISIT_TIME_S:
                log.info("state_checks.limited", opened=opened, states=len(self._waiting))
                return False
            shapes[state.needs.shape] += 1
            if shapes[state.needs.shape] > MAX_ALIKE:
                all_opened = False
                continue
            opened += 1
            if not await self._revisit(page, probe, load_again, state):
                all_opened = False
        if opened:
            log.info(
                "state_checks.done",
                states=opened,
                found=len(self.found),
                time_ms=round((time.monotonic() - started) * 1000),
            )
        return all_opened

    def _checks_for(self, needs: Needs) -> list[BrowserCheck]:
        """The checks that use the page and could find something in this state."""
        return [check for check in in_order(self.checks, OPENED_AGAIN) if check.needed(needs)]

    async def _revisit(
        self,
        page: Page,
        probe: InteractionProbe,
        load_again: Callable[[], Awaitable[bool]],
        state: WaitingState,
    ) -> bool:
        """False when the state did not open again."""
        before = len(self.found)
        complete = True
        is_open = False

        async def click_open() -> bool:
            """Open the state on the page as just loaded."""
            async with exploration_guard(page, set(), probe.blocked_labels):
                there = await probe.open_again(
                    page, state.path, before_last=lambda: note_shown(page)
                )
            return there and await look_at_revealed(page) is not None

        for check in self._checks_for(state.needs):
            part: Part[CheckResult] = Part(f"{check.key}@{state.needs.fingerprint}", CheckResult)
            done = self.progress.get(part)
            if done is not None:
                self._add(check.key, done)
                continue
            if self.progress.left_out(part.name):
                complete = False
                continue
            try:
                if not (is_open and await still_open(page)):
                    is_open = await load_again() and await click_open()
                if not is_open:
                    check_log.not_run(
                        check.key,
                        scope="page_state",
                        protected=self.private,
                        part=None if self.private else state.label[:80],
                        reason="The page state did not open again after the page was loaded.",
                    )
                    return False
                self.progress.starting(part.name)
                with live_progress.check(check.key):
                    result = await self._run(check, page, probe, click_open, state)
                await require_tab(page)
                if result.whole:
                    self.progress.keep(part, result)
                else:
                    complete = False
            except TabClosedError:
                raise
            except Exception as exc:
                complete = is_open = False
                self._not_run(check.key, "A check of an opened page state", exc)
                await require_tab(page)
        if complete and len(self.found) == before:
            self.clean.add(state.needs.fingerprint)
        return True

    async def _run(
        self,
        check: BrowserCheck,
        page: Page,
        probe: InteractionProbe,
        click_open: Callable[[], Awaitable[bool]],
        state: WaitingState,
    ) -> CheckResult:
        """Run one check in the open state, and give what it added to the report."""
        visit = Visit(photograph=self.photograph, opened_by=state.label, open_again=click_open)
        if check.guards_itself:
            result = await check.run(page, visit)
            found = await self._keep(page, check, result, state.label, state.state_key)
        else:
            async with exploration_guard(page, set(), probe.blocked_labels), only_revealed(page):
                result = await check.run(page, visit)
                found = await self._keep(page, check, result, state.label, state.state_key)
        return replace(result, found=found)

    async def _keep(
        self, page: Page, check: BrowserCheck, result: CheckResult, label: str, state_key: str
    ) -> tuple[Found, ...]:
        """Keep what is new on this page, each with a picture taken while the state is open."""
        new: list[Found] = []
        for item in result.found:
            if _key(item.occurrence) in self._reported:
                continue
            picture = item.picture
            if (
                self.photograph is not None
                and not check.takes_own_pictures
                # A locator such as "button.primary" can name one on the page around the
                # state too, and a picture of the wrong element is worse than none.
                and await page.locator(item.occurrence.target_selector).count() == 1
            ):
                picture = await self.photograph(page, item.occurrence.target_selector)
            item = replace(item, picture=picture, revealed_by=label, state_key=state_key)
            new.extend(self._add_found([item]))
        self._add(check.key, replace(result, found=()))
        return tuple(new)

    def _add(self, key: str, result: CheckResult) -> None:
        """Count what a check did in a state, and add what it found."""
        self.counts.setdefault(key, Counter()).update(result.counts)
        self._add_found(result.found)

    def _add_found(self, found: Iterable[Found]) -> list[Found]:
        """Add those that are not in the report for this page already, and give them."""
        new = []
        for item in found:
            if _key(item.occurrence) not in self._reported:
                self._reported.add(_key(item.occurrence))
                new.append(item)
        self.found.extend(new)
        return new

    def _not_run(self, check: str, what: str, exc: Exception) -> None:
        check_log.not_run(
            check,
            scope="page_state",
            protected=self.private,
            reason=check_log.failure(what, exc, protected=self.private),
        )
