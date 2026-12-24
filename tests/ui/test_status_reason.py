"""A status that needs a reason asks for it in the app's own dialog.

In progress, Fixed, Accepted risk and Not a problem need one. Until
2026-12-23 the app asked with ``window.prompt``. The desktop app is Electron,
which has no ``prompt()``: the call throws, so there none of the four was
ever saved, and nothing said so. Every page here has a ``prompt`` that throws,
as Electron's does. ESLint keeps ``prompt`` out of the frontend from now on
(``no-restricted-globals`` in eslint.config.js).

The dialog and its reasons: components/StatusReasonDialog.tsx. Four places
open it: one occurrence, all occurrences of a rule, all images of an issue
type, and one image.
"""

from __future__ import annotations

import asyncio
import re
import sqlite3
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from audit.db.repo import MAX_STATUS_RATIONALE_LENGTH

from ._dialogs import give_a_reason
from ._inspector_case import seed
from .test_accessibility_axe import _render_violations, _run_axe

pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]

playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect

NO_PROMPT = 'window.prompt = () => { throw new Error("prompt() is not supported."); };'
RULE = "reason-case"
CAPTURE = (
    '<!doctype html><html><body><main><button id="one"></button>'
    '<button id="two"></button></main></body></html>'
)
FINDINGS = [("#one", '<button id="one"></button>'), ("#two", '<button id="two"></button>')]
REASON = "Both buttons have a name since release 2."
HINT = "Say what was changed, and how you checked it."
EMPTY = "Type a reason. The status has not changed."

Choose = Callable[[Any, str, str], Awaitable[None]]


@pytest.fixture
def occurrences(seeded_db: tuple[Path, Path, int]) -> tuple[int, int]:
    """Two occurrences of one rule, on the seeded report's first page."""
    db_path, _, scan_id = seeded_db
    seed(db_path, scan_id, CAPTURE, RULE, FINDINGS)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("UPDATE scans SET axe_pages_scanned = 2 WHERE id = ?", (scan_id,))
        conn.commit()
        rows = "SELECT id FROM page_a11y_findings WHERE rule_id = ? ORDER BY id"
        one, two = (int(row[0]) for row in conn.execute(rows, (RULE,)))
    finally:
        conn.close()
    return one, two


def _saved(
    db_path: Path, finding: int, history: str = "a11y_finding_history"
) -> list[tuple[str, str | None]]:
    """Each status a person gave this occurrence or image, with its reason."""
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            f"SELECT to_status, note FROM {history} "  # noqa: S608, a table name of ours
            "WHERE finding_id = ? AND change_type = 'status_change' ORDER BY id",
            (finding,),
        ).fetchall()
    finally:
        conn.close()


async def _open(new_page: Any, url: str, **options: Any) -> Any:
    page = await new_page(**{"viewport": {"width": 1280, "height": 900}, **options})
    await page.add_init_script(NO_PROMPT)
    await page.goto(url, wait_until="networkidle")
    return page


def _one_occurrence(base: str, scan_id: int) -> str:
    return f"{base}/app/scans/{scan_id}/a11y?wcag_sc=4.1.2"


def _menu(page: Any, finding: int) -> Any:
    return page.get_by_role("combobox", name=f"Status for occurrence {finding}", exact=True)


def _box(page: Any) -> Any:
    return page.get_by_role("dialog").get_by_role("textbox", name="Reason (required)", exact=True)


def _change(page: Any, status: str = "Fixed") -> Any:
    return page.get_by_role("button", name=f"Change status to {status}", exact=True)


@pytest.mark.parametrize("choose_with", ["Enter", "Tab"])
async def test_a_status_is_saved_by_keyboard_alone(
    live_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    occurrences: tuple[int, int],
    new_page: Any,
    choose_with: str,
) -> None:
    """Tab chooses an option and moves focus on. It must not carry focus past
    the box, as it did while the dialog opened before Tab was done, and focus
    must come back to the menu that asked, not to the control after it."""
    base, scan_id = live_server
    one, _ = occurrences
    page = await _open(new_page, _one_occurrence(base, scan_id))
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    await _menu(page, one).focus()
    await page.keyboard.press("f")  # finds Fixed
    await page.keyboard.press(choose_with)
    dialog = page.get_by_role(
        "dialog", name=f"Change status of occurrence #{one} to Fixed?", exact=True
    )
    await expect(dialog).to_be_visible()
    await expect(_box(page)).to_be_focused()
    await expect(_box(page)).to_have_accessible_description(HINT)
    await page.keyboard.type(REASON)
    await page.keyboard.press("Tab")
    await expect(_change(page)).to_be_focused()
    await page.keyboard.press("Enter")

    await expect(page.get_by_text("Status saved", exact=True)).to_be_visible()
    await expect(dialog).to_be_hidden()
    await expect(_menu(page, one)).to_be_focused()
    await expect(_menu(page, one)).to_have_attribute("data-value", "remediated")
    assert _saved(seeded_db[0], one) == [("remediated", REASON)]
    assert errors == []


@pytest.mark.parametrize(
    ("screen", "menu", "button", "loads_again"),
    [
        pytest.param(
            "scans/{scan}/a11y?wcag_sc=4.1.2",
            "Status for occurrence {one}",
            None,  # the menu asks by itself
            "/a11y/findings",
            id="one occurrence",
        ),
        pytest.param(
            "scans/{scan}/a11y/by-rule",
            "New status for all:",
            "Change status of all 2",
            "/a11y/by-rule",
            id="a whole rule",
        ),
        pytest.param(
            "scans/{scan}/findings/grouped",
            "New status for all:",
            "Change status of all 1",
            "/findings/grouped",
            id="a group of images",
        ),
        pytest.param(
            "findings/1", "Change status to:", "Save status", "/findings/1", id="one image"
        ),
    ],
)
async def test_the_control_that_asked_keeps_focus_through_the_save(
    live_server: tuple[str, int],
    occurrences: tuple[int, int],
    new_page: Any,
    screen: str,
    menu: str,
    button: str | None,
    loads_again: str,
) -> None:
    """It can do nothing while the save runs, and says so. It was disabled,
    which drops focus: the reader was left on nothing, at the top of the page
    (SC 2.4.3 Focus Order, Level A). Then the screen loads the saved status
    and draws the control again."""
    base, scan_id = live_server
    page = await _open(new_page, f"{base}/app/{screen.format(scan=scan_id)}")
    release = asyncio.Event()
    sent: list[str] = []

    async def hold(route: Any) -> None:
        sent.append(route.request.url)
        await release.wait()
        await route.continue_()

    await page.route(re.compile(r"/api/(a11y-)?findings/(\d+/|bulk-)status$"), hold)
    name = menu.format(one=occurrences[0])
    asked = page.get_by_role("combobox", name=name, exact=True).first
    await asked.focus()
    await page.keyboard.press("f")  # finds Fixed
    await page.keyboard.press("Enter")
    if button:
        # The first of its kind, whose words change while it saves.
        asked = page.get_by_role("button", name=re.compile(f"^({button}|Changing…)$")).first
        await asked.press("Enter")
    await give_a_reason(page, REASON)
    await expect(asked).to_be_disabled()
    await expect(asked).to_be_focused()
    await page.keyboard.press("Enter")

    async with page.expect_response(
        lambda r: r.request.method == "GET" and urlsplit(r.url).path.endswith(loads_again)
    ):
        release.set()
    await page.wait_for_timeout(200)
    await expect(asked).to_be_focused()
    # The press in between asked nothing, opened nothing and sent nothing.
    await expect(page.get_by_role("dialog")).to_have_count(0)
    await expect(page.get_by_role("listbox")).to_have_count(0)
    assert len(sent) == 1


async def test_a_reason_left_empty_is_said_at_the_box(
    live_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    occurrences: tuple[int, int],
    new_page: Any,
    choose_option: Choose,
) -> None:
    base, scan_id = live_server
    one, _ = occurrences
    page = await _open(new_page, _one_occurrence(base, scan_id))
    await choose_option(page, f"Status for occurrence {one}", "remediated")
    # Nothing is wrong before a person has tried.
    await expect(_box(page)).to_have_attribute("aria-invalid", "false")
    for typed in ("", "  \n "):
        await _box(page).fill(typed)
        await _change(page).click()
        await expect(_box(page)).to_be_focused()
        await expect(_box(page)).to_have_attribute("aria-invalid", "true")
        await expect(_box(page)).to_have_accessible_description(f"{HINT} {EMPTY}")
        await expect(page.get_by_text(EMPTY, exact=True)).to_be_visible()
    assert _saved(seeded_db[0], one) == []
    await _box(page).press_sequentially("Named.")
    await expect(page.get_by_text(EMPTY, exact=True)).to_have_count(0)
    await expect(_box(page)).to_have_attribute("aria-invalid", "false")


@pytest.mark.parametrize("way", ["Escape", "Cancel status change"])
async def test_cancelling_changes_nothing_and_keeps_the_words(
    live_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    occurrences: tuple[int, int],
    new_page: Any,
    choose_option: Choose,
    way: str,
) -> None:
    base, scan_id = live_server
    one, _ = occurrences
    name = f"Status for occurrence {one}"
    page = await _open(new_page, _one_occurrence(base, scan_id))
    # A status with no reason to give is saved at once, and says so.
    await choose_option(page, name, "reviewing")
    said = page.get_by_text("Status saved", exact=True)
    await expect(said).to_be_visible()

    await choose_option(page, name, "remediated")
    await _box(page).fill(REASON)
    if way == "Escape":
        await page.keyboard.press("Escape")
    else:
        await page.get_by_role("button", name=way, exact=True).click()
    await expect(page.get_by_role("dialog")).to_have_count(0)
    await expect(_menu(page, one)).to_be_focused()
    await expect(_menu(page, one)).to_have_attribute("data-value", "reviewing")
    # What was said of the change before is gone, or it would read as this one's.
    await expect(said).to_have_count(0)
    assert _saved(seeded_db[0], one) == [("reviewing", None)]

    # The dialog covers what the reason is about, so the words are still there
    # when the same change is asked for again, and only then.
    await choose_option(page, name, "accepted_risk")
    await expect(_box(page)).to_have_value("")
    await page.keyboard.press("Escape")
    await choose_option(page, name, "remediated")
    await expect(_box(page)).to_have_value(REASON)


async def test_a_save_that_fails_keeps_the_words(
    live_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    occurrences: tuple[int, int],
    new_page: Any,
    choose_option: Choose,
) -> None:
    base, scan_id = live_server
    one, _ = occurrences
    name = f"Status for occurrence {one}"
    page = await _open(new_page, _one_occurrence(base, scan_id))
    await page.route("**/api/a11y-findings/*/status", lambda route: route.abort())
    await choose_option(page, name, "remediated")
    await give_a_reason(page, REASON)
    failed = page.get_by_text("Status not saved. Try again.", exact=True)
    await expect(failed).to_be_visible()
    await expect(_menu(page, one)).to_have_attribute("data-value", "new")

    await page.unroute("**/api/a11y-findings/*/status")
    await choose_option(page, name, "remediated")
    await expect(failed).to_have_count(0)
    await expect(_box(page)).to_have_value(REASON)
    await _change(page).click()
    await expect(page.get_by_text("Status saved", exact=True)).to_be_visible()
    assert _saved(seeded_db[0], one) == [("remediated", REASON)]

    # Saved, so the next time starts empty.
    await choose_option(page, name, "new")
    await expect(_menu(page, one)).to_have_attribute("data-value", "new")
    await choose_option(page, name, "remediated")
    await expect(_box(page)).to_have_value("")


async def test_a_reason_over_the_limit_is_said_and_never_cut(
    live_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    occurrences: tuple[int, int],
    new_page: Any,
    choose_option: Choose,
) -> None:
    base, scan_id = live_server
    one, _ = occurrences
    page = await _open(new_page, _one_occurrence(base, scan_id))
    await choose_option(page, f"Status for occurrence {one}", "remediated")
    long = "a" * (MAX_STATUS_RATIONALE_LENGTH + 37)
    too_long = "The reason is 37 characters too long. The limit is 2,000 characters."
    await _box(page).fill(long)
    await _change(page).click()
    await expect(page.get_by_text(too_long, exact=True)).to_be_visible()
    await expect(_box(page)).to_be_focused()
    await expect(_box(page)).to_have_accessible_description(f"{HINT} {too_long}")
    assert await _box(page).input_value() == long
    assert _saved(seeded_db[0], one) == []
    # Counted as the server counts: an emoji is one character, not two.
    most = "\U0001f642" * MAX_STATUS_RATIONALE_LENGTH
    await _box(page).fill(most)
    await _change(page).click()
    await expect(page.get_by_text("Status saved", exact=True)).to_be_visible()
    assert _saved(seeded_db[0], one) == [("remediated", most)]


async def test_a_whole_rule_names_how_many_and_is_sent_once(
    live_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    occurrences: tuple[int, int],
    new_page: Any,
    choose_option: Choose,
) -> None:
    base, scan_id = live_server
    page = await _open(new_page, f"{base}/app/scans/{scan_id}/a11y/by-rule")
    sent: list[Any] = []
    page.on(
        "request",
        lambda r: sent.append(r.post_data_json) if r.url.endswith("/bulk-status") else None,
    )
    await choose_option(page, "New status for all:", "remediated")
    opener = page.get_by_role("button", name="Change status of all 2", exact=True)
    await opener.click()
    await expect(
        page.get_by_role(
            "dialog", name=f"Change status of all 2 occurrences of “{RULE}” to Fixed?", exact=True
        )
    ).to_be_visible()
    await page.keyboard.press("Escape")
    await expect(opener).to_be_focused()
    assert sent == []

    await opener.click()
    await _box(page).fill(REASON)
    await _change(page).dblclick()
    await expect(page.get_by_text("Status changed for 2", exact=True)).to_be_visible()
    assert sent == [{"finding_ids": list(occurrences), "status": "remediated", "rationale": REASON}]
    for finding in occurrences:
        assert _saved(seeded_db[0], finding) == [("remediated", REASON)]


async def test_a_large_rule_is_changed_whole_and_says_how_many(
    live_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    new_page: Any,
    choose_option: Choose,
    choose_filter: Callable[..., Awaitable[None]],
) -> None:
    """The server took 500 at most until 2026-12-24, so a rule with more could
    not be changed at all. The line that says it is under way is in the page
    before it has words, or a screen reader may not read them out."""
    base, scan_id = live_server
    many = [(f"#n{n}", "<button></button>") for n in range(1_234)]
    seed(seeded_db[0], scan_id, CAPTURE, RULE, many)
    with sqlite3.connect(seeded_db[0]) as conn:
        conn.execute(
            "UPDATE page_a11y_findings SET status = 'reviewing'"
            " WHERE rule_id = ? AND target_selector IN ('#n0', '#n1')",
            (RULE,),
        )
    page = await _open(new_page, f"{base}/app/scans/{scan_id}/a11y/by-rule")
    answer = asyncio.Event()

    async def wait(route: Any) -> None:
        await answer.wait()
        await route.continue_()

    await page.route("**/bulk-status", wait)
    opener = page.get_by_role("button", name="Change status of all 1,234", exact=True)
    line = await opener.evaluate_handle("b => b.parentElement.querySelector('[role=status]')")
    says = "([line, words]) => line.textContent === words"
    assert await page.evaluate(says, [line, ""])

    await choose_option(page, "New status for all:", "remediated")
    await opener.click()
    question = f"Change status of all 1,234 occurrences of “{RULE}” to Fixed?"
    await expect(page.get_by_role("dialog", name=question, exact=True)).to_be_visible()
    await give_a_reason(page, REASON)
    changing = "Changing the status of 1,234 occurrences…"
    await page.wait_for_function(says, arg=[line, changing])
    # A filter chosen meanwhile leaves two in the list. The change is for all.
    await choose_filter(page, "Status", "reviewing", menu="Filter issues")
    rows = page.locator("table").first.locator("tbody tr")
    await expect(rows).to_have_count(2)
    assert await page.evaluate(says, [line, changing])
    await page.go_back()
    await expect(rows).not_to_have_count(2)
    answer.set()
    await page.wait_for_function(says, arg=[line, "Status changed for 1,234"])

    conn = sqlite3.connect(seeded_db[0])
    try:
        saved = conn.execute(
            "SELECT a.status, h.note, COUNT(*) FROM page_a11y_findings a "
            "JOIN a11y_finding_history h ON h.finding_id = a.id WHERE a.rule_id = ? "
            "GROUP BY a.status, h.note",
            (RULE,),
        ).fetchall()
    finally:
        conn.close()
    assert saved == [("remediated", REASON, 1_234)]


async def test_two_groups_of_one_rule_keep_their_own_words(
    live_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    occurrences: tuple[int, int],
    new_page: Any,
) -> None:
    """What a rule flagged and what it could not decide are two groups. With
    as many occurrences in each, both ask the same question, word for word.
    What was typed for one came up for the other, to be saved there."""
    base, scan_id = live_server
    conn = sqlite3.connect(seeded_db[0])
    try:
        undecided = "UPDATE page_a11y_findings SET engine_outcome = 'cant_tell' WHERE id = ?"
        conn.execute(undecided, (occurrences[1],))
        conn.commit()
    finally:
        conn.close()
    page = await _open(new_page, f"{base}/app/scans/{scan_id}/a11y/by-rule")
    openers = page.get_by_role("button", name="Change status of all 1", exact=True)
    await expect(openers).to_have_count(2)
    for menu in await page.get_by_role("combobox", name="New status for all:", exact=True).all():
        await menu.focus()
        await page.keyboard.press("f")  # finds Fixed
        await page.keyboard.press("Enter")

    await openers.first.click()
    await _box(page).fill(REASON)
    await page.keyboard.press("Escape")
    await openers.last.click()
    await expect(_box(page)).to_have_value("")
    await page.keyboard.press("Escape")
    await openers.first.click()
    await expect(_box(page)).to_have_value(REASON)


async def test_a_group_of_one_image_is_named_as_one(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """The seeded report has two issue types with one image each."""
    base, scan_id = live_server
    page = await _open(new_page, f"{base}/app/scans/{scan_id}/findings/grouped")
    menu = page.get_by_role("combobox", name="New status for all:", exact=True).first
    await menu.focus()
    await page.keyboard.press("f")  # finds Fixed
    await page.keyboard.press("Enter")
    await page.get_by_role("button", name="Change status of all 1", exact=True).first.click()
    await expect(
        page.get_by_role(
            "dialog", name=re.compile(r"^Change status of 1 image in “[^”]+” to Fixed\?$")
        )
    ).to_be_visible()
    await give_a_reason(page, REASON)
    await expect(page.get_by_text("Status changed for 1", exact=True)).to_be_visible()
    saved = [_saved(seeded_db[0], image, "finding_history") for image in (1, 2)]
    assert sorted(saved) == [[], [("remediated", REASON)]]


async def test_number_keys_ask_and_wait_behind_the_dialog(
    live_server: tuple[str, int], seeded_db: tuple[Path, Path, int], new_page: Any
) -> None:
    """On an image's page, 3 is Fixed and 1 is Reviewing, which needs no
    reason. In the dialog's box they are text. On its buttons they do
    nothing: 1 would save behind it."""
    base, _ = live_server
    page = await _open(new_page, f"{base}/app/findings/1")
    sent: list[str] = []
    page.on("request", lambda r: sent.append(r.url) if r.method == "POST" else None)
    await page.keyboard.press("3")
    dialog = page.get_by_role("dialog", name="Change status of image #1 to Fixed?", exact=True)
    await expect(_box(page)).to_be_focused()
    await expect(_box(page)).to_have_value("")
    await page.keyboard.type("1 of 3 done, 0 left.")
    await expect(_box(page)).to_have_value("1 of 3 done, 0 left.")
    await page.get_by_role("button", name="Cancel status change", exact=True).focus()
    await page.keyboard.press("1")
    await expect(dialog).to_be_visible()
    await page.keyboard.press("Enter")
    await expect(page.get_by_text("Status not changed", exact=True)).to_be_visible()
    assert sent == []

    await page.keyboard.press("3")
    await give_a_reason(page, REASON)
    await expect(page.get_by_text("Status changed to Fixed", exact=True)).to_be_visible()
    assert _saved(seeded_db[0], 1, "finding_history") == [("remediated", REASON)]


async def test_an_images_last_message_goes_when_the_dialog_opens(
    live_server: tuple[str, int], new_page: Any
) -> None:
    """A reader can keep messages until they dismiss them. "Status not
    changed" then stood behind the next question, and after a second Cancel
    nothing new was there to be said (SC 4.1.3 Status Messages, Level AA)."""
    base, _ = live_server
    page = await _open(new_page, f"{base}/app/about")
    keep = "localStorage.setItem('axcess.preferences', JSON.stringify({messageTiming: 'never'}))"
    await page.evaluate(keep)
    await page.goto(f"{base}/app/findings/1", wait_until="networkidle")
    said = page.get_by_text("Status not changed", exact=True)
    for _ in range(2):
        await page.keyboard.press("3")
        await expect(_box(page)).to_be_focused()
        await expect(said).to_have_count(0)
        await page.keyboard.press("Escape")
        await expect(said).to_be_visible()


async def test_leaving_the_screen_closes_the_question(
    live_server: tuple[str, int],
    seeded_db: tuple[Path, Path, int],
    occurrences: tuple[int, int],
    new_page: Any,
    choose_option: Choose,
) -> None:
    base, scan_id = live_server
    one, _ = occurrences
    page = await _open(new_page, f"{base}/app/scans/{scan_id}/a11y")
    await page.evaluate("window.__sameDocument = true")
    await page.get_by_role("link", name="WCAG 4.1.2", exact=True).click()
    await choose_option(page, f"Status for occurrence {one}", "remediated")
    await _box(page).fill(REASON)
    await page.go_back()
    await expect(page.get_by_role("dialog")).to_have_count(0)
    await expect(page.get_by_role("link", name="WCAG 4.1.2", exact=True)).to_be_visible()
    assert await page.evaluate("window.__sameDocument") is True
    assert _saved(seeded_db[0], one) == []


@pytest.mark.parametrize("width", [1280, 320])
@pytest.mark.parametrize("theme", ["light", "dark"])
async def test_the_open_dialog_passes_axe(
    live_server: tuple[str, int],
    occurrences: tuple[int, int],
    new_page: Any,
    choose_option: Choose,
    theme: str,
    width: int,
) -> None:
    base, scan_id = live_server
    page = await _open(
        new_page,
        f"{base}/app/scans/{scan_id}/a11y/by-rule",
        color_scheme=theme,
        viewport={"width": width, "height": 800},
    )
    await choose_option(page, "New status for all:", "false_positive")
    await page.get_by_role("button", name="Change status of all 2", exact=True).click()
    dialog = page.get_by_role("dialog")
    await expect(dialog).to_be_visible()
    violations = await _run_axe(page)
    assert not violations, f"{theme} {width}px:\n{_render_violations(violations)}"
    await _change(page, "Not a problem").click()
    await expect(page.get_by_text(EMPTY, exact=True)).to_be_visible()
    violations = await _run_axe(page)
    assert not violations, f"{theme} {width}px, no reason:\n{_render_violations(violations)}"
    # Nothing needs sideways scrolling (SC 1.4.10 Reflow, Level AA).
    assert await dialog.evaluate("(d) => d.scrollWidth <= d.clientWidth")
