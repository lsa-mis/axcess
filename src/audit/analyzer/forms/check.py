"""The form error check, as a scan runs it (``audit.analyzer.browser_check``)."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar, Self

from audit.analyzer.browser_check import PAGES, BrowserCheck, CheckResult, Found, Setup, Visit
from audit.analyzer.forms.base import FormFinding
from audit.analyzer.forms.probe import ErrorIdentificationProbe

if TYPE_CHECKING:
    from playwright.async_api import Page

    from audit.analyzer.revealed import Needs

#: How many forms it pressed, left alone, and pressed without getting an answer.
PRESSED = "pressed"
SKIPPED = "skipped"
NOT_CHECKED = "not_checked"


@dataclass
class FormsCheck(BrowserCheck):
    key: ClassVar[str] = "forms"
    # Of the form before and after the press; the page is loaded again after it.
    takes_own_pictures: ClassVar[bool] = True
    # Stricter than Click-Through's guard, and it loads the page between forms.
    guards_itself: ClassVar[bool] = True

    # One for each scan, so a form on every page (a footer sign-up) is checked once.
    probe: ErrorIdentificationProbe = field(default_factory=ErrorIdentificationProbe)

    @classmethod
    def build(cls, setup: Setup) -> Self:
        return cls(
            ErrorIdentificationProbe(
                send_empty=setup.setting("form_send_empty_forms"), private=setup.private
            )
        )

    def needed(self, holds: Needs) -> bool:
        return holds.fields

    async def run(self, page: Page, visit: Visit) -> CheckResult:
        photograph = visit.photograph

        async def capture(page: Page, selector: str) -> bytes | None:
            assert photograph is not None  # noqa: S101, only passed on when there is one
            # Centred on the page, so that the picture has the form's surroundings.
            on_page = not visit.in_state
            return await photograph(page, selector, center=on_page, stay=on_page)

        checked = await self.probe.run(
            page, capture=capture if photograph else None, opened=visit.open_again
        )
        found = []
        for result in checked.findings:
            if result.outcome != "fail":
                continue
            if visit.opened_by is not None:
                result.reason = (
                    f'after Axcess opened this form with "{visit.opened_by[:80]}" and pressed '
                    f'"{result.submit[:80]}", {result.reason}'
                )
            found.append(
                Found(
                    FormFinding.from_result(result),
                    picture=result.after_png,
                    before_picture=result.before_png,
                )
            )
        outcomes = Counter(result.outcome for result in checked.findings)
        return CheckResult(
            tuple(found),
            answered=(PAGES,) if checked.checked else (),
            counts={
                PRESSED: outcomes.total() - outcomes["skipped"],
                SKIPPED: outcomes["skipped"],
                NOT_CHECKED: outcomes["not_checked"],
            },
        )
