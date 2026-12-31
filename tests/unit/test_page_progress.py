"""What is written down of a page that a scan has not finished (migration 0066).

A check that is written down is not run again, one that is not is, and nothing is
counted twice (the developer's request, 2026-12-25).
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any, ClassVar, Self

import pytest

from audit import check_log
from audit.analyzer import page_checks
from audit.analyzer.alfa import AlfaResult
from audit.analyzer.alfa_states import AlfaPageChecks, AlfaStatesDone, finished, settle, states_done
from audit.analyzer.axe import AxeViolation
from audit.analyzer.browser_check import (
    PAGES,
    BrowserCheck,
    CheckResult,
    Found,
    SavedOccurrence,
    Setup,
    Visit,
)
from audit.analyzer.focus import FocusFinding
from audit.analyzer.interaction import InteractionResult, RevealedViolation, StateCapture
from audit.analyzer.ollama_base import OllamaError
from audit.analyzer.semantic.analyzers.sc_2_4_6 import HeadingsAndLabelsAnalyzer
from audit.analyzer.semantic.base import AnalysisContext, SemanticFinding
from audit.analyzer.semantic.runner import analyze_page
from audit.crawler import page_progress
from audit.crawler.orchestrator import CrawlConfig, _check_settings
from audit.crawler.page_progress import (
    MAX_LOSSES,
    MAX_LOSSES_ON_PAGE,
    PageProgress,
    Part,
    half_checked_pages,
)
from audit.crawler.stuck_page import TabClosedError
from audit.crawler.style_snapshot import CapturedSheet, StyleSnapshot

MIGRATION = Path(__file__).parents[2] / "src/audit/db/migrations/0066_page_progress"
URL = "https://x.test/"
PAGE = b"<!doctype html><title>Shop</title><main id='m'><p>12 visitors at 9:30</p></main>"
NUMBERS: Part[list[int]] = Part("numbers", list[int])


@pytest.fixture
def scan_id(tmp_db: sqlite3.Connection) -> int:
    row = tmp_db.execute(
        "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'running', '{}')", (URL,)
    )
    return int(row.lastrowid or 0)


def _visit(conn: sqlite3.Connection, scan_id: int, **options: Any) -> PageProgress:
    """The page is visited, once more each time."""
    return PageProgress(conn, scan_id=scan_id, url=URL, **options)


def _rows(conn: sqlite3.Connection) -> list[str]:
    return [row["part"] for row in conn.execute("SELECT part FROM page_progress ORDER BY part")]


def test_forward_rollback_forward(tmp_db: sqlite3.Connection, scan_id: int) -> None:
    _visit(tmp_db, scan_id).keep(NUMBERS, [1])
    tmp_db.executescript(MIGRATION.with_suffix(".rollback.sql").read_text())
    # A scan that runs before the migration goes on as it did without it.
    progress = _visit(tmp_db, scan_id)
    progress.same_page(PAGE)
    progress.keep(NUMBERS, [1])
    assert progress.get(NUMBERS) is None and half_checked_pages(tmp_db, scan_id) == []
    tmp_db.executescript(MIGRATION.with_suffix(".sql").read_text())
    assert _rows(tmp_db) == []


def test_the_rows_go_with_the_report(tmp_db: sqlite3.Connection, scan_id: int) -> None:
    _visit(tmp_db, scan_id).keep(NUMBERS, [1])
    tmp_db.execute("DELETE FROM scans WHERE id = ?", (scan_id,))
    assert _rows(tmp_db) == []


@pytest.mark.parametrize(
    ("now", "settings", "same"),
    [
        (PAGE, "A", True),
        (PAGE.replace(b"12 visitors at 9:30", b"857 visitors at 10:01"), "A", True),
        (PAGE.replace(b"</main>", b"<script>let a = 'other'</script></main>"), "A", False),
        (PAGE.replace(b"visitors", b"guests"), "A", False),
        (PAGE.replace(b"id='m'", b"id='n'"), "A", False),
        (PAGE, "AAA", False),
    ],
    ids=["same", "other numbers", "one more element", "other words", "other id", "other settings"],
)
def test_only_the_same_page_goes_on(
    tmp_db: sqlite3.Connection, scan_id: int, now: bytes, settings: str, same: bool
) -> None:
    first = _visit(tmp_db, scan_id, settings="A")
    first.same_page(PAGE)
    first.keep(NUMBERS, [1, 2])
    again = _visit(tmp_db, scan_id, settings=settings)
    again.same_page(now)
    assert again.get(NUMBERS) == ([1, 2] if same else None)


def test_what_is_in_the_report_stays_when_the_page_changed(
    tmp_db: sqlite3.Connection, scan_id: int
) -> None:
    first = _visit(tmp_db, scan_id)
    first.same_page(PAGE)
    first.keep(NUMBERS, [1])
    first.save_once("browser", lambda: None)
    again = _visit(tmp_db, scan_id)
    again.same_page(b"<p>Another page</p>")
    assert again.saved("browser") and again.get(NUMBERS) == [1]


def test_a_step_is_put_in_the_report_once_and_whole(
    tmp_db: sqlite3.Connection, scan_id: int
) -> None:
    def count() -> None:
        tmp_db.execute("UPDATE scans SET axe_pages_scanned = axe_pages_scanned + 1")

    def breaks() -> None:
        count()
        raise RuntimeError("stopped here")

    first = _visit(tmp_db, scan_id)
    with pytest.raises(RuntimeError):
        first.save_once("browser", breaks)
    assert not first.saved("browser") and not _visit(tmp_db, scan_id).saved("browser")
    first.save_once("browser", count)
    first.save_once("browser", count)
    _visit(tmp_db, scan_id).save_once("browser", count)
    assert tmp_db.execute("SELECT axe_pages_scanned FROM scans").fetchone()[0] == 1


def test_a_finished_page_leaves_nothing(tmp_db: sqlite3.Connection, scan_id: int) -> None:
    progress = _visit(tmp_db, scan_id)
    progress.same_page(PAGE)
    progress.mark_saved("page")
    assert half_checked_pages(tmp_db, scan_id) == [URL]
    progress.finish()
    # Something that ends late is not written down again.
    progress.keep(NUMBERS, [1])
    assert _rows(tmp_db) == [] and half_checked_pages(tmp_db, scan_id) == []


def test_an_unreadable_row_runs_the_check_again(
    tmp_db: sqlite3.Connection, scan_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    progress = _visit(tmp_db, scan_id)
    progress.keep(NUMBERS, [1])
    monkeypatch.setattr(page_progress, "VERSION", page_progress.VERSION + 1)
    assert _visit(tmp_db, scan_id).get(NUMBERS) is None
    tmp_db.execute("UPDATE page_progress SET payload = x'00'")
    assert _visit(tmp_db, scan_id).get(NUMBERS) is None


_VIOLATION = AxeViolation(
    "image-alt", "critical", "Help", "https://h.test", "1.1.1", None, "A", "img", "s", "<img>"
)


def test_everything_click_through_found_comes_back_as_it_was(
    tmp_db: sqlite3.Connection, scan_id: int
) -> None:
    css = "body { color: red }" * 200
    styles = StyleSnapshot((CapturedSheet(css, "", None),), True, {"samples": [1, None, "é"]})
    result = InteractionResult(
        findings=(RevealedViolation(_VIOLATION, "Menu", "k"),),
        states=2,
        screenshots={"hash": b"\x89PNG\xff\x00"},
        captures=tuple(StateCapture(key, "Menu", ("Menu",), b"\x1f\x8b", styles) for key in "ab"),
        limits=("clicks",),
    )
    part: Part[InteractionResult] = Part("interaction", InteractionResult)
    _visit(tmp_db, scan_id).keep(part, result)
    assert _visit(tmp_db, scan_id).get(part) == result


def test_a_checks_occurrence_comes_back_as_the_row_it_makes(
    tmp_db: sqlite3.Connection, scan_id: int
) -> None:
    finding = FocusFinding(
        rule_id="focus-obscured",
        criterion_sc="2.4.11",
        wcag_level="AA",
        impact="serious",
        help="Help",
        target_selector="#go",
        failure_summary="Covered",
        html_snippet="<a id=go>",
    )
    result = CheckResult((Found(finding, b"\x89", revealed_by="Menu", state_key="k"),), (PAGES,))
    part: Part[CheckResult] = Part("focus", CheckResult)
    _visit(tmp_db, scan_id).keep(part, result)
    back = _visit(tmp_db, scan_id).get(part)
    assert back is not None and back.answered == (PAGES,)
    [found] = back.found
    assert isinstance(found.occurrence, SavedOccurrence)
    assert found.occurrence.target_hash == finding.target_hash
    assert (found.picture, found.to_repo_kwargs()) == (b"\x89", result.found[0].to_repo_kwargs())


class _Page:
    url = URL


class _Check(BrowserCheck):
    key: ClassVar[str] = "keyboard"
    ran = 0
    answers = True
    unfinished = False

    @classmethod
    def build(cls, setup: Setup) -> Self:
        return cls()

    async def run(self, page: Any, visit: Visit) -> CheckResult:
        self.ran += 1
        return CheckResult(
            answered=(PAGES,) if self.answers else (),
            counts={"pressed": 3},
            unfinished=self.unfinished,
        )


async def _run_on_page(check: _Check, progress: PageProgress) -> page_checks.ChecksOnPage:
    on_page = page_checks.ChecksOnPage(page_checks.by_key(check), progress=progress)
    await on_page.run(_Page(), check)  # type: ignore[arg-type]
    return on_page


@pytest.mark.parametrize(
    ("answers", "unfinished", "runs"),
    [(True, False, 1), (False, False, 2), (True, True, 2)],
    ids=["answered", "failed", "a part of it got no answer"],
)
async def test_only_a_check_that_gave_its_whole_answer_is_not_run_again(
    tmp_db: sqlite3.Connection, scan_id: int, answers: bool, unfinished: bool, runs: int
) -> None:
    check = _Check()
    check.answers, check.unfinished = answers, unfinished
    await _run_on_page(check, _visit(tmp_db, scan_id))
    on_page = await _run_on_page(check, _visit(tmp_db, scan_id))
    assert check.ran == runs
    assert on_page.results["keyboard"].counts == {"pressed": 3}


async def test_a_result_from_a_lost_tab_is_not_written_down(
    tmp_db: sqlite3.Connection, scan_id: int
) -> None:
    """A check can take the browser's error for its own, and give half a result as a
    whole one. The loss is that check's, not the next one's."""

    class Lost(_Page):
        def locator(self, _selector: str) -> Any:
            raise RuntimeError("Locator.count: Target page, context or browser has been closed")

    progress = _visit(tmp_db, scan_id)
    on_page = page_checks.ChecksOnPage(page_checks.by_key(_Check()), progress=progress)
    with pytest.raises(TabClosedError):
        await on_page.run(Lost(), _Check())  # type: ignore[arg-type]
    progress.tab_lost()
    assert _rows(tmp_db) == ["lost:keyboard"] and on_page.results == {}


async def test_a_check_that_keeps_losing_the_tab_is_left_out(
    tmp_db: sqlite3.Connection, scan_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page's other checks would be lost with it."""
    logged: list[str] = []
    monkeypatch.setattr(check_log, "not_run", lambda key, **_said: logged.append(key))
    check = _Check()
    for _ in range(MAX_LOSSES):
        progress = _visit(tmp_db, scan_id)
        assert not progress.left_out("keyboard")
        progress.starting("keyboard")
        progress.tab_lost()
    on_page = await _run_on_page(check, _visit(tmp_db, scan_id))
    assert (check.ran, on_page.results, logged) == (0, {}, ["keyboard"])


def test_a_page_whose_every_check_loses_the_tab_is_saved_in_the_end(
    tmp_db: sqlite3.Connection, scan_id: int
) -> None:
    """Each loss is a check's doing, so the page is visited again until none is left."""
    visits = 0
    while True:
        progress = _visit(tmp_db, scan_id)
        left = [name for name in "abcdefgh" if not progress.left_out(name)]
        if not left:
            break
        visits += 1
        progress.starting(left[0])
        assert progress.tab_lost()
    assert visits == MAX_LOSSES_ON_PAGE
    # Lost while the page loads: that uses the page's own tries.
    assert not progress.tab_lost()


def test_a_tab_lost_after_a_check_is_not_that_checks_doing(
    tmp_db: sqlite3.Connection, scan_id: int
) -> None:
    for _ in range(MAX_LOSSES):
        progress = _visit(tmp_db, scan_id)
        progress.starting("numbers")
        progress.keep(NUMBERS, [1])
        progress.tab_lost()
    assert not _visit(tmp_db, scan_id).left_out("numbers")


async def test_alfas_checks_are_written_down_when_they_end(
    tmp_db: sqlite3.Connection, scan_id: int
) -> None:
    result = AlfaResult(URL, 200, (), 0, 0, False)
    part: Part[AlfaStatesDone] = Part("states", AlfaStatesDone)

    async def slow() -> AlfaResult:
        await asyncio.sleep(0.01)
        return result

    async def keep(stopped: bool) -> AlfaStatesDone | None:
        progress = _visit(tmp_db, scan_id)
        checks = AlfaPageChecks(load=finished(result))
        checks.take_back(AlfaStatesDone(((result, None, "Menu", "k"), (None, "Failed", "A", "a"))))
        states = (*checks.states, type(checks.states[0])(asyncio.create_task(slow()), "B", "b"))
        progress.keep_when_done(
            part, [state.task for state in states], lambda: states_done(states, ("No snapshot",))
        )
        assert _visit(tmp_db, scan_id).get(part) is None
        if stopped:
            states[-1].task.cancel()
        await asyncio.gather(*(state.task for state in states), return_exceptions=True)
        await asyncio.sleep(0)
        return _visit(tmp_db, scan_id).get(part)

    assert await keep(stopped=True) is None
    done = await keep(stopped=False)
    assert done is not None and [state[2] for state in done.states] == ["Menu", "A", "B"]
    again = AlfaPageChecks(load=finished(result))
    again.take_back(done)
    outcome = await settle(again)
    assert (outcome.states_checked, outcome.state_errors) == (2, ("No snapshot", "Failed"))


async def test_the_ai_model_is_asked_only_what_it_has_not_answered(
    tmp_db: sqlite3.Connection, scan_id: int
) -> None:
    asked: list[str] = []
    finding = SemanticFinding("2.4.4", "A", "serious", "Help", "a", "Vague", "<a>", "hash")

    class Analyzer:
        def __init__(self, criterion: str, fails: bool = False) -> None:
            self.criterion_sc, self.fails = criterion, fails

        async def analyze(self, _ctx: AnalysisContext) -> list[SemanticFinding]:
            asked.append(self.criterion_sc)
            if self.fails:
                raise RuntimeError("the model stopped")
            return [finding]

    page = AnalysisContext(body=PAGE, page=None, page_url=URL)
    first: list[Any] = [Analyzer("2.4.4"), Analyzer("2.4.6", fails=True)]
    assert await analyze_page(page, first, _visit(tmp_db, scan_id)) == [finding]
    second: list[Any] = [Analyzer("2.4.4"), Analyzer("2.4.6")]
    found = await analyze_page(page, second, _visit(tmp_db, scan_id))
    assert (asked, found) == (["2.4.4", "2.4.6", "2.4.6"], [finding, finding])


async def test_a_question_the_ai_model_did_not_answer_is_asked_again(
    tmp_db: sqlite3.Connection, scan_id: int
) -> None:
    """The check goes on without the answer, so it ends like one that found nothing."""

    class Model:
        asked = 0

        async def count_tokens(self, _text: str, *, model: str | None = None) -> int | None:
            return None

        async def generate_json(self, *_args: Any, **_options: Any) -> dict[str, Any]:
            self.asked += 1
            if self.asked == 1:
                raise OllamaError("the model stopped")
            return {"violations": []}

    model: Any = Model()
    body = b"<h1>Shop</h1><h2>Hours</h2><p>We are open every day of the week.</p>"
    for expected in (1, 2, 2):
        page = AnalysisContext(body=body, page=None, page_url=URL)
        analyzers = [HeadingsAndLabelsAnalyzer(provider=model, model="m")]
        assert await analyze_page(page, analyzers, _visit(tmp_db, scan_id)) == []
        assert model.asked == expected


def test_only_the_settings_that_change_what_a_check_finds_count() -> None:
    """Continue scan has its own limits, and is still the same visit."""
    config = CrawlConfig(seed_url=URL, max_pages=5)
    more = replace(config, max_pages=50, max_depth=9, workers=4)
    assert _check_settings(more) == _check_settings(config)
    other = replace(config, wcag_version="2.2")
    assert _check_settings(other) != _check_settings(config)
