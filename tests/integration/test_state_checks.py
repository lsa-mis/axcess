"""The page's other checks in the states that Click-Through opens.

Each page here holds its problem only after a click, so a check of the page as it
loads finds nothing. Every test runs the scan's own page visit (``JsFetcher``), in
the scan's order, on pages served to the browser from memory.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

import pytest

from audit.analyzer.axe import AxeAnalyzer
from audit.analyzer.focus import FocusProbe
from audit.analyzer.forms import ErrorIdentificationProbe
from audit.analyzer.interaction import InteractionProbe
from audit.analyzer.keyboard import KeyboardProbe
from audit.analyzer.markup import MarkupProbe
from audit.analyzer.responsive import ResponsiveProbe
from audit.analyzer.state_checks import LIMIT, MAX_ALIKE
from audit.analyzer.visual import VisualProbe
from audit.crawler.fetcher import FetchResult
from audit.crawler.js_fetcher import JsFetcher

pytestmark = pytest.mark.asyncio(loop_scope="module")

_PAGE = """<!doctype html><html lang=en><meta charset=utf-8><title>A page</title><style>
[hidden] {{ display: none !important }} body {{ font: 16px/1.4 sans-serif }}
.dialog {{ position: fixed; inset: 10% 20%; background: #fff; overflow: auto }}
</style><main><h1>A page</h1><p>Some words on the page.</p>{body}</main></html>"""

# A dialog as it should be: it keeps Tab inside, and closes with its button. With
# Escape too, unless ``escape`` is false.
_DIALOG = """<button id=opener>{name}</button>
<div id=box class=dialog role=dialog aria-modal=true aria-label="A dialog" hidden>{inside}
<button id=shut>Close</button></div><script>
const stops = () => [...box.querySelectorAll('button, input, textarea, a[href]')];
opener.onclick = () => {{ box.hidden = false; stops()[0].focus(); }};
shut.onclick = () => {{ box.hidden = true; }};
box.addEventListener('keydown', (e) => {{
  if (e.key === 'Escape' && {escape}) box.hidden = true;
  const at = stops().indexOf(document.activeElement);
  if (e.key !== 'Tab' || at !== (e.shiftKey ? 0 : stops().length - 1)) return;
  e.preventDefault();
  stops().at(e.shiftKey ? -1 : 0).focus();
}});</script>"""

_PANEL = """<button id=opener aria-expanded=false>{name}</button><div id=box hidden>{inside}</div>
<script>opener.onclick = () => {{ box.hidden = !box.hidden;
opener.setAttribute('aria-expanded', String(!box.hidden)); }};</script>"""

_KEEPS_TAB = """<script>note.addEventListener('keydown', (e) => {
  if (e.key === 'Tab') { e.preventDefault(); e.stopPropagation(); } });</script>"""

_RED_FORM = """<form novalidate action=/sent method=post onsubmit="event.preventDefault();
this.email.style.border = '3px solid rgb(220, 0, 0)';
this.email.setAttribute('aria-invalid', 'true')">
<label>Email <input name=email></label> <button>Add person</button></form>"""


def _dialog(inside: str, *, name: str = "Open the dialog", escape: bool = True) -> str:
    return _DIALOG.format(name=name, inside=inside, escape=str(escape).lower())


def _panel(inside: str, *, name: str = "Show more") -> str:
    return _PANEL.format(name=name, inside=inside)


class _Site:
    """Serves ``pages`` (path: body), and counts what the browser asked for."""

    def __init__(self, browser: Any, pages: dict[str, str]) -> None:
        self.browser, self.pages = browser, pages
        self.asked: Counter[str] = Counter()
        #: Answers for later loads of a path: ``path -> status``.
        self.then: dict[str, int] = {}

    async def __aenter__(self) -> _Site:
        self.context = await self.browser.new_context(
            viewport={"width": 1440, "height": 900}, service_workers="block"
        )

        async def answer(route: Any) -> None:
            path = "/" + route.request.url.split("/", 3)[3]
            self.asked[f"{route.request.method} {path}"] += 1
            status = self.then.get(path, 200) if self.asked[f"GET {path}"] > 1 else 200
            await route.fulfill(
                status=status,
                content_type="text/html",
                body=_PAGE.format(body=self.pages.get(path, "")),
            )

        await self.context.route("**/*", answer)
        axe = AxeAnalyzer.from_bundled()
        self.fetcher = JsFetcher(
            user_agent="test",
            shared_context=self.context,
            axe_analyzer=axe,
            keyboard_probe=KeyboardProbe(),
            focus_probe=FocusProbe(),
            responsive_probe=ResponsiveProbe(),
            markup_probe=MarkupProbe(),
            visual_probe=VisualProbe(),
            form_error_probe=ErrorIdentificationProbe(),
            interaction_probe=InteractionProbe(axe=axe),
            capture_screenshots=True,
        )
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.context.close()

    async def scan(self, path: str = "/") -> FetchResult:
        return await self.fetcher.fetch(f"http://page.test{path}")


def _rows(result: FetchResult) -> list[tuple[str, str]]:
    """The rule and the click of each occurrence found in an opened state."""
    rows = [item.to_repo_kwargs() for item in result.state_findings]
    return [(row["rule_id"], row["revealed_by"]) for row in rows]


@pytest.mark.parametrize(
    ("body", "rule"),
    [
        (_panel('<input placeholder="Type a name">'), "markup-placeholder-only"),
        (
            _dialog(f"<label>Note <textarea id=note></textarea></label>{_KEEPS_TAB}", escape=False),
            "keyboard-trap-stuck",
        ),
        (
            _panel(
                "<p style='height:22px;width:330px;overflow:hidden;margin:0'>"
                "These words fit in their box, but only just now.</p>"
            ),
            "responsive-text-spacing-clipped",
        ),
        (
            _panel("<div style='width:700px'>Wider than a phone.</div>"),
            "responsive-reflow-overflow",
        ),
        (_dialog(_RED_FORM), "form-error-identification"),
    ],
)
async def test_a_problem_behind_a_click_is_found(browser: Any, body: str, rule: str) -> None:
    async with _Site(browser, {"/": body}) as site:
        result = await site.scan()
    opener = "Open the dialog" if "role=dialog" in body else "Show more"
    assert _rows(result) == [(rule, opener)]
    (found,) = result.state_findings
    assert found.screenshot
    # The state it was in is saved, so the inspector can show it.
    assert found.state_key in {
        state.state_key
        for state in (*result.interaction_captures, *result.interaction_tentative_captures)
    }


async def test_what_a_dialog_covers_around_it_is_no_problem(browser: Any) -> None:
    """A good dialog, with one button that keeps Tab on it, over a page of links."""
    links = "".join(f"<p><a href='#{n}'>Link {n}</a></p>" for n in range(8))
    async with _Site(browser, {"/": links + _dialog("<p>All is well.</p>")}) as site:
        result = await site.scan()
    assert result.interaction_states == 1
    assert _rows(result) == []


async def test_a_bar_inside_a_dialog_that_covers_its_rows(browser: Any) -> None:
    rows = "".join(f"<p><a href='#{n}' id=r{n}>Row {n}</a></p>" for n in range(20))
    bar = "<div style='position:sticky;bottom:0;height:150px;background:#eee'>Totals</div>"
    async with _Site(browser, {"/": _dialog(rows + bar)}) as site:
        result = await site.scan()
    assert {rule for rule, _ in _rows(result)} == {"focus-not-obscured"}


async def test_an_editor_that_escape_frees_is_no_trap(browser: Any) -> None:
    """Tab types a tab in it until Escape is pressed, as many code editors do."""
    editor = """<label>Code <textarea id=note></textarea></label><script>let free = false;
    note.addEventListener('keydown', (e) => { if (e.key === 'Escape') { free = true; }
    else if (e.key === 'Tab' && !free) { e.preventDefault(); } e.stopPropagation(); });</script>"""
    async with _Site(browser, {"/": _dialog(editor, escape=False)}) as site:
        assert _rows(await site.scan()) == []


async def test_an_editor_that_fades_out_for_escape_is_no_trap(browser: Any) -> None:
    """Focus leaves a closed dialog late, so the check has to give it a moment."""
    fades = """<script>box.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') setTimeout(() => { box.hidden = true; }, 400); });</script>"""
    editor = f"<label>Note <textarea id=note></textarea></label>{_KEEPS_TAB}{fades}"
    async with _Site(browser, {"/": _dialog(editor, escape=False)}) as site:
        assert _rows(await site.scan()) == []


async def test_the_report_counts_a_form_pressed_in_a_dialog(browser: Any) -> None:
    async with _Site(browser, {"/": _dialog(_RED_FORM)}) as site:
        assert (await site.scan()).form_outcomes == {"fail": 1}


async def test_a_form_in_a_dialog_is_never_sent(browser: Any) -> None:
    """Also when the scan may send empty forms: that is for the page's own."""
    form = "<form action=/sent method=post><label>Name <input name=n></label><button>Add</button>"
    async with _Site(browser, {"/": _dialog(form + "</form>")}) as site:
        site.fetcher._form_error_probe = ErrorIdentificationProbe(send_empty=True)
        await site.scan()
        assert not site.asked["POST /sent"]


async def test_the_zoom_check_sees_the_page_as_it_opens(browser: Any) -> None:
    """Click-Through leaves the wide panel open. Until 2026-12-25 the zoom and layout
    check then said that the page as it loads needs sideways scrolling."""
    async with _Site(browser, {"/": _panel("<div style='width:700px'>Wide.</div>")}) as site:
        result = await site.scan()
    assert result.responsive_check_ran
    assert result.responsive_findings == ()


async def test_a_page_that_does_not_load_again(browser: Any) -> None:
    """Nothing is measured on an error page, and what was found before it is kept."""
    body = _panel('<input placeholder="Type a name">')
    async with _Site(browser, {"/": body}) as site:
        site.then["/"] = 500
        result = await site.scan()
    assert not result.responsive_check_ran
    assert _rows(result) == [("markup-placeholder-only", "Show more")]


async def test_a_state_that_does_not_open_again(browser: Any) -> None:
    """Its button is gone on the second load: skipped, and the scan goes on."""
    once = "<script>if (sessionStorage.seen) opener.remove(); sessionStorage.seen = 1</script>"
    async with _Site(browser, {"/": _panel("<a href='#a'>Once</a>") + once}) as site:
        result = await site.scan()
    assert result.interaction_states == 1
    assert _rows(result) == []


async def test_states_built_alike_are_sampled(browser: Any) -> None:
    """An "Edit" in each row opens the same dialog with other words."""
    rows = "".join(f"<p><button class=edit>Edit {n}</button></p>" for n in range(6))
    script = """<script>document.querySelectorAll('.edit').forEach((b) => { b.onclick = () => {
      who.textContent = b.textContent; box.hidden = false; }; });</script>"""
    async with _Site(browser, {"/": rows + _dialog("<p id=who></p>") + script}) as site:
        result = await site.scan()
        loads = site.asked["GET /"]
    assert LIMIT in result.interaction_limits
    # The first load, one for the zoom check, one more before the form check at most,
    # and one for each state opened again: three of the rows', and the button's own.
    assert loads <= 3 + 2 * (MAX_ALIKE + 1)


async def test_a_clean_state_is_not_opened_again_on_the_next_page(browser: Any) -> None:
    menu = _panel("<a href='#a'>In the menu</a>")
    async with _Site(browser, {"/": menu, "/two": menu}) as site:
        await site.scan()
        await site.scan("/two")
        assert site.asked["GET /two"] < site.asked["GET /"]


async def test_a_page_with_nothing_to_focus_is_checked_all_the_same(browser: Any) -> None:
    """Skipped because there is nothing to find, which is an answer."""
    async with _Site(browser, {"/": ""}) as site:
        result = await site.scan()
        assert site.asked["GET /"] == 1
    assert result.focus_check_ran
    assert result.motion_check_ran
    assert result.keyboard_traps == ()
