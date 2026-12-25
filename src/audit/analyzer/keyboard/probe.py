"""Playwright-driven keyboard-trap probe (SC 2.1.2).

What it does
============

The probe runs one conservative check against an already-loaded Playwright page:

1. **Bidirectional Tab-walk**, press Tab through the page and record
   ``document.activeElement`` after each press. A review lead is emitted
   only when the same observable element blocks several consecutive
   Tab attempts *and* several consecutive Shift+Tab attempts.

The probe deliberately does not infer a trap from a two-element focus
cycle, Escape behavior, or an iframe remaining ``document.activeElement``.
Those observations all have common conforming explanations. Missing iframe
titles are covered by the DOM engines and belong to accessible-name testing,
not SC 2.1.2.

What it does NOT detect
=======================

* Traps in page states that Click-Through does not reach. In the ones it
  does, ``run_after_click`` walks (``audit.analyzer.state_checks``).
* Traps inside closed shadow DOM or embedded browsing contexts.
* Pages behind login.
* Traps that only manifest with screen-reader virtual cursors.
* Components that use a documented non-standard keyboard command to exit.

These limits are surfaced in the Issues view via the existing
scope-honesty banner pattern.

Safety
======

The check is wrapped in a try/except that logs and returns ``[]``.
A bad page must never crash the crawl. Work is bounded to roughly
``max_focusable * 2`` forward Tab presses plus a small, fixed reverse
confirmation. A page with 800 focusable controls therefore cannot make
the production probe run without a cap. Nor can a stuck widget that never
takes the key: a press has a limit (``press_key``), and the walk ends there.
"""

from __future__ import annotations

import contextlib
import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from audit import check_log
from audit.analyzer.keyboard.base import (
    RULE_IFRAME,
    RULE_NO_ESCAPE,
    RULE_STUCK,
    KeyboardTrap,
)
from audit.analyzer.revealed import SCOPE_JS
from audit.crawler.stuck_page import press_key

if TYPE_CHECKING:
    from playwright.async_api import Page

log = logging.getLogger(__name__)


# --- Tunables. Exposed as constants so tests can monkey-patch and the
# orchestrator can override via construction. ---

# How many Tab presses count as "stuck on this element" before flagging.
# K=4 means: four attempts in each direction failed to move away from
# the same element. One direction alone is not enough: a component may
# intentionally use Tab internally while Shift+Tab provides an exit.
DEFAULT_STUCK_THRESHOLD = 4

# Hard cap on Tab presses per page. focusable_count * 2 + slack covers
# any well-behaved page; the extra slack accounts for elements that
# move focus into iframes / sub-documents we walk through.
DEFAULT_MAX_FOCUSABLE = 50

# Retained for source compatibility with callers that configured the old
# Escape observation. The production run no longer treats Escape behavior as
# proof of SC 2.1.2.
DEFAULT_MAX_MODALS = 5

# How many chars of the element's outerHTML we keep on the finding for
# rendering / debugging.
_SNIPPET_CHARS = 240

# For ``run_after_click``. The element that has focus, open shadow roots included.
_FOCUSED_JS = """
  let el = document.activeElement;
  while (el && el.shadowRoot && el.shadowRoot.activeElement) el = el.shadowRoot.activeElement;
"""
# Focuses the first thing in the part a click opened that takes focus, and says
# how many Tab may stop at there.
_FOCUS_REVEALED_JS = (
    "() => {"
    + SCOPE_JS
    + """
  const all = [];
  const walk = (root) => {
    for (const el of root.querySelectorAll('*')) {
      if (el.tabIndex >= 0 && !el.disabled && el.getClientRects().length && inScope(el)) {
        all.push(el);
      }
      if (el.shadowRoot) walk(el.shadowRoot);
    }
  };
  walk(document);
  for (const el of all) {
    try { el.focus(); } catch (e) { continue; }
    if (el.matches(':focus')) return all.length;
  }
  return 0;
}"""
)
_FOCUS_IS_REVEALED_JS = (
    "() => {" + SCOPE_JS + _FOCUSED_JS + " return !!el && el !== document.body && inScope(el); }"
)
_FOCUS_IS_PRESSABLE_JS = (
    "() => {"
    + _FOCUSED_JS
    + """
  return !!el && el.matches('button, summary, a[href], input[type=button], input[type=submit], ' +
    'input[type=reset], input[type=image], [role=button], [role=link], [role=menuitem]');
}"""
)
# Whether the element that has focus still shows. The browser takes focus off a
# hidden element only at its next paint, late in a tab behind another one: a
# dialog Escape had closed counted as a trap.
_FOCUS_SHOWS_JS = (
    "() => {" + _FOCUSED_JS + " return !!el && el.checkVisibility({visibilityProperty: true}); }"
)
# How long Escape, and then Tab, get to free the focus: a dialog can fade out.
_LET_GO_S = 1.0


@dataclass
class KeyboardProbe:
    """Reusable probe. Construct once per crawl, call :meth:`run` per page."""

    max_focusable: int = DEFAULT_MAX_FOCUSABLE
    stuck_threshold: int = DEFAULT_STUCK_THRESHOLD
    max_modals: int = DEFAULT_MAX_MODALS
    # Browser errors can include an authenticated URL or target text. The
    # protected companion opts into terse, non-evidence diagnostics instead.
    suppress_diagnostics: bool = False

    async def run_after_click(self, page: Page) -> list[KeyboardTrap]:
        """The Tab walk inside what a click opened (``audit.analyzer.revealed``).

        Starts at the first thing there that takes focus, and ends once Tab has
        left it. Never raises.

        A dialog with one button keeps Tab on it in both directions, as it should
        (WAI-ARIA Authoring Practices, dialog pattern), and closes with Escape or
        with that button. So here, unlike on the loaded page, focus that stays put
        is reported only when Escape does not free it either, and when it is not on
        a button or link, which may well be the way out.
        """
        try:
            stops = await page.evaluate(_FOCUS_REVEALED_JS)
            if not stops:
                return []
            limit = min(int(stops), self.max_focusable) * 2 + 4
            return await self._walk(page, limit, after_click=True)
        except Exception as exc:
            self._log_failure("tab_walk", exc, page=page)
            return []

    async def run(self, page: Page) -> list[KeyboardTrap]:
        """Probe ``page`` for keyboard traps. Returns a (possibly empty) list.

        Safe to call from inside ``JsFetcher.fetch``, operates on the
        live page before the context closes. Never raises; any failure
        logs at WARNING and returns the findings collected so far.
        """
        findings: list[KeyboardTrap] = []
        try:
            findings.extend(await self._probe_tab_walk(page))
        except Exception as exc:
            self._log_failure("tab_walk", exc, page=page)
        return findings

    # -----------------------------------------------------------------
    # Check 1, Tab walk.
    # -----------------------------------------------------------------

    async def _probe_tab_walk(self, page: Page) -> list[KeyboardTrap]:
        """Walk Tab from body; flag focus that cannot leave an element.

        Identity is exact, not heuristic: an in-page WeakMap hands every
        distinct focused element a stable integer id, so two different
        elements can never collide. (The first version of this probe
        keyed on an outerHTML prefix; dogfooding it against the tracker
        app produced false positives on nav links that share one long
        class string. Exact identity removes that whole failure class.)

        One high-precision review-lead shape is detected: the same
        observable element resists ``stuck_threshold`` exit attempts in
        both directions. Ordinary page wrapping and bounded composite-widget
        cycles are not treated as failures.
        """
        # Move focus to a deterministic starting point. Without this,
        # the walk starts wherever the page's autofocus landed, which
        # makes test results non-deterministic.
        # Some pages reject focus on body (e.g. designMode). The probe
        # still works, Playwright's keyboard.press routes to whatever
        # element is currently focused. Suppression is deliberate.
        with contextlib.suppress(Exception):
            await page.evaluate("() => { try { document.body.focus(); } catch (e) {} }")

        # Walk up to `max_focusable * 2 + 4` Tab presses; enough
        # headroom even for chrome that injects pseudo-focusable
        # elements (scrollbars, etc.).
        return await self._walk(page, self.max_focusable * 2 + 4)

    async def _walk(
        self, page: Page, max_tabs: int, *, after_click: bool = False
    ) -> list[KeyboardTrap]:
        """Press Tab up to ``max_tabs`` times from where focus is now."""
        last_id: int | None = None
        stuck_count = 0
        for _ in range(max_tabs):
            try:
                await press_key(page, "Tab")
            except Exception as exc:
                self._log_failure("tab_press", exc, page=page)
                break
            sig = await self._active_element_signature(page)
            if sig is None:
                # The page detached / navigated away. Stop cleanly.
                break
            if after_click and not await page.evaluate(_FOCUS_IS_REVEALED_JS):
                break
            el_id = int(sig["el_id"])

            # Body focus (id 0) means "no element is trapped", either
            # the page has no focusable controls or Tab wrapped through
            # the document. Reset all trap state.
            if el_id == 0:
                stuck_count = 0
                last_id = None
                continue

            # The parent document reports an iframe/object/embed (and a
            # closed-shadow custom element) as the active element while focus
            # may be moving normally inside it. We cannot observe that internal
            # movement, so repeated outer identity is not trap evidence.
            if sig.get("opaque") == "true":
                stuck_count = 0
                last_id = None
                continue

            # Shape 1: stuck on one element across consecutive presses.
            if last_id is not None and el_id == last_id:
                stuck_count += 1
                if stuck_count >= self.stuck_threshold:
                    reverse_blocked = await self._confirm_reverse_exit_blocked(page, el_id)
                    if reverse_blocked and after_click and await self._way_out(page, el_id):
                        return []
                    if reverse_blocked:
                        attempts = self.stuck_threshold
                        return [
                            KeyboardTrap(
                                rule_id=RULE_STUCK,
                                impact="critical",
                                target_selector=str(sig.get("selector", "(unknown)")),
                                failure_summary=(
                                    "Measured focus exit behavior: focus remained on this "
                                    f"same element after {attempts} Tab attempts and "
                                    f"{attempts} Shift+Tab attempts ({attempts * 2} failed "
                                    "exit attempts total). Axcess does not count ordinary "
                                    "focus wrapping, two-control cycles, modal containment, "
                                    "or opaque iframe focus as a trap. Confirm manually that "
                                    "the component has no documented keyboard exit command "
                                    "before recording a WCAG 2.1.2 failure."
                                    + (" Escape did not free it either." if after_click else "")
                                ),
                                html_snippet=str(sig.get("html", ""))[:_SNIPPET_CHARS],
                            )
                        ]
                    # Shift+Tab moved away, so this is demonstrably escapable.
                    # Continue from the new focus position without carrying the
                    # forward-only observation into another candidate.
                    stuck_count = 0
                    last_id = None
                    continue
            else:
                stuck_count = 0
            last_id = el_id

        return []

    async def _way_out(self, page: Page, candidate_id: int) -> bool:
        """Whether the element that holds focus is a control that can be pressed,
        or lets go of it for Escape, or for Tab after Escape."""
        if await page.evaluate(_FOCUS_IS_PRESSABLE_JS):
            return True
        for key in ("Escape", "Tab"):
            await press_key(page, key)
            until = time.monotonic() + _LET_GO_S
            while True:
                sig = await self._active_element_signature(page)
                if sig is None or int(sig["el_id"]) != candidate_id:
                    return True
                if not await page.evaluate(_FOCUS_SHOWS_JS):
                    return True
                if time.monotonic() > until:
                    break
                await page.wait_for_timeout(100)
        return False

    async def _confirm_reverse_exit_blocked(self, page: Page, candidate_id: int) -> bool:
        """Require the same focus identity after repeated reverse exits.

        This second direction is the precision gate. If Shift+Tab moves focus
        anywhere else, the component is keyboard-escapable and cannot support
        an automated SC 2.1.2 review lead from this observation.
        """
        for _ in range(self.stuck_threshold):
            try:
                await press_key(page, "Shift+Tab")
            except Exception as exc:
                self._log_failure("reverse_tab_press", exc, page=page)
                return False
            sig = await self._active_element_signature(page)
            if sig is None or sig.get("opaque") == "true":
                return False
            if int(sig["el_id"]) != candidate_id:
                return False
        return True

    # -----------------------------------------------------------------
    # Legacy observations, intentionally excluded from run().
    # -----------------------------------------------------------------

    # These helpers remain temporarily for direct downstream callers. Escape
    # behavior and missing iframe titles are useful manual-review signals, but
    # neither proves a keyboard trap. Axcess therefore does not persist their
    # output as SC 2.1.2 findings.

    async def _probe_modal_escape(self, page: Page) -> list[KeyboardTrap]:
        """For each open dialog, focus inside and press Esc, verify exit."""
        try:
            modals = await page.evaluate(
                # Arrow functions don't have `arguments`, so we
                # destructure the argument explicitly. Playwright
                # passes the second arg of `page.evaluate` as the
                # first (and only) argument to this function.
                """
                (maxModals) => {
                  const out = [];
                  const sel = (
                    'dialog[open], ' +
                    '[role="dialog"][aria-modal="true"], ' +
                    '[aria-modal="true"][role="alertdialog"]'
                  );
                  const list = document.querySelectorAll(sel);
                  for (let i = 0; i < list.length; i++) {
                    const el = list[i];
                    const inside = el.querySelectorAll(
                      'a[href], button, input, select, textarea, [tabindex]:not([tabindex="-1"])'
                    );
                    if (!inside.length) continue;
                    // Stamp a marker so we can find this element again
                    // post-Escape without keeping a JS handle alive.
                    const mark = 'kbprobe-modal-' + i;
                    el.setAttribute('data-kbprobe-mark', mark);
                    out.push({ mark: mark, snippet: el.outerHTML.slice(0, 240) });
                    if (out.length >= maxModals) break;
                  }
                  return out;
                }
                """,
                self.max_modals,
            )
        except Exception as exc:
            self._log_failure("modal_enumerate", exc, page=page)
            return []

        if not modals:
            return []

        findings: list[KeyboardTrap] = []
        for modal in modals:
            mark: str = modal["mark"]
            snippet: str = modal.get("snippet", "")
            try:
                # Move focus into the modal's first focusable element.
                # Playwright's locator API is the safe path, query
                # selectors via the live frame.
                focused = await page.evaluate(
                    f"""
                    () => {{
                      const el = document.querySelector('[data-kbprobe-mark="{mark}"]');
                      if (!el) return false;
                      const first = el.querySelector(
                        'a[href], button, input, select, textarea, [tabindex]:not([tabindex="-1"])'
                      );
                      if (!first) return false;
                      first.focus();
                      return document.activeElement === first;
                    }}
                    """
                )
                if not focused:
                    # Couldn't put focus inside; can't probe Escape
                    # reliably. Skip, not the same as a known trap.
                    continue

                await page.keyboard.press("Escape")

                # After Escape, where is focus? Walk up the DOM from
                # activeElement; if the marked modal is an ancestor,
                # focus is still trapped inside.
                still_inside = await page.evaluate(
                    f"""
                    () => {{
                      const ae = document.activeElement;
                      if (!ae) return false;
                      let cur = ae;
                      while (cur) {{
                        if (cur.getAttribute &&
                            cur.getAttribute('data-kbprobe-mark') === '{mark}') {{
                          return true;
                        }}
                        cur = cur.parentElement;
                      }}
                      return false;
                    }}
                    """
                )
                if still_inside:
                    findings.append(
                        KeyboardTrap(
                            rule_id=RULE_NO_ESCAPE,
                            impact="critical",
                            target_selector=f"[data-kbprobe-mark='{mark}']",
                            failure_summary=(
                                "Focus did not leave this modal after pressing Escape. "
                                "Modals must release focus on Escape so keyboard users can exit."
                            ),
                            html_snippet=snippet[:_SNIPPET_CHARS],
                        )
                    )
            except Exception as exc:
                self._log_failure("modal_escape_check", exc, page=page)
                continue

        # Clean up our markers so we don't leak DOM artifacts into the
        # caller's HTML hash / saved HTML. Suppression is deliberate;
        # marker cleanup is best-effort, never blocking.
        with contextlib.suppress(Exception):
            await page.evaluate(
                """
                () => {
                  document.querySelectorAll('[data-kbprobe-mark]').forEach(el => {
                    el.removeAttribute('data-kbprobe-mark');
                  });
                }
                """
            )

        return findings

    # -----------------------------------------------------------------
    # Check 3, Iframe heuristic.
    # -----------------------------------------------------------------

    async def _probe_iframe_sanity(self, page: Page) -> list[KeyboardTrap]:
        """Flag iframes that are likely to trap focus (missing title + no tabindex)."""
        try:
            raw = await page.evaluate(
                """
                () => {
                  const out = [];
                  const list = document.querySelectorAll('iframe');
                  for (let i = 0; i < list.length && out.length < 8; i++) {
                    const f = list[i];
                    const title = (f.getAttribute('title') || '').trim();
                    const ti = f.getAttribute('tabindex');
                    const hasContent = !!(f.src || f.srcdoc);
                    // Only an iframe a keyboard user can actually Tab INTO can
                    // trap focus. Tracking / ad / pixel iframes are
                    // display:none, 0x0, hidden, or aria-hidden, never in the
                    // tab order, so flagging them as keyboard traps is a false
                    // positive (and they're on nearly every real page). Gate on
                    // real visibility.
                    // clientWidth/Height are the content-box size: 0 for a
                    // display:none or width=0/height=0 iframe (getBoundingClientRect
                    // would report ~4px for the latter because of the default 2px
                    // frame border, which let tracking pixels slip through).
                    const cs = getComputedStyle(f);
                    const reachable = (
                      cs.display !== 'none' &&
                      cs.visibility !== 'hidden' &&
                      !f.hasAttribute('hidden') &&
                      f.getAttribute('aria-hidden') !== 'true' &&
                      f.clientWidth > 2 && f.clientHeight > 2
                    );
                    // Heuristic: a visible, Tab-reachable iframe (tabindex !==
                    // '-1') with content and no title is the canonical "user
                    // gets stuck in the embedded doc" shape.
                    if (hasContent && reachable && title === '' && ti !== '-1') {
                      out.push({
                        selector: 'iframe' + (f.id ? '#' + f.id : ''),
                        snippet: f.outerHTML.slice(0, 240),
                      });
                    }
                  }
                  return out;
                }
                """
            )
        except Exception as exc:
            self._log_failure("iframe_scan", exc, page=page)
            return []

        return [
            KeyboardTrap(
                rule_id=RULE_IFRAME,
                # Heuristic, not a confirmed trap; impact serious rather
                # than critical so it doesn't outrank the confirmed cases.
                impact="serious",
                target_selector=item.get("selector", "iframe"),
                failure_summary=(
                    "Iframe is reachable by Tab but has no title. Keyboard users can land "
                    "inside but cannot tell what they entered, and if the embedded document "
                    'traps focus, they cannot escape. Add title="..." and ensure the '
                    "embedded document is itself keyboard-accessible."
                ),
                html_snippet=item.get("snippet", "")[:_SNIPPET_CHARS],
            )
            for item in (raw or [])
        ]

    # -----------------------------------------------------------------
    # Helpers.
    # -----------------------------------------------------------------

    async def _active_element_signature(self, page: Page) -> dict[str, str] | None:
        """Return an exact identity record for document.activeElement.

        Identity comes from an in-page WeakMap that hands every distinct
        focused element a stable integer id for the lifetime of the
        page. Two different elements can never share an id, no matter
        how similar their markup is. (The first version keyed on an
        outerHTML prefix and false-positived on nav links that share a
        long class string; dogfooding caught it.)

        Returns ``None`` if the page has detached (navigation away,
        crash). Returns a dict with:

          * ``el_id``: "0" for body or no focus, otherwise a stable
            positive integer unique to this element.
          * ``selector``: best-effort CSS selector for reporting.
          * ``html``: outerHTML prefix for the finding's snippet.
        """
        try:
            raw: object = await page.evaluate(
                """
                () => {
                  // Descend through (open) shadow roots to the innermost
                  // focused element. Without this, a web component's HOST
                  // shows up as document.activeElement for every Tab press
                  // while focus actually moves through its internal
                  // controls, which the tab-walk misreads as focus being
                  // "stuck" on the host (a false trap). Closed shadow roots
                  // expose no activeElement, so those stay opaque.
                  let ae = document.activeElement;
                  while (ae && ae.shadowRoot && ae.shadowRoot.activeElement) {
                    ae = ae.shadowRoot.activeElement;
                  }
                  if (!ae || ae === document.body) {
                    return { el_id: 0, selector: 'body', html: '', opaque: false };
                  }
                  if (!window.__kbprobe_ids) {
                    window.__kbprobe_ids = { map: new WeakMap(), next: 1 };
                  }
                  const reg = window.__kbprobe_ids;
                  if (!reg.map.has(ae)) {
                    reg.map.set(ae, reg.next);
                    reg.next += 1;
                  }
                  const tag = ae.tagName.toLowerCase();
                  // Focus movement inside these boundaries is not observable
                  // from the parent document. Repeated host identity must not
                  // be mistaken for repeated focus on the same inner control.
                  const opaque = (
                    ['iframe', 'object', 'embed'].includes(tag) ||
                    (tag.includes('-') && !ae.shadowRoot)
                  );
                  const id = ae.id ? '#' + ae.id : '';
                  // Try to build something selector-ish for reporting.
                  let sel = tag + id;
                  if (!id && ae.className && typeof ae.className === 'string') {
                    const cls = ae.className.trim().split(/\\s+/).slice(0, 2).join('.');
                    if (cls) sel = tag + '.' + cls;
                  }
                  const html = (ae.outerHTML || '').slice(0, 240);
                  return {
                    el_id: reg.map.get(ae), selector: sel, html: html, opaque: opaque
                  };
                }
                """
            )
        except Exception as exc:
            self._log_failure("active_element", exc, page=page, debug=True)
            return None
        # `page.evaluate` is typed as Any in Playwright's stubs; we
        # know our JS returns either a 3-key object or undefined.
        # Narrow it through a runtime shape check so the function's
        # declared return type is sound.
        if isinstance(raw, dict) and "el_id" in raw:
            return {
                "el_id": str(raw.get("el_id", 0)),
                "selector": str(raw.get("selector", "(unknown)")),
                "html": str(raw.get("html", "")),
                "opaque": "true" if bool(raw.get("opaque", False)) else "false",
            }
        return None

    def _log_failure(
        self, check: str, exc: Exception, *, page: Any = None, debug: bool = False
    ) -> None:
        """Log, as ``check.not_run``, which step of the check failed and why.

        A sign-in scan's line carries no address and only the error's type.
        """
        protected = self.suppress_diagnostics
        check_log.not_run(
            "keyboard",
            scope="page",
            part=check,
            url=None if protected else check_log.url_of(page),
            protected=protected,
            debug=debug,
            reason=check_log.failure(
                f"The keyboard trap check's {check.replace('_', ' ')} step",
                exc,
                protected=protected,
            ),
        )
