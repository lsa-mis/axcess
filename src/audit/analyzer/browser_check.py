"""The one form of a browser check: what a check that runs in an open page is.

The keyboard, focus, motion, page code, zoom and layout, and form error checks
each have a folder here. Its ``probe.py`` finds the problems. Its ``check.py``
is the :class:`BrowserCheck` around the probe: when the check is needed, and how
it runs on a page and in a page state that a click opened. The crawler knows
only this form. ``audit.analyzer.page_checks`` lists the checks and their order.

Not of this form: axe and Alfa run on every page and in every state and need no
such question, and Click-Through is what opens the states.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Annotated, Any, ClassVar, Protocol, Self

from pydantic import PlainSerializer, PlainValidator

if TYPE_CHECKING:
    from playwright.async_api import Page

    from audit.analyzer.browser_check_finding import ProbeResult
    from audit.analyzer.revealed import Needs
    from audit.analyzer.vlm.vision import OllamaVisionProvider
    from audit.crawler.orchestrator import CrawlConfig

#: The count of the pages a check gave an answer on.
PAGES = "pages"


class Occurrence(Protocol):
    """What a probe reports: one problem on one element."""

    @property
    def rule_id(self) -> str: ...

    @property
    def target_selector(self) -> str: ...

    @property
    def target_hash(self) -> str: ...

    def to_repo_kwargs(self) -> dict[str, Any]: ...


@dataclass(frozen=True)
class SavedOccurrence:
    """An occurrence from an earlier visit to the page (``audit.crawler.page_progress``).

    The row that its check made of it, in place of the check's own class: from here on
    only the row is asked for.
    """

    row: Mapping[str, Any]

    @property
    def rule_id(self) -> str:
        return str(self.row["rule_id"])

    @property
    def target_selector(self) -> str:
        return str(self.row["target_selector"])

    @property
    def target_hash(self) -> str:
        return str(self.row["target_hash"])

    def to_repo_kwargs(self) -> dict[str, Any]:
        return dict(self.row)


class Photograph(Protocol):
    """Takes a picture of the element at a CSS selector; None when it cannot.

    ``center`` and ``stay`` as ``JsFetcher._capture_element`` has them.
    """

    def __call__(
        self, page: Page, selector: str, /, *, center: bool = False, stay: bool = False
    ) -> Awaitable[bytes | None]: ...


@dataclass(frozen=True)
class Found:
    """One occurrence, with its pictures and, in a page state, the click that opened it."""

    occurrence: Annotated[
        Occurrence,
        # In this order: the one that reads it back would replace the one that writes it.
        PlainValidator(SavedOccurrence),
        PlainSerializer(lambda occurrence: occurrence.to_repo_kwargs()),
    ]
    picture: bytes | None = field(default=None, repr=False)
    #: From before the check acted: the form error check's, before its press.
    before_picture: bytes | None = field(default=None, repr=False)
    #: As ``RevealedViolation``'s. None on the page as it loaded.
    revealed_by: str | None = None
    state_key: str = ""

    def to_repo_kwargs(self) -> dict[str, Any]:
        """The row to save. In a state, the click that opened it takes the place of
        the form error check's own ``revealed_by``, its submit control: that is in
        the summary."""
        row = self.occurrence.to_repo_kwargs()
        if self.revealed_by is not None:
            row["revealed_by"] = self.revealed_by
            row["revealed_state_key"] = self.state_key or None
        return row


@dataclass(frozen=True)
class CheckResult:
    """What one check did in one place."""

    found: tuple[Found, ...] = ()
    #: Whether it gave an answer: the name of each count of pages that this page adds
    #: to. ``PAGES``, or a name for each part of a check that has parts. A page where
    #: it found nothing counts, and one where it failed does not. Read for the page
    #: itself: a page state adds no page.
    answered: tuple[str, ...] = ()
    #: What else the report counts, by name: how many forms were pressed.
    counts: Mapping[str, int] = field(default_factory=dict)
    #: A part of it got no answer. What it has is saved, and when the page is visited
    #: again before it is finished, the check runs again.
    unfinished: bool = False

    @property
    def whole(self) -> bool:
        """Whether to write it down, so that the check does not run here again."""
        return bool(self.answered) and not self.unfinished

    @classmethod
    def of(
        cls,
        result: ProbeResult[Any],
        *,
        picture: Callable[[Any], bytes | None] = lambda _found: None,
    ) -> CheckResult:
        """A probe's result, for a check that has one part. ``picture`` gives the one
        that the probe took of an occurrence itself."""
        return cls(
            tuple(Found(item, picture=picture(item)) for item in result.findings),
            answered=(PAGES,) if result.checked else (),
        )

    def with_counts(self, more: Mapping[str, int]) -> CheckResult:
        return replace(self, counts=dict(Counter(self.counts) + Counter(more)))


@dataclass(frozen=True)
class Visit:
    """Where a check runs, and what the crawler lends it there."""

    #: Takes a picture; None when the scan keeps none.
    photograph: Photograph | None = None
    #: What the check's own ``before_any`` returned for this page.
    noted: Any = None
    #: The words of the control whose click opened the state; None on the page itself.
    opened_by: str | None = None
    #: Opens the state again on the page as just loaded, for a check that loads it.
    open_again: Callable[[], Awaitable[bool]] | None = None

    @property
    def in_state(self) -> bool:
        return self.opened_by is not None


@dataclass(frozen=True)
class Setup:
    """What a check is built from, once for a scan."""

    config: CrawlConfig
    #: A sign-in scan: the check's log lines say nothing about the page.
    private: bool = False
    #: The AI model that looks at pictures; None when off or not reachable.
    vision: OllamaVisionProvider | None = None

    def setting(self, name: str) -> Any:
        """What was chosen for one of the check's settings (``CheckSetting.stored``)."""
        return getattr(self.config, name)


class BrowserCheck(ABC):
    """One check. Built once for a scan and shared by its pages: it holds no page's state."""

    #: The check's key everywhere: its folder, its stored ``pipeline``, its log name.
    key: ClassVar[str]
    #: It pictures what it finds itself, while the problem shows.
    takes_own_pictures: ClassVar[bool] = False
    #: It keeps the page from sending anything itself, and loads it again itself.
    guards_itself: ClassVar[bool] = False

    @classmethod
    @abstractmethod
    def build(cls, setup: Setup) -> Self:
        """The check as this scan's settings have it."""

    def needed(self, holds: Needs) -> bool:
        """The pre-check: whether it could find something where this is what there is.

        False only when it could find nothing at all.
        """
        return True

    async def before_any(self, page: Page) -> Any:
        """What it must note before the first check acts on the page. Never raises."""
        return None

    @abstractmethod
    async def run(self, page: Page, visit: Visit) -> CheckResult:
        """Check the page, or the part of it that a click opened (``revealed.only_revealed``)."""
