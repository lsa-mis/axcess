"""Click controls on a rendered page and re-run axe on what appears.

Most of a modern page does not exist when ``load`` fires. Menus are closed,
dialogs unopened, tabs unswitched, "add another row" rows unadded. A
load-time axe pass cannot see any of it, so the defects in those states are
invisible to every other pipeline here.

This probe operates the page's controls one at a time and re-runs axe
whenever a click actually changed the DOM, in the page and in every frame
embedded in it. It is deliberately conservative:
it never clicks anything whose accessible name matches a destructive word,
it queues navigation for the crawler, and it is bounded on four
independent axes (total clicks, repeats of one structural shape, recursion
depth and elapsed time) so a calendar with 365 day cells cannot turn one page into an
afternoon.

**Only new markup is reported.** The caller passes the load-state
violations as ``baseline``; every hash seen is remembered as exploration
proceeds. A violation on the site header is found once, at load, and never
again, not once per click, and not once per revealed state. That filtering
happens here rather than being left to the database's unique constraint so
the crawl does not pay for hundreds of redundant upserts per page.
"""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import re
import time
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from audit import check_log
from audit.analyzer.alfa import AlfaError
from audit.analyzer.alfa_states import AlfaPageChecks, AlfaStateCheck
from audit.analyzer.axe import AxeAnalyzer, AxeError, AxeViolation, Level
from audit.analyzer.element_path import ELEMENT_PATH_JS
from audit.analyzer.interaction.base import (
    InteractionResult,
    RevealedLink,
    RevealedViolation,
    StateCapture,
)
from audit.analyzer.interaction.safety import (
    RefusedRequest,
    Sends,
    address_of_new_tab,
    exploration_guard,
    safe_url,
)
from audit.crawler.url_policy import registrable_domain
from audit.logging import get_logger
from audit.wcag_version import LEGACY_WCAG_VERSION, WcagVersion

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from playwright.async_api import Frame, Locator, Page

    from audit.analyzer.alfa_worker import AlfaWorker
    from audit.analyzer.state_checks import StateChecks
    from audit.crawler.style_snapshot import StyleSnapshot

    #: Takes an element screenshot for a CSS selector, or returns None. Supplied
    #: per call rather than held on the probe: the probe is shared by every
    #: crawl worker, and it must not learn how the crawler makes a PNG.
    ShotFn = Callable[[Page, str], Awaitable[bytes | None]]
    StylesFn = Callable[[Page], Awaitable[StyleSnapshot | None]]

log = get_logger(__name__)

# Never operate a control whose accessible name contains one of these. The
# probe runs against real sites, sometimes authenticated ones: clicking
# "Delete account" because it happened to be a <button> is not an acceptable
# failure mode. Matched case-insensitively as a substring, so "Sign out of
# all devices" is caught by "sign out".
DEFAULT_BLOCKED_LABELS: tuple[str, ...] = (
    "sign out",
    "signout",
    "log out",
    "logout",
    "delete",
    "remove",
    "unsubscribe",
    "deactivate",
    "close account",
    "cancel subscription",
    "subscribe",
    "subscription",
    "purchase",
    "buy now",
    "checkout",
    "check out",
    "pay",
    "buy",
    "add to cart",
    "book now",
    "reserve now",
    "place bid",
    "redeem",
    "enroll",
    "register",
    "sign up",
    "signup",
    "create account",
    "authorize",
    "revoke",
    "disconnect",
    "install",
    "accept invitation",
    "agree",
    "pay now",
    "payment",
    "place order",
    "donate",
    "transfer",
    "withdraw",
    "upload",
    "download",
    "submit",
    "save",
    "send",
    "publish",
    "invite",
    "reset password",
    "change password",
    "confirm",
    "approve",
    "accept all",
    "grant access",
    "connect account",
    "start trial",
    "upgrade",
    # Marking messages or tasks changes the account, not just the page. A
    # signed-in scan pressed a notifications menu's "Mark all as read" on 98
    # of 100 pages before these were added. Phrases, not the bare word: "mark"
    # alone would also refuse "Markdown" and "Market". "archive" is left out
    # on purpose: these words also stop click-through from queueing a link
    # whose address holds them, and "/blog/archive" is an ordinary page.
    "mark all",
    "mark as",
    "mark read",
    "mark unread",
    "mark complete",
    "mark done",
    "bookmark",
)

# Native and explicitly semantic controls, including controls implemented as
# placeholder anchors. Real links remain the crawler's responsibility. A link
# whose address is only a script ("javascript:void(0)") is not one: the crawler
# drops it, so nobody pressed it. A real course site lists each class that way
# in its menu, and a scan from its To Do page never reached one (2026-12-23).
_CANDIDATE_SELECTOR = (
    'button, input[type="button"], input[type="checkbox"], input[type="radio"], '
    '[role="button"], [role="tab"], [role="menuitem"], [role="menuitemcheckbox"], '
    '[role="menuitemradio"], [role="treeitem"], [role="option"], '
    '[role="switch"], [role="checkbox"], [role="radio"], '
    "details > summary, [aria-expanded], [aria-haspopup], [onclick], [tabindex], "
    'a[href^="javascript:" i]'
)

# Every link in a revealed state: its resolved address and an approximate
# accessible name (aria-labelledby, aria-label, text, image alt, title), the
# order the link-purpose check's reader uses (semantic/extractor.py).
# Bounded to 1000 links and 2048-character addresses, as before.
_LINKS_JS = r"""
nodes => nodes.slice(0, 1000).filter(n => n.href.length <= 2048).map(n => {
  const squash = s => (s || '').replace(/\s+/g, ' ').trim();
  const byId = (n.getAttribute('aria-labelledby') || '').split(/\s+/)
    .map(id => id && document.getElementById(id)).filter(Boolean)
    .map(el => squash(el.textContent)).filter(Boolean).join(' ');
  const img = n.querySelector('img[alt]');
  const name = byId || squash(n.getAttribute('aria-label')) || squash(n.innerText)
    || squash(img && img.getAttribute('alt')) || squash(n.getAttribute('title'));
  return [n.href, name.slice(0, 300)];
})
"""

# Two helpers shared by the control list (_DESCRIBE_JS) and the diagnosis of a
# control that could not be found again (_DIAGNOSE_JS), so the diagnosis
# reports exactly the rule the list applied. ``unusable`` is why a control
# cannot be used right now, or '' when it can: no size, not visible, inside
# content the page hid (inert, or aria-hidden as a modal dialog library sets
# on everything behind the dialog), or disabled. ``labelOf`` is its name.
_CONTROL_HELPERS_JS = r"""
  const unusable = (el) => {
    if (!el.getClientRects().length) return 'no_size';
    if (getComputedStyle(el).visibility !== 'visible') return 'not_visible';
    if (el.closest('[inert]')) return 'inert';
    if (el.closest('[aria-hidden="true"]')) return 'aria_hidden';
    if (el.matches(':disabled') || el.getAttribute('aria-disabled') === 'true') {
      return 'disabled';
    }
    return '';
  };
  const labelOf = (el) => {
    const labelled = (el.getAttribute('aria-labelledby') || '').split(/\s+/)
      .map(id => document.getElementById(id)?.textContent || '').join(' ').trim();
    return (labelled || el.getAttribute('aria-label') ||
        Array.from(el.labels || []).map(l => l.textContent).join(' ') ||
        el.textContent || el.getAttribute('value') || el.getAttribute('title') || '')
      .replace(/\s+/g, ' ').trim();
  };
"""

# Keep identity separate from the repeat-sampling shape. A broad selector such
# as button.card must never be passed to .first(): that re-clicks card one
# while claiming to have tested every card. Paths also distinguish equal names.
_DESCRIBE_JS = (
    r"""
(el) => {
"""
    + ELEMENT_PATH_JS
    + _CONTROL_HELPERS_JS
    + r"""
  const style = getComputedStyle(el);
  if (unusable(el)) return null;
  const anchor = el.closest('a');
  const address = (anchor?.getAttribute('href') || '').trim();
  if (anchor && (anchor.hasAttribute('download') ||
      !(['', '#'].includes(address) || /^javascript:/i.test(address)))) return null;
  const tag = el.tagName.toLowerCase();
  const role = el.getAttribute('role') || '';
  // Focusable widget containers and focus targets are not themselves
  // actions. Custom menu entries often have tabindex but no valid ARIA
  // role (precisely one of the defects the auditor must still reach).
  if (['listbox', 'menu', 'menubar', 'tablist', 'tree', 'grid'].includes(role)) return null;
  if (el.hasAttribute('tabindex') && !el.matches(
      'button, input[type="button"], input[type="checkbox"], input[type="radio"], ' +
      '[role="button"], [role="tab"], [role="menuitem"], [role="menuitemcheckbox"], ' +
      '[role="menuitemradio"], [role="treeitem"], [role="option"], [role="switch"], ' +
      '[role="checkbox"], [role="radio"], summary, [aria-expanded], [aria-haspopup], ' +
      '[onclick], a[href^="javascript:" i]'
  )) {
    if (['input', 'textarea', 'select'].includes(tag) || el.isContentEditable) return null;
    if (style.cursor !== 'pointer' && !el.parentElement?.closest(
        '[role="listbox"], [role="menu"], [role="menubar"], [role="tree"]')) return null;
  }
  if (tag === 'select' || ['file', 'submit', 'reset', 'password', 'hidden'].includes(el.type)) {
    // A plain button outside a form has type=submit but cannot submit anything.
    if (!(tag === 'button' && !el.form && el.type === 'submit')) return null;
  }
  const label = labelOf(el);
  const classes = typeof el.className === 'string' ?
    el.className.trim().split(/\s+/).filter(Boolean).slice(0, 2) : [];
  return {
    // From the top of the page: it is looked up again after clicks.
    selector: elementPath(el, false), tag, label: label.slice(0, 300),
    // Every name a person could know it by: a picture's "Submit", or a visible
    // "Submit" under another aria-label. A long text is a card's, not a name.
    safetyLabel: [label, el.getAttribute('title'), el.getAttribute('name'),
      el.id, el.getAttribute('formaction'), el.getAttribute('aria-label'),
      (el.innerText || '').trim().length <= 80 ? el.innerText : '',
      // Words a stylesheet adds; an icon's address is not one.
      ...['::before', '::after'].map(part => getComputedStyle(el, part).content)
        .filter(added => added.startsWith('"')),
      ...Array.from(el.querySelectorAll('img[alt], [aria-label]'))
        .map(part => part.getAttribute('alt') || part.getAttribute('aria-label')),
      label,
    ].filter(Boolean).join(' ').replace(/\s+/g, ' ').slice(0, 4000),
    shape: tag + (el.id ? '#' + el.id : '.' + classes.join('.')),
    isGlobal: !!el.closest('header, nav, footer, [role="banner"], [role="navigation"]'),
    fresh: !el.__axcessSeen,
  };
}
"""
)
_COLLECT_JS = (
    "(sel) => Array.from(document.querySelectorAll(sel)).slice(0, 2000).map("
    + _DESCRIBE_JS
    + ").filter(Boolean)"
)
_MARK_JS = (
    "(sel) => { for (const el of document.querySelectorAll(sel)) { if (("
    + _DESCRIBE_JS
    + ")(el)) el.__axcessSeen = true; } }"
)
_RESET_MARKS_JS = (
    "(sel) => { for (const el of document.querySelectorAll(sel)) delete el.__axcessSeen; }"
)

# Why a control seen earlier cannot be found again, for the log only. It
# looks at every element, the ones the control list skips included, both at
# the control's locator and anywhere with its name: "gone" when there is no
# such element, else the first one's state, which is ``unusable``'s reason,
# "other_name" when the locator now holds an element with another name, or
# "usable". ``hidden_by`` is the element that hides it (inert or
# aria-hidden), as tag#id or tag.class. ``usable_controls`` counts the
# elements of the control kinds that are usable right now: near zero means
# the page is still drawing or was replaced, not that one control went.
_DIAGNOSE_JS = (
    r"""
([selector, label, candidates]) => {
"""
    + _CONTROL_HELPERS_JS
    + r"""
  const named = (el) => labelOf(el).slice(0, 300) === label;
  const stateOf = (el) => unusable(el) || (named(el) ? 'usable' : 'other_name');
  const shapeOf = (el) => el.tagName.toLowerCase() + (el.id ? '#' + el.id :
    '.' + Array.from(el.classList).slice(0, 2).join('.'));
  let atLocator = [];
  try { atLocator = Array.from(document.querySelectorAll(selector)); } catch (e) {}
  const all = Array.from(document.querySelectorAll(candidates));
  const sameName = all.filter(named);
  const first = atLocator[0] || sameName[0];
  const hider = first && first.closest('[inert], [aria-hidden="true"]');
  return {
    at_locator: atLocator.length,
    at_locator_state: atLocator.length ? stateOf(atLocator[0]) : 'gone',
    same_name: sameName.length,
    same_name_state: sameName.length ? stateOf(sameName[0]) : 'gone',
    hidden_by: hider ? shapeOf(hider) : '',
    usable_controls: all.filter(el => !unusable(el)).length,
  };
}
"""
)

# A modal covers the page. Until it is closed, a click aimed at anything
# underneath lands on the overlay instead, so a sweep that keeps going past
# an open modal reports controls it never actually operated.
#
# Modality is read from the two declarations that define it: aria-modal, and
# a native <dialog> opened with showModal(). A role="dialog" without either
# is NOT modal, it sits in the page like any other panel and blocks nothing,
# so halting on one would throw away the rest of a page for no reason. (A
# dialog that behaves modally without declaring it is its own defect, and one
# this check will not see.) Identity is a JS expando rather than an
# attribute: attributes serialize into the stored HTML and change its hash.
_OPEN_DIALOGS_JS = (
    r"""
() => {
"""
    + ELEMENT_PATH_JS
    + r"""
  const out = [];
  const nodes = document.querySelectorAll(
    'dialog[open], [role="dialog"], [role="alertdialog"], [aria-modal="true"]');
  for (const el of nodes) {
    const style = getComputedStyle(el);
    if (!el.getClientRects().length || style.visibility === 'hidden' ||
        style.display === 'none' || el.closest('[inert]')) continue;
    let modal = el.getAttribute('aria-modal') === 'true';
    if (!modal && el.tagName === 'DIALOG') {
      try { modal = el.matches(':modal'); } catch (e) { modal = false; }
    }
    if (!modal) continue;
    if (!el.__axcessDialog) {
      el.__axcessDialog = 'dlg' + Math.random().toString(36).slice(2, 10);
    }
    out.push({
      id: el.__axcessDialog,
      selector: elementPath(el, false),
      label: (el.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim().slice(0, 120),
      snippet: el.outerHTML.slice(0, 400),
    });
  }
  return out;
}
"""
)

# How long a page just loaded may take to show the first control of a path
# (``open_again``).
_FIRST_CONTROL_S = 3.0

# How long a dialog may take to go after Escape or its close control.
_DIALOG_CLOSE_MS = 3000
# Time for a page a press opened in the same tab to finish drawing.
_VIEW_SETTLE_MS = 2000

# Only unambiguously dismissive names. "OK", "Done" and "Continue" are left
# out on purpose: on a confirmation dialog those are the button that performs
# the action, and pressing one to tidy up the DOM is exactly the consequential
# click the rest of this module exists to avoid.
# The three glyphs are the real close-button characters, not the letter x.
_CLOSE_WORDS = (
    "close",
    "cancel",
    "dismiss",
    "no thanks",
    "not now",
    "go back",
    "×",  # noqa: RUF001 - MULTIPLICATION SIGN, the usual close glyph
    "✕",
    "✖",
)
_CLOSE_CONTROL_JS = (
    r"""
(args) => {
  const [id, words] = args;
  let dialog = null;
  for (const el of document.querySelectorAll('*')) {
    if (el.__axcessDialog === id) { dialog = el; break; }
  }
  if (!dialog) return null;
  const describe = """
    + _DESCRIBE_JS
    + r""";
  for (const el of dialog.querySelectorAll('button, [role="button"], [aria-label], a')) {
    const info = describe(el);
    if (!info) continue;
    const name = (info.label || el.getAttribute('aria-label') || '')
      .replace(/\s+/g, ' ').trim().toLowerCase();
    if (!name || name.length > 40) continue;
    if (!words.some(word => name === word || name.includes(word))) continue;
    return info;
  }
  return null;
}
"""
)

# Refused in an embedded frame only, as whole words. A frame can be another
# company's widget (a video player, a social feed) that knows the person the
# browser is signed in as, so "Like" or "Follow" there would act as them.
# Whole words, because on the page itself "Looks like" or "Follow these
# steps" are ordinary text. "Subscribe" is already refused everywhere.
_FRAME_BLOCKED_WORDS = re.compile(r"\b(like|unlike|follow|unfollow)\b")

# Refused as well when presses may send anything, as whole words: then these
# act on the account instead of only opening something. Each was met on one
# real course site (2026-12-23): "Check my work" and "Hint" in a homework,
# "Yes, renew access", "Start Your Free Trial", "Open chat", and a Language
# menu that left the account, and the rest of the report, in Spanish.
#
# Then the other names of handing work in, and of sending, saving, deleting and
# paying in Spanish, French and German: with sending allowed, only the name
# keeps a homework from being handed in.
_SEND_BLOCKED_WORDS = re.compile(
    r"\b(check( my)? (work|answers?)|new attempt|hint|hints|renew|free trial|chat|language|idioma"
    r"|(turn|hand)( it| this)? in|finish|end (test|exam|quiz|attempt|assignment)"
    r"|(leave|drop) (class|course)|unenrol|español|français"
    r"|enviar|entregar|guardar|eliminar|borrar|comprar|pagar"
    r"|soumettre|envoyer|rendre|enregistrer|supprimer|acheter|payer"
    r"|absenden|abschicken|abgeben|senden|speichern|löschen|kaufen|bezahlen)\b"
)
# Refused in every scan, as whole words: the other names of signing out, also in
# Spanish, French and German. ``blocked_labels`` has the usual two, as parts of
# words. A button that is called "Exit" and nothing else often leaves the
# account; "Exit ticket" is schoolwork. The name comes first and last in what is
# searched here (``safetyLabel``), with what else the button says in between.
_SIGN_OUT_WORDS = re.compile(
    r"(?<![a-z])(?:log|sign)(?:ing)? ?(?:(?:me|you|user) )?(?:out|off)(?![a-z])"
    r"|\b(end|close) (my |this )?session\b|\b(switch|change) (accounts?|users?)\b"
    r"|\bexit (to )?(the )?(app|application|portal|site|account|login|sign in)\b"
    r"|^(?P<leave>exit|quit|salir|quitter|beenden)(?:(?: .*)? (?P=leave))?$"
    r"|\b(cerrar( la)? sesi[oó]n|(se )?d[eé]connecter|d[eé]connexion|abmelden|ausloggen)\b"
)
# Characters that are in a name but not seen: "Sub\u00admit" reads "Submit".
_UNSEEN = re.compile("[\u00ad\u200b-\u200d\u2060\ufeff]")

DEFAULT_MAX_CLICKS = 100
DEFAULT_MAX_REPEATED = 20
DEFAULT_MAX_DEPTH = 5
DEFAULT_MAX_INERT_REPEATS = 3
# ...but only for a shape with at least this many members. Three duds out of
# four controls is not evidence the fourth is a dud, and skipping it loses a
# real defect; three out of thirty-one is a date grid. Sampling is an
# inference about a population, so it needs a population to infer from.
DEFAULT_MIN_INERT_POPULATION = 8
# Element screenshots kept per page, and the bytes they may hold. Lower than
# the load-state pass's cap: these are taken mid-sweep, so they compete with
# exploration for the page's time budget rather than running after it.
DEFAULT_MAX_STATE_SHOTS = 25
_MAX_SHOT_TOTAL_BYTES = 12_000_000
_SHOT_TIMEOUT_S = 5.0
# A selector that names the whole document is not evidence of anything.
_UNUSABLE_SELECTORS = frozenset({"", "body", "html", "(unknown)", "(none)"})
DEFAULT_TIMEOUT_S = 120.0
# With presses that may send, a page's sweep goes on through what they open
# (``_explore_view``): a class page with two homeworks took 73 clicks and 240
# seconds before their graph tools were pressed too (2026-12-23). So the
# clicks, time and kept states of one page are this many times larger.
SENDS_LIMITS = 5

# Bounds on capturing revealed-state markup. The probe is shared by every
# crawl worker and captures are held until the page is persisted, so these cap
# memory, not just the database.
#
# ``_CAPTURE_TIMEOUT_S`` is small on purpose: a capture is a nice-to-have for
# the inspector, while the exploration it would steal time from is the point of
# the pass. ``_MAX_CAPTURE_BYTES`` mirrors ``_MAX_STORED_HTML_BYTES`` in the
# orchestrator, since a document too large to store is not worth carrying.
DEFAULT_MAX_STATE_CAPTURES = 25
_MAX_CAPTURE_BYTES = 2_000_000
_MAX_CAPTURE_TOTAL_BYTES = 8_000_000
# Tentative captures: states axe found nothing new in, kept in case Alfa's
# background check of the same state does. Alfa's results arrive after the
# state is closed, so the markup has to be taken while it is open, before
# anyone knows whether it is needed. The orchestrator keeps only the ones an
# Alfa occurrence points to and drops the rest. Their own count and byte
# budget, so they can never crowd out a state axe needs.
DEFAULT_MAX_TENTATIVE_CAPTURES = 25
_MAX_TENTATIVE_TOTAL_BYTES = 8_000_000
_CAPTURE_TIMEOUT_S = 3.0
# Reading a state's CSS. Usually quick: a site's cross-origin sheets were
# already fetched for the page as it loaded and are cached for the scan.
_STYLES_TIMEOUT_S = 5.0

# Length of the serialized document, asked for before the bytes themselves so
# an enormous DOM is refused without ever crossing the CDP boundary.
_DOM_LENGTH_JS = "() => document.documentElement.outerHTML.length"

# Cheap 32-bit rolling hash of the rendered body. Only ever compared against
# another hash taken the same way moments earlier on the same page, so
# collision resistance is irrelevant and speed is not.
_DOM_HASH_JS = """
() => {
  const s = document.body ? document.body.innerHTML : '';
  let h = 0;
  for (let i = 0; i < s.length; i++) h = ((h << 5) - h + s.charCodeAt(i)) | 0;
  return h;
}
"""

_DIGITS = re.compile(r"\d+")


_UNNAMED_NOUN = {"a": "link", "button": "button", "input": "control", "summary": "summary"}


def _control_label(control: dict[str, Any]) -> str:
    """What "After clicking ..." names: the control's accessible name.

    A control with no name used to read as its bare tag, ``<button>``, so
    every unnamed icon button on a page said "After clicking “<button>”"
    and nobody could tell which one to click to reproduce the issue. It now
    reads "button with no name (button.menu-toggle)": the plain words first
    and the element locator (CSS selector) after, in parentheses, as
    docs/plain-language.md asks. The locator is the control's id or first
    two classes (``shape``), the same one repeat sampling groups by.
    """
    if control.get("label"):
        return str(control["label"])
    tag = str(control.get("tag") or "element")
    noun = _UNNAMED_NOUN.get(tag, "element")
    shape = str(control.get("shape") or tag).rstrip(".")
    if shape == tag:
        return f"{noun} with no name (<{tag}>)"
    return f"{noun} with no name ({shape})"


def _diagnosed_state(found: dict[str, Any]) -> str:
    """One word for a ``_DIAGNOSE_JS`` result: the element at the locator if
    there is exactly one, else the only one with the name, else "gone" or
    "several"."""
    if found["at_locator"] == 1:
        return str(found["at_locator_state"])
    if found["same_name"] == 1:
        return str(found["same_name_state"])
    if not found["at_locator"] and not found["same_name"]:
        return "gone"
    return "several"


def _shape_of(control: dict[str, Any], pinned: str) -> str:
    """Group key for repeat sampling: one calendar is one shape."""
    signature = _signature(control.get("shape", control["selector"]))
    scope = "GLOBAL" if control["isGlobal"] else pinned
    if control.get("frame"):
        scope += "#" + control["frame"]
    return f"{scope}|{signature}"


def _signature(selector: str) -> str:
    """Collapse digits so structurally identical controls share one shape.

    ``day-cell-1`` … ``day-cell-365`` all become ``day-cell-#``, which is what
    lets the repeat cap treat a whole calendar as one group instead of 365
    separate controls that each look novel.
    """
    return _DIGITS.sub("#", selector.lower())


@dataclass
class _Budget:
    """Caps shared across the whole interaction tree for one page load."""

    remaining: int
    signature_counts: dict[str, int] = field(default_factory=dict)
    seen_keys: set[str] = field(default_factory=set)
    seen_hashes: set[str] = field(default_factory=set)
    # Clicks that actually changed the DOM. Each one is a state of the page
    # that a load-time pass cannot reach, whether or not it contained a
    # defect, which makes it the honest measure of what interaction added
    # to a scan's coverage.
    states_found: int = 0
    clicks_succeeded: int = 0
    # Distinct controls, keyed like ``seen_keys``. A blocked control can be
    # met in more than one sweep and a control can be clicked more than once
    # when a menu has to be reopened, so both are sets: counters here would
    # report more controls than the page has.
    operated_keys: set[str] = field(default_factory=set)
    blocked_keys: set[str] = field(default_factory=set)
    #: Dialogs a click opened, and the count that would not close again.
    dialogs_opened: int = 0
    dialogs_stuck: int = 0
    #: Set once a dialog refuses to close. Everything under it is
    #: unreachable, so the page's sweep stops rather than clicking an
    #: overlay and recording the result as coverage.
    halted: bool = False
    #: Reproduction detail for the first stuck dialog, bounded for storage.
    detail: str = ""
    limits: set[str] = field(default_factory=set)
    urls: set[str] = field(default_factory=set)
    #: What the safety guard stopped, in order, for the log only: each
    #: click's ``interaction.clicked`` line names what it tried to do.
    refused: list[RefusedRequest] = field(default_factory=list)
    # What presses may send, and what they sent; None when they may not.
    sends: Sends | None = None
    #: url -> the first link seen there after a click, with that click's
    #: control. Bounded like ``urls``.
    revealed_links: dict[str, RevealedLink] = field(default_factory=dict)
    # Every control this page exposed, including the ones a click revealed
    # and the ones that were then refused or capped. Keyed the same way as
    # ``seen_keys`` so a control found again in a later sweep is one control,
    # which is what makes "operated N of M" a ratio rather than two
    # unrelated numbers.
    discovered_keys: set[str] = field(default_factory=set)
    #: Markup of the states that held a new defect, keyed by state so a control
    #: reopened to reach its siblings does not store its state twice. First
    #: write wins, matching ``page_a11y_findings.revealed_by``: the pass that
    #: first observes a finding is the one whose state explains it.
    captures: dict[str, StateCapture] = field(default_factory=dict)
    #: Running total of compressed capture bytes held for this page.
    capture_bytes: int = 0
    #: States taken in case Alfa finds something new there (see
    #: ``DEFAULT_MAX_TENTATIVE_CAPTURES``), and their compressed bytes.
    tentative: dict[str, StateCapture] = field(default_factory=dict)
    tentative_bytes: int = 0
    #: ``target_hash`` -> element PNG, taken while the state is still open.
    screenshots: dict[str, bytes] = field(default_factory=dict)
    shot_bytes: int = 0
    #: Reads a state's CSS while it is open, or None when the scan does not
    #: save styles. Held here rather than on the probe: the probe is shared
    #: by every worker, and this belongs to one page's fetch.
    capture_styles: StylesFn | None = None
    #: This page's pending Alfa checks; each new state adds one. ``None``
    #: when the scan does not run Alfa in the crawler's tab.
    alfa_checks: AlfaPageChecks | None = None
    #: Run axe in each state. False when there is no axe, or when axe failed
    #: on the loaded page and there is no baseline to compare states with.
    use_axe: bool = True
    #: The page's other checks, or None when the scan runs none of them.
    state_checks: StateChecks | None = None
    #: Consecutive clicks per shape that changed nothing. A date grid answers
    #: every cell the same way, so once a few have done nothing the rest will
    #: too, and the page's remaining budget is better spent elsewhere. Reset
    #: when a member of the shape does change something, because then the shape
    #: is not inert and the run of duds was incidental.
    inert_counts: dict[str, int] = field(default_factory=dict)
    #: The frame being swept ("frame3"), or "" for the page itself. Frames are
    #: swept one after another, never at once, so one field is enough. It is
    #: put on every control found, so a button in one frame is never taken
    #: for the same button in another: Google Sites' embeds all have the
    #: address about:blank and the same markup.
    frame: str = ""
    #: Frames axe has read with the page, each with the address it showed.
    frames_checked: set[tuple[Frame, str]] = field(default_factory=set)
    #: Addresses of the pages gone through in this tab after a press opened
    #: them (``_explore_view``). Each once: "Next" and "Previous" would
    #: otherwise lead round in a circle.
    views: set[str] = field(default_factory=set)
    #: The controls that led to the view being gone through, by name.
    view_path: tuple[str, ...] = ()
    #: Seconds spent in each phase of the sweep, for the ``interaction.coverage``
    #: log line. Diagnostic only: never stored, never shown in a report. The
    #: phases do not nest, so they add up to at most the sweep's own time and
    #: the rest ("other") is the work between them.
    timing: dict[str, float] = field(default_factory=dict)


@contextlib.contextmanager
def _timed(budget: _Budget, phase: str) -> Iterator[None]:
    """Add the time spent inside the block to ``budget.timing[phase]``."""
    start = time.perf_counter()
    try:
        yield
    finally:
        budget.timing[phase] = budget.timing.get(phase, 0.0) + time.perf_counter() - start


def _timing_ms(budget: _Budget, total_s: float) -> dict[str, int]:
    """Phase times in whole milliseconds, plus ``other`` and ``total``."""
    phases = {name: round(seconds * 1000) for name, seconds in sorted(budget.timing.items())}
    phases["other"] = max(0, round(total_s * 1000) - sum(phases.values()))
    phases["total"] = round(total_s * 1000)
    return phases


@dataclass
class InteractionProbe:
    """Re-runs the rule checks against DOM states reached by operating controls.

    Construct one per crawl and reuse it across pages: it holds no per-page
    state, and the :class:`AxeAnalyzer` it wraps is the same instance the
    load-state pass uses, so axe is injected once per page either way.

    ``axe`` and ``alfa`` are the two rule check tools; either may be absent
    (the scan's choice), not both. Axe runs inline in each state. Alfa only
    takes a snapshot of the state, and checks it in the background
    (:meth:`AlfaWorker.submit`), so a state costs the tab about 0.1-0.6 s
    more, not the 1.5 s Alfa's rules take.
    """

    axe: AxeAnalyzer | None
    level: Level = "AA"
    # The WCAG version ``level`` is read against; the scan's own choice.
    version: WcagVersion = LEGACY_WCAG_VERSION
    # Total clicks per page load, across the whole recursion. The dominant
    # cost is one axe pass per state that actually changed, so this is
    # effectively a per-page time budget.
    max_clicks: int = DEFAULT_MAX_CLICKS
    # How many controls sharing one structural shape to sample.
    max_repeated: int = DEFAULT_MAX_REPEATED
    # How deep to follow "clicking this revealed more things to click".
    max_depth: int = DEFAULT_MAX_DEPTH
    timeout_s: float = DEFAULT_TIMEOUT_S
    # Time for a revealed state to settle (animations, async content).
    # Time for a revealed state to settle (animations, async content).
    #
    # Deliberately a fixed wait, and deliberately taken even after the DOM
    # has been seen to change. Two faster designs were tried and both
    # under-reported:
    #
    #   * Skip the settle once the DOM hash differs. A click usually mutates
    #     twice, synchronously to flip `aria-expanded` or a class, then again
    #     when the panel it revealed actually renders. The first mutation is
    #     not the last one.
    #   * Wait for mutations to stop for a quiet period. A pending
    #     `setTimeout` is indistinguishable from a finished page: the
    #     observer reports quiet during the gap and axe runs too early.
    #
    # `tests/integration/test_interaction_settle.py` holds a fixture whose
    # panel renders 250ms after the click, with the defect inside it. Both
    # designs above report nothing for it, and nothing is what a clean scan
    # looks like. Re-measure against that test before shortening this again.
    settle_ms: int = 400
    blocked_labels: tuple[str, ...] = DEFAULT_BLOCKED_LABELS
    # Store the markup of states that held a new defect, so the inspector can
    # show the element in the state it exists in. Off leaves the probe's
    # behaviour exactly as it was.
    capture_states: bool = True
    max_state_captures: int = DEFAULT_MAX_STATE_CAPTURES
    max_tentative_captures: int = DEFAULT_MAX_TENTATIVE_CAPTURES
    # How many same-shaped controls may change nothing before the rest of that
    # shape is left alone. Far below ``max_repeated``: proving a date grid
    # inert takes three clicks, not twenty.
    max_inert_repeats: int = DEFAULT_MAX_INERT_REPEATS
    min_inert_population: int = DEFAULT_MIN_INERT_POPULATION
    max_state_shots: int = DEFAULT_MAX_STATE_SHOTS
    # The scan-long Alfa worker, when the scan runs Alfa in the crawler's tab.
    alfa: AlfaWorker | None = None
    #: Whether log lines may name where a refused request was going. False in
    #: a sign-in scan, whose log lines carry no page addresses
    #: (``orchestrator._page_fields``): they say "this_host", "same_site" or
    #: "other_site" instead. A query string is never logged either way.
    log_addresses: bool = True
    #: Whether an address is one a pressed control may send to; None (the
    #: default) refuses everything a press would send (``safety.Sends``).
    may_send: Callable[[str], bool] | None = None

    async def run(
        self,
        page: Page,
        *,
        baseline: Sequence[AxeViolation] = (),
        capture_screenshot: ShotFn | None = None,
        capture_styles: StylesFn | None = None,
        alfa_checks: AlfaPageChecks | None = None,
        use_axe: bool = True,
        state_checks: StateChecks | None = None,
    ) -> InteractionResult:
        """Return violations reachable only by operating the page.

        ``baseline`` is the load-state axe result for this page. Anything in
        it is already recorded against the page, so it is seeded into the
        seen set and never reported again no matter how many states it
        survives into. Passing nothing is allowed but means the first
        revealed state re-reports the whole page.

        ``alfa_checks`` is this page's pending Alfa checks, holding the load
        check that is Alfa's baseline. Each new state adds an Alfa check to
        it; ``alfa_states.settle`` later keeps what each state revealed.

        ``use_axe`` is False when axe failed on the loaded page: without its
        baseline every state would look new, so states get no axe check.

        ``state_checks`` runs the page's other checks in each state: the ones
        that only read while the state is open here, and the rest after this
        returns (``audit.analyzer.state_checks``).
        """
        budget = _Budget(
            remaining=self.max_clicks,
            seen_hashes={v.target_hash for v in baseline},
            capture_styles=capture_styles,
            alfa_checks=alfa_checks if self.alfa is not None else None,
            use_axe=use_axe and self.axe is not None,
            state_checks=state_checks,
            sends=Sends(self.may_send) if self.may_send is not None else None,
            frames_checked={(frame, frame.url) for frame in page.frames},
        )
        found: list[RevealedViolation] = []
        evaluated = False
        stopped_by = ""
        started = time.perf_counter()
        start = page.url
        try:
            async with exploration_guard(
                page,
                budget.urls,
                self.blocked_labels,
                refused=budget.refused,
                sends=budget.sends,
            ):
                try:
                    async with asyncio.timeout(self.timeout_s):
                        await page.evaluate(_RESET_MARKS_JS, _CANDIDATE_SELECTOR)
                        evaluated = True
                        await self._explore(
                            page.main_frame,
                            budget,
                            found,
                            pinned=start,
                            depth=0,
                            fresh_only=False,
                            shot=capture_screenshot,
                        )
                        await self._explore_frames(page, budget, found)
                        await self._learn_new_tabs(page, budget)
                finally:
                    # The time can run out inside a homework. The checks after
                    # this one read the page this tab shows, and would report
                    # the homework's as this page's.
                    if budget.sends is not None and page.url != start:
                        await self._restore(page.main_frame, budget, start, loaded=True)
        except TimeoutError:
            budget.limits.add("time")
            log.info("interaction.limited", reason="time_limit")
        except Exception as exc:
            # A probe is evidence-gathering, not a gate. Whatever we managed
            # to reach before something went wrong is still valid evidence.
            # The orchestrator logs why the page's sweep stopped early
            # (``stopped_by``), with the page address the probe does not
            # have and the scan's privacy setting.
            stopped_by = type(exc).__name__
        if budget.remaining <= 0:
            budget.limits.add("clicks")
        log.info(
            "interaction.coverage",
            controls_discovered=len(budget.discovered_keys),
            clicks_attempted=self.max_clicks - budget.remaining,
            clicks_succeeded=budget.clicks_succeeded,
            controls_operated=len(budget.operated_keys),
            states=budget.states_found,
            blocked_controls=len(budget.blocked_keys),
            dialogs_opened=budget.dialogs_opened,
            dialogs_stuck=budget.dialogs_stuck,
            limits=sorted(budget.limits),
            time_ms=_timing_ms(budget, time.perf_counter() - started),
        )
        if found:
            log.info(
                "interaction.revealed",
                violations=len(found),
                clicks_used=self.max_clicks - budget.remaining,
            )
        return InteractionResult(
            findings=tuple(found),
            states=budget.states_found,
            screenshots=dict(budget.screenshots),
            captures=tuple(budget.captures.values()),
            tentative_captures=tuple(budget.tentative.values()),
            urls=tuple(sorted(budget.urls)),
            revealed_links=tuple(budget.revealed_links.values()),
            evaluated=evaluated,
            controls_discovered=len(budget.discovered_keys),
            clicks_attempted=self.max_clicks - budget.remaining,
            clicks_succeeded=budget.clicks_succeeded,
            controls_operated=len(budget.operated_keys),
            blocked_controls=len(budget.blocked_keys),
            limits=tuple(sorted(budget.limits)),
            dialogs_opened=budget.dialogs_opened,
            dialogs_stuck=budget.dialogs_stuck,
            detail=budget.detail,
            stopped_by=stopped_by,
        )

    async def _explore_view(
        self,
        page: Frame,
        budget: _Budget,
        found: list[RevealedViolation],
        *,
        path_labels: tuple[str, ...],
        shot: ShotFn | None,
    ) -> None:
        """Go through a page a press opened in this tab, like the page itself.

        Only when presses may send (``safety.Sends``). A course site keeps
        only the last homework started, and shows a question only in the tab
        that opened it, so the crawl cannot come back for either later (a real
        class, 2026-12-23). Its controls are pressed too: "Next" leads to the
        next question. The page's own clicks and time are shared, so this is
        bounded with it. The caller goes back afterwards.
        """
        outer, outer_path = budget.frame, budget.view_path
        # Two homeworks share one address, so their "Continue" buttons need
        # telling apart.
        budget.frame = f"view{len(budget.views)}"
        budget.view_path = path_labels
        try:
            # Its frames first: a control of the page can lead to the next
            # question, and that site shows an error page on the way back.
            await self._explore_frames(page.page, budget, found)
            await self._explore(
                page, budget, found, pinned=page.url, depth=0, fresh_only=False, shot=shot
            )
        finally:
            budget.frame, budget.view_path = outer, outer_path
            # A dialog that would not close is left behind with its page.
            budget.halted = False

    async def _explore_frames(
        self, page: Page, budget: _Budget, found: list[RevealedViolation]
    ) -> None:
        """Sweep each frame on the page the same way, after the page itself.

        A frame on a page in the scan's scope is part of that page, so its
        controls are clicked like the page's own, under the same budget,
        guard and blocked words (plus ``_FRAME_BLOCKED_WORDS``). Google Sites
        puts a site's own "Custom embed" content three frames deep, so
        without this a site built there showed no controls at all. Frames
        nested in frames are in ``page.frames`` too.

        What a frame held before any click is already reported, by the check
        of the page or page state it appeared in (``AxeAnalyzer.run`` with
        ``frames``). It is read again here, by itself, as the baseline for
        the clicks inside it: that check named each element by its frame
        first, so the two would not match.
        """
        outer, home, index = budget.frame, page.url, 0
        while (index := index + 1) < len(page.frames):
            # Read again each time: opening the page again replaces its frames.
            frame = page.frames[index]
            if budget.remaining <= 0 or budget.halted:
                return
            try:
                element = await frame.frame_element()
                # No script runs in such a frame, so no control does anything,
                # and axe never answers: each cost half a minute.
                sandbox = await element.get_attribute("sandbox")
                if sandbox is not None and "allow-scripts" not in sandbox.casefold():
                    continue
                # A hidden frame's controls cannot be clicked; each would only
                # spend its timeout.
                if not await element.is_visible():
                    continue
                # With "needs review" results, as every re-run below asks for
                # them: a frame's load-time cant_tell rows would otherwise all
                # look revealed by the first click inside it.
                if self.axe is not None and budget.use_axe:
                    budget.seen_hashes.update(
                        v.target_hash
                        for v in await self.axe.run(
                            frame, self.level, self.version, include_incomplete=True
                        )
                    )
            except Exception as exc:
                log.debug("interaction.frame_skipped", error_type=type(exc).__name__)
                continue
            budget.frame = f"{outer}frame{index}"
            await self._explore(frame, budget, found, pinned=frame.url, depth=0, fresh_only=False)
            if budget.sends is not None and page.url != home:
                # A tool in a frame can load its page in the whole tab. That
                # page is the crawl's, and the frame's other controls are
                # still to press; those already pressed are not pressed again.
                self._keep_address(page.main_frame, budget)
                await self._restore(page.main_frame, budget, home, loaded=True)
                if page.url == home:
                    index -= 1
        budget.frame = outer

    async def _explore(
        self,
        page: Frame,
        budget: _Budget,
        found: list[RevealedViolation],
        *,
        pinned: str,
        depth: int,
        fresh_only: bool,
        path: tuple[dict[str, Any], ...] = (),
        shot: ShotFn | None = None,
    ) -> None:
        """Sweep controls and operate the ones this probe has not touched.

        ``fresh_only`` is what makes depth mean nesting rather than breadth.
        A nested sweep runs with it set, so it considers only controls that
        became operable as a result of the click that opened it, not the
        whole document. Without it, the first control that changed anything
        pulled every other control on the page down into its subtree: an
        instrumented run of the stress fixture spent 11 of 12 clicks at
        depth 1 on buttons that had been sitting in the markup all along,
        which exhausted the depth budget before any genuine
        menu -> submenu -> item chain could be reached.
        """
        if budget.remaining <= 0 or budget.halted:
            return

        # Exactly one pass per level. Mark-and-diff makes a second pass not
        # just redundant but wrong: every control operable at this level is
        # already in `controls`, and anything that becomes operable later did
        # so because a click revealed it, which makes it the nested sweep's
        # business, one level down. Re-reading the document here would hand
        # those revealed controls back to *this* level, and that is precisely
        # how the depth limit came to mean nothing. A five-level chain was
        # walked all the way to level three under ``max_depth=1``, because
        # each extra pass picked up the next level's button and clicked it at
        # depth 0. Termination no longer rests on a progress counter: the
        # control list is finite and the recursion is bounded by max_depth.
        try:
            with _timed(budget, "find_controls"):
                controls: list[dict[str, Any]] = await page.evaluate(
                    _COLLECT_JS, _CANDIDATE_SELECTOR
                )
        except Exception:
            return  # navigated or detached mid-sweep
        if fresh_only:
            controls = [c for c in controls if c["fresh"]]
        for control in controls:
            control["frame"] = budget.frame
        # Count what this level exposed before any bound is applied. A
        # control that the depth cap, the repeat cap or the label filter
        # stops us reaching is still a control the page has and this scan
        # did not exercise; hiding it would make coverage look complete.
        # How many controls at this level share each shape. The inert rule is
        # a sample-and-generalise, so it only applies where there is a
        # population to generalise over.
        shape_population: dict[str, int] = {}
        for control in controls:
            budget.discovered_keys.add(self._interaction_key(control, pinned))
            member = _shape_of(control, pinned)
            shape_population[member] = shape_population.get(member, 0) + 1
        if depth >= self.max_depth:
            if controls:
                budget.limits.add("depth")
            return

        for control in controls:
            # A detached frame went with the page it was on: what is left in
            # it is pressed when that page is open again, not claimed here.
            if budget.remaining <= 0 or page.is_detached() or budget.halted:
                break
            if self._is_blocked(
                control.get("safetyLabel", control["label"]),
                in_frame=page.parent_frame is not None,
            ):
                budget.blocked_keys.add(self._interaction_key(control, pinned))
                log.info(
                    "interaction.refused",
                    control=str(control["label"])[:60],
                    reason="blocked_label",
                )
                continue

            key = self._interaction_key(control, pinned)
            if key in budget.seen_keys:
                continue

            shape = _shape_of(control, pinned)
            if budget.signature_counts.get(shape, 0) >= self.max_repeated:
                budget.limits.add("repeated_controls")
                continue
            if (
                shape_population.get(shape, 0) >= self.min_inert_population
                and budget.inert_counts.get(shape, 0) >= self.max_inert_repeats
            ):
                # Still counted as discovered above, so coverage reports the
                # control the page has rather than hiding what was skipped.
                budget.limits.add("inert_controls")
                continue

            # Claim the control BEFORE operating it. _operate recurses into a
            # nested sweep of whatever the click reveals; if the claim landed
            # afterwards that sweep would still see this control as untouched
            # and click it again. An end-to-end run caught exactly that: one
            # "Add another guest" button pressed three times, three inputs
            # appended, one defect reported as three findings.
            budget.seen_keys.add(key)
            budget.signature_counts[shape] = budget.signature_counts.get(shape, 0) + 1

            await self._operate(
                page,
                budget,
                found,
                control,
                pinned=pinned,
                depth=depth,
                path=path,
                shape=shape,
                shot=shot,
            )

    async def _resolve_control(self, page: Frame, control: dict[str, Any]) -> Locator | None:
        """Resolve the same action again after a framework replaces its menu.

        Prefer the exact DOM location. A recreated portal can get a new ID;
        then require one unambiguous match by tag, label and structural shape.
        Never fall back to the first button or an arbitrary duplicate name.
        """
        in_frame = page.parent_frame is not None
        locator = page.locator(control["selector"])
        count = await locator.count()
        if count:
            if count != 1 or not await locator.is_visible():
                return None
            current = await locator.evaluate(_DESCRIBE_JS)
            if current and current["label"] == control["label"]:
                blocked = self._is_blocked(current["safetyLabel"], in_frame=in_frame)
                return None if blocked else locator
            return None
        controls = await page.evaluate(_COLLECT_JS, _CANDIDATE_SELECTOR)
        matches = [
            item
            for item in controls
            if item["tag"] == control["tag"]
            and item["label"] == control["label"]
            and _signature(item["shape"]) == _signature(control["shape"])
            and not self._is_blocked(item["safetyLabel"], in_frame=in_frame)
        ]
        if len(matches) != 1:
            return None
        return page.locator(matches[0]["selector"])

    async def _reopen_path(
        self,
        page: Frame,
        budget: _Budget,
        control: dict[str, Any],
        path: tuple[dict[str, Any], ...],
        *,
        pinned: str,
    ) -> Locator | None:
        """Replay only missing ancestors, charging every replay to the budget."""
        for index, ancestor in enumerate(path):
            next_control = path[index + 1] if index + 1 < len(path) else control
            with _timed(budget, "find_controls"):
                if await self._resolve_control(page, next_control) is not None:
                    continue
            if budget.remaining <= 0:
                return None
            with _timed(budget, "find_controls"):
                opener = await self._resolve_control(page, ancestor)
            if opener is None:
                return None
            budget.remaining -= 1
            if budget.sends is not None:
                budget.sends.new_press()
            with _timed(budget, "reopen"):
                await opener.click(timeout=self._press_timeout_ms())
                budget.clicks_succeeded += 1
                await page.wait_for_timeout(self.settle_ms)
                if budget.sends is not None:
                    await budget.sends.finished(page)
            if page.url != pinned:
                self._keep_address(page, budget)
                await self._restore(page, budget, pinned)
                return None
            log.info("interaction.reopened", control=ancestor["label"][:60], depth=index)
        with _timed(budget, "find_controls"):
            return await self._resolve_control(page, control)

    async def open_again(
        self,
        page: Page,
        path: Sequence[dict[str, Any]],
        *,
        before_last: Callable[[], Awaitable[None]],
    ) -> bool:
        """Click ``path``, the controls that led to a state, on a page just loaded.

        ``before_last`` runs right before the click that opens the state itself.
        False when a control on the way is not there, or not the same any more: a
        state can also rest on clicks that are not on its path. The caller holds
        the guard (``exploration_guard``) and has loaded the page.
        """
        frame = page.main_frame
        pinned = page.url
        for index, control in enumerate(path):
            locator = await self._resolve_control(frame, control)
            deadline = time.monotonic() + (_FIRST_CONTROL_S if index == 0 else 0)
            while locator is None and time.monotonic() < deadline:
                # The page's own code may still be building it.
                await page.wait_for_timeout(200)
                locator = await self._resolve_control(frame, control)
            if locator is None:
                return False
            if index == len(path) - 1:
                await before_last()
            await locator.click(timeout=3000)
            await page.wait_for_timeout(self.settle_ms)
            if page.url != pinned:
                return False
        return True

    async def _log_unreachable(
        self,
        page: Frame,
        budget: _Budget,
        control: dict[str, Any],
        *,
        label: str,
        depth: int,
        path: tuple[dict[str, Any], ...],
        pinned: str,
    ) -> None:
        """Log a control that was seen but could not be found again, and why.

        Diagnostic only: it changes nothing the probe does. The fields come
        from ``_DIAGNOSE_JS`` for the control, plus the same check's verdict on
        each control that led to it (``path``, "name: state"), the modal
        dialogs open now, whether the frame is still on the page it started
        on, and the clicks left. A sign-in scan on 2026-12-21 logged two
        buttons as unreachable with no word of why; these fields say whether
        something hid them, the page changed, or they went.
        """
        fields: dict[str, Any] = {}
        with _timed(budget, "diagnose"):
            try:
                fields.update(
                    await page.evaluate(
                        _DIAGNOSE_JS, [control["selector"], control["label"], _CANDIDATE_SELECTOR]
                    )
                )
                steps = []
                for ancestor in path:
                    found = await page.evaluate(
                        _DIAGNOSE_JS,
                        [ancestor["selector"], ancestor["label"], _CANDIDATE_SELECTOR],
                    )
                    steps.append(f"{_control_label(ancestor)[:40]}: {_diagnosed_state(found)}")
                fields["path"] = steps
                fields["open_dialogs"] = len(await self._open_dialogs(page))
            except Exception as exc:
                fields["diagnosis_failed"] = type(exc).__name__
        log.info(
            "interaction.unreachable",
            control=label[:60],
            depth=depth,
            on_start_page=page.url == pinned,
            clicks_left=budget.remaining,
            **fields,
        )

    def _refused_fields(self, refused: Sequence[RefusedRequest], pinned: str) -> dict[str, Any]:
        """``refused=[...]`` for a click's log line, or nothing when nothing was.

        Each entry is "kind method where", once each, at most eight: for
        example "send POST this_host" or "new_tab GET same_site". ``where`` is
        the address without its query, or in a sign-in scan only how it
        relates to the page (``log_addresses``).
        """
        entries: list[str] = []
        for item in refused:
            entry = f"{item.kind} {item.method} {self._where(item.url, pinned)}".strip()
            if entry not in entries:
                entries.append(entry)
            if len(entries) >= 8:
                break
        return {"refused": entries} if entries else {}

    def _where(self, url: str, pinned: str) -> str:
        """Where a refused request was going, as much as the log may say."""
        if not url:
            return ""
        try:
            to, page_at = urlsplit(url), urlsplit(pinned)
            port = f":{to.port}" if to.port else ""
        except ValueError:
            return "unreadable_address"
        to_host, page_host = to.hostname or "", page_at.hostname or ""
        if self.log_addresses:
            # The host, not netloc: a user name or password never reaches the log.
            return f"{to.scheme}://{to_host}{port}{to.path[:80]}"
        if to_host == page_host:
            return "this_host"
        if to_host and registrable_domain(to_host) == registrable_domain(page_host):
            return "same_site"
        return "other_site"

    def _is_blocked(self, label: str, *, in_frame: bool = False) -> bool:
        # NFKC: full-width letters read the same, and are other characters.
        seen = _UNSEEN.sub("", unicodedata.normalize("NFKC", label))
        lowered = re.sub(r"[-_]+", " ", seen).casefold()
        if _SIGN_OUT_WORDS.search(lowered):
            return True
        if in_frame and _FRAME_BLOCKED_WORDS.search(lowered):
            return True
        if self.may_send is not None and _SEND_BLOCKED_WORDS.search(lowered):
            return True
        return any(
            re.sub(r"[-_]+", " ", word).casefold() in lowered for word in self.blocked_labels
        )

    def _interaction_key(self, control: dict[str, Any], pinned: str) -> str:
        """Distinct DOM locations remain distinct even when names match.

        The budget is per page run, including navigation controls. Nothing is
        deduplicated across pages: the same menu can expose different content.
        """
        scope = "GLOBAL" if control["isGlobal"] else pinned
        if control.get("frame"):
            scope += "#" + control["frame"]
        return f"{scope}|{control['selector']}|{control['label']}"

    async def _operate(
        self,
        page: Frame,
        budget: _Budget,
        found: list[RevealedViolation],
        control: dict[str, Any],
        *,
        pinned: str,
        depth: int,
        path: tuple[dict[str, Any], ...] = (),
        shape: str = "",
        shot: ShotFn | None = None,
    ) -> bool:
        """Click one control; record anything new it revealed.

        Each candidate is attempted once; failed attempts remain bounded.
        """
        selector = control["selector"]
        label = _control_label(control)
        try:
            with _timed(budget, "find_controls"):
                locator = await self._resolve_control(page, control)
            if locator is None and path:
                locator = await self._reopen_path(page, budget, control, path, pinned=pinned)
            if locator is None or budget.remaining <= 0:
                await self._log_unreachable(
                    page, budget, control, label=label, depth=depth, path=path, pinned=pinned
                )
                return False

            # Everything operable right now is "old". Whatever the click
            # makes operable will be the only unmarked set afterwards, which
            # is exactly what the nested sweep descends into.
            with _timed(budget, "find_controls"):
                await page.evaluate(_MARK_JS, _CANDIDATE_SELECTOR)

            with _timed(budget, "page_hash"):
                before_hash = await page.evaluate(_DOM_HASH_JS)
            with _timed(budget, "dialogs"):
                before_dialogs = {item["id"] for item in await self._open_dialogs(page)}
            refused_before = len(budget.refused)
            # Not in a frame: at load too, these checks read the page alone.
            checks = budget.state_checks if page.parent_frame is None else None
            if checks is not None:
                with _timed(budget, "other_checks"):
                    await checks.before_click(page.page)
            if budget.sends is not None:
                budget.sends.new_press()
            budget.remaining -= 1
            with _timed(budget, "click"):
                await locator.click(timeout=self._press_timeout_ms())
            budget.clicks_succeeded += 1
            budget.operated_keys.add(self._interaction_key(control, pinned))
            with _timed(budget, "wait"):
                with contextlib.suppress(Exception):
                    await page.wait_for_function(
                        "before => (" + _DOM_HASH_JS + ")() !== before",
                        arg=before_hash,
                        timeout=max(1000, self.settle_ms),
                    )
                await page.wait_for_timeout(self.settle_ms)
                if budget.sends is not None:
                    await budget.sends.finished(page)
                    await self._learn_new_tabs(page.page, budget)
            # What the guard stopped this click doing, for its log line. A
            # request the page sends after the wait is named on the next
            # click's line instead.
            tried = self._refused_fields(budget.refused[refused_before:], pinned)

            # A click that navigated is out of this probe's remit: the page
            # it landed on belongs to the crawl frontier, which owns scope,
            # robots, and rate limiting. Undo it and carry on where we were.
            #
            # Except, when presses may send, a page that opens only in this
            # tab: one the press loaded by sending something, or drew without
            # leaving the document (``_explore_view``).
            moved = page.url != pinned
            loaded = budget.sends is not None and budget.sends.loaded_page
            opened_view = False
            if moved and path and loaded:
                # The next panel's button can look the same and load
                # another page: each homework's panel has its own
                # "Continue". Bounded by the panels, each opened once.
                budget.seen_keys.discard(self._interaction_key(control, pinned))
            if moved and budget.sends is not None and page.parent_frame is None:
                view = budget.sends.opened_at(page.url)
                # Not a site the scan does not cover: an answer can send the
                # tab on to another company's, whose buttons were then pressed
                # and whose issues were reported as this page's (2026-12-25).
                opened_view = view not in budget.views and (
                    (loaded and budget.sends.to(page.url))
                    or page.url.split("#")[0] == pinned.split("#")[0]
                )
                if opened_view:
                    # Only a page gone through here: any other stays with the
                    # crawl, which ``_keep_address`` gives its address to.
                    budget.views.update((pinned, view))
            if moved:
                self._keep_address(page, budget)
            if opened_view:
                # Time for the app to finish it: a question's answer box was
                # read before its label was there, and reported without one.
                await page.wait_for_timeout(_VIEW_SETTLE_MS)
            if moved and not opened_view:
                log.info(
                    "interaction.clicked",
                    control=label[:60],
                    selector=selector[:80],
                    depth=depth,
                    outcome="navigated",
                    **tried,
                )
                await self._restore(page, budget, pinned)
                return True

            with _timed(budget, "page_hash"):
                after_hash = await page.evaluate(_DOM_HASH_JS)
            if before_hash == after_hash and not moved:
                log.info(
                    "interaction.clicked",
                    control=label[:60],
                    selector=selector[:80],
                    depth=depth,
                    outcome="no_dom_change",
                    **tried,
                )
                # Opening a new tab is something, though this page stays as it is.
                opened_tab = any(one.kind == "new_tab" for one in budget.refused[refused_before:])
                if shape and not opened_tab:
                    budget.inert_counts[shape] = budget.inert_counts.get(shape, 0) + 1
                return True  # inert control; spent, but nothing to scan

            budget.states_found += 1
            # This shape does something after all.
            budget.inert_counts.pop(shape, None)
            # Recorded here rather than after the nested sweep: exploring a
            # dialog can click its own close control, and a dialog that
            # closed itself is still a dialog this click opened.
            with _timed(budget, "dialogs"):
                opened = [
                    item
                    for item in await self._open_dialogs(page)
                    if item["id"] not in before_dialogs
                ]
            budget.dialogs_opened += len(opened)
            # Links can be created by menus/dialogs after the load-time
            # snapshot. Keep them for the crawler's normal scope checks, and
            # with their names and this control's for the Documents tab.
            with _timed(budget, "links"):
                links = await page.locator("a[href]").evaluate_all(_LINKS_JS)
            for item in links:
                if not (isinstance(item, list) and len(item) == 2):
                    continue
                url, name = item
                if isinstance(url, str) and url.endswith("#"):
                    continue  # the top of a page, not another one
                if not (isinstance(url, str) and safe_url(url, self.blocked_labels)):
                    continue
                if len(budget.urls) < 1000:
                    budget.urls.add(url)
                if url not in budget.revealed_links and len(budget.revealed_links) < 1000:
                    budget.revealed_links[url] = RevealedLink(
                        url=url, name=str(name)[:300], revealed_by=label[:300]
                    )
            before_found = len(found)
            state_key = self._interaction_key(control, pinned)
            if opened_view:
                # Each homework's "Continue" is the same button to this key.
                state_key += f"|view{len(budget.views)}"
            path_labels = (
                *budget.view_path,
                *(_control_label(item) for item in (*path, control)),
            )
            with _timed(budget, "axe"):
                await self._collect(page, budget, found, label, state_key)
            kept_for = None
            if checks is not None:
                with _timed(budget, "other_checks"):
                    kept_for = await checks.in_open_state(
                        page.page,
                        state_key=state_key,
                        label=label,
                        # What a press sent the site is not sent again to open
                        # that page, or a state of it, a second time.
                        path=None if opened_view or budget.view_path else (*path, control),
                        new_page=opened_view,
                    )
            # Only states that held something new are worth keeping: a state
            # nothing was found in is real coverage, but no finding points at
            # it, so nothing would ever ask the inspector to show it. A view
            # that opens nowhere else is kept: a person still has to review it.
            if len(found) > before_found or kept_for == "found" or opened_view:
                # Before the nested sweep and before any dialog is dismissed:
                # this is the only moment the revealed element is on screen.
                with _timed(budget, "screenshots"):
                    await self._capture_shots(page, budget, found[before_found:], shot)
                with _timed(budget, "save_state"):
                    await self._capture_state(
                        page,
                        budget,
                        state_key=state_key,
                        label=label,
                        path_labels=path_labels,
                    )
            elif kept_for == "later" or (
                budget.alfa_checks is not None
                and any(check.state_key == state_key for check in budget.alfa_checks.states)
            ):
                # Alfa is checking this state in the background, or the checks
                # that use the page come back to it later. Either may find
                # something new in it after it closes: keep its markup now,
                # tentatively. The orchestrator keeps it only if they do.
                with _timed(budget, "save_state"):
                    await self._capture_state(
                        page,
                        budget,
                        state_key=state_key,
                        label=label,
                        path_labels=path_labels,
                        tentative=True,
                    )
            log.info(
                "interaction.clicked",
                control=label[:60],
                selector=selector[:80],
                depth=depth,
                outcome="dom_changed",
                new_violations=len(found) - before_found,
                **tried,
            )
            if opened_view:
                await self._explore_view(
                    page,
                    budget,
                    found,
                    path_labels=path_labels,
                    shot=shot,
                )
                await self._restore(page, budget, pinned, loaded=loaded)
                return True

            # Whatever this click opened may itself contain controls. Only
            # those: fresh_only keeps the descent inside what appeared.
            await self._explore(
                page,
                budget,
                found,
                pinned=pinned,
                depth=depth + 1,
                fresh_only=True,
                path=(*path, control),
                shot=shot,
            )

            # A dialog is not a menu. Whatever depth opened it, it has to be
            # closed before the next control is touched, because its overlay
            # sits over every one of them. Verified, not assumed: an
            # unverified Escape is how a sweep ends up reporting clicks that
            # only ever hit an overlay. Dialogs the nested sweep already
            # closed need nothing further.
            #
            # Every modal dialog that was not open before this click, not only
            # the ones the click itself opened (``opened``). To reach a
            # dialog's next button after its "Close", the nested sweep opens
            # it again (``_reopen_path``), and a library that builds a new
            # element each time gives that copy an identity ``opened`` never
            # held. Left open, it hid the rest of the page (aria-hidden) and
            # every later control was lost: a sign-in scan on 2026-12-22
            # never pressed a class page's two "Launch" buttons for this.
            with _timed(budget, "dialogs"):
                for dialog in await self._open_dialogs(page):
                    if dialog["id"] in before_dialogs:
                        continue
                    if not await self._dismiss_dialog(
                        page, budget, dialog, opener=label, depth=depth
                    ):
                        return True

            # Close the state we opened so the next sibling is reachable.
            # Escaping every nested click can close the ancestor menu and
            # hide all its remaining siblings. Unwind at the root only, and
            # not when a dialog was already dismissed above.
            if depth == 0 and not opened:
                with _timed(budget, "wait"):
                    await page.page.keyboard.press("Escape")
                    await page.wait_for_timeout(150)
            return True

        except Exception as exc:
            # Info, not debug, so a scan's log shows every control that was
            # found but not clicked. Playwright's message is not copied: it
            # quotes the page's code. Only whether something lay over the
            # control (an open dialog's backdrop, say) is kept.
            log.info(
                "interaction.click_failed",
                control=label[:60],
                depth=depth,
                error_type=type(exc).__name__,
                covered="intercepts pointer events" in str(exc),
            )
            # If the failure left the browser somewhere else, get back.
            if page.url != pinned:
                await self._restore(page, budget, pinned)
            return True

    async def _open_dialogs(self, page: Frame) -> list[dict[str, Any]]:
        try:
            dialogs: list[dict[str, Any]] = await page.evaluate(_OPEN_DIALOGS_JS)
        except Exception:
            return []
        return dialogs

    async def _dismiss_dialog(
        self,
        page: Frame,
        budget: _Budget,
        dialog: dict[str, Any],
        *,
        opener: str,
        depth: int,
    ) -> bool:
        """Close a dialog this click opened, and verify that it actually went.

        Escape first, then the dialog's own close control if it has one whose
        name is unambiguously a dismissal. Returns False when the dialog is
        still there afterwards, which ends the page: a modal overlays
        everything, so the clicks that would follow it land on the overlay
        and any coverage recorded for them would be a fiction.
        """
        attempts: list[str] = []

        async def still_open() -> bool:
            # Up to _DIALOG_CLOSE_MS, looking each settle: a dialog fades out
            # before it goes, and a scan tab that draws one frame a second
            # (measured 2026-12-22) took longer than one settle to finish. It
            # was called stuck, and the page's sweep stopped, for a dialog
            # that Escape had closed. A dialog that is really stuck costs
            # this wait once per way of closing it, then the page stops.
            waited = 0
            while True:
                await page.wait_for_timeout(self.settle_ms)
                waited += max(self.settle_ms, 50)
                if not any(item["id"] == dialog["id"] for item in await self._open_dialogs(page)):
                    break
                if waited >= _DIALOG_CLOSE_MS:
                    return True
            log.info(
                "interaction.dialog_closed", opener=opener[:60], depth=depth, attempted=attempts
            )
            return False

        with contextlib.suppress(Exception):
            await page.page.keyboard.press("Escape")
            attempts.append("Escape")
            if not await still_open():
                return True

        control = None
        with contextlib.suppress(Exception):
            control = await page.evaluate(_CLOSE_CONTROL_JS, [dialog["id"], list(_CLOSE_WORDS)])
        if control and not self._is_blocked(control.get("safetyLabel", control["label"])):
            name = str(control["label"])[:40]
            with contextlib.suppress(Exception):
                if budget.remaining > 0:
                    budget.remaining -= 1
                    await page.locator(control["selector"]).click(timeout=3000)
                    # A dismissal is housekeeping, not coverage: it counts as
                    # a dispatched click but never as another control
                    # operated, so "operated N of M" cannot exceed M.
                    budget.clicks_succeeded += 1
                    attempts.append(f'"{name}"')
                    if not await still_open():
                        return True

        budget.dialogs_stuck += 1
        budget.halted = True
        budget.limits.add("dialog_not_dismissed")
        named = dialog["label"] or dialog["selector"]
        tried = ", ".join(attempts) or "no safe dismissal control"
        if not budget.detail:
            budget.detail = (
                f'Dialog "{named}" opened by "{opener[:40]}" did not close '
                f"(tried {tried}); page exploration stopped."
            )[:200]
        log.warning(
            "interaction.dialog_stuck",
            dialog=str(named)[:60],
            opener=opener[:60],
            attempted=attempts,
            depth=depth,
        )
        return False

    async def _collect(
        self,
        page: Frame,
        budget: _Budget,
        found: list[RevealedViolation],
        label: str,
        state_key: str = "",
    ) -> None:
        """Check the current state: axe keeps only unseen violations, Alfa
        takes a snapshot to check in the background."""
        await self._submit_alfa(page, budget, label, state_key)
        if self.axe is None or not budget.use_axe:
            return
        # A frame this press brought in (a dialog's player, a question's graph
        # tool) is part of the state it opened. The others are not read again.
        new_frames = {(frame, frame.url) for frame in page.page.frames} - budget.frames_checked
        budget.frames_checked |= new_frames
        try:
            violations = await self.axe.run(
                page,
                self.level,
                self.version,
                include_incomplete=True,
                frames=bool(new_frames),
            )
        except AxeError as exc:
            # No address: the probe does not know whether this is a sign-in
            # scan. The reason itself follows the analyzer's privacy setting.
            check_log.not_run("axe", scope="page_state", part=label[:80], reason=str(exc))
            return
        except Exception as exc:
            check_log.not_run(
                "axe",
                scope="page_state",
                reason=f"Axe failed in a page state a click opened ({type(exc).__name__}).",
            )
            return
        for violation in violations:
            digest = violation.target_hash
            if digest in budget.seen_hashes:
                continue
            budget.seen_hashes.add(digest)
            found.append(
                RevealedViolation(violation=violation, revealed_by=label, state_key=state_key)
            )

    async def _submit_alfa(self, page: Frame, budget: _Budget, label: str, state_key: str) -> None:
        """Snapshot the whole page in this state for Alfa, like the load check.

        Always the top document, even for a state inside a frame: the load
        check that serves as Alfa's baseline is of the top document too, so
        the two compare like for like.
        """
        checks = budget.alfa_checks
        if checks is None or self.alfa is None:
            return
        try:
            task = await self.alfa.submit(page.page, level=self.level, version=self.version)
        except AlfaError as exc:
            checks.state_errors.append(str(exc))
            return
        checks.states.append(AlfaStateCheck(task=task, revealed_by=label, state_key=state_key))

    async def _capture_shots(
        self,
        page: Frame,
        budget: _Budget,
        revealed: Sequence[RevealedViolation],
        shot: ShotFn | None,
    ) -> None:
        """Photograph the elements this state just revealed. Never raises.

        The load-state pass runs after exploration finishes, by which point the
        sweep has closed the menus and dismissed the dialogs it opened, so a
        revealed element is gone or hidden and every one of these findings went
        to the report with no screenshot at all. Here the state is still open.

        Bounded and swallowed for the same reason as the DOM capture: this sits
        inside ``_operate``'s ``try``, ahead of the dialog-dismissal loop, so an
        exception escaping would leave a modal open and every later click would
        land on its overlay while the ledger counted them as coverage.
        """

        # Not in a frame: the screenshot helper finds the element in the page,
        # where a frame's locator would miss it or match the wrong element.
        if shot is None or page.parent_frame is not None:
            return
        for revealed_violation in revealed:
            if len(budget.screenshots) >= self.max_state_shots:
                budget.limits.add("state_shots")
                return
            if budget.shot_bytes >= _MAX_SHOT_TOTAL_BYTES:
                budget.limits.add("state_shots")
                return
            digest = revealed_violation.target_hash
            selector = revealed_violation.target_selector
            if digest in budget.screenshots or selector in _UNUSABLE_SELECTORS:
                continue
            try:
                async with asyncio.timeout(_SHOT_TIMEOUT_S):
                    png = await shot(page.page, selector)
            except Exception as exc:
                log.debug(
                    "interaction.shot_failed",
                    selector=selector[:80],
                    error_type=type(exc).__name__,
                )
                continue
            if png:
                budget.screenshots[digest] = png
                budget.shot_bytes += len(png)

    async def _capture_state(
        self,
        page: Frame,
        budget: _Budget,
        *,
        state_key: str,
        label: str,
        path_labels: tuple[str, ...],
        tentative: bool = False,
    ) -> None:
        """Store this state's markup, or store nothing. Never raises.

        ``tentative`` stores it in ``budget.tentative`` instead, under its own
        limits, for a state only Alfa may turn out to need.

        The caller sits inside ``_operate``'s ``try``, whose ``except`` covers
        the nested sweep, the dialog-dismissal loop and the Escape unwind. A
        capture that raised there would skip dismissing a dialog this click
        opened, and every later click would land on that dialog's overlay while
        the ledger recorded them as coverage. Losing a capture is a cosmetic
        loss; letting one escape corrupts the numbers the pass exists to
        produce, so every failure here is swallowed.

        ``page.content()`` takes no timeout of its own and genuinely throws in
        normal operation ("page is navigating and changing the content"), so it
        gets one. ``asyncio.timeout`` is deliberate: it raises ``CancelledError``
        rather than the builtin ``TimeoutError`` that ``wait_for`` raises, and
        only the former is safe to let past ``except Exception``. It is caught
        here regardless.
        """
        # Not in a frame: a saved state is shown as the whole page in the
        # inspector, and a frame's document is not the page.
        if not self.capture_states or state_key in budget.captures or page.parent_frame:
            return
        if tentative:
            if (
                state_key in budget.tentative
                or len(budget.tentative) >= self.max_tentative_captures
            ):
                return
        elif len(budget.captures) >= self.max_state_captures:
            budget.limits.add("state_captures")
            return
        try:
            async with asyncio.timeout(_CAPTURE_TIMEOUT_S):
                # Ask for the size before the bytes, so a document too large to
                # keep is refused without serializing it across CDP.
                length = int(await page.evaluate(_DOM_LENGTH_JS))
                if length <= 0 or length > _MAX_CAPTURE_BYTES:
                    return
                html = await page.page.content()
            blob = gzip.compress(html.encode("utf-8", "replace"), compresslevel=1, mtime=0)
        except Exception as exc:
            log.debug(
                "interaction.capture_failed",
                control=label[:60],
                error_type=type(exc).__name__,
            )
            return
        if tentative:
            if budget.tentative_bytes + len(blob) > _MAX_TENTATIVE_TOTAL_BYTES:
                return
        elif budget.capture_bytes + len(blob) > _MAX_CAPTURE_TOTAL_BYTES:
            budget.limits.add("state_captures")
            return
        # The state's CSS, read while it is still open. Its own timeout, and
        # never fatal: losing it only means the inspector loads this state's
        # CSS from the live site, as it does for older reports.
        styles = None
        if budget.capture_styles is not None:
            try:
                async with asyncio.timeout(_STYLES_TIMEOUT_S):
                    styles = await budget.capture_styles(page.page)
            except Exception as exc:
                log.debug("interaction.styles_failed", error_type=type(exc).__name__)
        capture = StateCapture(
            state_key=state_key,
            revealed_by=label,
            path_labels=path_labels,
            html=blob,
            styles=styles,
        )
        if tentative:
            budget.tentative_bytes += len(blob)
            budget.tentative[state_key] = capture
        else:
            budget.capture_bytes += len(blob)
            budget.captures[state_key] = capture

    def _press_timeout_ms(self) -> int:
        """How long a press may wait for its button to stop moving.

        Longer when presses may send: a button that starts something is worth
        waiting for. A scan tab can draw about once a second, and a panel
        still sliding in then ran one homework's "Continue" out of 3 seconds
        (seen on a real class, 2026-12-22).
        """
        return 3000 if self.may_send is None else 10_000

    async def _learn_new_tabs(self, page: Page, budget: _Budget) -> None:
        """Give the crawl the pages that presses open in a new tab by sending
        a form, such as a course's eBook. Unlike a homework, they are not gone
        through here: a new tab's page opens again at its address."""
        if budget.sends is None:
            return
        for tab in tuple(budget.sends.tabs):  # A site can open more meanwhile.
            with contextlib.suppress(Exception):
                await tab.close()
        while budget.sends.new_tabs:
            action, sent = budget.sends.new_tabs.pop(0)
            try:
                address, why_not = await address_of_new_tab(page, action, sent, budget.sends.to)
            except Exception as exc:
                address, why_not = "", type(exc).__name__
            if address and not safe_url(address, self.blocked_labels):
                address, why_not = "", "blocked_word"
            if address and len(budget.urls) < 1000:
                budget.urls.add(address)
            log.info(
                "interaction.new_tab",
                sent_to=self._where(action, page.url),
                address=self._where(address, page.url) if address else "not_kept",
                **({"reason": why_not} if why_not else {}),
            )

    def _keep_address(self, page: Frame, budget: _Budget) -> None:
        """Give the page a press opened to the crawl, which checks its scope."""
        sends = budget.sends
        address = sends.opened_at(page.url) if sends is not None else page.url
        if sends is not None and sends.refused_write and not sends.loaded_page:
            # The app moved on by itself after something it sent was refused:
            # that homework went to its own "#/error" page, which a person
            # would not meet, and the report then held an error page.
            log.info("interaction.address_not_kept", reason="refused_write")
            return
        if address in budget.views and sends is not None and not sends.loaded_page:
            # Gone through here already (``_explore_view``). Opened by itself, a
            # question was a blank page, reported with issues of its own.
            return
        if safe_url(address, self.blocked_labels) and len(budget.urls) < 1000:
            budget.urls.add(address)

    async def _restore(
        self, page: Frame, budget: _Budget, pinned: str, *, loaded: bool | None = None
    ) -> None:
        """Return the browser to the page we are probing.

        Best-effort by design: if we cannot get back, the next sweep's
        control collection simply finds nothing familiar and the probe
        winds down. Failing to restore must never fail the page fetch,
        which has already produced its load-state evidence. A frame that
        went elsewhere is left there, by the same rule: going back in the
        page's history could undo more than the frame's step.

        A page that a press loaded by sending something is not gone back
        from: the step before it can be the page that did the sending. The
        page being probed is opened again, with time for its app to draw it.
        ``loaded`` says so when other presses came after that one.
        """
        if page.parent_frame is not None:
            return
        if loaded is None:
            loaded = budget.sends is not None and budget.sends.loaded_page
        with _timed(budget, "go_back"):
            if not loaded:
                with contextlib.suppress(Exception):
                    await page.page.go_back(timeout=5000, wait_until="domcontentloaded")
            if page.url != pinned:
                with contextlib.suppress(Exception):
                    await page.goto(pinned, timeout=10000, wait_until="domcontentloaded")
            if loaded:
                with contextlib.suppress(Exception):
                    await page.wait_for_load_state("networkidle", timeout=10000)
                await page.wait_for_timeout(self.settle_ms)
            elif budget.sends is not None:
                await page.wait_for_timeout(self.settle_ms)
                await budget.sends.finished(page)
