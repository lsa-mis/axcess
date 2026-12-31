"""Integration tests for the live-page interaction probe.

Real Playwright + real axe against ``tests/fixtures/site/interaction/``.

The fixture is built so each guarantee fails loudly rather than silently:

  * an ``image-alt`` violation is present at load — it must be reported by
    the load-state pass and never again, however many revealed states it
    survives into;
  * an unlabelled input does not exist until "Add another guest" is pressed
    — a load-time-only scan cannot see it at all;
  * a "Sign out" button records its own activation, so the blocked-label
    guard is verified by observation rather than assumed;
  * ten same-shaped calendar buttons increment a counter, so the repeat cap
    is measured rather than assumed.
"""

from __future__ import annotations

import asyncio
import gzip
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import pytest_asyncio
from structlog.testing import capture_logs

from audit.analyzer.axe import AxeAnalyzer
from audit.analyzer.interaction import InteractionProbe, safety
from audit.analyzer.interaction.safety import asks_by_itself, guard_closes_tabs_of
from audit.analyzer.page_checks import by_key
from audit.analyzer.responsive.check import ResponsiveCheck
from audit.crawler.js_fetcher import JsFetcher

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "site" / "interaction"


def _file_url(name: str) -> str:
    return (FIXTURE_DIR / name).resolve().as_uri()


playwright = pytest.importorskip("playwright.async_api")

# One browser per module (tests/integration/conftest.py), so the tests run on
# the module's event loop. Each still gets its own context from ``page``, and
# the tests that take ``browser`` build and close their own.
pytestmark = pytest.mark.asyncio(loop_scope="module")


@pytest_asyncio.fixture(loop_scope="module")
async def page(browser):  # type: ignore[no-untyped-def]
    ctx = await browser.new_context(viewport={"width": 1440, "height": 900})
    try:
        p = await ctx.new_page()
        yield p
    finally:
        await ctx.close()


@pytest.fixture
def axe() -> AxeAnalyzer:
    return AxeAnalyzer.from_bundled()


@pytest.mark.integration
async def test_reveals_violation_that_only_exists_after_a_click(page, axe) -> None:  # type: ignore[no-untyped-def]
    """The unlabelled input appears only after "Add another guest"."""
    await page.goto(_file_url("hidden_state.html"))
    baseline = await axe.run(page, "AA")

    # The whole premise: a load-time pass cannot see this.
    assert not any(v.rule_id == "label" for v in baseline)

    probe = InteractionProbe(axe=axe)
    revealed = (await probe.run(page, baseline=baseline)).findings

    label_findings = [r for r in revealed if r.violation.rule_id == "label"]
    assert label_findings, "probe did not find the input revealed by clicking"
    assert "Add another guest" in label_findings[0].revealed_by


@pytest.mark.integration
async def test_load_state_violation_is_never_reported_again(page, axe) -> None:  # type: ignore[no-untyped-def]
    """The core dedupe guarantee.

    ``image-alt`` is on the page at load and survives into every state a
    click reveals. It must appear in the baseline and be entirely absent
    from the probe's output — otherwise it would be reported once per
    clicked state.
    """
    await page.goto(_file_url("hidden_state.html"))
    baseline = await axe.run(page, "AA")
    assert any(v.rule_id == "image-alt" for v in baseline), "fixture regressed"

    revealed = (await InteractionProbe(axe=axe).run(page, baseline=baseline)).findings

    assert not any(r.violation.rule_id == "image-alt" for r in revealed)
    # Nothing is emitted twice, whatever the rule.
    hashes = [r.violation.target_hash for r in revealed]
    assert len(hashes) == len(set(hashes))


@pytest.mark.integration
async def test_never_operates_a_destructive_control(page, axe) -> None:  # type: ignore[no-untyped-def]
    """ "Sign out" must not be clicked, and the page proves it."""
    await page.goto(_file_url("hidden_state.html"))
    baseline = await axe.run(page, "AA")

    await InteractionProbe(axe=axe).run(page, baseline=baseline)

    signed_out = await page.evaluate("() => document.body.dataset.signedOut || 'no'")
    assert signed_out == "no", "probe clicked a control whose label is blocked"


@pytest.mark.integration
async def test_never_marks_messages_read_or_bookmarks(page, axe) -> None:  # type: ignore[no-untyped-def]
    """ "Mark all as read" and its kin change the account, so are never pressed.

    Real pages: a signed-in scan pressed a notifications menu's "Mark all as
    read" on 98 of 100 pages. The menu itself is still opened and checked.
    """
    await page.goto(_file_url("notifications_menu.html"))
    baseline = await axe.run(page, "AA")

    result = await InteractionProbe(axe=axe).run(page, baseline=baseline)

    pressed = await page.evaluate("() => document.body.dataset.pressed || ''")
    assert pressed == "", f"probe pressed state-changing controls: {pressed}"
    assert result.blocked_controls == 4
    assert result.states >= 1, "the menu holding them must still be opened"


@pytest.mark.integration
async def test_repeated_controls_are_sampled_not_exhausted(page, axe) -> None:  # type: ignore[no-untyped-def]
    """Ten same-shaped buttons must not produce ten clicks."""
    await page.goto(_file_url("hidden_state.html"))
    baseline = await axe.run(page, "AA")

    await InteractionProbe(axe=axe, max_repeated=3).run(page, baseline=baseline)

    clicks = int(await page.evaluate("() => document.getElementById('clicks').textContent"))
    assert clicks <= 3, f"repeat cap ignored: {clicks} calendar buttons clicked"


@pytest.mark.integration
async def test_click_budget_is_respected(page, axe) -> None:  # type: ignore[no-untyped-def]
    """A tight budget bounds the work even on a page full of controls."""
    await page.goto(_file_url("hidden_state.html"))
    baseline = await axe.run(page, "AA")

    revealed = (await InteractionProbe(axe=axe, max_clicks=2).run(page, baseline=baseline)).findings

    # The budget counts CLICKS, not findings: one revealed state can carry
    # several violations at once (an unlabelled input fails `label` and
    # `target-size` together). So bound the number of distinct controls
    # credited with a reveal, which is what the budget actually governs.
    controls_used = {r.revealed_by for r in revealed}
    assert len(controls_used) <= 2


@pytest.mark.integration
async def test_a_control_is_operated_only_once(page, axe) -> None:  # type: ignore[no-untyped-def]
    """Regression: the nested sweep must not re-click its own parent.

    ``_operate`` recurses into whatever the click revealed. That nested
    sweep re-reads the DOM, so if the control were only recorded as seen
    *after* ``_operate`` returned, the nested sweep would find it untouched
    and press it again — once per depth level. An end-to-end run caught this
    as one "Add another guest" press appending three inputs and reporting
    one defect three times over.

    The form holds one input per press, so it counts the presses directly.
    """
    await page.goto(_file_url("hidden_state.html"))
    baseline = await axe.run(page, "AA")

    revealed = (await InteractionProbe(axe=axe, max_depth=2).run(page, baseline=baseline)).findings

    presses = await page.evaluate(
        "() => document.getElementById('guests').querySelectorAll('input').length"
    )
    assert presses == 1, f"control operated {presses} times, expected once"

    # ...and therefore the one unlabelled input is one finding, not three.
    assert len([r for r in revealed if r.violation.rule_id == "label"]) == 1


async def test_nested_control_is_explored_at_depth_one(page, axe) -> None:  # type: ignore[no-untyped-def]
    """A control revealed by a click must be reachable, and cost one level.

    The stress fixture holds a genuine two-level chain: "Account menu"
    reveals "More options", which reveals an unlabelled field. Reaching
    that field is only possible if the nested sweep looks at what the
    click revealed instead of re-reading the whole document — when it
    re-read the document, the first control that changed anything dragged
    every flat button on the page down to depth 1, and the depth budget
    was gone before the chain could be walked.
    """
    await page.goto(_file_url("stress.html"))
    baseline = await axe.run(page, "AA")

    revealed = (
        await InteractionProbe(axe=axe, max_clicks=40, max_depth=2).run(page, baseline=baseline)
    ).findings

    deep = [r for r in revealed if r.violation.target_selector == "#deep-field"]
    assert deep, (
        "the field behind Account menu -> More options was not reached; "
        "nested sweeps are not scoped to the revealed subtree"
    )
    assert deep[0].violation.rule_id == "label"
    # Attributed to the control actually operated, not to the outer menu.
    assert deep[0].revealed_by == "More options"


async def test_flat_controls_do_not_consume_recursion_depth(page, axe) -> None:  # type: ignore[no-untyped-def]
    """Depth must measure nesting, not "how many clicks changed something".

    With ``max_depth=1`` no nested sweep may run at all. Every control that
    was operable at load must still be operated, because none of them are
    nested — they only looked nested when the sweep re-read the document.
    """
    await page.goto(_file_url("stress.html"))
    baseline = await axe.run(page, "AA")

    revealed = (
        await InteractionProbe(axe=axe, max_clicks=40, max_depth=1).run(page, baseline=baseline)
    ).findings

    # Reachable without descending: each is a top-level control.
    for label in ("Add another guest", "Photos", "Open booking dialog"):
        assert any(r.revealed_by == label for r in revealed), (
            f'"{label}" is a load-state control and must be operated at depth 0'
        )
    # Not reachable: it only exists after another click.
    assert not any(r.revealed_by == "More options" for r in revealed), (
        "max_depth=1 forbids descending, so the nested control must be skipped"
    )


@pytest.mark.parametrize("max_depth", [1, 2, 3, 4, 5])
async def test_depth_limit_counts_nesting_levels_exactly(page, axe, max_depth) -> None:  # type: ignore[no-untyped-def]
    """``max_depth=N`` must reach exactly N levels of a nesting chain.

    ``nested_depth.html`` is a five-level chain where each level reveals both
    an uniquely-numbered unlabelled field and the button for the next level,
    so the deepest field found is an exact readout of the recursion depth.

    This pins down two failures that both let depth drift from nesting. The
    sweep used to re-read the whole document on every pass, so a revealed
    button was picked back up at depth 0 and clicked there: the chain walked
    to level three under ``max_depth=1``. And the nested sweep used to see
    the whole document rather than what the click revealed, which spent the
    depth budget on flat controls before any chain could be walked.
    """
    await page.goto(_file_url("nested_depth.html"))
    baseline = await axe.run(page, "AA")

    revealed = (
        await InteractionProbe(axe=axe, max_clicks=60, max_depth=max_depth).run(
            page, baseline=baseline
        )
    ).findings

    # A set: one field can fail several rules (label *and* target-size), and
    # what is being measured is which levels were reached, not how many
    # violations each level happened to contain.
    reached = sorted(
        {
            int(m.group(1))
            for r in revealed
            if (m := re.match(r"#field-(\d)$", r.violation.target_selector))
        }
    )
    assert reached == list(range(1, max_depth + 1)), (
        f"max_depth={max_depth} should reach levels 1..{max_depth}, reached {reached}"
    )


async def test_concurrent_pages_each_get_their_own_state_count(browser, axe) -> None:  # type: ignore[no-untyped-def]
    """One probe serves every worker, so its result must not be shared state.

    The count was kept on the probe and read after the call. The probe is
    built once per crawl and used by two workers concurrently, so one page's
    pass reset the field before another read it: a scan whose log showed
    2,637 state-changing clicks recorded 2,585. A returned value cannot be
    raced, and this fails if the count ever moves back onto the instance.
    """
    probe = InteractionProbe(axe=axe, max_clicks=40)

    async def _scan(name: str):  # type: ignore[no-untyped-def]
        context = await browser.new_context(viewport={"width": 1440, "height": 900})
        page = await context.new_page()
        try:
            await page.goto(_file_url(name))
            baseline = await axe.run(page, "AA")
            return await probe.run(page, baseline=baseline)
        finally:
            await context.close()

    # The same probe instance, two pages in flight at once.
    stress, hidden = await asyncio.gather(_scan("stress.html"), _scan("hidden_state.html"))

    assert stress.states > 0, "the busier fixture reached no states"
    assert hidden.states > 0, "the simpler fixture reached no states"
    # Each result describes its own page: a shared field would have made one
    # of these carry the other's total, or zero.
    assert stress.states != hidden.states or len(stress.findings) != len(hidden.findings)
    assert len(stress.findings) == len({f.violation.target_hash for f in stress.findings})


class _NoopAxe:
    async def run(self, *_args, **_kwargs):  # type: ignore[no-untyped-def]
        return []


async def test_distinct_equal_named_controls_and_fixed_controls_are_clicked(page) -> None:  # type: ignore[no-untyped-def]
    await page.set_content("""
        <main id="cards"></main><aside style="position:fixed;right:0;top:0">
        <button id="fixed" onclick="window.clicked.push('fixed')">Open help</button></aside>
        <label><input type="checkbox" onclick="window.clicked.push('checkbox')">Show details</label>
        <a href="#" role="button"
          onclick="event.preventDefault();window.clicked.push('anchor')">Expand</a>
        <script>
          window.clicked = [];
          for (let i=0; i<8; i++) {
            const button = document.createElement('button');
            button.className = 'card'; button.textContent = 'Details';
            // Each card opens its own detail, so the cards are a shape that
            // does something. A control that changes nothing is sampled a few
            // times and then left alone, which is a different guarantee and
            // has its own test; this one is about equal names at distinct
            // locations being distinct controls.
            button.onclick = () => {
              window.clicked.push(i);
              button.insertAdjacentHTML('afterend', '<p>Detail ' + i + '</p>');
            };
            document.getElementById('cards').append(button);
          }
        </script>
    """)
    await InteractionProbe(axe=_NoopAxe(), settle_ms=0).run(page)  # type: ignore[arg-type]
    clicked = await page.evaluate("window.clicked")
    assert clicked == [*range(8), "fixed", "checkbox", "anchor"]


async def test_nested_siblings_survive_escape_handling(page) -> None:  # type: ignore[no-untyped-def]
    await page.set_content("""
        <button id="menu" onclick="panel.hidden=false">Menu</button>
        <div id="panel" hidden>
          <button id="first"
          onclick="window.clicked.push('first');this.dataset.used='1'">First</button>
          <button id="second"
          onclick="window.clicked.push('second');this.dataset.used='1'">Second</button>
        </div>
        <script>
          window.clicked=[];
          document.addEventListener('keydown', e => {if (e.key==='Escape') panel.hidden=true});
        </script>
    """)
    await InteractionProbe(axe=_NoopAxe(), settle_ms=0).run(page)  # type: ignore[arg-type]
    assert await page.evaluate("window.clicked") == ["first", "second"]


async def test_disabled_and_unsafe_actions_are_not_clicked(page) -> None:  # type: ignore[no-untyped-def]
    await page.set_content("""
        <script>window.clicked=[]</script>
        <button onclick="window.clicked.push('subscription')">Subscribe now</button>
        <span id="pay-label">Make payment</span>
        <button aria-labelledby="pay-label"
          onclick="window.clicked.push('payment')">Continue</button>
        <button onclick="window.clicked.push('save')">Save changes</button>
        <button onclick="window.clicked.push('send')">Send invitation</button>
        <button disabled onclick="window.clicked.push('disabled')">More</button>
        <button aria-disabled="true" onclick="window.clicked.push('aria-disabled')">More</button>
        <form onsubmit="window.clicked.push('form');return false">
          <button>Continue</button><input type="submit" value="Continue">
        </form>
        <button
          onclick="if(confirm('Proceed?'))window.clicked.push('confirmed')">Show preview</button>
        <button onclick="window.clicked.push('safe')">Open details</button>
    """)
    await InteractionProbe(axe=_NoopAxe(), settle_ms=0).run(page)  # type: ignore[arg-type]
    assert await page.evaluate("window.clicked") == ["safe"]


async def test_network_writes_and_popups_are_blocked_without_affecting_other_tabs(browser) -> None:  # type: ignore[no-untyped-def]
    context = await browser.new_context(service_workers="block")
    requests: list[tuple[str, str]] = []
    html = """
        <button id="preview"
          onclick="fetch('/api/update', {method:'POST'}).catch(()=>{})">Preview</button>
        <button id="reset" onclick="fetch('/api/delete?id=1').catch(()=>{})">More details</button>
        <button id="popup" onclick="window.open('/payment')">View account</button>
        <button id="external"
          onclick="fetch('https://elsewhere.test/read').catch(()=>{})">Open resource</button>
        <button id="nav" onclick="location.href='/results'">Results</button>
        <button id="read"
          onclick="fetch('/api/content').then(()=>this.dataset.loaded='1')">Help</button>
    """

    async def fixture(route):  # type: ignore[no-untyped-def]
        requests.append((route.request.method, route.request.url))
        await route.fulfill(status=200, content_type="text/html", body=html)

    await context.route("**/*", fixture)
    page = await context.new_page()
    other = await context.new_page()
    try:
        await page.goto("https://fixture.test/")
        await other.goto("https://fixture.test/other")
        requests.clear()
        probe = InteractionProbe(axe=_NoopAxe(), settle_ms=10)  # type: ignore[arg-type]
        task = asyncio.create_task(probe.run(page))
        await asyncio.sleep(0.1)
        await other.evaluate("fetch('/unrelated', {method:'POST'})")
        result = await task
        assert ("POST", "https://fixture.test/unrelated") in requests
        assert ("GET", "https://fixture.test/api/content") in requests
        assert all(
            "/api/update" not in url
            and "/api/delete" not in url
            and "/payment" not in url
            and "/results" not in url
            and "elsewhere.test" not in url
            for _, url in requests
        )
        assert "https://fixture.test/results" in result.urls
        # "payment" is a blocked label, so this one is refused twice over.
        assert not any("/payment" in url for url in result.urls)
        # The temporary guard must not leak into later page work.
        await page.evaluate("fetch('/after', {method:'POST'})")
        assert ("POST", "https://fixture.test/after") in requests
    finally:
        await context.close()


# Cut down from a real course site (2026-12-22). Each homework has a panel with
# its own "Continue"; that sends one request, then loads the homework in the tab
# with a second one. The homework changes its address once it has read it. "Next"
# there sends a PUT and then shows a question, or its error page when that is refused.
_COURSE = """<!doctype html><title>Class</title><main></main>
<button onclick="history.pushState(0, '', '/results')">Results</button><script>
  const main = document.querySelector('main');
  setTimeout(() => {
    main.innerHTML = '<button>Launch Graphs</button><button>Launch Costs</button>';
    for (const b of main.querySelectorAll('button')) b.onclick = () => {
      const work = b.textContent.split(' ')[1];
      document.querySelector('[role=dialog]')?.remove();
      const panel = document.createElement('div');
      panel.setAttribute('role', 'dialog'); panel.setAttribute('aria-modal', 'true');
      panel.innerHTML = '<button>Continue</button>';
      panel.onkeydown = e => { if (e.key === 'Escape') panel.remove(); };
      document.body.append(panel);
      panel.firstChild.focus();
      panel.firstChild.onclick = async () => {
        await fetch('/start', {method: 'POST'});
        const form = document.createElement('form');
        form.method = 'post'; form.action = 'https://work.fixture.test/open?work=' + work;
        document.body.append(form); form.submit();
      };
    };
  }, 200);
</script>"""
_HOMEWORK = """<!doctype html><title>Homework</title>
<script>
  setTimeout(() => location.replace('#/activity'), 150);
  const draw = () => document.querySelector('h1').textContent =
    location.hash === '#/question' ? 'Question 1' : 'Homework';
  addEventListener('hashchange', draw);
</script><h1>Homework</h1><button onclick="fetch('/next', {method: 'PUT'})
  .then(() => fetch('https://elsewhere.test/draft', {method: 'DELETE', mode: 'cors'}))
  .then(() => { location.hash = '#/question'; })
  .catch(() => { location.hash = '#/error'; })">Next</button>
<button onclick="fetch('/check', {method: 'POST'})">Check my work</button>
<iframe srcdoc="<button onclick=&quot;this.after('Graph described')&quot;>Graph Summary</button>">
</iframe>"""


class _TextAxe(_NoopAxe):
    """Keeps the text of every page it is asked to check."""

    def __init__(self) -> None:
        self.texts: list[str] = []

    async def run(self, page, *args, **kwargs):  # type: ignore[no-untyped-def]
        self.texts.append(await page.inner_text("body"))
        return await super().run(page, *args, **kwargs)


async def _course(browser, *, may_send, start="https://class.fixture.test/", axe=None):  # type: ignore[no-untyped-def]
    context = await browser.new_context(service_workers="block")
    sent: list[tuple[str, str]] = []

    async def site(route):  # type: ignore[no-untyped-def]
        request = route.request
        if request.method != "GET":
            sent.append((request.method, request.url))
        body = _HOMEWORK if "work." in request.url else _COURSE
        await route.fulfill(
            status=200,
            content_type="text/html",
            headers={"access-control-allow-origin": "*"},
            body=body,
        )

    await context.route("**/*", site)
    page = await context.new_page()
    try:
        await page.goto(start)
        await page.locator("button").first.wait_for()
        await page.wait_for_timeout(400)
        probe = InteractionProbe(axe=axe or _NoopAxe(), settle_ms=50, may_send=may_send)  # type: ignore[arg-type]
        return sent, await probe.run(page), page.url
    finally:
        await context.close()


async def test_a_button_that_may_send_reaches_the_page_it_loads(browser) -> None:  # type: ignore[no-untyped-def]
    """Both homeworks are found, at the address each opened with, and the
    probe ends on the page it started on."""
    axe = _TextAxe()
    sent, result, at = await _course(browser, may_send=lambda url: "fixture.test" in url, axe=axe)
    # A page the app opens at its own address is the crawl's, as always.
    assert "https://class.fixture.test/results" in result.urls
    works = {url for url in result.urls if "work." in url}
    # Not the questions' addresses: those were gone through where they opened.
    assert works == {f"https://work.fixture.test/open?work={work}" for work in ("Graphs", "Costs")}
    # Gone through where they opened, each homework's question too: this site
    # would not open the first homework again.
    assert [capture.path_labels for capture in result.captures] == [
        (*homework, *question)
        for homework in (("Launch Graphs", "Continue"), ("Launch Costs", "Continue"))
        for question in ((), ("Next",))
    ]
    assert at == "https://class.fixture.test/"
    # In each homework and question, the graph tool in its frame was pressed (it
    # keeps what the first press added), but never "Check my work".
    assert sum(text.count("Graph described") == 1 for text in axe.texts) == 4
    assert sum(text.count("Graph described") == 2 for text in axe.texts) == 2
    assert not any(url.endswith("/check") for _, url in sent)
    # Each homework is started once.
    assert [url for _, url in sent if "/open" in url] == [
        "https://work.fixture.test/open?work=Graphs",
        "https://work.fixture.test/open?work=Costs",
    ]


async def _sending_page(browser, html, *, home="https://class.fixture.test/", **probe):  # type: ignore[no-untyped-def]
    """Click-Through with presses that may send, on ``html``; any other
    address of the site shows a homework that asks before it is left."""
    work = """<!doctype html><title>Homework</title><h1>Homework</h1>
      <button onclick="this.after('Opened')">Tool</button>
      <script>onbeforeunload = e => { e.preventDefault(); return 'Leave?'; }</script>"""
    context = await browser.new_context(service_workers="block")
    sent: list[str] = []

    async def site(route):  # type: ignore[no-untyped-def]
        request = route.request
        if request.method != "GET":
            sent.append(request.url)
        if "/poll" in request.url:
            await asyncio.sleep(0.4)
        await route.fulfill(
            status=200, content_type="text/html", body=html if request.url == home else work
        )

    await context.route("**/*", site)
    page = await context.new_page()
    try:
        await page.goto(home)
        may_send = lambda url: "fixture.test" in url  # noqa: E731
        settings = {"settle_ms": 50, "may_send": may_send, **probe}
        result = await InteractionProbe(axe=_NoopAxe(), **settings).run(page)  # type: ignore[arg-type]
        return sent, result, page.url, await page.inner_text("body")
    finally:
        await context.close()


_LAUNCH = """const form = document.createElement('form'); form.method = 'post';
  form.action = 'https://work.fixture.test/open'; document.body.append(form); form.submit()"""


async def test_a_homework_that_asks_before_it_is_left_is_left(browser) -> None:  # type: ignore[no-untyped-def]
    _, result, at, text = await _sending_page(
        browser,
        f"""<title>Class</title><button onclick="{_LAUNCH}">Launch</button>
        <button onclick="this.after('Reached')">Second</button>""",
    )
    assert at == "https://class.fixture.test/" and "Reached" in text
    assert [capture.path_labels for capture in result.captures] == [("Launch",)]


async def test_running_out_of_time_in_a_homework_ends_on_the_page_checked(browser) -> None:  # type: ignore[no-untyped-def]
    """The checks after Click-Through read the page this tab shows."""
    _, result, at, _ = await _sending_page(
        browser,
        """<title>Class</title><button id="next">Next</button><script>let i = 0;
        next.onclick = () => { location.hash = '#/question/' + (++i); next.after(i); }</script>""",
        timeout_s=6,
    )
    assert "time" in result.limits and at == "https://class.fixture.test/"


async def test_a_frame_that_takes_over_the_tab_costs_nothing_after_it(browser) -> None:  # type: ignore[no-untyped-def]
    _, result, at, _ = await _sending_page(
        browser,
        """<title>Class</title><iframe title="Tool" srcdoc="
        <form method=post target=_top action=https://work.fixture.test/open>
        <button type=button onclick='this.form.submit()'>Open tool</button></form>
        <button onclick='parent.name += 1'>Second</button>"></iframe>""",
    )
    assert "https://work.fixture.test/open" in result.urls
    assert at == "https://class.fixture.test/" and result.controls_operated == 2


_NEW_TAB_FORM = """<form method=post target=_blank action="{action}">
  <input type=hidden name=user value="José &amp; co"><input type=hidden name=submit value=1>
  <button type=button onclick="HTMLFormElement.prototype.submit.call(this.form)">{name}</button>
  </form>"""


async def _new_tabs(browser, class_page, *, session=False):  # type: ignore[no-untyped-def]
    """Click-Through on ``class_page`` at 127.0.0.1, the site scanned, with
    localhost as another company's site. A real server: Playwright cannot show
    where a real answer sends the browser on. Returns the result, what was
    asked of each site, and the tabs left open."""
    asked: list[tuple[str, str, str]] = []

    class Site(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            fields = self.rfile.read(int(self.headers.get("content-length") or 0)).decode()
            asked.append((self.headers["host"].split(":")[0], self.path.split("?")[0], fields))
            other = f"http://localhost:{self.server.server_port}/shelf"
            on = {
                "/lti": "/pass?token=secret",
                "/pass": "/book?ready=1",
                "/sso": other,
                "/bye": "/logout?all=1",
            }
            pages = {
                "/": class_page.replace("OTHER", other),
                "/book": "<script>history.replaceState({}, '', '/book/2')</script>",
                "/hop": f"<script>location.href = '{other}'</script>",
                "/shelf": "<button onclick=\"fetch('/act', {method: 'POST'})\">Like</button>",
            }
            if self.path == "/never":
                time.sleep(3)
            if self.path in ("/never", "/cut"):
                self.close_connection = True
                return
            on |= {f"/lti/{n}": f"/shelf/{n}" for n in range(9)}
            to = on.get(self.path.split("?")[0])
            self.send_response(302 if to else 200)
            if to:
                self.send_header("location", to)
            self.send_header("content-type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(pages.get(self.path.split("?")[0], "<h1>Hello</h1>").encode())

        do_POST = do_GET  # noqa: N815

        def log_message(self, *_args: object) -> None: ...

    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    context = await browser.new_context(service_workers="block")

    async def close_opened(tab):  # type: ignore[no-untyped-def]
        opener = await tab.opener()
        if opener and not guard_closes_tabs_of(opener):
            await tab.close()

    by_itself: list[str] = []

    async def note_who_asks(route):  # type: ignore[no-untyped-def]
        if await asks_by_itself(route.request):
            by_itself.append(urlsplit(route.request.url).path)
        await route.fallback()

    if session:  # what a sign-in scan does with a tab a site opens
        context.on("page", close_opened)
        await context.route("**/*", note_who_asks)
    home = f"http://127.0.0.1:{server.server_port}/"
    try:
        page = await context.new_page()
        await page.goto(home)
        result = await InteractionProbe(
            axe=_NoopAxe(),  # type: ignore[arg-type]
            settle_ms=50,
            may_send=lambda url: url.startswith(home),
        ).run(page)
        assert page.url == home
        if session:
            # The form is sent because of a press, so a sign-in scan holds its
            # address to the stricter rule: no token in it.
            assert by_itself == ["/"]
        return result, [one for one in asked if one[1] != "/favicon.ico"], len(context.pages), home
    finally:
        await context.close()
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("session", [False, True])
async def test_a_new_tab_a_form_is_sent_to_is_given_to_the_crawl(browser, session) -> None:  # type: ignore[no-untyped-def]
    """A course opens its eBook so: an empty tab, then a form sent in it."""
    result, asked, tabs, home = await _new_tabs(
        browser,
        """<title>Class</title><button onclick="const tab = window.open();
          tab.document.write(`<form method=post action='${location.origin}/lti'>
          <input name=user value='José &amp; co'><input name=submit value=1></form>`);
          tab.HTMLFormElement.prototype.submit.call(tab.document.forms[0])">eBook</button>
        <button onclick="this.after('Reached')">Second</button>""",
        session=session,
    )
    assert set(result.urls) == {f"{home}book/2"}
    # Sent once, with its fields as they were, and followed to the book.
    assert asked == [
        ("127.0.0.1", "/", ""),
        ("127.0.0.1", "/lti", "user=Jos%C3%A9+%26+co&submit=1"),
        ("127.0.0.1", "/pass", ""),
        ("127.0.0.1", "/book", ""),
    ]
    assert result.controls_operated == 2 and tabs == 1


async def test_a_new_tab_never_reaches_a_site_the_scan_does_not_cover(browser) -> None:  # type: ignore[no-untyped-def]
    """Not by the form, by where its answer sends the tab, or by a script.
    Nor does it reach the address that signs the person out."""
    forms = "".join(
        _NEW_TAB_FORM.format(action=action, name=name)
        for action, name in (
            ("/sso", "Tutor"),
            ("OTHER", "Shop"),
            ("/hop", "Game"),
            ("/bye", "Old book"),
        )
    )
    result, asked, tabs, _ = await _new_tabs(browser, f"<title>Class</title>{forms}")
    assert {path for _, path, _ in asked} == {"/", "/sso", "/hop", "/bye"}
    assert not any(host == "localhost" for host, _, _ in asked)
    assert result.urls == () and result.controls_operated == 4 and tabs == 1


async def test_another_companys_page_that_a_press_leads_to_is_left_alone(browser) -> None:  # type: ignore[no-untyped-def]
    """The answer to a form sends this tab to another company's site. Its
    buttons were pressed, and its issues reported as this page's."""
    form = _NEW_TAB_FORM.format(action="/sso", name="Tutor").replace(" target=_blank", "")
    result, asked, _, _ = await _new_tabs(
        browser, f"""<title>Class</title>{form}<button onclick="this.after('.')">Second</button>"""
    )
    # Where a real answer sends the tab on cannot be stopped; pressing can.
    assert [path for host, path, _ in asked if host == "localhost"] == ["/shelf"]
    assert result.captures == () and result.controls_operated == 2


async def test_every_book_in_a_list_is_found_not_only_the_first_three(browser) -> None:  # type: ignore[no-untyped-def]
    """Such a button changes nothing on its own page, which is how controls
    not worth pressing are told apart."""
    forms = "".join(_NEW_TAB_FORM.format(action=f"/lti/{n}", name=f"Book {n}") for n in range(9))
    result, _, _, home = await _new_tabs(browser, f"<title>Class</title>{forms}")
    assert set(result.urls) == {f"{home}shelf/{n}" for n in range(9)}


async def test_a_new_tab_without_an_address_of_its_own_is_not_given_to_the_crawl(  # type: ignore[no-untyped-def]
    browser, monkeypatch
) -> None:
    """The form's own answer, one that never comes, and one that breaks off."""
    monkeypatch.setattr(safety, "_SEND_TIMEOUT_S", 1.0)
    paths = ("/answer", "/never", "/cut")
    forms = "".join(_NEW_TAB_FORM.format(action=path, name=f"Tool {path}") for path in paths)
    result, asked, tabs, _ = await _new_tabs(browser, f"<title>Class</title>{forms}")
    assert set(paths) <= {path for _, path, _ in asked}
    assert result.urls == () and tabs == 1


async def test_a_name_a_person_sees_or_hears_keeps_a_button_from_being_pressed(browser) -> None:  # type: ignore[no-untyped-def]
    names = (
        "><img alt='Submit' src='data:,'>",
        " aria-label='Go'>Submit",
        ">Sub&shy;mit",
        ">CHECK<br>MY WORK",
        ">Turn in",
        ">Finish attempt",
        ">Entregar",
        ">" + "".join(f"&#{ord(letter) + 0xFEE0};" for letter in "Submit"),  # full-width
        " class=styled>",
    )
    buttons = "".join(
        f"<button onclick=\"fetch('/act', {{method: 'POST'}})\"{n}</button>" for n in names
    )
    style = "<style>.styled::before { content: 'Submit' }</style>"
    sent, result, _, _ = await _sending_page(browser, f"<title>Class</title>{style}{buttons}")
    assert sent == [] and result.blocked_controls == len(names)


def _form(action: str, method: str = "post") -> str:
    return (
        f"const f = document.createElement('form'); f.method = '{method}'; f.action = '{action}';"
        " document.body.append(f); f.submit()"
    )


@pytest.mark.parametrize("may_send", [lambda url: "fixture.test" in url, None])
async def test_no_press_signs_the_person_out(browser, may_send) -> None:  # type: ignore[no-untyped-def]
    """Whatever the button is called, and however it sends it: also with
    presses that may send anything (the developer's decision, 2026-12-31)."""
    asked: list[str] = []
    presses = (
        "fetch('/logout', {method: 'POST'})",
        "fetch('/Account/LogOff')",
        "fetch('/api/session', {method: 'DELETE'})",
        "fetch('/ajax', {method: 'POST', body: new URLSearchParams({action: 'logout'})})",
        "navigator.sendBeacon('/users/sign_out')",
        "location = '/wp-login.php?action=logout'",
        "new Image().src = '/signoff'",
        "const i = document.createElement('iframe'); i.src = '/logout'; document.body.append(i)",
        _form("/logout"),
        _form("/connect/endsession", "get"),
        "window.open('/logout')",
    )
    buttons = "".join(
        f'<button onclick="{do}; this.after({n})">Tool {n}</button>' for n, do in enumerate(presses)
    )
    html = f"""<title>Class</title>{buttons}
      <button onclick="fetch('/answer', {{method: 'PUT'}}); this.after('Reached')">Last</button>"""
    context = await browser.new_context(service_workers="block")

    async def site(route):  # type: ignore[no-untyped-def]
        asked.append(f"{route.request.method} {route.request.url.split('test', 1)[1]}")
        await route.fulfill(status=200, content_type="text/html", body=html)

    await context.route("**/*", site)
    page = await context.new_page()
    try:
        await page.goto("https://class.fixture.test/")
        probe = InteractionProbe(axe=_NoopAxe(), settle_ms=50, may_send=may_send)  # type: ignore[arg-type]
        result = await probe.run(page)
        assert "Reached" in await page.inner_text("body")
    finally:
        await context.close()
    assert result.controls_operated == len(presses) + 1
    assert [one for one in asked if one != "GET /"] == (["PUT /answer"] if may_send else [])


async def test_a_button_named_for_signing_out_is_not_pressed(browser) -> None:  # type: ignore[no-untyped-def]
    names = ("Log off", "Sign me out", "SIGN-OFF", "End session", "Exit", "Switch account")
    names += ("Cerrar sesi&oacute;n", "Se d&eacute;connecter", "Abmelden")
    opens = "".join(
        f"<button onclick=\"this.after('x')\">{name}</button>"
        for name in ("Exit ticket", "Catalog offers", "Exit full screen", "Signing ceremony")
    )
    buttons = "".join(f"<button onclick=\"fetch('/act')\">{name}</button>" for name in names)
    buttons += '<input type="button" id="x" value="Exit"><button title="Log off">x</button>'
    _, result, _, _ = await _sending_page(browser, f"<title>Class</title>{buttons}{opens}")
    assert result.blocked_controls == len(names) + 2 and result.controls_operated == 4


async def test_a_page_that_keeps_asking_its_server_does_not_use_up_the_time(browser) -> None:  # type: ignore[no-untyped-def]
    buttons = "".join(f"<button onclick=\"this.after('x')\">Tool {n}</button>" for n in range(6))
    _, result, _, text = await _sending_page(
        browser,
        f"<title>Class</title>{buttons}<script>setInterval(() => fetch('/poll'), 100)</script>",
        timeout_s=30,
    )
    # Ten seconds a press before: three buttons, then the time was up.
    assert text.count("x") == 6 and "time" not in result.limits


async def test_a_frame_whose_scripts_cannot_run_is_passed_over(browser, axe) -> None:  # type: ignore[no-untyped-def]
    """Axe never answered in one, and each cost half a minute."""
    context = await browser.new_context(service_workers="block")
    try:
        page = await context.new_page()
        await page.set_content(
            "<title>Class</title><iframe sandbox srcdoc='<button>Menu</button>'></iframe>"
        )
        async with asyncio.timeout(10):
            result = await InteractionProbe(axe=axe, settle_ms=50).run(page)
        assert result.clicks_attempted == 0 and not result.limits
    finally:
        await context.close()


async def test_a_link_whose_address_is_only_a_script_is_pressed(browser) -> None:  # type: ignore[no-untyped-def]
    """The course site's menu lists each class as such a link (2026-12-23);
    the crawler drops the address, so only a press leads to the class."""
    context = await browser.new_context(service_workers="block")
    html = """<title>To do</title>
      <a href="javascript:void(0)"
        onclick="history.pushState({}, '', '/class/1')">Economics</a>
      <a href="JavaScript:;" onclick="document.body.dataset.gone = 1">Remove class</a>
      <a href="/ordinary" onclick="document.body.dataset.followed = 1">Calendar</a>"""

    async def site(route):  # type: ignore[no-untyped-def]
        await route.fulfill(status=200, content_type="text/html", body=html)

    await context.route("**/*", site)
    page = await context.new_page()
    try:
        await page.goto("https://class.fixture.test/todo")
        result = await InteractionProbe(axe=_NoopAxe(), settle_ms=50).run(page)  # type: ignore[arg-type]
        assert "https://class.fixture.test/class/1" in result.urls
        assert await page.evaluate(
            "[document.body.dataset.gone, document.body.dataset.followed]"
        ) == [
            None,
            None,
        ]
    finally:
        await context.close()


async def test_nothing_is_sent_unless_it_was_chosen_or_to_another_site(browser) -> None:  # type: ignore[no-untyped-def]
    sent, result, _ = await _course(browser, may_send=None)
    assert sent == [] and not any("work." in url for url in result.urls)
    sent, result, _ = await _course(browser, may_send=lambda url: "class.fixture.test" in url)
    assert {url for _, url in sent} == {"https://class.fixture.test/start"}
    assert not any("work." in url for url in result.urls)


async def test_a_question_that_a_put_opens_is_checked_where_it_opened(browser) -> None:  # type: ignore[no-untyped-def]
    axe = _TextAxe()
    sent, result, at = await _course(
        browser,
        may_send=lambda url: "fixture.test" in url,
        start="https://work.fixture.test/open?work=Graphs",
        axe=axe,
    )
    # A request to another site is not blocked either.
    # Pressed again in the question, which leads nowhere new.
    assert sent == 2 * [
        ("PUT", "https://work.fixture.test/next"),
        ("DELETE", "https://elsewhere.test/draft"),
    ]
    assert not any(url.endswith("#/error") for url in result.urls)
    assert any("Question 1" in text for text in axe.texts)
    # Kept with no issue in it: the report has no other copy of the question.
    assert [capture.path_labels for capture in result.captures] == [("Next",)]
    assert at == "https://work.fixture.test/open?work=Graphs#/activity"


async def test_a_button_that_opens_a_tab_reports_where_it_pointed(browser) -> None:  # type: ignore[no-untyped-def]
    """A new-tab control is the one link the DOM cannot tell the crawler about.

    ``window.open`` and ``target="_blank"`` both reach the guard before their
    popup has a frame, so they take its unattributable-request path. That path
    correctly refuses to let the request through, and used to forget the URL
    with it, which left pages reachable only from such a button invisible to
    the crawl even when they sat inside its own scope.

    Refusing the request and remembering the destination are separate things.
    The frontier still applies scope, the blocklist, and its own dedupe before
    fetching anything.
    """
    context = await browser.new_context(service_workers="block")
    fetched: list[str] = []
    html = """
        <button id="open" onclick="window.open('/reports/summary')">Open summary</button>
    """

    async def fixture(route):  # type: ignore[no-untyped-def]
        fetched.append(route.request.url)
        await route.fulfill(status=200, content_type="text/html", body=html)

    await context.route("**/*", fixture)
    page = await context.new_page()
    try:
        await page.goto("https://fixture.test/")
        fetched.clear()
        result = await InteractionProbe(axe=_NoopAxe(), settle_ms=10).run(page)  # type: ignore[arg-type]
        assert "https://fixture.test/reports/summary" in result.urls
        assert not any("/reports/summary" in url for url in fetched), (
            "the popup must still be blocked from loading"
        )
    finally:
        await context.close()


async def test_a_page_with_its_own_back_button_is_checked_to_the_end(page, axe) -> None:  # type: ignore[no-untyped-def]
    """Click-Through presses it. It led to the empty page that a new tab starts with, so
    every check after it looked at nothing (found 2026-12-24)."""

    async def site(route):  # type: ignore[no-untyped-def]
        body = """<h1>Course</h1><button onclick="history.back()">Go back</button>
        <button onclick="document.body.append('More')">Show more</button>
        <p style="width:900px">Wider than a small window</p>"""
        await route.fulfill(status=200, content_type="text/html", body=body)

    await page.context.route("https://site.test/**", site)
    fetcher = JsFetcher(
        user_agent="test",
        shared_context=page.context,
        axe_analyzer=axe,
        interaction_probe=InteractionProbe(axe=axe),
        checks=by_key(ResponsiveCheck()),
    )

    result = await fetcher.fetch("https://site.test/")

    assert (result.interaction_clicks_succeeded, result.interaction_states) == (2, 1)
    assert result.checks["responsive"].found


async def test_time_budget_retains_earlier_evidence_and_removes_guard(page) -> None:  # type: ignore[no-untyped-def]
    async def fixture(route):  # type: ignore[no-untyped-def]
        await route.fulfill(status=200, content_type="text/html", body="<main>Fixture</main>")

    await page.context.route("**/*", fixture)
    await page.goto("https://fixture.test/")
    await page.set_content("<button onclick=\"this.textContent='Opened'\">Open</button>")

    class SlowAxe:
        async def run(self, *_args, **_kwargs):  # type: ignore[no-untyped-def]
            await asyncio.sleep(10)
            return []

    result = await InteractionProbe(axe=SlowAxe(), timeout_s=0.3, settle_ms=0).run(page)  # type: ignore[arg-type]
    assert result.states == 1
    assert result.evaluated
    assert await page.evaluate("fetch('/after', {method:'POST'}).then(r => r.status)") == 200


async def test_focusable_categories_reopen_after_every_selection(page, axe) -> None:  # type: ignore[no-untyped-def]
    """Missing ARIA roles must not prevent auditing a real custom menu."""
    await page.goto(_file_url("focusable_categories.html"))
    baseline = await axe.run(page, "AA")
    result = await InteractionProbe(axe=axe, settle_ms=10).run(page, baseline=baseline)
    assert await page.evaluate("window.selected") == [
        "My Favorites",
        "LSA-TS",
        "User Access",
        "History",
    ]
    assert await page.evaluate("window.openings") == 4
    assert await page.evaluate("window.focusTargetClicks") == 0
    assert {
        item.violation.target_selector
        for item in result.findings
        if item.violation.rule_id == "label"
    } == {"#category-0", "#category-1", "#category-2", "#category-3"}


async def test_reopening_categories_consumes_the_click_budget(page) -> None:  # type: ignore[no-untyped-def]
    await page.goto(_file_url("focusable_categories.html"))
    await InteractionProbe(axe=_NoopAxe(), max_clicks=4, settle_ms=10).run(page)  # type: ignore[arg-type]
    assert await page.evaluate("window.selected") == ["My Favorites", "LSA-TS"]
    assert await page.evaluate("window.openings") == 2


async def test_reopens_the_full_path_when_a_nested_menu_closes_all_ancestors(page) -> None:  # type: ignore[no-untyped-def]
    await page.set_content("""
        <button id="root">Categories</button>
        <main id="content"></main>
        <script>
          window.selected=[]; window.rootOpenings=0; window.subOpenings=0;
          root.onclick = () => {
            window.rootOpenings++;
            const parent=document.createElement('div');
            parent.id='parent-'+window.rootOpenings;
            const opener=document.createElement('button');
            opener.textContent='Departments';
            opener.onclick=() => {
              window.subOpenings++;
              const sub=document.createElement('div');
              sub.id='sub-'+window.subOpenings;
              ['First', 'Second'].forEach(name => {
                const item=document.createElement('button'); item.textContent=name;
                item.onclick=() => {
                  window.selected.push(name); content.textContent=name;
                  sub.remove(); parent.remove();
                };
                sub.append(item);
              });
              document.body.append(sub);
            };
            parent.append(opener); document.body.append(parent);
          };
        </script>
    """)
    await InteractionProbe(axe=_NoopAxe(), settle_ms=10).run(page)  # type: ignore[arg-type]
    assert await page.evaluate("window.selected") == ["First", "Second"]
    assert await page.evaluate("[window.rootOpenings, window.subOpenings]") == [2, 2]


@pytest.mark.integration
async def test_coverage_counts_operated_controls_and_names_the_bound(page, axe) -> None:  # type: ignore[no-untyped-def]
    """A capped sweep must report what it left alone, not just what it did.

    ``hidden_state.html`` holds ten same-shaped calendar buttons plus a
    blocked "Sign out". With the repeat cap at three, most of those controls
    are discovered and never operated — which is exactly the case a coverage
    number must not round up to "checked".
    """
    await page.goto(_file_url("hidden_state.html"))
    baseline = await axe.run(page, "AA")

    result = await InteractionProbe(axe=axe, max_repeated=3).run(page, baseline=baseline)

    assert result.evaluated
    assert result.controls_operated < result.controls_discovered
    assert result.controls_operated <= result.clicks_succeeded <= result.clicks_attempted
    assert result.blocked_controls >= 1
    assert "repeated_controls" in result.limits


@pytest.mark.integration
async def test_controls_revealed_by_a_click_are_counted_as_discovered(page, axe) -> None:  # type: ignore[no-untyped-def]
    """Depth-limited exploration still records the controls it uncovered."""
    await page.goto(_file_url("nested_depth.html"))
    baseline = await axe.run(page, "AA")

    shallow = await InteractionProbe(axe=axe, max_depth=1).run(page, baseline=baseline)
    await page.reload()
    deep = await InteractionProbe(axe=axe, max_depth=4).run(page, baseline=baseline)

    # The depth-1 sweep opens the first level and sees what it exposed
    # without being allowed to press it, so discovery exceeds clicks and the
    # bound that stopped it is named.
    assert shallow.controls_discovered > shallow.controls_operated
    assert "depth" in shallow.limits
    assert deep.controls_operated > shallow.controls_operated


@pytest.mark.integration
async def test_a_dialog_is_closed_before_the_next_control_is_used(page, axe) -> None:  # type: ignore[no-untyped-def]
    """Escape-closable and button-closable dialogs must both be cleared.

    The fixture's veil covers the page whenever a dialog is up, so the plain
    control at the end can only be clicked if both dialogs were actually
    dismissed first. Its counter is the assertion.
    """
    await page.goto(_file_url("modal_dismissal.html"))
    baseline = await axe.run(page, "AA")

    # Without the undismissable one in play, the sweep must run to the end.
    await page.evaluate("() => document.getElementById('stuck').remove()")
    result = await InteractionProbe(axe=axe).run(page, baseline=baseline)

    assert result.dialogs_opened == 2, "both dialogs should have been opened"
    assert result.dialogs_stuck == 0
    assert "dialog_not_dismissed" not in result.limits
    clicks = await page.evaluate("() => document.getElementById('after-count').textContent")
    assert int(clicks) == 1, (
        "the control after the dialogs was never reached: a dialog was left open"
    )


@pytest.mark.integration
async def test_a_dialog_that_will_not_close_stops_the_page_and_is_reported(page, axe) -> None:  # type: ignore[no-untyped-def]
    """The stuck dialog must end the sweep rather than click through an overlay.

    Its only exit is labelled "Delete everything", so the probe has no safe
    way out and must say so instead of pressing it.
    """
    await page.goto(_file_url("modal_dismissal.html"))
    baseline = await axe.run(page, "AA")
    # Put the undismussable dialog first so there is still page left to lose.
    await page.evaluate(
        "() => { const s = document.getElementById('stuck');"
        " s.parentElement.insertBefore(s, document.getElementById('escapable')); }"
    )

    result = await InteractionProbe(axe=axe).run(page, baseline=baseline)

    assert result.dialogs_stuck == 1
    assert "dialog_not_dismissed" in result.limits
    assert "did not close" in result.detail
    assert "Open undismissable dialog" in result.detail
    # The destructive control inside it was never used to tidy up.
    assert await page.evaluate("() => document.getElementById('m-stuck').hasAttribute('data-open')")
    # And the sweep stopped instead of clicking the overlay.
    clicks = await page.evaluate("() => document.getElementById('after-count').textContent")
    assert int(clicks) == 0, "clicking continued past an open modal"


@pytest.mark.integration
async def test_controls_inside_a_dialog_are_still_explored_before_it_closes(page, axe) -> None:  # type: ignore[no-untyped-def]
    """Closing the dialog must not cost the coverage inside it.

    Each dialog holds an unlabelled input, which axe only sees while the
    dialog is open.
    """
    await page.goto(_file_url("modal_dismissal.html"))
    baseline = await axe.run(page, "AA")

    result = await InteractionProbe(axe=axe).run(page, baseline=baseline)

    revealed = {finding.violation.rule_id for finding in result.findings}
    assert "label" in revealed, "the dialog's unlabelled input was never scanned"
    assert result.states >= 1


@pytest.mark.integration
async def test_a_dialog_ignoring_escape_is_closed_by_its_own_close_control(page, axe) -> None:  # type: ignore[no-untyped-def]
    """Escape is not the only exit, so a dialog that ignores it still closes.

    ``max_depth=1`` stops the nested sweep from entering the dialog, so the
    dialog's own Close button cannot be pressed as ordinary exploration.
    Anything that closes it here is the dismissal path.
    """
    await page.goto(_file_url("modal_dismissal.html"))
    baseline = await axe.run(page, "AA")
    await page.evaluate(
        "() => { for (const id of ['escapable', 'stuck']) document.getElementById(id).remove(); }"
    )

    result = await InteractionProbe(axe=axe, max_depth=1).run(page, baseline=baseline)

    assert result.dialogs_opened == 1
    assert result.dialogs_stuck == 0
    assert not await page.evaluate(
        "() => document.getElementById('m-button').hasAttribute('data-open')"
    )
    clicks = await page.evaluate("() => document.getElementById('after-count').textContent")
    assert int(clicks) == 1, "the control after the dialog was never reached"


@pytest.mark.integration
async def test_a_non_modal_dialog_never_stops_the_page(page, axe) -> None:  # type: ignore[no-untyped-def]
    """role="dialog" alone is not modal, and must not cost the rest of the page.

    Regression: treating every visible dialog as blocking halted a sweep on
    an ordinary inline panel that covered nothing, losing every control after
    it. Only aria-modal and a native showModal() dialog block.
    """
    await page.goto(_file_url("modal_dismissal.html"))
    baseline = await axe.run(page, "AA")
    await page.evaluate(
        "() => { for (const id of ['escapable', 'button-only', 'stuck'])"
        " document.getElementById(id).remove(); }"
    )

    result = await InteractionProbe(axe=axe).run(page, baseline=baseline)

    assert result.dialogs_opened == 0, "a non-modal dialog was treated as blocking"
    assert result.dialogs_stuck == 0
    assert "dialog_not_dismissed" not in result.limits
    # It stayed open, and the sweep carried on regardless.
    assert await page.evaluate("() => document.getElementById('m-plain').hasAttribute('data-open')")
    clicks = await page.evaluate("() => document.getElementById('after-count').textContent")
    assert int(clicks) == 1


@pytest.mark.integration
async def test_capture_records_the_state_a_finding_was_revealed_in(page, axe) -> None:  # type: ignore[no-untyped-def]
    """Every revealed finding must be able to reach the markup it was found in.

    The stored page HTML is the load state, so a click-revealed element is not
    in it. A capture is what lets the inspector show that element at all, and
    it is only useful if the finding can be matched back to one.
    """
    await page.goto(_file_url("modal_dismissal.html"))
    baseline = await axe.run(page, "AA")

    result = await InteractionProbe(axe=axe).run(page, baseline=baseline)

    assert result.findings, "fixture should reveal at least one violation"
    assert result.captures, "a revealed finding must come with its state"
    # Captures are the subset of states that held something new, never all of
    # them, and never more than the caller asked to keep.
    assert len(result.captures) <= result.states
    by_key = {capture.state_key: capture for capture in result.captures}
    for finding in result.findings:
        assert finding.state_key in by_key, finding.revealed_by
    for capture in result.captures:
        assert gzip.decompress(capture.html).lstrip().lower().startswith(b"<!doctype")
        # The chain ends with the control that produced this state, so the
        # last entry always matches the label shown beside it.
        assert capture.path_labels[-1] == capture.revealed_by


@pytest.mark.integration
async def test_a_failed_capture_costs_nothing_but_the_capture(page, axe) -> None:  # type: ignore[no-untyped-def]
    """A capture that throws must not take the sweep down with it.

    ``_operate`` runs the nested sweep, the dialog-dismissal loop and the
    Escape unwind inside one ``try``. An exception escaping the capture would
    skip dismissing a dialog the click just opened, and every later click would
    land on that dialog's overlay while the ledger counted them as coverage.
    ``page.content()`` throws in normal operation, so this is not hypothetical.
    """
    await page.goto(_file_url("modal_dismissal.html"))
    baseline = await axe.run(page, "AA")
    await page.evaluate("() => document.getElementById('stuck').remove()")

    async def explode() -> str:
        raise RuntimeError("page is navigating and changing the content")

    page.content = explode  # type: ignore[method-assign]
    result = await InteractionProbe(axe=axe).run(page, baseline=baseline)

    assert result.captures == (), "the capture should have been abandoned"
    # Everything the capture sits in front of still happened.
    assert result.findings, "detection must be unaffected by a capture failure"
    assert result.dialogs_opened == 2, "dialog cleanup ran"
    assert result.dialogs_stuck == 0
    clicks = await page.evaluate("() => document.getElementById('after-count').textContent")
    assert int(clicks) == 1, "the sweep reached the control past the dialogs"


@pytest.mark.integration
async def test_a_grid_of_inert_controls_does_not_consume_the_page_budget(page, axe) -> None:  # type: ignore[no-untyped-def]
    """A date picker must not cost a page its whole sweep.

    Its cells share one shape and answer a click by changing nothing, so the
    repeat cap alone lets a page spend twenty clicks proving the same thing
    twenty times. On a real authenticated scan that was most of the run: 40% of
    every click produced no DOM change, weekday cells were clicked over a
    hundred times each, and the controls that did hold defects came last.
    """
    await page.goto(_file_url("inert_grid.html"))
    baseline = await axe.run(page, "AA")

    result = await InteractionProbe(axe=axe, max_clicks=30).run(page, baseline=baseline)

    clicks = await page.evaluate("() => window.cellClicks")
    assert clicks <= 4, f"kept clicking an inert grid ({clicks} times)"
    assert "inert_controls" in result.limits, "the skip must be reported as a bound"
    # The point of stopping early: the budget reaches the control that matters.
    assert any(finding.revealed_by == "Open options" for finding in result.findings), (
        "the inert grid crowded out the control that reveals a defect"
    )


@pytest.mark.integration
async def test_a_small_group_of_controls_is_never_sampled(page, axe) -> None:  # type: ignore[no-untyped-def]
    """Three duds out of four is not evidence about the fourth.

    Counterexample from review: giving up on a shape after three no-change
    clicks lost a real defect when the shape had only four members and the
    last one opened a panel. Sampling is an inference about a population, so
    it must not run without one -- below the population floor every control is
    tried, whatever the inert cutoff says.
    """
    await page.set_content(
        """
        <button class="op" id="a" onclick="void 0">Option A</button>
        <button class="op" id="b" onclick="void 0">Option B</button>
        <button class="op" id="c" onclick="void 0">Option C</button>
        <button class="op" id="d">Option D</button>
        <div id="panel" hidden><input id="unlabelled"></div>
        <script>
          document.getElementById('d').onclick = () => { panel.hidden = false; };
        </script>
        """
    )
    baseline = await axe.run(page, "AA")

    result = await InteractionProbe(axe=axe, settle_ms=0, max_inert_repeats=3).run(
        page, baseline=baseline
    )

    assert any(f.violation.rule_id == "label" for f in result.findings), (
        "the fourth control was skipped and its defect lost"
    )


@pytest.mark.integration
async def test_a_revealed_element_is_photographed_while_its_state_is_open(page, axe) -> None:  # type: ignore[no-untyped-def]
    """The only moment the element is on screen.

    The load-state screenshot pass runs after exploration, by which point the
    sweep has closed the menus and dismissed the dialogs it opened. Every
    interaction-revealed finding therefore reached the report with no
    screenshot at all -- 1,128 of them on one real scan.
    """
    await page.goto(_file_url("modal_dismissal.html"))
    baseline = await axe.run(page, "AA")
    seen: list[str] = []

    async def shot(target_page, selector: str) -> bytes:  # type: ignore[no-untyped-def]
        # Proves the element is actually present when the probe asks for it,
        # rather than merely that a callback was invoked.
        assert await target_page.locator(selector).first.count() == 1, selector
        seen.append(selector)
        return b"PNG:" + selector.encode()

    result = await InteractionProbe(axe=axe).run(page, baseline=baseline, capture_screenshot=shot)

    assert result.findings, "fixture should reveal a violation"
    assert seen, "no revealed element was offered to the screenshot pass"
    # Keyed by target_hash, which is what the repo layer looks them up by.
    for finding in result.findings:
        if finding.target_selector not in ("", "body", "html"):
            assert finding.target_hash in result.screenshots, finding.revealed_by


@pytest.mark.integration
async def test_a_screenshot_failure_costs_nothing_but_the_screenshot(page, axe) -> None:  # type: ignore[no-untyped-def]
    """It sits ahead of the dialog-dismissal loop, like the DOM capture.

    An exception escaping here would leave a modal open, and every later click
    would land on its overlay while the ledger counted them as coverage.
    """
    await page.goto(_file_url("modal_dismissal.html"))
    baseline = await axe.run(page, "AA")
    await page.evaluate("() => document.getElementById('stuck').remove()")

    async def explode(_page, _selector: str) -> bytes:  # type: ignore[no-untyped-def]
        raise RuntimeError("screenshot timeout")

    result = await InteractionProbe(axe=axe).run(
        page, baseline=baseline, capture_screenshot=explode
    )

    assert result.screenshots == {}
    assert result.findings, "detection must be unaffected"
    assert result.dialogs_opened == 2, "dialog cleanup still ran"
    assert result.dialogs_stuck == 0


# Google Sites puts a site's own "Custom embed" three frames deep, and every
# embed frame has the same address. These pages copy that shape with nested
# srcdoc frames, which all have the address about:srcdoc.
_EMBED_JS = """
    const embed = (name, body) => {
      const inner = '<iframe name="' + name + '" srcdoc="' +
        body.replaceAll('&', '&amp;').replaceAll('"', '&quot;') + '"></iframe>';
      const outer = document.createElement('iframe');
      outer.srcdoc = inner;
      document.body.append(outer);
    };
"""


async def _embeds_ready(page, *names: str) -> None:  # type: ignore[no-untyped-def]
    for name in names:
        for _ in range(50):
            frame = page.frame(name=name)
            if frame is not None:
                break
            await page.wait_for_timeout(50)
        assert frame is not None, f"frame {name} never loaded"
        await frame.wait_for_selector("button")


async def test_controls_inside_embedded_frames_are_clicked(page) -> None:  # type: ignore[no-untyped-def]
    """A frame on the page is part of the page: its controls are clicked, and
    what a click reveals there is explored too. Two frames with the same
    address and markup are still two frames, and "Like" and "Follow" inside a
    frame are refused, while "Follow" in ordinary page text is not."""
    body = (
        '<button id=policies onclick="this.hidden=true;list.hidden=false;'
        "top.clicked.push(window.name+':policies')\">Policies and Procedures</button>"
        "<div id=list hidden><button onclick=\"top.clicked.push(window.name+':indirect');"
        "this.insertAdjacentHTML('afterend','<p>Indirect cost</p>')\">"
        "Indirect Cost Policy</button></div>"
        "<button onclick=\"top.clicked.push(window.name+':like')\">Like</button>"
        "<button onclick=\"top.clicked.push(window.name+':follow')\">Follow</button>"
    )
    await page.set_content(f"""
        <body><script>window.clicked = [];</script>
        <button onclick="clicked.push('page');this.insertAdjacentHTML('afterend','<p>1</p>')">
          Follow these steps</button>
        <script>{_EMBED_JS} embed('A', `{body}`); embed('B', `{body}`);</script>
    """)
    await _embeds_ready(page, "A", "B")

    result = await InteractionProbe(axe=_NoopAxe(), settle_ms=0).run(page)  # type: ignore[arg-type]

    clicked = await page.evaluate("window.clicked")
    assert sorted(clicked) == sorted(
        ["page", "A:policies", "A:indirect", "B:policies", "B:indirect"]
    ), clicked
    assert result.blocked_controls == 4  # Like and Follow, in each frame


async def test_a_frame_reports_only_what_a_click_revealed(page, axe) -> None:  # type: ignore[no-untyped-def]
    """The load-state check reads only the page, so the probe reads each frame
    before clicking: an image without alt text that was in the frame from the
    start was not revealed by a click and is not reported as if it were."""
    body = (
        "<img src=data:image/gif;base64,R0lGODlhAQABAAAAACw= width=20 height=20>"
        "<button onclick=\"this.insertAdjacentHTML('afterend','<input type=text>')\">"
        "Show form</button>"
    )
    await page.set_content(f"<body><script>{_EMBED_JS} embed('A', `{body}`);</script>")
    await _embeds_ready(page, "A")
    baseline = await axe.run(page, "AA")
    assert not any(v.rule_id in {"label", "image-alt"} for v in baseline), "fixture regressed"

    revealed = (await InteractionProbe(axe=axe).run(page, baseline=baseline)).findings

    rules = {r.violation.rule_id: r for r in revealed}
    assert "label" in rules, "the input revealed inside the frame was not checked"
    assert rules["label"].revealed_by == "Show form"
    assert "image-alt" not in rules


# Real page, cut down: a class page in a sign-in scan (2026-12-22). A one-time
# question whose "No" shows the class's buttons, an "Archive Class" dialog
# (ng-bootstrap) built anew each time it opens that hides the rest of the page
# with aria-hidden, and a "Launch" button after it. The scan's log showed the
# reopened dialog still open and "Launch" hidden behind it, never pressed.
_LOST_BUTTON_PAGE = """
    <div id="app">
      <div id="question"><p>Do you have the textbook?</p><button id="no">No</button></div>
      <div id="cards"></div>
    </div>
    <script>
      window.launched = [];
      const app = document.getElementById('app');
      function openArchive() {
        const dialog = document.createElement('div');
        dialog.setAttribute('role', 'dialog');
        dialog.setAttribute('aria-modal', 'true');
        dialog.setAttribute('aria-label', 'Archive class');
        dialog.innerHTML = '<button class="close">Close</button>' +
          '<button class="help">Show help</button>';
        dialog.querySelector('.close').onclick = () => {
          dialog.remove(); app.removeAttribute('aria-hidden');
        };
        dialog.querySelector('.help').onclick = () => dialog.append('Archived classes move.');
        document.body.append(dialog);
        app.setAttribute('aria-hidden', 'true');
      }
      document.addEventListener('keydown', event => {
        if (event.key === 'Escape') document.querySelector('.close')?.click();
      });
      document.getElementById('no').onclick = () => {
        document.getElementById('question').remove();
        document.getElementById('cards').innerHTML =
          '<button id="archive">Archive Class</button>' +
          '<button id="launch">Launch Graphing Homework</button>';
        document.getElementById('archive').onclick = openArchive;
        document.getElementById('launch').onclick = () => window.launched.push('launch');
      };
    </script>
"""


async def test_a_dialog_opened_again_is_closed_before_the_next_control(page) -> None:  # type: ignore[no-untyped-def]
    """The copy a nested click reopened must not hide the buttons after it."""
    await page.set_content(_LOST_BUTTON_PAGE)
    with capture_logs() as logs:
        result = await InteractionProbe(axe=_NoopAxe(), settle_ms=10).run(page)  # type: ignore[arg-type]

    assert await page.evaluate("window.launched") == ["launch"]
    assert await page.evaluate("document.querySelectorAll('[role=dialog]').length") == 0
    assert result.dialogs_stuck == 0
    assert not [e for e in logs if e["event"] == "interaction.unreachable"]


async def test_a_dialog_that_fades_out_slowly_is_not_called_stuck(page) -> None:  # type: ignore[no-untyped-def]
    """The same class page: the dialog outlived one settle, then closed."""
    await page.set_content(
        _LOST_BUTTON_PAGE.replace(
            "dialog.remove(); app.removeAttribute('aria-hidden');",
            "setTimeout(() => { dialog.remove(); app.removeAttribute('aria-hidden'); }, 1200);",
        )
    )
    result = await InteractionProbe(axe=_NoopAxe(), settle_ms=100).run(page)  # type: ignore[arg-type]
    assert result.dialogs_stuck == 0
    assert await page.evaluate("window.launched") == ["launch"]


async def test_a_lost_control_is_logged_with_why_it_was_lost(page) -> None:  # type: ignore[no-untyped-def]
    """The log says what hid the control and what became of the way to it."""
    await page.set_content("""
        <div id="app">
          <button id="no">No</button><div id="cards"></div>
        </div>
        <script>
          document.getElementById('no').onclick = () => {
            document.getElementById('no').remove();
            document.getElementById('cards').innerHTML =
              '<button id="hide">Show details</button><button id="launch">Launch</button>';
            document.getElementById('hide').onclick = () =>
              document.getElementById('app').setAttribute('aria-hidden', 'true');
          };
        </script>
    """)
    with capture_logs() as logs:
        await InteractionProbe(axe=_NoopAxe(), settle_ms=10).run(page)  # type: ignore[arg-type]

    lost = [e for e in logs if e["event"] == "interaction.unreachable"]
    assert [e["control"] for e in lost] == ["Launch"]
    assert lost[0]["at_locator"] == 1
    assert lost[0]["at_locator_state"] == "aria_hidden"
    assert lost[0]["same_name_state"] == "aria_hidden"
    assert lost[0]["hidden_by"] == "div#app"
    assert lost[0]["path"] == ["No: gone"]
    assert lost[0]["open_dialogs"] == 0
    assert lost[0]["on_start_page"] is True
    assert lost[0]["clicks_left"] > 0


async def test_a_click_line_names_what_the_guard_refused(browser) -> None:  # type: ignore[no-untyped-def]
    """A click's log line says what it tried to send or open, never the query."""
    context = await browser.new_context(service_workers="block")
    html = """
        <button onclick="fetch('/api/launch?token=secret', {method: 'POST'}).catch(() => {})">
          Launch homework</button>
        <button onclick="window.open('https://homework.example.edu/start?code=secret')">
          Open homework</button>
        <button onclick="if (confirm('Start now?')) location.href = '/attempt'">
          Start attempt</button>
    """

    async def fixture(route):  # type: ignore[no-untyped-def]
        await route.fulfill(status=200, content_type="text/html", body=html)

    await context.route("**/*", fixture)
    page = await context.new_page()
    try:
        await page.goto("https://class.example.edu/")
        with capture_logs() as logs:
            await InteractionProbe(  # type: ignore[arg-type]
                axe=_NoopAxe(), settle_ms=10, log_addresses=False
            ).run(page)
    finally:
        await context.close()

    refused = {e["control"]: e.get("refused") for e in logs if e["event"] == "interaction.clicked"}
    assert refused == {
        "Launch homework": ["send POST this_host"],
        "Open homework": ["new_tab GET same_site"],
        "Start attempt": ["browser_dialog confirm"],
    }
    assert "secret" not in str(logs)
