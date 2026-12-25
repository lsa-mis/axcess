"""Check fixes from an Axcess fix brief with axe-core and Playwright.

Axcess copies this file, word for word, into every fix brief
(:mod:`audit.exports.fix_brief`). A coding agent saves it as
``axcess_check.py`` and runs it to check a fix the same way the scan found
the problem: it opens the page in Chromium with Playwright, waits until the
page has filled itself in, adds the axe-core version the brief names, and runs
only the one axe rule of the issue type. The result is the exit code, so it is
the same every time for the same page code:

* 0: passed. The rule no longer fails at the element (or, for a whole issue
  type, anywhere on the listed pages).
* 1: failed. The rule still fails there.
* 2: could not check. For example the element is gone, its locator now
  matches more than one element, the place appears only after a click, the
  axe-core version is not the one the brief names, the page did not load or answered with
  an error (such as 404 Not Found), the page sent the browser to another
  address (such as a sign-in page), or axe-core could not decide (an
  "incomplete" result). A person or a new scan in Axcess has to decide.

A pass is never the default. The script finds the saved element in the page
first, and it must match exactly one element. axe-core then hands back the
elements it checked, and the script compares those elements themselves with
the saved one, not their locator text: axe-core can describe one element with
a different locator after a change (adding ``id="hero"`` turns ``img`` into
``#hero``), and a text match would then call a failing element a pass.

It reads its checks from the brief itself, from the one ``untrusted-data``
block that holds the JSON written by Axcess. Page addresses and element
locators come from the scanned site, so they are only ever data here: they
go to Playwright and axe-core as values, never into a shell command.

Needs Python 3.9 or later, Playwright and its Chromium (see
:data:`GET_PLAYWRIGHT` and :data:`GET_BROWSER`), and axe-core's ``axe.min.js``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from contextlib import suppress
from io import TextIOWrapper
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit, urlunsplit

FORMAT = "axcess-fix-brief-checks/1"
PASSED, FAILED, NOT_CHECKED = 0, 1, 2
GET_PLAYWRIGHT = "python -m pip install playwright"
GET_BROWSER = "python -m playwright install chromium"

# The scan waits like this before it checks a page, so that a page that fills itself
# in after it has loaded is checked when it is full: until the network is quiet, then
# until no page code (DOM) was added, removed or rewritten for a moment. Some pages
# never go quiet, so each wait has a limit. What a page adds later is not seen, by the
# scan or here. This file has to work alone, so these are copies: the first is
# ``js_idle_timeout_ms`` in audit/crawler/orchestrator.py, and the others have the same
# names in audit/crawler/js_fetcher.py, which gives the reasons. A test keeps them the
# same.
_NETWORK_MAX_MS = 2_500
_SETTLE_QUIET_MS = 200
_SETTLE_MAX_MS = 2_000
_SETTLE_JS = """
async ({ quietMs, maxMs }) => {
  const root = document.documentElement;
  if (!root) return "no-document";
  const cloaked = () =>
    document.querySelector("[x-cloak], [v-cloak], [ng-cloak], .ng-cloak") !== null;
  const start = performance.now();
  let last = start;
  const observer = new MutationObserver(() => { last = performance.now(); });
  observer.observe(root, { childList: true, subtree: true, characterData: true });
  try {
    for (;;) {
      const now = performance.now();
      if (now - start >= maxMs) return "timeout";
      if (now - last >= quietMs && !cloaked()) return "settled";
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
  } finally {
    observer.disconnect();
  }
}
"""

_FENCE = re.compile(r"^(`{3,})untrusted-data\n(.*?)\n\1$", re.MULTILINE | re.DOTALL)
# Finds the saved element (when there is a locator to look for), runs the one
# rule, and says for each element axe-core reported whether it is that same
# element (``===`` on the element itself, through axe-core's ``elementRef``).
# ``count`` is how many elements the locator matches, or -1 if it is not a
# valid locator in this browser. ``status`` is the HTTP status of the page that
# the rule ran in, or None in a Chromium older than 109.
_RUN_RULE = """async ([rule, locator]) => {
    let saved = null;
    let count = null;
    if (locator !== null) {
        try {
            const found = document.querySelectorAll(locator);
            count = found.length;
            if (count === 1) saved = found[0];
        } catch (e) {
            count = -1;
        }
    }
    // Read before the rule runs: the page can load an axe-core of its own meanwhile.
    const version = window.axe.version;
    const result = await window.axe.run(document, {
        runOnly: { type: 'rule', values: [rule] },
        resultTypes: ['violations', 'incomplete'],
        elementRef: true,
    });
    const nodes = (results) => results.flatMap((r) => r.nodes.map((n) => ({
        target: n.target,
        saved: saved !== null && n.element === saved,
    })));
    return {
        version,
        status: performance.getEntriesByType('navigation')[0]?.responseStatus,
        count,
        failing: nodes(result.violations),
        unsure: nodes(result.incomplete),
    };
}"""


def load_checks(brief_text: str) -> dict[str, Any]:
    """The checks JSON from the brief's one Axcess checks block."""

    found = []
    for match in _FENCE.finditer(brief_text.replace("\r\n", "\n")):
        try:
            data = json.loads(match.group(2))
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("format") == FORMAT:
            found.append(data)
    if len(found) != 1:
        raise ValueError(f"expected 1 checks block in the brief, found {len(found)}")
    return found[0]


def pick(checks: dict[str, Any], wanted: str) -> list[dict[str, Any]]:
    """The places for ``3.1`` (one place) or ``3`` (every place of issue type 3)."""

    places = checks["places"]
    if wanted in places:
        return [places[wanted]]
    chosen = [places[key] for key in places if key.split(".")[0] == wanted]
    if not chosen:
        raise KeyError(f"no check {wanted!r} in this brief")
    return chosen


def with_origin(url: str, origin: str | None) -> str:
    """``url`` on ``origin`` (for example your local copy of the site)."""

    if not origin:
        return url
    new, old = urlsplit(origin), urlsplit(url)
    return urlunsplit((new.scheme, new.netloc, old.path, old.query, old.fragment))


def same_page(opened: str, wanted: str) -> bool:
    """Whether the browser is at the address that was asked for.

    http or https, a final slash, and the order of the names in the query make
    no other page. The part after ``#`` does: on some sites it is the page.
    """
    keep = "surrogateescape"  # bytes that are no text stay apart from each other

    def steps(path: str) -> list[str]:
        return [unquote(step, errors=keep) for step in path.removesuffix("/").split("/")]

    def parts(address: str) -> tuple[Any, ...]:
        at = urlsplit(address)
        port = None if at.port == {"http": 80, "https": 443}.get(at.scheme) else at.port
        query = parse_qsl(at.query, keep_blank_values=True, errors=keep)
        query.sort(key=lambda pair: pair[0])
        return at.hostname, port, steps(at.path), query, steps(at.fragment)

    return parts(opened) == parts(wanted)


def site_of(url: str) -> str:
    """The site of ``url``, to print. The rest of an address can hold private details."""

    at = urlsplit(url)
    return f"{at.scheme}://{at.netloc.rsplit('@', 1)[-1]}"


def target_text(target: list[Any]) -> str:
    """axe's target list as one locator, joined the way Axcess saved it."""

    text = " > ".join(str(part) for part in target) if target else "(unknown)"
    return " ".join(text.split())


def response_problem(response: Any, status: int | None) -> str | None:
    """Why a page's response cannot be checked, or None if it can.

    Playwright does not treat an error page as a failure: a 404 or 500 page
    loads like any other. Checking it would check the error page, and a rule
    such as ``html-has-lang`` could pass there.

    ``response`` is the answer when the page was opened. The page can have
    reloaded itself since then, and be an error page now. So ``status`` counts
    first: the one of the page that the rule ran in.
    """

    if response is None:
        return "the browser got no response for it"
    status = int(status or response.status)
    if not 200 <= status < 300:
        return f"it answered with HTTP status {status}, not the page"
    return None


def verdict(
    place: dict[str, Any], outcome: dict[str, Any], *, whole_page: bool, url: str
) -> tuple[int, str]:
    """The result for one place, from what axe-core reported on its page.

    ``outcome`` is what the in-page check returned: ``count`` (how many
    elements the saved locator matches, -1 if it is not valid, None if no
    locator was looked for), and the ``failing`` and ``unsure``
    (axe-core "incomplete") elements, each with its ``target`` and whether it
    is the ``saved`` element itself.
    """

    failing = outcome["failing"]
    unsure = outcome["unsure"]
    if whole_page or not place["locator_exact"]:
        if failing:
            return FAILED, f"{len(failing)} element(s) on {url}"
        if unsure:
            return NOT_CHECKED, f"axe-core could not decide {len(unsure)} element(s) on {url}"
        return PASSED, f"no element fails the rule on {url}"
    count = outcome["count"]
    if count == 0:
        return NOT_CHECKED, f"the element is no longer found on {url}"
    if count is None or count < 0:
        return NOT_CHECKED, f"the saved element locator does not work in this browser on {url}"
    if count > 1:
        return (
            NOT_CHECKED,
            f"the saved element locator now matches {count} elements on {url}, so the "
            "result cannot be tied to the one element",
        )
    if any(node["saved"] for node in failing):
        return FAILED, f"the element on {url}"
    if any(node["saved"] for node in unsure):
        return NOT_CHECKED, f"axe-core could not decide whether the element passes on {url}"
    return PASSED, f"the element on {url}"


async def open_browser(playwright: Any) -> Any:
    """Chromium, or an error that says in plain words why there is none."""

    try:
        return await playwright.chromium.launch()
    except Exception as error:
        browser = "Playwright's browser (Chromium)"
        if "Executable doesn't exist" not in str(error):
            raise RuntimeError(f"{browser} could not start. {error}") from error
        raise RuntimeError(
            f"{browser} is not installed. With the same Python, run `{GET_BROWSER}`."
        ) from error


async def evaluate(page: Any, script: str, arg: Any, limit: int) -> Any:
    """``page.evaluate()``, but for ``limit`` milliseconds at most.

    Nothing else can run on a page whose script never ends, and Playwright would wait
    for it forever. Closing the page ends the call.
    """

    call = asyncio.ensure_future(page.evaluate(script, arg))
    done, _ = await asyncio.wait([call], timeout=limit / 1000)
    if not done:
        await page.close()
        with suppress(Exception):
            await call
        raise RuntimeError(
            f"the page did not answer for {limit // 1000} seconds, maybe because a script "
            "on it never ends"
        )
    return call.result()


async def run(args: argparse.Namespace) -> int:
    from playwright.async_api import async_playwright

    checks = load_checks(Path(args.brief).read_text(encoding="utf-8"))
    places = pick(checks, args.check)
    axe_source = Path(args.axe).read_text(encoding="utf-8")
    limit = max(1, args.timeout) * 1000  # to Playwright, 0 would mean no limit
    worst = PASSED
    async with async_playwright() as playwright:
        browser = await open_browser(playwright)
        for place in places:
            label = f"check {place['id']} ({place['rule']})"
            if place["after_click"]:
                print(f"NOT CHECKED {label}: this place appears only after a click.")
                worst = max(worst, NOT_CHECKED)
                continue
            if not place["page_exact"]:
                print(f"NOT CHECKED {label}: its page address was cut short or redacted.")
                worst = max(worst, NOT_CHECKED)
                continue
            url = with_origin(place["page"], args.origin)
            whole_page = bool(args.whole_page or not place["locator_exact"])
            try:
                # Each place gets a new tab with nothing kept from the place before, and no
                # service worker, as a public scan opens its pages. One tab for all gave
                # wrong answers: it was still busy with the browser's error page after a page
                # that cannot be loaded, it loaded nothing between two "#/" routes, and a
                # site's offline page was checked in place of one that is down. Some sites
                # also reload when their service worker starts, in the middle of the check.
                async with await browser.new_page(
                    viewport=checks["viewport"], service_workers="block"
                ) as page:
                    response = await page.goto(url, wait_until="load", timeout=limit)
                    # As long as the scan waits, however short --timeout is: a page checked
                    # sooner can pass before the problem is on it.
                    with suppress(Exception):  # some pages never stop asking for more
                        await page.wait_for_load_state("networkidle", timeout=_NETWORK_MAX_MS)
                    settle = {"quietMs": _SETTLE_QUIET_MS, "maxMs": _SETTLE_MAX_MS}
                    await evaluate(page, _SETTLE_JS, settle, _SETTLE_MAX_MS + limit)
                    await evaluate(page, axe_source, None, limit)
                    wanted = [place["rule"], None if whole_page else place["locator"]]
                    outcome = await evaluate(page, _RUN_RULE, wanted, limit)
                    problem = response_problem(response, outcome["status"])
                    if problem is not None:
                        print(f"NOT CHECKED {label}: {url} was not checked: {problem}.")
                        worst = max(worst, NOT_CHECKED)
                        continue
                    opened = page.url
                    if not same_page(opened, url):
                        print(
                            f"NOT CHECKED {label}: {url} sent the browser to another address "
                            f"on {site_of(opened)}. It is not shown in full, because it can "
                            "hold private details."
                        )
                        worst = max(worst, NOT_CHECKED)
                        continue
            except Exception as error:  # any failure means "not checked"
                print(f"NOT CHECKED {label}: {url} could not be checked: {error}")
                worst = max(worst, NOT_CHECKED)
                continue
            if outcome["version"] != checks["axe_version"]:
                print(
                    f"NOT CHECKED {label}: axe-core {outcome['version']}, the brief names "
                    f"{checks['axe_version']}."
                )
                worst = max(worst, NOT_CHECKED)
                continue
            status, where = verdict(place, outcome, whole_page=whole_page, url=url)
            word = {PASSED: "PASSED", FAILED: "FAILED", NOT_CHECKED: "NOT CHECKED"}[status]
            print(f"{word} {label}: {where}")
            if status != PASSED:
                for node in outcome["failing"][:10]:
                    print(f"  still failing: {target_text(node['target'])}")
                for node in outcome["unsure"][:10]:
                    print(f"  axe-core could not decide: {target_text(node['target'])}")
            worst = max(worst, status)
        await browser.close()
    return worst


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("brief", help="the fix brief, saved as a Markdown file")
    parser.add_argument("check", help="a place such as 3.1, or an issue type such as 3")
    parser.add_argument("--axe", default="axe.min.js", help="path to axe-core's axe.min.js")
    parser.add_argument("--origin", help="check your copy instead, e.g. http://127.0.0.1:8000")
    parser.add_argument(
        "--whole-page",
        action="store_true",
        help="fail if the rule fails anywhere on the page, not only at the element",
    )
    parser.add_argument("--timeout", type=int, default=30, help="seconds to wait for a page")
    args = parser.parse_args(argv)
    if isinstance(sys.stdout, TextIOWrapper):
        # On Windows, the output may not know every character of a locator. It then shows
        # the character's number: an error here would end the check of every place.
        sys.stdout.reconfigure(errors="backslashreplace")
    try:
        return asyncio.run(run(args))
    except ModuleNotFoundError:
        problem = (
            "Playwright is not installed. With the same Python, run "
            f"`{GET_PLAYWRIGHT}`, then `{GET_BROWSER}`."
        )
    except Exception as error:  # never exit code 1, which means that a rule still fails
        problem = str(error)
    print(f"NOT CHECKED: {problem}")
    return NOT_CHECKED


if __name__ == "__main__":
    sys.exit(main())
