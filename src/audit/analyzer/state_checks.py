"""The page's other checks, in the page states that Click-Through opens.

axe and Alfa run in every state themselves (``interaction.probe``). This runs
the rest, in two rounds:

1. **While the state is open**, right after axe: the checks that only read, the
   page code check and the motion check (``in_open_state``).
2. **Once Click-Through is done with the page**: the checks that use it
   (``revisit``). The focus and keyboard checks move focus, which closes many
   menus. The zoom and layout check resizes the window. The form error check
   presses the submit control. In the middle of Click-Through each of them would
   leave another page behind than the one the next click expects. So each state
   they are needed in is opened again: the page is loaded, and the clicks that
   led to the state are made again.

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

Not in frames: these checks read the page alone at load, too.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from audit import check_log
from audit.analyzer.forms.base import FormFinding
from audit.analyzer.interaction.safety import exploration_guard
from audit.analyzer.revealed import (
    Needs,
    look_at_revealed,
    note_shown,
    only_revealed,
    still_open,
)
from audit.crawler import live_progress
from audit.logging import get_logger

if TYPE_CHECKING:
    from playwright.async_api import Page

    from audit.analyzer.focus import FocusProbe
    from audit.analyzer.forms import ErrorIdentificationProbe
    from audit.analyzer.interaction.probe import InteractionProbe
    from audit.analyzer.keyboard import KeyboardProbe
    from audit.analyzer.markup import MarkupProbe
    from audit.analyzer.responsive import ResponsiveProbe
    from audit.analyzer.visual import VisualProbe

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

#: Photographs the element at a CSS selector; None when it cannot.
Photograph = Callable[["Page", str], Awaitable[bytes | None]]


class _Finding(Protocol):
    @property
    def target_hash(self) -> str: ...

    def to_repo_kwargs(self) -> dict[str, Any]: ...


def _key(finding: _Finding) -> tuple[str, str, str]:
    """The same for one problem on one element, in whichever state it shows.

    Not ``target_hash``: taking a picture leaves an empty ``style`` on a field, so
    one placeholder in a dialog was reported again for the next button that opens it.
    """
    row = finding.to_repo_kwargs()
    code = str(row["html_snippet"]).replace(' style=""', "")
    return str(row["rule_id"]), str(row["target_selector"]), code


@dataclass(frozen=True)
class StateFinding:
    """What one of these checks found in a page state, and the click that opened it."""

    finding: _Finding
    #: As ``RevealedViolation``'s.
    revealed_by: str
    state_key: str
    screenshot: bytes | None = field(default=None, repr=False)
    #: The form error check's picture from before its press.
    before_screenshot: bytes | None = field(default=None, repr=False)

    def to_repo_kwargs(self) -> dict[str, Any]:
        """The row, with the click that opened the state in place of the form
        check's own ``revealed_by``, its submit control: that is in the summary."""
        return {
            **self.finding.to_repo_kwargs(),
            "revealed_by": self.revealed_by,
            "revealed_state_key": self.state_key or None,
        }


@dataclass(frozen=True)
class _Waiting:
    """A state to open again."""

    state_key: str
    label: str
    path: tuple[dict[str, Any], ...]
    needs: Needs


@dataclass
class StateChecks:
    """These checks for one page. Built per page: it holds what they found there."""

    markup: MarkupProbe | None = None
    visual: VisualProbe | None = None
    keyboard: KeyboardProbe | None = None
    focus: FocusProbe | None = None
    responsive: ResponsiveProbe | None = None
    forms: ErrorIdentificationProbe | None = None
    photograph: Photograph | None = None
    #: A sign-in scan, whose log lines say nothing the page wrote.
    private: bool = False
    clean: CleanStates = field(default_factory=set)
    findings: list[StateFinding] = field(default_factory=list)
    #: What is in the report for this page already (``_key``).
    _reported: set[tuple[str, str, str]] = field(default_factory=set)
    _waiting: list[_Waiting] = field(default_factory=list)

    @property
    def wants_revisits(self) -> bool:
        """Whether a state is waiting to be opened again."""
        return bool(self._waiting)

    def already_reported(self, findings: Iterable[_Finding]) -> None:
        """Leave these out: the same checks found them on the page as it loaded."""
        self._reported.update(_key(finding) for finding in findings)

    async def before_click(self, page: Page) -> None:
        """Call right before each click."""
        await note_shown(page)

    async def in_open_state(
        self, page: Page, *, state_key: str, label: str, path: Sequence[dict[str, Any]]
    ) -> str | None:
        """Run the checks that only read, and note whether the others are needed.

        "found" when one of them found something, "later" when the state will be
        opened again, else None. Never raises.
        """
        needs = await look_at_revealed(page)
        if needs is None:
            return None
        before = len(self.findings)
        try:
            async with only_revealed(page):
                found: list[Any] = []
                if self.markup is not None:
                    found += await self.markup.run(page)
                if self.visual is not None and needs.media:
                    found += await self.visual.run_after_click(page)
            for finding in found:
                await self._keep(page, finding, label, state_key)
        except Exception as exc:
            self._not_run("markup", "The checks of an opened page state", exc)
        if self._checks_for(needs) and needs.fingerprint not in self.clean:
            self._waiting.append(_Waiting(state_key, label, tuple(path), needs))
        if len(self.findings) > before:
            return "found"
        return "later" if self._waiting and self._waiting[-1].state_key == state_key else None

    async def revisit(
        self, page: Page, probe: InteractionProbe, load_again: Callable[[], Awaitable[bool]]
    ) -> bool:
        """Open each waiting state again and run the checks that use the page there.

        ``load_again`` loads the page anew and says whether it is the same page.
        False when a bound was reached before the last state. Never raises.
        """
        started = time.monotonic()
        opened = 0
        all_opened = True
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
            await self._revisit(page, probe, load_again, state)
        if opened:
            log.info(
                "state_checks.done",
                states=opened,
                found=len(self.findings),
                time_ms=round((time.monotonic() - started) * 1000),
            )
        return all_opened

    def _checks_for(self, needs: Needs) -> list[str]:
        """The checks that use the page and could find something in this state,
        in the order they run: the one that changes the page least comes first."""
        wanted = (
            ("focus", self.focus is not None and needs.focusable),
            ("keyboard", self.keyboard is not None and needs.focusable),
            ("responsive", self.responsive is not None and needs.text),
            ("forms", self.forms is not None and needs.fields),
        )
        return [name for name, needed in wanted if needed]

    async def _revisit(
        self,
        page: Page,
        probe: InteractionProbe,
        load_again: Callable[[], Awaitable[bool]],
        state: _Waiting,
    ) -> None:
        before = len(self.findings)
        complete = True
        is_open = False

        async def click_open() -> bool:
            """Open the state on the page as just loaded."""
            async with exploration_guard(page, set(), probe.blocked_labels):
                there = await probe.open_again(
                    page, state.path, before_last=lambda: note_shown(page)
                )
            return there and await look_at_revealed(page) is not None

        for name in self._checks_for(state.needs):
            try:
                if not (is_open and await still_open(page)):
                    is_open = await load_again() and await click_open()
                if not is_open:
                    check_log.not_run(
                        name,
                        scope="page_state",
                        protected=self.private,
                        part=None if self.private else state.label[:80],
                        reason="The page state did not open again after the page was loaded.",
                    )
                    return
                with live_progress.check(name):
                    complete &= await self._run(name, page, probe, click_open, state)
            except Exception as exc:
                complete = is_open = False
                self._not_run(name, "A check of an opened page state", exc)
        if complete and len(self.findings) == before:
            self.clean.add(state.needs.fingerprint)

    async def _run(
        self,
        name: str,
        page: Page,
        probe: InteractionProbe,
        click_open: Callable[[], Awaitable[bool]],
        state: _Waiting,
    ) -> bool:
        """Run one check in the open state. False when it did not get to its end."""
        complete = True
        if name == "forms":
            # Its own guard, stricter than this one, and its own page loads.
            if self.forms is None:
                return True
            for result in await self.forms.run(page, capture=self.photograph, opened=click_open):
                if result.outcome == "fail":
                    result.reason = (
                        f'after Axcess opened this form with "{state.label[:80]}" and pressed '
                        f'"{result.submit[:80]}", {result.reason}'
                    )
                    finding = FormFinding.from_result(result)
                    self._add(
                        StateFinding(
                            finding,
                            state.label,
                            state.state_key,
                            screenshot=result.after_png,
                            before_screenshot=result.before_png,
                        )
                    )
            return True
        found: list[Any] = []
        async with exploration_guard(page, set(), probe.blocked_labels), only_revealed(page):
            if name == "focus" and self.focus is not None:
                focus = await self.focus.run(page)
                found += focus.findings
                complete = focus.checked
            elif name == "keyboard" and self.keyboard is not None:
                found += await self.keyboard.run_after_click(page)
            elif name == "responsive" and self.responsive is not None:
                found += await self.responsive.run(page, shot=self.photograph)
            for finding in found:
                await self._keep(page, finding, state.label, state.state_key)
        return complete

    async def _keep(self, page: Page, finding: Any, label: str, state_key: str) -> None:
        if _key(finding) in self._reported:
            return
        # The zoom and layout check takes its own, while the failure shows.
        picture = getattr(finding, "screenshot", None)
        if (
            picture is None
            and self.photograph is not None
            and finding.to_repo_kwargs()["pipeline"] != "responsive"
            # A locator such as "button.primary" can name one on the page around the
            # state too, and a picture of the wrong element is worse than none.
            and await page.locator(finding.target_selector).count() == 1
        ):
            picture = await self.photograph(page, finding.target_selector)
        self._add(StateFinding(finding, label, state_key, screenshot=picture))

    def _add(self, found: StateFinding) -> None:
        if _key(found.finding) not in self._reported:
            self._reported.add(_key(found.finding))
            self.findings.append(found)

    def _not_run(self, check: str, what: str, exc: Exception) -> None:
        check_log.not_run(
            check,
            scope="page_state",
            protected=self.private,
            reason=check_log.failure(what, exc, protected=self.private),
        )
