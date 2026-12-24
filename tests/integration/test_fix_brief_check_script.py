"""The fix brief's check script, run for real on the fix brief test site.

The brief (``audit.exports.fix_brief``) tells a coding agent to check each
fix with ``axcess_check.py``: Playwright opens the page, adds the scan's
axe-core, and runs only the issue type's rule. This test does what the agent
would do, in a temporary copy of ``tests/fixtures/fix_brief_site``: save the
brief and the script, run a check before a fix (it fails), fix one problem,
and run it again (it passes), while the problems not fixed still fail.

The locators are the ones a real scan of the site saved (see
``docs/fix-brief-manual-check/``). The pages are recorded at the scan's
address and checked on a local server through ``--origin``, as an agent
checks its own copy.
"""

from __future__ import annotations

import shutil
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest
from support.rich_scan import dom_finding

from audit.analyzer.axe import DEFAULT_AXE_BUNDLE
from audit.db import repo
from audit.exports import axcess_check
from audit.exports.collector import collect_scan
from audit.exports.fix_brief import CHECK_SCRIPT, render_fix_brief

pytest.importorskip("playwright.sync_api")
pytestmark = [pytest.mark.integration, pytest.mark.browser]

SITE = Path(__file__).resolve().parents[1] / "fixtures" / "fix_brief_site"
SCANNED = "http://127.0.0.1:8799"


class _QuietHandler(SimpleHTTPRequestHandler):
    #: Addresses that send the browser on, for a test to fill in.
    moved: ClassVar[dict[str, str]] = {}
    #: Addresses that are down: the connection closes without an answer.
    down: ClassVar[frozenset[str]] = frozenset()
    #: Addresses whose page is there for one visit. After that they answer 404.
    once: ClassVar[frozenset[str]] = frozenset()

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:
        if self.path in self.down:
            return
        to = self.moved.get(self.path)
        if to is None:
            super().do_GET()
            if self.path in self.once:
                Path(self.translate_path(self.path)).unlink(missing_ok=True)
            return
        self.send_response(302)
        self.send_header("Location", to)
        self.send_header("Content-Length", "0")
        self.end_headers()


@pytest.fixture
def site(tmp_path: Path) -> Iterator[tuple[Path, str]]:
    """A copy of the test site, served on this computer only."""

    root = tmp_path / "site"
    shutil.copytree(SITE, root)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_QuietHandler, directory=str(root)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield root, f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


#: Page, rule, element locator, impact, and the control that shows it.
_Found = tuple[str, str, str, str, str | None]
_FOUND: tuple[_Found, ...] = (
    ("about.html", "color-contrast", ".fine-print", "serious", None),
    ("index.html", "color-contrast", "p", "serious", None),
    ("index.html", "image-alt", "img", "critical", None),
    ("index.html", "button-name", "button", "critical", "Open the cart"),
)


def _brief(
    conn: sqlite3.Connection,
    found: Sequence[_Found] = _FOUND,
    *,
    landed: Mapping[str, str] | None = None,
) -> str:
    """The brief of a scan with these results.

    ``landed`` names the pages that sent the scan's browser on, and where to.
    """
    cur = conn.execute(
        "INSERT INTO scans (seed_url, status, page_count, finding_count, config_json) "
        "VALUES (?, 'completed', 2, 0, '{}')",
        (f"{SCANNED}/index.html",),
    )
    scan_id = int(cur.lastrowid or 0)
    pages = {
        name: repo.upsert_page(
            conn,
            scan_id=scan_id,
            url_normalized=f"{SCANNED}/{name}",
            final_url=f"{SCANNED}/{landed[name]}" if landed and name in landed else None,
            status_code=200,
            title="Harbor Books",
            render_mode="js",
            html_hash="a" * 64,
        )
        for name in dict.fromkeys(page for page, *_ in found)
    }
    for page, rule, target, impact, revealed_by in found:
        dom_finding(
            conn,
            scan_id=scan_id,
            page_id=pages[page],
            rule_id=rule,
            help_text=f"Rule {rule}",
            target=target,
            impact=impact,
            revealed_by=revealed_by,
        )
    return render_fix_brief(
        collect_scan(conn, scan_id),
        conn=conn,
        generated_at=datetime(2026, 11, 6, 12, 0, tzinfo=UTC),
    )


def _place(checks: dict[str, object], rule: str, page: str) -> str:
    places = checks["places"]
    assert isinstance(places, dict)
    return next(
        key
        for key, place in places.items()
        if place["rule"] == rule and place["page"] == f"{SCANNED}/{page}"
    )


def test_a_check_fails_before_the_fix_and_passes_after_it(
    tmp_db: sqlite3.Connection, tmp_path: Path, site: tuple[Path, str]
) -> None:
    root, origin = site
    work = tmp_path / "agent"
    work.mkdir()
    brief = _brief(tmp_db)
    # What the brief tells the agent to save.
    (work / "fix-brief.md").write_text(brief, encoding="utf-8")
    (work / "axcess_check.py").write_text(CHECK_SCRIPT, encoding="utf-8")
    shutil.copyfile(DEFAULT_AXE_BUNDLE, work / "axe.min.js")
    checks = axcess_check.load_checks(brief)
    fine_print = _place(checks, "color-contrast", "about.html")
    promo = _place(checks, "color-contrast", "index.html")
    image = _place(checks, "image-alt", "index.html")
    cart = _place(checks, "button-name", "index.html")

    def check(*args: str) -> tuple[int, str]:
        done = subprocess.run(  # noqa: S603 - this interpreter, the script Axcess wrote
            [sys.executable, "axcess_check.py", "fix-brief.md", *args, "--origin", origin],
            cwd=work,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        return done.returncode, done.stdout

    # Before the fix: the rule fails at the element.
    code, out = check(fine_print)
    assert code == axcess_check.FAILED, out
    assert f"FAILED check {fine_print} (color-contrast)" in out
    assert "still failing: .fine-print" in out

    # Fix one problem, as an agent would: a darker text color (#595959 on white
    # is 7.0:1).
    css = root / "assets" / "site.css"
    css.write_text(
        css.read_text().replace(".fine-print { color: #c4c4c4;", ".fine-print { color: #595959;"),
        encoding="utf-8",
    )

    # After the fix: it passes, and running it again gives the same result.
    first = check(fine_print)
    assert first[0] == axcess_check.PASSED, first[1]
    assert first == check(fine_print)

    # The problems not fixed still fail, so a pass is not the default.
    assert check(promo)[0] == axcess_check.FAILED
    assert check(image)[0] == axcess_check.FAILED
    # The whole issue type still fails: one of its two places is not fixed.
    code, out = check(fine_print.split(".")[0])
    assert code == axcess_check.FAILED, out
    assert f"PASSED check {fine_print}" in out and f"FAILED check {promo}" in out
    # A place that appears only after a click is never reported as passed.
    code, out = check(cart)
    assert code == axcess_check.NOT_CHECKED, out

    # If the element is gone, the script cannot say the rule passes there.
    index = root / "index.html"
    index.write_text(
        index.read_text().replace('<img src="assets/cover.png" class="cover-art"', "<span"),
        encoding="utf-8",
    )
    code, out = check(image)
    assert code == axcess_check.NOT_CHECKED, out
    assert "no longer found" in out


def test_a_different_axe_core_version_is_not_checked(
    tmp_db: sqlite3.Connection, tmp_path: Path, site: tuple[Path, str]
) -> None:
    _, origin = site
    work = tmp_path / "agent"
    work.mkdir()
    brief = _brief(tmp_db)
    (work / "fix-brief.md").write_text(brief, encoding="utf-8")
    (work / "axcess_check.py").write_text(CHECK_SCRIPT, encoding="utf-8")
    # The scan's bundle, with its version string changed.
    bundle = DEFAULT_AXE_BUNDLE.read_text(encoding="utf-8")
    version = axcess_check.load_checks(brief)["axe_version"]
    (work / "axe.min.js").write_text(bundle.replace(f'"{version}"', '"0.0.1"'), encoding="utf-8")
    place = _place(axcess_check.load_checks(brief), "image-alt", "index.html")

    done = subprocess.run(  # noqa: S603 - this interpreter, the script Axcess wrote
        [sys.executable, "axcess_check.py", "fix-brief.md", place, "--origin", origin],
        cwd=work,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert done.returncode == axcess_check.NOT_CHECKED, done.stdout
    assert "axe-core 0.0.1, the brief names" in done.stdout


# A page that loads an axe-core of its own while the rule runs, as a site can that
# its developers test with axe-core. (axe-core sets ``window.axe`` first, then ``run``.)
_OWN_AXE = """<!doctype html><html lang="en"><title>Shelf</title><script>
let axe;
Object.defineProperty(window, "axe", {
    get: () => axe,
    set: (added) => {
        let run;
        Object.defineProperty(added, "run", {
            set: (given) => { run = given; },
            get: () => async (...asked) => {
                const result = await run(...asked);
                axe = { version: "VERSION" };
                return result;
            },
        });
        axe = added;
    },
});
</script><img alt="A shop by the sea" src="assets/cover.png"></html>"""


def test_the_version_is_the_one_of_the_axe_core_that_ran(
    tmp_db: sqlite3.Connection, tmp_path: Path, site: tuple[Path, str]
) -> None:
    """PR #130 review: another axe-core on the page could lend its version to it."""
    root, origin = site
    brief = _brief(tmp_db)
    work = _agent(tmp_path, brief)
    version = axcess_check.load_checks(brief)["axe_version"]
    bundle = DEFAULT_AXE_BUNDLE.read_text(encoding="utf-8")
    (work / "axe.min.js").write_text(bundle.replace(f'"{version}"', '"0.0.1"'), encoding="utf-8")
    (root / "index.html").write_text(_OWN_AXE.replace("VERSION", version), encoding="utf-8")
    place = _place(axcess_check.load_checks(brief), "image-alt", "index.html")

    code, out = _run(work, origin, place)

    assert code == axcess_check.NOT_CHECKED, out
    assert "axe-core 0.0.1, the brief names" in out


def _agent(tmp_path: Path, brief: str) -> Path:
    """The folder an agent saves the brief, the script and axe-core in."""

    work = tmp_path / "agent"
    work.mkdir()
    (work / "fix-brief.md").write_text(brief, encoding="utf-8")
    (work / "axcess_check.py").write_text(CHECK_SCRIPT, encoding="utf-8")
    shutil.copyfile(DEFAULT_AXE_BUNDLE, work / "axe.min.js")
    return work


def _run(work: Path, origin: str, *args: str) -> tuple[int, str]:
    done = subprocess.run(  # noqa: S603 - this interpreter, the script Axcess wrote
        [sys.executable, "axcess_check.py", "fix-brief.md", *args, "--origin", origin],
        cwd=work,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    return done.returncode, done.stdout


def test_a_new_locator_for_the_same_failing_element_is_not_a_pass(
    tmp_db: sqlite3.Connection, tmp_path: Path, site: tuple[Path, str]
) -> None:
    """PR #60 review: axe's locator changes, the element still fails."""
    root, origin = site
    brief = _brief(tmp_db)
    work = _agent(tmp_path, brief)
    image = _place(axcess_check.load_checks(brief), "image-alt", "index.html")
    # An id, but still no alt text: axe now names the element "#hero", while
    # the saved locator "img" still finds the same element.
    index = root / "index.html"
    index.write_text(
        index.read_text().replace(
            '<img src="assets/cover.png"', '<img id="hero" src="assets/cover.png"'
        ),
        encoding="utf-8",
    )

    code, out = _run(work, origin, image)

    assert code == axcess_check.FAILED, out
    assert "still failing: #hero" in out


def test_a_locator_that_matches_two_elements_is_not_checked(
    tmp_db: sqlite3.Connection, tmp_path: Path, site: tuple[Path, str]
) -> None:
    root, origin = site
    brief = _brief(tmp_db)
    work = _agent(tmp_path, brief)
    promo = _place(axcess_check.load_checks(brief), "color-contrast", "index.html")
    # A second paragraph: the saved locator "p" no longer names one element.
    index = root / "index.html"
    index.write_text(
        index.read_text().replace("</main>", "<p>Open every day.</p></main>"),
        encoding="utf-8",
    )

    code, out = _run(work, origin, promo)

    assert code == axcess_check.NOT_CHECKED, out
    assert "now matches 2 elements" in out


def test_an_undecided_axe_result_is_not_checked(
    tmp_db: sqlite3.Connection, tmp_path: Path, site: tuple[Path, str]
) -> None:
    """PR #60 review: axe-core "incomplete" is never reported as a pass."""
    root, origin = site
    brief = _brief(tmp_db)
    work = _agent(tmp_path, brief)
    fine_print = _place(axcess_check.load_checks(brief), "color-contrast", "about.html")
    # A background image: axe-core cannot measure the contrast, so it reports
    # the element as incomplete instead of as a violation.
    css = root / "assets" / "site.css"
    css.write_text(
        css.read_text() + "\n.fine-print { background-image: url(cover.png); }\n",
        encoding="utf-8",
    )

    code, out = _run(work, origin, fine_print)
    assert code == axcess_check.NOT_CHECKED, out
    assert "could not decide" in out
    # The same in whole-page mode.
    code, out = _run(work, origin, fine_print, "--whole-page")
    assert code == axcess_check.NOT_CHECKED, out


def test_an_error_page_is_not_checked(
    tmp_db: sqlite3.Connection, tmp_path: Path, site: tuple[Path, str]
) -> None:
    """PR #60 review: a 404 page is never checked in place of the page."""
    root, origin = site
    brief = _brief(tmp_db)
    work = _agent(tmp_path, brief)
    fine_print = _place(axcess_check.load_checks(brief), "color-contrast", "about.html")
    (root / "about.html").unlink()

    code, out = _run(work, origin, fine_print)

    assert code == axcess_check.NOT_CHECKED, out
    assert "HTTP status 404" in out


def test_a_missing_browser_is_not_a_failed_check(
    tmp_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The script knows it from Playwright's own words, so this asks Playwright itself."""
    work = _agent(tmp_path, _brief(tmp_db))
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "none"))

    code, out = _run(work, SCANNED, "1")

    assert code == axcess_check.NOT_CHECKED, out
    assert "is not installed" in out
    assert f"`{axcess_check.GET_BROWSER}`" in out


def _on_three_pages(conn: sqlite3.Connection, rule: str, locator: str) -> tuple[str, list[str]]:
    """The brief of a rule that failed on three pages, and the files of those
    pages in the order the script checks them."""
    names = ("shelf-a.html", "shelf-b.html", "shelf-c.html")
    brief = _brief(conn, [(name, rule, locator, "critical", None) for name in names])
    places = axcess_check.load_checks(brief)["places"]
    return brief, [places[key]["page"].rsplit("/", 1)[-1] for key in ("1.1", "1.2", "1.3")]


_NO_ALT = '<!doctype html><html lang="en"><title>Shelf</title><img src="assets/cover.png"></html>'
_ALT = _NO_ALT.replace("<img ", '<img alt="A shop by the sea" ')


def test_the_places_after_a_page_that_is_down_are_still_checked(
    tmp_db: sqlite3.Connection,
    tmp_path: Path,
    site: tuple[Path, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Found on the way in PR #99: the tab was still busy with the browser's
    error page, so the next two places were not checked either."""
    root, origin = site
    brief, (first, second, third) = _on_three_pages(tmp_db, "image-alt", "img")
    work = _agent(tmp_path, brief)
    monkeypatch.setattr(_QuietHandler, "down", frozenset({f"/{first}"}))
    (root / second).write_text(_NO_ALT, encoding="utf-8")
    (root / third).write_text(_ALT, encoding="utf-8")

    code, out = _run(work, origin, "1")

    assert code == axcess_check.NOT_CHECKED, out
    assert "NOT CHECKED check 1.1 (image-alt)" in out
    assert "FAILED check 1.2 (image-alt)" in out
    assert "PASSED check 1.3 (image-alt)" in out


# A page that loads, and then runs a script that never ends.
_STUCK = _NO_ALT.replace(
    "</html>",
    "<script>addEventListener('load', () => setTimeout(() => { for (;;) {} }, DELAY));</script>"
    "</html>",
)


@pytest.mark.parametrize("delay", ["0", "600"])
def test_a_page_whose_script_never_ends_does_not_hold_up_the_check(
    tmp_db: sqlite3.Connection, tmp_path: Path, site: tuple[Path, str], delay: str
) -> None:
    """Nothing else can run on such a page, and the check waited for it forever.

    After 600 ms the check is already waiting in the page. Playwright does not keep
    its own time limits there.
    """
    root, origin = site
    brief, (first, second, third) = _on_three_pages(tmp_db, "image-alt", "img")
    work = _agent(tmp_path, brief)
    stuck = _STUCK.replace("DELAY", delay)
    for name, page in ((first, stuck), (second, _NO_ALT), (third, _ALT)):
        (root / name).write_text(page, encoding="utf-8")

    code, out = _run(work, origin, "1", "--timeout", "5")

    assert code == axcess_check.NOT_CHECKED, out
    assert "NOT CHECKED check 1.1 (image-alt)" in out
    assert "FAILED check 1.2 (image-alt)" in out
    assert "PASSED check 1.3 (image-alt)" in out


# A page that is empty when it has loaded and is filled in later, as React and Vue do.
_FILLED_LATER = """<!doctype html><html lang="en"><title>Shelf</title><main></main><script>
addEventListener("load", () => setTimeout(() => {
    document.querySelector("main").innerHTML = '<img src="assets/cover.png">';
}, 300));
</script></html>"""
_NEVER_QUIET = _FILLED_LATER.replace(
    "</script>",
    "setInterval(() => { fetch('assets/cover.png'); document.title = Date.now(); }, 100);</script>",
)


def test_a_page_that_fills_itself_in_is_checked_when_it_is_full(
    tmp_db: sqlite3.Connection, tmp_path: Path, site: tuple[Path, str]
) -> None:
    """The check ran as soon as a page had loaded. The image was not there yet, so the
    whole page passed. A page that never goes quiet is checked after a while."""
    root, origin = site
    brief, (first, second, third) = _on_three_pages(tmp_db, "image-alt", "img")
    work = _agent(tmp_path, brief)
    fixed = _FILLED_LATER.replace("<img ", '<img alt="A shop by the sea" ')
    for name, page in ((first, _FILLED_LATER), (second, _NEVER_QUIET), (third, fixed)):
        (root / name).write_text(page, encoding="utf-8")

    code, out = _run(work, origin, "1")

    assert code == axcess_check.FAILED, out
    assert "FAILED check 1.1 (image-alt)" in out
    assert "FAILED check 1.2 (image-alt)" in out
    assert "PASSED check 1.3 (image-alt)" in out

    code, out = _run(work, origin, "1.1", "--whole-page")
    assert code == axcess_check.FAILED, out


def test_a_short_timeout_does_not_check_a_page_too_soon(
    tmp_db: sqlite3.Connection, tmp_path: Path, site: tuple[Path, str]
) -> None:
    """PR #130 review: it cut the wait too, and the page passed before its image was there."""
    root, origin = site
    brief, (first, *_) = _on_three_pages(tmp_db, "image-alt", "img")
    work = _agent(tmp_path, brief)
    late = _NEVER_QUIET.replace("}, 300));", "}, 1800));")
    assert late != _NEVER_QUIET
    (root / first).write_text(late, encoding="utf-8")

    code, out = _run(work, origin, "1.1", "--whole-page", "--timeout", "1")

    assert code == axcess_check.FAILED, out


# A page that loads, and then loads itself again.
_RELOADS = _NO_ALT.replace(
    "</html>",
    "<script>addEventListener('load', () => setTimeout(() => location.reload(), 300));</script>"
    "</html>",
)


def test_a_page_that_turns_into_an_error_page_is_not_checked(
    tmp_db: sqlite3.Connection,
    tmp_path: Path,
    site: tuple[Path, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PR #130 review: the page had answered 200 at first, so its error page passed.

    The answer for the page that the rule ran in counts. A redirect on the way to
    it does not, and an error in a frame does not either.
    """
    root, origin = site
    brief, (first, second, third) = _on_three_pages(tmp_db, "image-alt", "img")
    work = _agent(tmp_path, brief)
    monkeypatch.setattr(_QuietHandler, "once", frozenset({f"/{first}"}))
    monkeypatch.setattr(_QuietHandler, "moved", {f"/{second}": f"/{second}?"})
    framed = _NO_ALT.replace("</html>", '<iframe title="Map" src="none.html"></iframe></html>')
    for name, page in ((first, _RELOADS), (second, framed), (third, _ALT)):
        (root / name).write_text(page, encoding="utf-8")

    code, out = _run(work, origin, "1", "--whole-page")

    assert code == axcess_check.NOT_CHECKED, out
    assert "NOT CHECKED check 1.1 (image-alt)" in out
    assert "HTTP status 404" in out
    assert "FAILED check 1.2 (image-alt)" in out
    assert "PASSED check 1.3 (image-alt)" in out


# A site that shows a page of its own while it cannot be reached.
_KEEPS_AN_OFFLINE_PAGE = """
self.addEventListener("install", (event) => {
    self.skipWaiting();
    event.waitUntil(caches.open("site").then((cache) => cache.add("offline.html")));
});
self.addEventListener("fetch", (event) => {
    if (event.request.mode !== "navigate") return;
    event.respondWith(fetch(event.request).catch(() => caches.match("offline.html")));
});
"""
_OFFLINE = '<!doctype html><html lang="en"><title>Offline</title><h1>You are offline</h1></html>'
_NO_TITLE = (
    '<!doctype html><html lang="en"><h1>Shelf</h1>'
    '<script>navigator.serviceWorker.register("worker.js");</script></html>'
)


def test_a_sites_offline_page_is_not_checked_in_place_of_the_page(
    tmp_db: sqlite3.Connection,
    tmp_path: Path,
    site: tuple[Path, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The pages before it had set the offline page up, and the rule passes on it."""
    root, origin = site
    brief, (first, second, third) = _on_three_pages(tmp_db, "document-title", "html")
    work = _agent(tmp_path, brief)
    (root / "worker.js").write_text(_KEEPS_AN_OFFLINE_PAGE, encoding="utf-8")
    (root / "offline.html").write_text(_OFFLINE, encoding="utf-8")
    for name in (first, second):
        (root / name).write_text(_NO_TITLE, encoding="utf-8")
    monkeypatch.setattr(_QuietHandler, "down", frozenset({f"/{third}"}))

    code, out = _run(work, origin, "1")

    assert code == axcess_check.NOT_CHECKED, out
    assert "NOT CHECKED check 1.3 (document-title)" in out
    assert out.count("FAILED check") == 2, out


_SIGN_IN = (
    '<!doctype html><html lang="en"><title>Sign in</title>'
    '<h1>Sign in</h1><p class="fine-print">Use your store account.</p></html>'
)


def test_a_sign_in_page_is_not_checked_in_place_of_the_page(
    tmp_db: sqlite3.Connection,
    tmp_path: Path,
    site: tuple[Path, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PR #58 review: the rule passes on the sign-in page, which proves nothing."""
    root, origin = site
    (root / "sign-in.html").write_text(_SIGN_IN, encoding="utf-8")
    monkeypatch.setattr(_QuietHandler, "moved", {"/about.html": "/sign-in.html?next=about"})
    brief = _brief(tmp_db)
    work = _agent(tmp_path, brief)
    fine_print = _place(axcess_check.load_checks(brief), "color-contrast", "about.html")

    code, out = _run(work, origin, fine_print)

    assert code == axcess_check.NOT_CHECKED, out
    # Only the site: the rest of an address can hold private details.
    assert f"sent the browser to another address on {origin}. " in out
    assert "sign-in.html" not in out


def test_a_page_is_checked_where_the_scan_was_sent(
    tmp_db: sqlite3.Connection,
    tmp_path: Path,
    site: tuple[Path, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A site that moves its pages is still checked, at the address the scan saw."""
    root, origin = site
    shutil.copyfile(root / "about.html", root / "our-story.html")
    monkeypatch.setattr(_QuietHandler, "moved", {"/about.html": "/our-story.html"})
    brief = _brief(tmp_db, landed={"about.html": "our-story.html"})
    work = _agent(tmp_path, brief)
    fine_print = _place(axcess_check.load_checks(brief), "color-contrast", "our-story.html")

    code, out = _run(work, origin, fine_print)

    assert code == axcess_check.FAILED, out
    assert "still failing: .fine-print" in out

    # The first address shows a page of its own by now, with nothing wrong. The
    # problem is still where the scan found it (PR #99 review).
    monkeypatch.setattr(_QuietHandler, "moved", {})
    (root / "about.html").write_text(_SIGN_IN, encoding="utf-8")

    code, out = _run(work, origin, fine_print)

    assert code == axcess_check.FAILED, out


# One file, whose script shows the page that the route after the "#" names.
_ROUTES = """<!doctype html><html lang="en"><title>Shop</title><main></main><script>
const pages = {
    "#/cart": '<h1>Cart</h1><img src="assets/cover.png">',
    "#/help": '<h1>Help</h1><img src="assets/cover.png" alt="A shop by the sea">',
};
document.querySelector("main").innerHTML = pages[location.hash] ?? "<h1>Home</h1>";
</script></html>"""


def test_a_route_after_the_hash_is_the_page_that_is_checked(
    tmp_db: sqlite3.Connection, tmp_path: Path, site: tuple[Path, str]
) -> None:
    """PR #58 review: the copy's start page was opened in place of the route."""
    root, origin = site
    (root / "app.html").write_text(_ROUTES, encoding="utf-8")
    found: list[_Found] = [
        ("app.html#/cart", "image-alt", "img", "critical", None),
        ("app.html#/help", "image-alt", "img", "critical", None),
    ]
    brief = _brief(tmp_db, found)
    work = _agent(tmp_path, brief)
    checks = axcess_check.load_checks(brief)
    cart = _place(checks, "image-alt", "app.html#/cart")
    help_page = _place(checks, "image-alt", "app.html#/help")

    # Both in one run: the browser loads nothing when only the route changes,
    # so the second page would have had no response to check.
    code, out = _run(work, origin, "1")

    assert code == axcess_check.FAILED, out
    assert f"FAILED check {cart} (image-alt)" in out
    assert f"PASSED check {help_page} (image-alt)" in out


# The same without a slash after the "#", as on the page where a sign-in ends.
_COURSES = """<!doctype html><html lang="en"><title>Courses</title><main></main><script>
const pages = {
    "#my-courses": '<h1>My courses</h1><img src="assets/cover.png">',
    "#sign-in": '<h1>Sign in</h1><img src="assets/cover.png" alt="The school">',
};
const home = '<h1>Home</h1><img src="assets/cover.png">';
if (!signedIn) location.replace("#sign-in");
document.querySelector("main").innerHTML = pages[location.hash] ?? home;
</script></html>"""


def test_a_name_after_the_hash_is_the_page_that_is_checked(
    tmp_db: sqlite3.Connection, tmp_path: Path, site: tuple[Path, str]
) -> None:
    """PR #99 review: the name was dropped, and any other one was taken for it.
    One that was not asked for was taken for a place in the page."""
    root, origin = site
    app = root / "app.html"
    app.write_text(_COURSES.replace("!signedIn", "false"), encoding="utf-8")
    brief = _brief(
        tmp_db,
        [
            ("app.html#my-courses", "image-alt", "img", "critical", None),
            ("app.html", "image-alt", "img", "critical", None),
        ],
    )
    work = _agent(tmp_path, brief)

    code, out = _run(work, origin, "1")
    assert code == axcess_check.FAILED, out
    assert out.count("FAILED check") == 2, out

    # Signed out, the site shows its sign-in page, where the rule passes.
    app.write_text(_COURSES.replace("!signedIn", "true"), encoding="utf-8")

    code, out = _run(work, origin, "1")
    assert code == axcess_check.NOT_CHECKED, out
    assert out.count("NOT CHECKED check") == 2, out
