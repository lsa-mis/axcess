"""The axcess-scan skill builds the scan that the New scan form would send.

``skills/axcess-scan/scripts/form_policy.mjs`` turns settings given in chat
into a scan request. It runs the form's own settings code, and it mirrors by
hand a few rules that live in the form's screen components (each one marked
"Mirrors:" in the script). These tests are the proof that the script and the
real form agree. Playwright works the form in the built SPA, the same choices
go to the script, and the two results must be equal:

- the request the form POSTs and the script's ``body``: a public scan with
  the default settings, a public scan with several settings changed, and a
  sign-in scan;
- the "What this scan will do" card and the script's ``summary``;
- the labels the script describes and the words on the form.

No scan starts and no sign-in window opens. Each POST is answered in the
page and never reaches the server.

Change this file together with ``form_policy.mjs``. The script reads the
form's source and the page runs the built bundle, so build the frontend
first (``make frontend-build``): a bundle older than the source can fail
here without the script being wrong.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from .test_accessibility_axe import _open_scan_groups as _open_groups
from .test_new_scan_form import _rail_items

# One browser per module (tests/ui/conftest.py), so the tests run on the
# module's event loop. Each ``new_page`` call still opens its own context.
pytestmark = [pytest.mark.ui, pytest.mark.asyncio(loop_scope="module")]
playwright_async = pytest.importorskip("playwright.async_api")
expect = playwright_async.expect

_REPO = Path(__file__).resolve().parents[2]
_FRONTEND = _REPO / "src" / "audit" / "web" / "frontend"
_FORM_POLICY = _REPO / "skills" / "axcess-scan" / "scripts" / "form_policy.mjs"
_NODE = shutil.which("node")

# The script bundles the form's TypeScript with the frontend's own esbuild,
# so without Node.js or the frontend's packages there is nothing to compare.
if _NODE is None:  # pragma: no cover - gated
    pytest.skip("Node.js is not installed, so form_policy.mjs cannot run", allow_module_level=True)
if not (_FRONTEND / "node_modules" / "esbuild").is_dir():  # pragma: no cover - gated
    pytest.skip(
        "The frontend's packages are not installed (run `make frontend-install`), "
        "so form_policy.mjs cannot bundle the form's code",
        allow_module_level=True,
    )

_PUBLIC_ADDRESS = "https://example.com/section/"
_SIGN_IN_ADDRESS = "https://app.example.test/secure/"

# Where each of the script's two pathways is in the app: New scan's two tabs.
_TAB = {"public": "/app/scans/new", "sign-in": "/app/scans/new?mode=login"}

# What this computer can run changes what the form offers, and can change the
# scan: New scan switches off a check the computer cannot run. So both sides
# are told the same thing, that everything can run. The page gets these in
# place of the server's two capability answers, and the script gets them as
# ``capabilities``, in the shape the skill passes (axcess_scan.py).
_ALFA: dict[str, Any] = {"available": True, "reason": None}
_LOCAL_ANALYSIS: dict[str, Any] = {
    "ocr": {
        "available": True,
        "engine": "Tesseract 5",
        "language": "eng",
        "bundled_in_desktop": True,
    },
    "ollama": {"reachable": True},
    "vision": {
        "available": True,
        "model": "canned-vision-model",
        "installed_size_bytes": 1_900_000_000,
        "reason": None,
    },
    "semantic": {
        "available": True,
        "models": ["canned-language-model"],
        "ready_models": ["canned-language-model"],
        "missing_models": [],
        "checks_per_page": 4,
        "reason": None,
    },
}
_CAPABILITIES = {"alfa": _ALFA, "local": _LOCAL_ANALYSIS}

# "Up to 10,000 pages" is written by each side's own number formatting
# (limitText in scanPolicy.ts), which follows the locale: the browser's in the
# page, the computer's in Node. Both are set to US English, so the two cannot
# differ only because of the computer the tests run on.
_BROWSER_LOCALE = "en-US"
_NODE_LOCALE = "en_US.UTF-8"

# What the page is told in place of the server's answer to a POST.
_REFUSAL = "This test stops the request here, before anything can start."


def _form_policy(command: str, pathway: str, **request: Any) -> dict[str, Any]:
    """Run one ``form_policy.mjs`` command and return the JSON object it prints.

    The request carries the pinned capabilities unless it names its own. The script exits
    with 2 when the form would refuse the request and with 5 when it could
    not load the form's code. Either way it prints the reason, and the
    failure here shows it.
    """
    assert _NODE is not None
    # Our own script and fixed requests, run by the Node found on PATH.
    result = subprocess.run(  # noqa: S603
        [_NODE, str(_FORM_POLICY), "--frontend", str(_FRONTEND), command, "--pathway", pathway],
        input=json.dumps({"capabilities": _CAPABILITIES, **request}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
        env={**os.environ, "LC_ALL": _NODE_LOCALE},
    )
    assert result.returncode == 0, result.stdout or result.stderr
    answer: dict[str, Any] = json.loads(result.stdout)
    return answer


def _answering(body: dict[str, Any]) -> Any:
    """A route handler that answers a request with ``body``, in the page."""

    async def fulfil(route: Any) -> None:
        await route.fulfill(json=body)

    return fulfil


async def _read_only(route: Any) -> None:
    """Let the page read from the server, and drop anything that would change it."""
    if route.request.method in ("GET", "HEAD"):
        await route.continue_()
    else:
        await route.abort()


async def _open_form(new_page: Any, base: str, pathway: str) -> Any:
    """Open the New scan form on one pathway's tab, with the capabilities pinned."""
    page = await new_page(viewport={"width": 1280, "height": 900}, locale=_BROWSER_LOCALE)
    # A safety net under every other route in this file. These tests press
    # the form's real start button, so a request they do not answer themselves
    # may read from the server but never change it: if a route is ever
    # renamed, the start is dropped here and the test fails, and no scan of a
    # real website starts. Playwright asks the routes added later first.
    await page.route("**/api/**", _read_only)
    await page.route("**/api/capabilities/alfa", _answering(_ALFA))
    await page.route("**/api/capabilities/local-analysis", _answering(_LOCAL_ANALYSIS))
    await page.goto(f"{base}{_TAB[pathway]}", wait_until="networkidle")
    return page


async def _start_and_capture(page: Any, path: str, start: str) -> Any:
    """Press the start button named ``start`` and return the JSON body POSTed to ``path``.

    The request is answered here, in the page, with a refusal. It never
    reaches the server, so no scan starts and no sign-in window opens.
    """
    posted: list[Any] = []

    async def capture(route: Any) -> None:
        if route.request.method != "POST":
            await route.continue_()
            return
        posted.append(route.request.post_data_json)
        # Refuse politely so the form stays put and nothing starts.
        await route.fulfill(status=409, json={"error": _REFUSAL})

    await page.route(f"**{path}", capture)
    await page.get_by_role("button", name=start).click()
    # The form shows the refusal once the request has been sent and answered.
    await expect(page.get_by_role("alert").filter(has_text=_REFUSAL)).to_be_visible()
    assert len(posted) == 1, posted
    return posted[0]


def _is_scope_preview(response: Any) -> bool:
    return "/api/scope-preview" in response.url


async def _card_lines(summary: Any, term: str) -> list[str]:
    """The lines under one part of the summary card that is not a list.

    ``_rail_items`` reads the two parts that are lists. Website, Pages to
    scan and Standard put each line in a ``dd`` of its own instead.
    """
    texts = (
        await summary.locator("dt", has_text=re.compile(rf"^{term}$"))
        .locator("xpath=following-sibling::dd")
        .all_text_contents()
    )
    return [text.strip() for text in texts]


async def _not_shown(form: Any, labels: list[str]) -> list[str]:
    """The labels that are not the whole of any piece of visible text in the form."""
    return [
        label
        for label in labels
        if not await form.get_by_text(label, exact=True).filter(visible=True).count()
    ]


async def test_the_public_form_and_the_script_build_the_same_default_scan(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Nothing changed: the form POSTs the script's ``body`` to the script's ``route``."""
    base, _ = live_server
    expected = _form_policy("build", "public", url=_PUBLIC_ADDRESS)
    page = await _open_form(new_page, base, "public")
    await page.get_by_role("textbox", name="Website address", exact=True).fill(_PUBLIC_ADDRESS)

    posted = await _start_and_capture(page, expected["route"], "Start scan")

    assert posted == expected["body"]


async def test_the_public_form_and_the_script_build_the_same_scan_after_changes(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """Six settings changed on the form, and the same six given to the script."""
    base, _ = live_server
    # Typed without https://, as a person gives an address in chat. The form
    # and the script each complete it (lib/webAddress.ts), and must agree.
    typed = "example.com/section/"
    expected = _form_policy(
        "build",
        "public",
        url=typed,
        # Each value as text, the way the skill passes it on (axcess_scan.py, --set).
        changes=[
            ["max_pages", "300"],
            ["max_depth", "4"],
            ["whole_host", "on"],
            ["wcag_version", "2.2"],
            ["click_through", "off"],
            ["forms", "off"],
        ],
    )
    page = await _open_form(new_page, base, "public")
    await page.get_by_role("textbox", name="Website address", exact=True).fill(typed)
    await _open_groups(page)
    await page.get_by_role("spinbutton", name="Maximum pages", exact=True).fill("300")
    await page.get_by_role("spinbutton", name="Maximum link depth", exact=True).fill("4")
    await page.get_by_role("switch", name=re.compile(r"^Scan the whole website")).check()
    versions = page.get_by_role("group", name="WCAG version")
    await versions.get_by_role("radio", name="2.2", exact=True).check()
    click_through = re.compile(r"^Open menus, tabs, and pop-up windows")
    await page.get_by_role("switch", name=click_through).uncheck()
    forms = page.get_by_role("group", name="Check that forms describe their errors")
    await forms.get_by_role("radio", name="Don\u2019t check forms").check()

    posted = await _start_and_capture(page, expected["route"], "Start scan")

    assert posted == expected["body"]


async def test_the_sign_in_form_and_the_script_build_the_same_default_scan(
    fake_sign_in: type, live_server: tuple[str, int], new_page: Any
) -> None:
    """Authorized and otherwise untouched: the same request for a sign-in scan.

    ``fake_sign_in`` is a second guard. The POST is answered in the page, so
    the server is never asked for a sign-in window. If it ever were, it
    would make the fake one, and the last line here would fail.
    """
    base, _ = live_server
    expected = _form_policy("build", "sign-in", url=_SIGN_IN_ADDRESS, authorized=True)
    page = await _open_form(new_page, base, "sign-in")
    address = page.get_by_role("textbox", name=re.compile(r"^Website address to scan"))
    await address.fill(_SIGN_IN_ADDRESS)
    await page.get_by_role("checkbox", name=re.compile(r"^The site owner allows this scan")).check()

    posted = await _start_and_capture(page, expected["route"], "Open browser to sign in")

    assert posted == expected["body"]
    assert fake_sign_in.instances == []


async def test_the_summary_card_and_the_script_describe_the_same_default_scan(
    live_server: tuple[str, int],
    new_page: Any,
) -> None:
    """The "What this scan will do" card, part by part, is the script's ``summary``."""
    base, _ = live_server
    page = await _open_form(new_page, base, "public")
    # The card's Website lines come from what the server says about the
    # address (/api/scope-preview). The script is given the answer the page
    # got, as the skill gives it the server's answer (axcess_scan.py, cmd_plan).
    async with page.expect_response(_is_scope_preview) as answered:
        await page.get_by_role("textbox", name="Website address", exact=True).fill(_PUBLIC_ADDRESS)
    preview = await (await answered.value).json()
    card = _form_policy("build", "public", url=_PUBLIC_ADDRESS, scope_preview=preview)["summary"]
    assert card["website"] is not None, preview

    summary = page.get_by_role("complementary", name=card["title"])
    await expect(summary.get_by_text(card["state"], exact=True)).to_be_visible()
    # The address has been answered once its first line is on the card.
    await expect(summary).to_contain_text(card["website"]["scope"])
    part = card["labels"]
    assert await _card_lines(summary, part["website"]) == [
        card["website"]["scope"],
        card["website"]["note"],
    ]
    assert await _card_lines(summary, part["pages"]) == card["pages"]
    assert await _card_lines(summary, part["standard"]) == [card["standard"]]
    assert await _rail_items(summary, part["checks"]) == card["checks"]
    assert await _rail_items(summary, part["not_included"]) == card["not_included"]


@pytest.mark.parametrize("pathway", ["public", "sign-in"])
async def test_every_label_the_script_describes_is_on_the_form(
    live_server: tuple[str, int], new_page: Any, pathway: str
) -> None:
    """A setting renamed on the form, or taken off it, no longer matches the script."""
    base, _ = live_server
    described = _form_policy("describe", pathway)
    settings = described["settings"]
    # The check reads enough of the script's list to mean something.
    assert len(settings) >= 25, [setting["key"] for setting in settings]
    page = await _open_form(new_page, base, pathway)
    # The pathway is the tab the script says it is.
    tab = page.get_by_role("tab", name=described["tab"], exact=True)
    await expect(tab).to_have_attribute("aria-selected", "true")
    form = page.locator("form#scan-form")

    # Not in view when the form opens: the settings sit in four groups that
    # start closed, and a closed group's words are hidden. Open them all, so
    # each label is looked for where a person would read it.
    await _open_groups(page)
    labels = [
        described["website_address"]["label"],
        *(setting["label"] for setting in settings),
        described["start"]["label"],
    ]
    if pathway == "sign-in":
        labels.append(described["authorization"]["label"])
    missing = await _not_shown(form, labels)
    assert not missing, f"Not visible text on the {described['tab']} form: {missing}"

    if pathway == "sign-in":
        # One more label is not on the form as it opens, for another reason:
        # the box that confirms where images are saved is there only while
        # "Read text inside images (OCR)" is on, and a sign-in scan starts
        # with it off (routes/NewScan.tsx, ``afterGroups``). Turn it on and
        # look for the label then, rather than skip it.
        await page.get_by_role("switch", name=re.compile(r"^Read text inside images")).check()
        confirmation = described["image_confirmation"]["label"]
        await expect(form.get_by_text(confirmation, exact=True)).to_be_visible()


def test_the_plan_card_names_alfas_memory_use_whenever_alfa_runs() -> None:
    """The form gives Alfa's memory note in the Workers hint; chat has no hint, so the card does."""
    (workers,) = [
        setting
        for setting in _form_policy("describe", "public")["settings"]
        if setting["key"] == "workers"
    ]
    note = workers["alfa_note"]
    alfa = _form_policy("build", "public", url=_PUBLIC_ADDRESS, changes=[["scan_engine", "alfa"]])
    both = _form_policy("build", "public", url=_PUBLIC_ADDRESS, changes=[["scan_engine", "both"]])
    axe = _form_policy("build", "public", url=_PUBLIC_ADDRESS)

    assert note in alfa["summary"]["notes"]
    assert note in both["summary"]["notes"]
    assert note not in axe["summary"]["notes"]


def test_a_criterion_the_standard_does_not_require_says_best_practice() -> None:
    """The Issues table shows a criterion's level, or "Best practice" when the
    scan's standard does not require it, such as a WCAG 2.2 criterion in a
    WCAG 2.1 scan. Without that word the summary would read as a requirement."""
    scan = {
        "status": "completed",
        "coverage": {"ended": "all_found", "pages_visited": 1},
        "methods_used": [],
        "error_count": 0,
        "dom_state_count": 0,
    }
    rows = [
        {
            "name": "Focus is hidden",
            "wcag_sc": "2.4.11",
            "wcag_name": "Focus Not Obscured (Minimum)",
            "conformance": "BP",
        },
        {"name": "Images", "wcag_sc": "1.1.1", "wcag_name": "Non-text Content", "conformance": "A"},
        {"name": "Region", "wcag_sc": None, "conformance": "BP"},
    ]
    words = _form_policy("report", "public", scan=scan, rows=rows, by_how_sure=[])
    badge = (_FRONTEND / "src" / "components" / "ConformanceBadge.tsx").read_text(encoding="utf-8")

    # Mirrored from ConformanceBadge.tsx, so a change there must change the script too.
    assert '"BP" ? "Best practice"' in badge
    assert [row["criterion"] for row in words["rows"]] == [
        "WCAG 2.4.11 Focus Not Obscured (Minimum), Best practice",
        "WCAG 1.1.1 Non-text Content, Level A",
        "Best practice",
    ]


def test_the_motion_hint_says_what_this_computer_will_run() -> None:
    """LocalAiGroup.tsx ends the motion hint with what will run: its screenshot
    review needs the vision model, and with AI off only the browser checks run."""

    def motion_hint(local: dict[str, Any]) -> str:
        described = _form_policy("describe", "public", capabilities={"alfa": _ALFA, "local": local})
        (motion,) = [setting for setting in described["settings"] if setting["key"] == "motion"]
        return str(motion["hint"])

    group = (_FRONTEND / "src" / "components" / "newScan" / "LocalAiGroup.tsx").read_text(
        encoding="utf-8"
    )
    no_vision = {**_LOCAL_ANALYSIS, "vision": {**_LOCAL_ANALYSIS["vision"], "available": False}}
    endings = {
        "AI is off; only the regular browser checks run.": motion_hint(
            {**_LOCAL_ANALYSIS, "ai_enabled": False}
        ),
        "Adds one vision model review per page.": motion_hint(_LOCAL_ANALYSIS),
        "The vision model review starts once the model is installed on this computer.": (
            motion_hint(no_vision)
        ),
    }
    for ending, hint in endings.items():
        # Mirrored from LocalAiGroup.tsx, so a change there must change the script too.
        assert ending in group
        assert hint.endswith(ending), hint


def test_the_coverage_notes_are_the_forms_own_words() -> None:
    """Hints the form shows in place of another, passed on in the form's words."""
    settings = {
        setting["key"]: setting for setting in _form_policy("describe", "public")["settings"]
    }
    coverage = (_FRONTEND / "src" / "components" / "newScan" / "CoverageGroup.tsx").read_text(
        encoding="utf-8"
    )

    assert settings["max_pages"]["all_pages_note"]
    # Mirrored from CoverageGroup.tsx, so a change there must change the script too.
    assert settings["skip_rendered_storage"]["fast_scan_note"] in coverage
