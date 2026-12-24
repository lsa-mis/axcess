"""An open report, or the list of them, outlives a refresh that fails.

The rule is in ``hooks/reportRefresh.ts``. A report is loaded again while it is
open. When that failed once, an error took the place of the whole screen: the
reader lost their place, the focus and words that were not saved yet. Now the
screen stays, and one notice says that Axcess tries again. An error takes the
place of a screen only when there is nothing to show, or when the server says
that the report is gone or not theirs to see.

The clock is the test's own, so the seconds to the next try pass at once.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from ._inspector_case import open_manual_review, seed
from .conftest import ALL_HOW_SURE
from .test_accessibility_axe import _AXE_TAGS, _AXE_TEXT, _render_violations

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect

RULE = "stays-open"
CAPTURE = '<!doctype html><html><body><button id="one"></button></body></html>'
FINDINGS = [("#one", '<button id="one"></button>')]
ISSUES = f"/issues?{ALL_HOW_SURE}"

# What Axcess says instead of its answer, and how a screen that has nothing
# else to show then puts it.
NO_ANSWER = 0
SAYS = {
    NO_ANSWER: "Failed to fetch",
    401: "Access token required",
    403: "You may not open this report",
    404: "Report not found",
    500: "Internal Server Error",
}

# An element keeps this mark only when the screen was not built again.
MARK = "element => { element.mine = true; }"
IN_THE_WAY = """notice => {
  const box = notice.closest('[role=status]').getBoundingClientRect();
  return [...document.querySelectorAll('main :is(a, button, input)')].filter(control => {
    const it = control.getBoundingClientRect();
    return it.width && it.left < box.right && it.right > box.left
      && it.top < box.bottom && it.bottom > box.top;
  }).map(control => control.textContent);
}"""
# How much of the control with the focus is under the notice, or under the top bar.
OVER_THE_FOCUS = """notice => notice.closest('[role=status]').getBoundingClientRect().bottom
  - document.activeElement.getBoundingClientRect().top"""
WAKES_UP = "() => ['offline', 'online'].forEach(name => dispatchEvent(new Event(name)))"


class _Report:
    """An open report, and what Axcess says when the browser asks about it."""

    def __init__(self, page: Any, says: int | None) -> None:
        self.page = page
        self.says = says  # None: the real answer
        self.notice = page.get_by_text("Could not refresh. Trying again…")
        self.table = page.get_by_role("table")

    def error(self, says: int) -> Any:
        return self.page.get_by_role("main").get_by_text(SAYS[says]).first

    async def answer(self, route: Any) -> None:
        if self.says is None:
            await route.continue_()
        elif self.says == NO_ANSWER:
            await route.abort()
        else:
            await route.fulfill(status=self.says, json={"detail": SAYS[self.says]})

    async def refresh(self) -> None:
        """The computer wakes up: what is on screen is old, and is loaded again."""
        await self.page.clock.fast_forward(6_000)
        for frame in self.page.frames:  # a panel of Compare reports is a page of its own
            await frame.evaluate(WAKES_UP)

    async def refresh_fails(self) -> None:
        self.says = NO_ANSWER
        await self.refresh()
        await expect(self.notice.or_(self.error(NO_ANSWER)).first).to_be_visible()

    async def shows_only_the_error(self, says: int) -> None:
        await expect(self.error(says)).to_be_visible()
        await expect(self.table).to_have_count(0)
        await expect(self.notice).to_be_hidden()


class _Person:
    """Who is asking, where people sign in to Axcess: checked every 15 seconds."""

    def __init__(self, page: Any, scan_id: int) -> None:
        self.page = page
        self.record = f"/api/scans/{scan_id}"
        self.name: str | None = "a"  # None: the check fails

    async def answer(self, route: Any) -> None:
        if self.name is None:
            await route.abort()
        else:
            await route.fulfill(json={"subject_fingerprint": self.name * 32})

    async def is_checked(self, name: str | None) -> None:
        """The next check, with another answer: the report's record is loaded again for it."""
        self.name = name
        record = self.page.expect_request(lambda request: request.url.endswith(self.record))
        async with record as asked:
            await self.page.clock.fast_forward(15_000)
        await (await asked.value).response()  # none when it fails


async def _open(
    new_page: Any,
    live_server: tuple[str, int],
    screen: str | None,  # None: the list of reports
    says: int | None = None,
    **options: Any,
) -> _Report:
    base, scan_id = live_server
    path = "" if screen is None else f"/{scan_id}{screen}"
    page = await new_page(**{"viewport": {"width": 1280, "height": 500}, **options})
    report = _Report(page, says)
    await page.route("**/api/scans/**", report.answer)
    await page.route("**/api/sites", report.answer)
    await page.clock.install()
    # By a name, as a hosted Axcess is opened: there the browser loads a report
    # again when the network is back. Chromium sends the name to this computer.
    base = base.replace("127.0.0.1", "axcess.localhost")
    await page.goto(f"{base}/app/scans{path}", wait_until="networkidle")
    return report


async def test_issues_stay_and_so_does_the_readers_place(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    db_path, _, scan_id = seeded_db
    report = await _open(new_page, live_server, ISSUES)
    search = report.page.get_by_role("searchbox")
    await search.fill("se")  # in one of the two issue types, and in the one below
    await expect(report.table.get_by_role("row")).to_have_count(2)  # with the header row
    await report.table.evaluate(MARK)
    await report.page.evaluate("() => scrollTo(0, 150)")
    place = "table => [scrollY, table.getBoundingClientRect().top]"
    before = await report.table.evaluate(place)
    assert before[0] == 150

    await report.refresh_fails()

    await expect(report.table).to_have_js_property("mine", True)
    await expect(search).to_be_focused()
    await expect(search).to_have_value("se")
    assert await report.table.evaluate(place) == before
    await expect(report.page.get_by_role("status").filter(has=report.notice)).to_be_visible()

    # The next try works: it brings what is new, and the notice goes.
    seed(db_path, scan_id, CAPTURE, RULE, FINDINGS)
    report.says = None
    await report.page.clock.fast_forward(15_000)
    await expect(report.table.get_by_role("link", name="Edge case")).to_be_visible()
    await expect(report.notice).to_be_hidden()
    await expect(report.table).to_have_js_property("mine", True)


async def test_the_list_of_reports_stays(live_server: tuple[str, int], new_page: Any) -> None:
    report = await _open(new_page, live_server, None)
    await report.table.evaluate(MARK)

    # Also when nothing fails: a hosted Axcess has no settings for AI features to load.
    async with report.page.expect_response("**/api/ai/preferences") as settings:
        await report.refresh()
    assert (await settings.value).status == 404
    await expect(report.table).to_have_js_property("mine", True)

    await report.refresh_fails()

    await expect(report.table).to_have_js_property("mine", True)
    # Nothing is running, so nothing else would load it again.
    report.says = None
    await report.page.clock.fast_forward(15_000)
    await expect(report.notice).to_be_hidden()
    await expect(report.table).to_have_js_property("mine", True)


async def test_words_typed_in_the_inspector_stay(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    db_path, _, scan_id = seeded_db
    page_id = seed(db_path, scan_id, CAPTURE, RULE, FINDINGS)
    report = await _open(new_page, live_server, f"/pages/{page_id}/inspect?issue=axe:{RULE}")
    await open_manual_review(report.page)
    await report.page.route("**/review", lambda route: route.abort())  # nor are they saved
    notes = report.page.get_by_role("textbox", name="Issue notes for the report")
    await notes.fill("Heard with a screen reader: no name.")

    await report.refresh_fails()

    await expect(notes).to_have_value("Heard with a screen reader: no name.")
    await expect(notes).to_be_focused()


async def test_a_running_scan_stays(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Its page is loaded again every two seconds, without anyone asking."""
    with sqlite3.connect(seeded_db[0]) as conn:
        conn.execute("UPDATE scans SET status = 'running', finished_at = NULL")
    report = await _open(new_page, live_server, "")
    stop = report.page.get_by_role("button", name="Stop scan")
    await stop.focus()

    report.says = 500
    await expect(report.notice.or_(report.error(500)).first).to_be_visible()

    await expect(stop).to_be_focused()
    report.says = None
    await expect(report.notice).to_be_hidden()
    await expect(stop).to_be_focused()


@pytest.mark.parametrize("no", [401, 403, 404])
async def test_a_no_from_the_server_takes_the_report_away(
    no: int, live_server: tuple[str, int], new_page: Any
) -> None:
    """Deleted, or not theirs to see any more: nothing of it stays on screen."""
    report = await _open(new_page, live_server, ISSUES)
    await expect(report.table).to_be_visible()

    report.says = no
    await report.refresh()
    await report.shows_only_the_error(no)

    # Nor does it come back when the next try fails for another reason.
    report.says = NO_ANSWER
    await report.refresh()
    await report.shows_only_the_error(NO_ANSWER)


async def test_a_first_load_that_fails_says_so_in_place_of_the_report(
    live_server: tuple[str, int], new_page: Any
) -> None:
    report = await _open(new_page, live_server, ISSUES, says=NO_ANSWER)
    await report.shows_only_the_error(NO_ANSWER)


async def test_a_no_to_one_part_takes_that_part_away(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """This screen reads its counts and not their error, so it went on showing them."""
    report = await _open(new_page, live_server, "/a11y")
    counts = report.page.get_by_role("heading", name="Rule check issues by WCAG criterion")
    await expect(counts).to_be_visible()

    # Deleted, while the report's own record cannot be loaded, which keeps the screen.
    await report.page.route(
        "**/api/scans/*/a11y",
        lambda route: route.fulfill(status=404, json={"detail": SAYS[404]}),
    )
    report.says = NO_ANSWER
    await report.refresh()
    await expect(report.notice).to_be_visible()
    await expect(counts).to_have_count(0)

    report.says = 404
    await report.refresh()
    await report.shows_only_the_error(404)
    # The name of its site goes too.
    trail = report.page.get_by_role("navigation", name="Breadcrumb")
    await expect(trail).not_to_contain_text("example.com")


async def test_a_live_page_says_that_it_could_not_be_loaded_again(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """Without a saved copy, each load opens the site, so Axcess does not try again."""
    db_path, _, scan_id = seeded_db
    page_id = seed(db_path, scan_id, CAPTURE, RULE, FINDINGS)
    report = await _open(new_page, live_server, f"/pages/{page_id}/inspect?issue=axe:{RULE}")
    page, site = report.page, {"opened": 0, "answers": True}

    async def live(route: Any) -> None:
        site["opened"] += 1
        if site["answers"]:
            inspection = await (await route.fetch()).json()
            inspection["page"]["saved_copy"] = False
            inspection["render"]["source"] = "live"
            await route.fulfill(json=inspection)
        else:
            await route.abort()

    await page.route("**/api/scans/*/pages/*/inspect", live)
    await page.reload(wait_until="networkidle")
    shown = page.locator("iframe")
    await shown.evaluate(MARK)
    says = page.get_by_role("status").filter(has_text="Could not reload the live page.")
    await expect(says).to_have_count(0)

    site.update(opened=0, answers=False)
    await report.refresh()
    await expect(says).to_be_visible()
    await expect(shown).to_have_js_property("mine", True)
    for _ in range(3):
        await page.clock.fast_forward(15_000)
    await expect(says).to_be_visible()
    assert site["opened"] == 1

    # Loaded again when the network comes back, as before.
    site["answers"] = True
    await report.refresh()
    await expect(says).to_have_count(0)


async def test_a_failed_check_of_who_is_asking_keeps_a_public_report(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Where people sign in to Axcess, who is asking is checked every 15 seconds.

    A report's record is kept for each person. A check that failed left nobody
    known and no record, so the open report was taken away and built again.
    """
    report = await _open(new_page, live_server, ISSUES)
    page, person = report.page, _Person(report.page, live_server[1])
    await page.route("**/api/protected-scans/identity-context", person.answer)
    await page.reload(wait_until="networkidle")
    # Open for some minutes: the record from before the first check is gone.
    async with page.expect_request_finished(lambda request: "identity-context" in request.url):
        await page.clock.fast_forward(6 * 60_000)
    await report.table.evaluate(MARK)

    await person.is_checked(None)
    await expect(report.table).to_have_js_property("mine", True)
    await person.is_checked("a")
    await expect(report.table).to_have_js_property("mine", True)

    # Never for another person, also when nobody is known after them.
    report.says = NO_ANSWER
    await person.is_checked("b")
    await report.shows_only_the_error(NO_ANSWER)
    await person.is_checked(None)
    await report.shows_only_the_error(NO_ANSWER)
    # And once the server refuses it to one, the first one's copy is gone too.
    report.says = 403
    await person.is_checked("b")
    await report.shows_only_the_error(403)
    report.says = NO_ANSWER
    await person.is_checked("a")
    await report.shows_only_the_error(NO_ANSWER)


async def test_a_first_load_that_failed_does_not_take_the_report_away_later(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """It failed before anybody was known, so that error waited for the next failed check."""
    report = await _open(new_page, live_server, ISSUES)
    page, person = report.page, _Person(report.page, live_server[1])
    await page.route("**/api/protected-scans/identity-context", person.answer)
    person.name, report.says = None, NO_ANSWER
    await page.reload(wait_until="networkidle")
    await report.shows_only_the_error(NO_ANSWER)

    report.says = None
    await person.is_checked("a")
    await report.table.evaluate(MARK)
    await person.is_checked(None)
    await expect(report.table).to_have_js_property("mine", True)


@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_the_notice_covers_no_control_on_a_narrow_screen(
    scheme: str, live_server: tuple[str, int], new_page: Any
) -> None:
    report = await _open(
        new_page,
        live_server,
        ISSUES,
        viewport={"width": 320, "height": 640},
        color_scheme=scheme,
    )
    await report.refresh_fails()
    assert await report.notice.evaluate(IN_THE_WAY) == []

    await report.page.add_script_tag(content=_AXE_TEXT)
    violations = await report.page.evaluate(
        "async tags => (await axe.run({ runOnly: { type: 'tag', values: tags } })).violations",
        _AXE_TAGS,
    )
    assert not violations, _render_violations(violations)


async def test_the_notice_never_covers_the_control_with_the_focus(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """Nothing scrolled the page for a control that had the focus before the notice came."""
    report = await _open(new_page, live_server, ISSUES)
    link = report.table.get_by_role("link").first
    await link.focus()
    # As Shift+Tab leaves it: under the top bar, where the notice comes.
    await link.evaluate("link => scrollBy(0, link.getBoundingClientRect().top - 88)")

    await report.refresh_fails()

    await expect(link).to_be_focused()
    assert await report.notice.evaluate(OVER_THE_FOCUS) <= 0


async def test_the_notice_covers_no_tab_in_a_panel_of_compare_reports(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """A panel has no top bar, and less room over its tabs."""
    report = await _open(new_page, live_server, "/compare", viewport={"width": 1000, "height": 900})
    panel = report.page.frame_locator("iframe")
    await expect(panel.get_by_role("navigation", name="Report views")).to_be_visible()
    report.says = NO_ANSWER
    await report.refresh()
    notice = panel.get_by_text("Could not refresh. Trying again…")
    await expect(notice).to_be_visible()
    assert await notice.evaluate(IN_THE_WAY) == []
