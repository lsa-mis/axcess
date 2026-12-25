"""Axe-core runner, full WCAG 2.x AA scan against an already-rendered page.

This module is the **second analyzer** in the codebase (after `ocr/` and
`vlm/` which feed the WCAG 1.4.5 image-of-text pipeline). It runs at a
different layer: instead of analyzing a *blob* (an image), it analyzes
the *DOM* of a page that Playwright already rendered. So it sits next
to the JS fetcher, not the VLM.

Why axe-core specifically:

* It's a Deque-maintained, open-source library that codifies most of the
  WCAG 2.x AA criteria that can be checked from the DOM alone. It
  catches the obvious-but-tedious failures, color contrast, missing
  form labels, ARIA misuse, that human auditors burn hours on.
* We already bundle ``axe.min.js`` (553 KB, served at
  ``/static/axe.min.js``) for our own UI's in-test baseline scan. Same
  bundle, used on the user's site instead of ours.

Important scope caveats, surface these in the UI:

* Axe auto-detects roughly **30-40% of WCAG 2.x AA SCs**. The remainder
  (SC 1.1.1 *meaningful* alt text, SC 2.4.6 *descriptive* headings,
  SC 3.3.2 *clear* labels, etc.) need human judgment. A clean axe scan
  is necessary, not sufficient.
* The product's existing WCAG 1.4.5 pipeline (image-of-text) catches
  things axe can't, axe flags ``image-alt`` (missing) but never
  "this image *contains text* and the alt is decorative." The two
  passes are complementary, not redundant.

Usage::

    from playwright.async_api import Page
    from audit.analyzer.axe import AxeAnalyzer, AxeViolation

    analyzer = AxeAnalyzer.from_bundled()
    violations: list[AxeViolation] = await analyzer.run(page, level="AA")
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import secrets
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from audit import check_log
from audit.wcag_version import LEGACY_WCAG_VERSION, WcagVersion

if TYPE_CHECKING:
    from playwright.async_api import Frame, Page

log = logging.getLogger(__name__)


# Path to the axe-core bundle inside the repo. The web UI serves the same
# file at /static/axe.min.js, we just read it off disk for crawl-time
# injection so we don't depend on a running web server.
DEFAULT_AXE_BUNDLE = Path(__file__).resolve().parents[1] / "web" / "static" / "axe.min.js"


Level = Literal["A", "AA", "AAA"]


# Axe tag → WCAG SC mapping. Axe annotates each rule with one or more
# tags like ``wcag2a``, ``wcag2aa``, ``wcag143``, ``wcag22aa``, etc. The
# ``wcagNNN`` tags encode the success criterion: ``wcag143`` = SC 1.4.3.
# We translate that back to dotted notation for human consumption.
#
# This is intentionally a table, not parsing logic. Axe occasionally
# coins a non-numeric tag (``EN-301-549``, ``ACT``, ``section508``) that
# we want to ignore. Explicit list = explicit policy.
#
# The WCAG 2.1 table is the 2.2 table without the ``wcag22*`` tags: the
# rules axe files under WCAG 2.2 test success criteria that 2.1 does not
# have (target size, for example), so a 2.1 scan does not run them.
_LEVEL_TAGS_21: dict[Level, frozenset[str]] = {
    "A": frozenset(
        # WCAG 2.0/2.1 Level A
        ["wcag2a", "wcag21a"]
    ),
    "AA": frozenset(
        # Each higher level inherits the lower one's tag set.
        ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]
    ),
    "AAA": frozenset(
        [
            "wcag2a",
            "wcag2aa",
            "wcag2aaa",
            "wcag21a",
            "wcag21aa",
        ]
    ),
}
_LEVEL_TAGS: dict[WcagVersion, dict[Level, frozenset[str]]] = {
    "2.1": _LEVEL_TAGS_21,
    "2.2": {
        "A": _LEVEL_TAGS_21["A"] | {"wcag22a"},
        "AA": _LEVEL_TAGS_21["AA"] | {"wcag22a", "wcag22aa"},
        "AAA": _LEVEL_TAGS_21["AAA"] | {"wcag22a", "wcag22aa"},
    },
}


def tags_for_level(level: Level, version: WcagVersion = LEGACY_WCAG_VERSION) -> list[str]:
    """Axe tag list to pass into ``axe.run`` for a WCAG level and version.

    ``version`` "2.1" leaves out every ``wcag22*`` tag; "2.2" includes
    them. The default is "2.2", the rule set every caller ran before the
    version was selectable, so an unthreaded caller keeps its behavior.

    The list always includes ``best-practice``, axe's own recommended
    rules that don't map cleanly to a single SC but catch real bugs
    (e.g. ``region``, top-level content not in a landmark). Best-practice
    findings are tagged ``best-practice`` and we surface them with
    ``wcag_level = None`` in the DB so the user can filter them out.
    """
    return sorted(_LEVEL_TAGS[version][level] | {"best-practice"})


def _extract_wcag_scs(tags: list[str]) -> tuple[str | None, str | None, Level | None]:
    """Pull WCAG SC dotted strings out of axe's tag list.

    Returns ``(primary_sc, all_scs_csv, level)``. Picks the lowest-numbered
    SC as primary (so ``["wcag143","wcag146"]`` → primary ``"1.4.3"``)
    because the lower SC is usually the more universally-applicable one
    (1.4.3 is AA, 1.4.6 is AAA, fix the AA bar first).
    """
    scs: list[str] = []
    levels: set[Level] = set()
    for tag in tags:
        if not tag.startswith("wcag"):
            continue
        rest = tag.removeprefix("wcag")
        # Level tags like wcag2a, wcag21aa, wcag22aaa, distinguish from
        # SC tags like wcag143 by checking whether the suffix is purely
        # digits (SC) vs has letters (level).
        if not rest or not rest[0].isdigit():
            continue
        # Pull out the level suffix if present
        if rest.endswith("aaa"):
            levels.add("AAA")
            continue
        if rest.endswith("aa"):
            levels.add("AA")
            continue
        if rest.endswith("a"):
            levels.add("A")
            continue
        # Pure digits = SC like "143" → "1.4.3" or "1411" → "1.4.11"
        if rest.isdigit():
            sc = _digits_to_sc(rest)
            if sc:
                scs.append(sc)
    primary = sorted(scs, key=_sc_sort_key)[0] if scs else None
    csv = ",".join(sorted(set(scs), key=_sc_sort_key)) if scs else None
    # Pick the most strict level the rule maps to: AAA > AA > A.
    level: Level | None = (
        "AAA" if "AAA" in levels else "AA" if "AA" in levels else "A" if "A" in levels else None
    )
    return primary, csv, level


def _digits_to_sc(digits: str) -> str | None:
    """Convert axe's compact SC digits to dotted form.

    Examples:
        ``"143"`` → ``"1.4.3"``
        ``"1411"`` → ``"1.4.11"`` (the 1.4.11 non-text contrast SC)
        ``"2411"`` → ``"2.4.11"``

    Axe's scheme: first two digits are the principle and guideline
    (one digit each). Everything after is the success criterion number,
    which can be 1 or 2 digits. We disambiguate by length: 3-digit ⇒
    1-digit SC; 4-digit ⇒ 2-digit SC.
    """
    if len(digits) < 3 or len(digits) > 4 or not digits.isdigit():
        return None
    principle = digits[0]
    guideline = digits[1]
    sc = digits[2:]  # remaining 1 or 2 digits
    if not (principle and guideline and sc):
        return None
    return f"{principle}.{guideline}.{sc}"


def _sc_sort_key(sc: str) -> tuple[int, int, int]:
    """Numeric sort for SC strings, ``"1.4.11"`` should follow ``"1.4.3"``."""
    parts = sc.split(".")
    if len(parts) != 3:
        return (99, 99, 99)
    try:
        return (int(parts[0]), int(parts[1]), int(parts[2]))
    except ValueError:
        return (99, 99, 99)


#: How long one frame may take to accept axe, and to answer it. Axe's own
#: default for the answer is a minute, for a frame that may never answer.
_FRAME_SETUP_S = 5.0
_FRAME_WAIT_MS = 15_000

_VERSION_BANNER = re.compile(r"axe v(\d+\.\d+\.\d+)")


@lru_cache(maxsize=4)
def bundled_axe_version(path: Path = DEFAULT_AXE_BUNDLE) -> str | None:
    """The axe-core version of the bundle a scan runs, from its banner.

    ``axe.min.js`` opens with ``/*! axe v4.10.2 ...``. Recorded with each
    scan, so a report says which rule set produced it and two reports can
    be compared across tools and over time. None when the file is missing
    or has no banner; a scan never fails over it.
    """
    try:
        with path.open(encoding="utf-8") as handle:
            head = handle.read(200)
    except OSError:
        return None
    match = _VERSION_BANNER.search(head)
    return match.group(1) if match else None


#: Set on the copy of axe-core this analyzer adds to a page, so the next run on
#: that page knows it from an axe the page has of its own. The name is new each
#: time Axcess starts, so a page cannot carry it before Axcess puts it there.
_OUR_COPY = f"axcessCopy{secrets.token_hex(8)}"


#: What axe decided about one node. ``failed`` is a violation; ``cant_tell``
#: is axe's "incomplete" result ("needs review"), where axe could not decide,
#: for example a text colour over a background image. The word matches the
#: ``engine_outcome`` column Alfa already fills with the same two values.
AxeOutcome = Literal["failed", "cant_tell"]


@dataclass(slots=True, frozen=True)
class AxeViolation:
    """One axe rule failure against one DOM node.

    Multiple nodes on the same page failing the same rule become multiple
    ``AxeViolation`` instances, axe groups them under one rule in its
    raw output, but we flatten because the UI's natural unit is "one
    finding = one thing to fix in one place."
    """

    rule_id: str
    impact: str | None  # critical | serious | moderate | minor | None
    help: str
    help_url: str
    wcag_sc: str | None
    wcag_scs: str | None
    wcag_level: Level | None
    target_selector: str
    failure_summary: str
    html_snippet: str
    # Default "failed" so every existing caller and fixture means what it did.
    outcome: AxeOutcome = "failed"

    @property
    def target_hash(self) -> str:
        """Stable hash for the (rule, target, snippet) tuple, dedupe key.

        A ``cant_tell`` result adds its outcome, so it never shares a row with
        a failure of the same element: the database dedupes on
        ``(page_id, rule_id, target_hash)``, and a menu opened by Click-Through
        can turn a load-time "needs review" into a real failure. A failure's
        hash is unchanged, so earlier scans still compare row for row.
        """
        h = hashlib.sha256()
        h.update(self.rule_id.encode("utf-8", errors="replace"))
        h.update(b"\x00")
        h.update(self.target_selector.encode("utf-8", errors="replace"))
        h.update(b"\x00")
        h.update(self.html_snippet.encode("utf-8", errors="replace"))
        if self.outcome == "cant_tell":
            h.update(b"\x00cant_tell")
        return h.hexdigest()


class AxeError(RuntimeError):
    """axe-core could not check the page or page state; the message says why.

    Raised rather than returning an empty list: an empty list means "axe
    checked and found nothing", and a page axe never checked must not be
    counted as checked.
    """


@dataclass(slots=True)
class AxeAnalyzer:
    """Reusable axe-core runner. Construct once per crawl, reuse per page."""

    axe_source: str
    # Protected scans keep page diagnostics out of logs: browser exceptions
    # can echo an authenticated URL, a fragment of a selector, or a response
    # detail. Public scans retain the existing actionable diagnostic output.
    suppress_diagnostics: bool = False

    @classmethod
    def from_bundled(
        cls, path: Path | None = None, *, suppress_diagnostics: bool = False
    ) -> AxeAnalyzer:
        """Load the axe-core bundle from disk and return a ready analyzer."""
        bundle = path or DEFAULT_AXE_BUNDLE
        if not bundle.is_file():
            raise FileNotFoundError(
                f"axe bundle not found at {bundle}, run `make setup` to fetch it."
            )
        return cls(
            axe_source=bundle.read_text(encoding="utf-8"),
            suppress_diagnostics=suppress_diagnostics,
        )

    async def run(
        self,
        page: Page | Frame,
        level: Level = "AA",
        version: WcagVersion = LEGACY_WCAG_VERSION,
        *,
        include_incomplete: bool = False,
        frames: bool = False,
    ) -> list[AxeViolation]:
        """Inject axe into ``page`` (or one of its frames) and return the flattened violations.

        ``frames`` also checks every frame shown in it, other sites' frames
        included: what a frame shows is part of the page a person meets, so
        its issues are the page's (the developer, 2026-12-24). Axe names each
        element by its frame first ("#tool > .button") and leaves out rules
        about a whole page, such as its title. Off by default: a check of
        every frame after each press would spend the page's time on frames
        the press did not change.

        ``include_incomplete`` also returns axe's "incomplete" results (what
        axe's own tools call "needs review") with ``outcome="cant_tell"``.
        Axe could not decide on those, so they are leads for a person, never
        failures. Off by default: callers that only compare failures (the
        frame and search baselines) keep doing so.

        ``level`` controls the tag pack: ``"AA"`` (default) catches every
        rule axe knows for Level A or AA, plus axe's ``best-practice`` set.
        ``"AAA"`` adds the AAA rules; ``"A"`` narrows to Level A only.
        ``version`` picks the WCAG version those levels are read against:
        "2.1" drops the rules axe files under WCAG 2.2 only.

        Raises :class:`AxeError`, with the reason, when axe could not check
        the page: the caller must not count it as checked.
        """
        # Execute the bundled source through Playwright's evaluation channel
        # instead of appending an inline <script>.  Authenticated applications
        # such as Canvas commonly use a strict script-src policy with per-page
        # nonces; add_script_tag(content=...) is correctly rejected by those
        # pages even though the auditor controls the browser.  page.evaluate
        # runs in Playwright's execution context, does not weaken or modify the
        # target's CSP, and keeps the bundle entirely local.
        #
        # Ask the page whether axe is already there before shipping half a
        # megabyte of bundle across the CDP connection. The interaction probe
        # re-runs this analyzer on the same page once per DOM-changing click,
        # up to a hundred times, and every one of those used to re-send the
        # whole bundle. A fresh navigation clears the JS context, so this
        # cannot skip an injection the page actually needs.
        #
        # The check is a separate round trip rather than an in-page `eval` of
        # the bundle, deliberately: eval inside the page is subject to the
        # target's own script-src, which is the restriction the evaluation
        # channel exists to avoid.
        #
        # It asks for the copy this analyzer added, not for any axe. A page is
        # free to have a `window.axe` of its own: a site that tests itself
        # loads axe-core, in whatever version and with whatever rules it
        # chose, and a stand-in can have a `run` that finds nothing. Taking
        # one of those for ours would check the page with other rules, and the
        # failure mode is a page reporting fewer violations rather than an
        # error. Under-reporting an accessibility scan is the one outcome
        # worth an extra round trip to avoid.
        already_loaded = f"() => window.axe?.{_OUR_COPY} === true"
        try:
            if not await page.evaluate(already_loaded):
                await page.evaluate(f"{self.axe_source}\n;window.axe.{_OUR_COPY} = true;")
        except Exception as exc:
            raise AxeError(
                check_log.failure(
                    "Adding axe-core to the page", exc, protected=self.suppress_diagnostics
                )
            ) from exc
        if frames:
            await self._prepare_frames(page)
        tags = tags_for_level(level, version)
        # axe.run returns the full result object; we keep `violations`, and
        # `incomplete` when asked. `passes` and `inapplicable` stay in the
        # page. The `runOnly: {type: 'tag', values: tags}` filter is what
        # gives us the WCAG-tagged subset of axe's rule set.
        try:
            raw: dict[str, list[dict[str, Any]]] = await page.evaluate(
                """async ([tags, withIncomplete, frames, frameWaitTime]) => {
                    const check = (iframes) => window.axe.run(document, {
                        runOnly: { type: 'tag', values: tags },
                        iframes,
                        frameWaitTime,
                        // "This frame was not checked": only true to say
                        // where the frames were meant to be.
                        rules: iframes ? {} : { 'frame-tested': { enabled: false } },
                    });
                    // One frame that does not answer fails axe's whole run:
                    // then the page itself is still checked.
                    const r = frames
                        ? await check(true).catch(() => check(false))
                        : await check(false);
                    return {
                        violations: r.violations,
                        incomplete: withIncomplete ? r.incomplete : [],
                    };
                }""",
                [tags, include_incomplete, frames, _FRAME_WAIT_MS],
            )
        except Exception as exc:
            # The caller logs it, with its own scope (page or page state),
            # and does not count the page as checked.
            raise AxeError(
                check_log.failure(
                    "Axe's check of the page", exc, protected=self.suppress_diagnostics
                )
            ) from exc
        found = list(_flatten(raw.get("violations") or []))
        found.extend(_flatten(raw.get("incomplete") or [], outcome="cant_tell"))
        return found

    async def _prepare_frames(self, page: Page | Frame) -> None:
        """Put axe in ``page`` and every frame inside it, so they can answer it.

        Axe talks between frames by message and by default only within one
        site, which would leave out most embedded tools. A frame that cannot
        take axe in time is reported by axe as not checked ("frame-tested").
        """

        async def prepare(frame: Frame) -> None:
            with contextlib.suppress(Exception):
                async with asyncio.timeout(_FRAME_SETUP_S):
                    if not await frame.evaluate("() => typeof window.axe?.run === 'function'"):
                        await frame.evaluate(self.axe_source)
                    await frame.evaluate(
                        "() => window.axe.configure({ allowedOrigins: ['<unsafe_all_origins>'] })"
                    )

        def inside(frame: Frame) -> list[Frame]:
            return [frame, *(deeper for child in frame.child_frames for deeper in inside(child))]

        top = cast("Frame", getattr(page, "main_frame", page))
        await asyncio.gather(*(prepare(frame) for frame in inside(top)))


def _flatten(
    raw_violations: list[dict[str, Any]], *, outcome: AxeOutcome = "failed"
) -> Iterator[AxeViolation]:
    """Expand axe's per-rule grouping into one row per (rule, node)."""
    for v in raw_violations:
        rule_id = str(v.get("id", "?"))
        impact = v.get("impact")
        if impact is not None and impact not in {"critical", "serious", "moderate", "minor"}:
            impact = None
        help_text = str(v.get("help", rule_id))
        help_url = str(v.get("helpUrl", ""))
        tags = [str(t) for t in v.get("tags", [])]
        wcag_sc, wcag_scs, wcag_level = _extract_wcag_scs(tags)
        nodes = v.get("nodes") or []
        for node in nodes:
            target = node.get("target") or []
            # axe target is a list of CSS selectors (one per iframe hop).
            # Most of our pages aren't iframed, so this is usually a
            # single-element list; we join with " > " when it isn't.
            target_selector = " > ".join(str(t) for t in target) if target else "(unknown)"
            failure_summary = str(node.get("failureSummary", "") or "")
            html_snippet = str(node.get("html", "") or "")[:4000]
            yield AxeViolation(
                rule_id=rule_id,
                impact=impact,
                help=help_text,
                help_url=help_url,
                wcag_sc=wcag_sc,
                wcag_scs=wcag_scs,
                wcag_level=wcag_level,
                target_selector=target_selector,
                failure_summary=failure_summary,
                html_snippet=html_snippet,
                outcome=outcome,
            )


def to_json(violations: list[AxeViolation]) -> str:
    """Serialize a list of violations for logging / debug dumps."""
    return json.dumps(
        [
            {
                "rule_id": v.rule_id,
                "impact": v.impact,
                "wcag_sc": v.wcag_sc,
                "wcag_level": v.wcag_level,
                "target_selector": v.target_selector,
            }
            for v in violations
        ],
        indent=2,
    )
