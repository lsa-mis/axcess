"""Form error check (WCAG SC 3.3.1 Error Identification): the browser part.

For each form on a rendered page, at most ``max_forms``:

1. Describe it without touching it (``_COLLECT_JS``) and decide whether it may
   be submitted at all (``base.skip_reason``). Sign-in, payment, destructive,
   CAPTCHA and search forms, forms with nothing empty, and forms with no
   submit control are never pressed.
2. Record each field's state and the page's visible text (``_SNAPSHOT_JS``),
   and start watching for text that appears, the browser's own ``invalid``
   events and ``alert()`` messages (``_ARM_JS``).
3. Press the form's submit control once, with nothing typed, inside
   Click-Through's network guard in its strict mode (``interaction.safety``):
   every request the page makes, reads included, and every page navigation,
   is blocked. Sends over sockets the page already has open, and new
   sockets, are held in the page for the same moment (``_HOLD_JS``): a
   socket is not a request, so the guard cannot see it. A send held or a
   write refused counts as the form trying to send itself, which leaves it
   "not checked". The check never types, never clears a value, and never
   presses Enter.
4. Wait for the page to settle, take the second record, and hand both to
   ``base.classify``. When the scan keeps screenshots, the form is also
   photographed, outlined, just before the press and once the page settled
   (``capture``), as the evidence a reviewer confirms a finding against.
5. Load the page again before the next form, so each form starts as the page
   first showed it.

In a page state that Click-Through opened (``opened``), loading the page again
closes the state, so the caller's ``opened`` opens it anew after each load. A
form found there is never sent to the site, also when the scan may send empty
forms: the person who allowed that saw the page's own forms, and what a click
opens in a signed-in site can be a form that creates something.

A form that appears on many pages (a footer sign-up) is checked once per
probe instance, which lives for one scan, keyed by its fields and its submit
control. Never raises: a form the probe could not finish is left out.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Set
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from audit import check_log
from audit.analyzer.browser_check_finding import ProbeResult
from audit.analyzer.element_path import ELEMENT_PATH_JS
from audit.analyzer.forms.base import (
    Attempt,
    FieldState,
    FormResult,
    Message,
    classify,
    skip_reason,
)
from audit.analyzer.interaction.probe import DEFAULT_BLOCKED_LABELS
from audit.analyzer.interaction.safety import Submission, exploration_guard, open_page
from audit.logging import get_logger

if TYPE_CHECKING:
    from playwright.async_api import Dialog, Frame, Page, Request, Response

log = get_logger(__name__)

# Photographs the element at a CSS selector on the page, outlined, or returns
# None (the fetcher's ``_capture_element``).
Capture = Callable[["Page", str], Awaitable[bytes | None]]
# Opens a page state again on a page that was just loaded; False when it cannot.
Opened = Callable[[], Awaitable[bool]]

DEFAULT_MAX_FORMS = 5
# Long enough for validation that runs a moment after the click (a debounce or
# a short async check); a page that takes longer is a known limit.
DEFAULT_SETTLE_MS = 1200
DEFAULT_TIMEOUT_S = 30.0
# Empty forms sent to the site, at most, in one scan when sending is allowed.
DEFAULT_MAX_SENDS = 25
# How long, after a reload, to wait for a form a script builds after "load".
RELOAD_WAIT_S = 3.0
# How long the page the site sends back may take to load.
_REPLY_TIMEOUT_MS = 15000

# Held for the press, in every frame: WebSocket and RTCDataChannel sends
# are dropped, and new WebSockets cannot open, recording when each was tried.
# The guard blocks requests; sockets are not requests (safety review,
# docs/internal/form-error-check.md). The prototype is patched, so a socket
# opened before the press is held too, unless the page kept its own copy of
# ``send``, which is the remaining known gap.
_HOLD_JS = r"""
() => {
  if (window.__axcessHeld) return;
  const tried = [];
  const restore = [];
  const drop = function () { tried.push(Date.now()); };
  for (const Kind of [window.WebSocket, window.RTCDataChannel]) {
    const proto = Kind && Kind.prototype;
    if (proto && typeof proto.send === 'function') {
      const original = proto.send;
      proto.send = drop;
      restore.push(() => { proto.send = original; });
    }
  }
  if (window.WebSocket) {
    const Original = window.WebSocket;
    const Blocked = function () {
      tried.push(Date.now());
      throw new DOMException('Blocked while Axcess checks this form', 'SecurityError');
    };
    Blocked.prototype = Original.prototype;
    window.WebSocket = Blocked;
    restore.push(() => { window.WebSocket = Original; });
  }
  window.__axcessHeld = {tried, restore};
}
"""

# Undo ``_HOLD_JS`` and return the times a send or a new socket was tried.
_RELEASE_JS = r"""
() => {
  const held = window.__axcessHeld;
  if (!held) return [];
  for (const undo of held.restore) undo();
  delete window.__axcessHeld;
  return held.tried;
}
"""

_COLLECT_JS = (
    r"""
() => {
  // Open shadow roots. A web component keeps its fields and messages in its
  // own part of the page, which querySelectorAll, contains and closest do
  // not enter, so its forms were never judged (case f21; Shoelace, Lion,
  // Spectrum and Material Web pages had no form at all). A page with no
  // shadow root keeps the native lookups.
  const SHADOW = [...document.querySelectorAll('*')].some(e => e.shadowRoot);
  const deepAll = (root, cap = 1e9) => {
    if (!SHADOW) return [...root.querySelectorAll('*')].slice(0, cap);
    const out = [];
    const walk = r => {
      for (const el of r.querySelectorAll('*')) {
        if (out.length >= cap) return;
        out.push(el);
        if (el.shadowRoot) walk(el.shadowRoot);
      }
    };
    if (root.shadowRoot) walk(root.shadowRoot);
    walk(root);
    return out;
  };
  const deepQuery = (root, sel) =>
    SHADOW ? deepAll(root).filter(el => el.matches(sel)) : [...root.querySelectorAll(sel)];
  const up = n => n.parentElement || (n.parentNode && n.parentNode.host) || null;
  const deepContains = (a, b) => {
    if (!SHADOW) return a.contains(b);
    for (let n = b; n; n = up(n)) if (n === a) return true;
    return false;
  };
  const deepClosest = (el, sel) => {
    if (!SHADOW) return el.closest(sel);
    for (let n = el; n; n = up(n)) if (n.matches && n.matches(sel)) return n;
    return null;
  };
  // An id is looked up in the element's own part of the page first.
  const byId = (from, id) => {
    const r = from.getRootNode && from.getRootNode();
    return (r && r.getElementById && r.getElementById(id)) || document.getElementById(id);
  };
  const FIELD = 'input:not([type=hidden]):not([type=submit]):not([type=button])' +
    ':not([type=reset]):not([type=image]), textarea, select';
  const shown = el => !!el && el.getClientRects().length > 0 &&
    (el.checkVisibility
      ? el.checkVisibility({opacityProperty: true, visibilityProperty: true}) : true);
  const squash = s => (s || '').replace(/\s+/g, ' ').trim();
  const nameOf = el => squash(el.getAttribute('aria-label') || el.innerText || el.value ||
    el.getAttribute('title') || '');
  const fieldsIn = root => deepQuery(root, FIELD)
    .filter(f => shown(f) && !f.disabled && !f.readOnly);
  const labelOf = f => {
    const by = (f.getAttribute('aria-labelledby') || '').split(/\s+/)
      .map(id => byId(f, id)?.textContent || '').join(' ');
    return squash(by || [...(f.labels || [])].map(l => l.textContent).join(' ') ||
      f.getAttribute('aria-label') || f.placeholder || f.name || '');
  };
  const isEmpty = f => {
    if (f.type === 'checkbox' || f.type === 'radio') return !f.checked;
    if (f.tagName === 'SELECT') return f.selectedIndex <= 0 || !f.value;
    return !f.value;
  };
  // Whether a field differs from how the page's markup set it: something
  // ticked, typed or chosen since. Click-Through runs first on the same
  // page and ticks radio buttons and checkboxes without leaving the page.
  const changed = f => {
    if (f.type === 'checkbox' || f.type === 'radio') return f.checked !== f.defaultChecked;
    if (f.tagName === 'SELECT') {
      const opts = [...f.options];
      if (f.multiple) return opts.some(o => o.selected !== o.defaultSelected);
      let first = -1;
      opts.forEach((o, i) => { if (o.defaultSelected) first = i; });
      if (first < 0 && f.size <= 1) first = opts.findIndex(o => !o.disabled);
      return f.selectedIndex !== first;
    }
    // A slider or colour field has a value even when the markup sets none,
    // so it would always look changed; neither is ever empty anyway.
    if (f.type === 'range' || f.type === 'color') return false;
    return f.value !== f.defaultValue;
  };
  // Climbs until the path matches this element alone (or reaches a unique
  // id). A fixed five steps matched four forms on primevue.org, so the
  // report and the screenshots pointed at the wrong form.
"""
    + ELEMENT_PATH_JS
    + r"""
  const path = el => elementPath(el, true);
  // "validate": Section 508's baseline pages check a field with a button
  // named "Validate Number" and no <form>; without it they were never judged.
  const SUBMITISH = new RegExp('\\b(submit|send|continue|next|sign up|register|apply|' +
    'request|join|subscribe|contact|book|create|add|update|save|go|done|finish|' +
    'get started|confirm|validate)\\b', 'i');
  const units = [];
  const taken = [];
  for (const form of document.querySelectorAll('form')) {
    if (!shown(form)) continue;
    const fields = fieldsIn(form);
    if (!fields.length) continue;
    // [type=submit]: a web component's button (<sl-button type="submit">).
    const SUBMITS = 'button[type=submit], button:not([type]), ' +
      'input[type=submit], input[type=image], [type=submit]';
    let submit = [...form.querySelectorAll(SUBMITS)].find(shown) || null;
    if (!submit && form.id) {
      submit = [...document.querySelectorAll('[form="' + CSS.escape(form.id) + '"]')]
        .find(b => shown(b) && (b.type === 'submit' || b.tagName === 'BUTTON')) || null;
    }
    // A form whose only submit control is not a button: RSD Ingenieria's
    // "before" contact form (a course project's deliberate error) submits
    // from a <div onclick>. Taken only when it is the one clickable element
    // with text after the last field, holding no field or control. Two (a
    // "Clear" and a "Send") would be a guess, and one above the fields is a
    // help toggle, not a submit control.
    if (!submit) {
      // Compared in the page itself: a field inside a component stands for
      // the component.
      let last = fields[fields.length - 1];
      while (last.getRootNode() !== document && last.getRootNode().host) {
        last = last.getRootNode().host;
      }
      const control = 'input, select, textarea, button, a[href], label';
      const clickable = [...form.querySelectorAll('[onclick], [role=button], [tabindex]')]
        .filter(el => shown(el) && !el.matches(control) && !el.querySelector(control) &&
          squash(el.textContent) && getComputedStyle(el).cursor === 'pointer' &&
          (last.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING));
      // A clickable element inside another counts once, as the outer one.
      const outer = clickable.filter(el => !clickable.some(o => o !== el && o.contains(el)));
      if (outer.length === 1) submit = outer[0];
    }
    units.push({root: form, submit, fields});
    taken.push(form);
  }
  // A group of fields with a submit-like button and no <form>, as many
  // single-page apps build them: the nearest container of the button that
  // holds fields.
  for (const b of document.querySelectorAll('button, [role=button], input[type=button]')) {
    if (deepClosest(b, 'form') || !shown(b) || !SUBMITISH.test(nameOf(b))) continue;
    let c = up(b);
    for (let depth = 0; c && depth < 6 && !fieldsIn(c).length; depth++) c = up(c);
    if (!c || c === document.body || c === document.documentElement) continue;
    if (taken.some(t => deepContains(t, c) || deepContains(c, t))) continue;
    taken.push(c);
    units.push({root: c, submit: b, fields: fieldsIn(c)});
  }
  // Each field's own group: the largest ancestor that holds no other field,
  // so its label, hint and error text count as "beside it".
  // Radio buttons and checkboxes that share a name are one question, and a
  // page marks and describes them once: Parsley puts its message after the
  // paragraph holding the whole radio group. So their group is the largest
  // ancestor holding that set of fields and no other. Judged one by one,
  // every radio button but the one nearest the message read as undescribed
  // (a false failure on parsleyjs.org). Not when the set shares its nearest
  // container with other fields: then nothing holds the question alone.
  const groupsOf = u => u.fields.map(f => {
    const set = (f.type === 'radio' || f.type === 'checkbox') && f.name
      ? u.fields.filter(o => o.type === f.type && o.name === f.name) : [f];
    let g = f;
    let n = 1;
    if (set.length > 1) {
      let c = up(set[0]);
      while (c && c !== u.root && !set.every(o => deepContains(c, o))) c = up(c);
      if (c && c !== u.root && fieldsIn(c).length === set.length) [g, n] = [c, set.length];
    }
    while (up(g) && up(g) !== u.root && fieldsIn(up(g)).length === n) g = up(g);
    return g;
  });
  for (const u of units) {
    u.groups = groupsOf(u);
    u.meta = u.fields.map(f => ({id: f.id, name: f.name, tag: f.tagName, label: labelOf(f)}));
  }
  window.__axcessForms = units;
  // A page that redraws the whole form on submit (React, Vue, PrimeVue)
  // replaces the field elements recorded before the click, so the record
  // after it would describe detached elements that never changed. Find each
  // field again, by id, then name, then label, and compare the new element
  // with the old record. Returns whether anything had to be found again.
  window.__axcessRebind = index => {
    const u = units[index];
    if (u.root.isConnected && u.fields.every(f => f.isConnected)) return false;
    const current = fieldsIn(document);
    u.fields = u.meta.map((m, k) => {
      const old = u.fields[k];
      if (old.isConnected) return old;
      return (m.id && document.getElementById(m.id)) ||
        current.find(f => f.tagName === m.tag && m.name && f.name === m.name) ||
        current.find(f => f.tagName === m.tag && m.label && labelOf(f) === m.label) || old;
    });
    const live = u.fields.find(f => f.isConnected);
    if (!u.root.isConnected && live) u.root = live.closest('form') || live.parentElement;
    u.groups = groupsOf(u);
    return true;
  };
  const heading = root => {
    const h = root.querySelector('h1,h2,h3,h4,legend') ||
      root.previousElementSibling?.matches?.('h1,h2,h3,h4') && root.previousElementSibling;
    return squash(root.getAttribute('aria-label') || (h && h.textContent) || '');
  };
  return units.map(u => {
    const r = u.root;
    const words = [u.submit ? nameOf(u.submit) : '', heading(r)].join(' ');
    const ac = u.fields.map(f =>
      [f.getAttribute('autocomplete') || '', f.name || '', f.id || ''].join(' '));
    return {
      selector: path(r),
      snippet: r.outerHTML.slice(0, 600),
      label: heading(r) || (u.submit ? nameOf(u.submit) : '') || 'form',
      submit: u.submit ? nameOf(u.submit) : '',
      words,
      fields: u.fields.map((f, key) => ({
        key, label: labelOf(f), type: f.type || f.tagName.toLowerCase(), empty: isEmpty(f)})),
      // The browser shows its own message only for a real submit of a form
      // without novalidate. checkValidity() (Bootstrap's pattern) fires the
      // same invalid events and shows nothing.
      // Nor for a control that does not submit the form itself (a clickable
      // div, a type=button button): the page's own script decides.
      noValidate: r.tagName !== 'FORM' || r.noValidate || !u.submit ||
        !['submit', 'image'].includes(u.submit.type) || !!u.submit.formNoValidate,
      hasPassword: u.fields.some(f => f.type === 'password') ||
        !!r.querySelector('input[type=password]'),
      hasCard: ac.some(a => /\bcc-|card|cvv|cvc/i.test(a)),
      hasCaptcha: !!r.querySelector('iframe[src*="captcha" i], iframe[src*="turnstile" i], ' +
        '.g-recaptcha, .h-captcha, .cf-turnstile'),
      isSearch: r.matches('[role=search]') || !!r.closest('[role=search]') ||
        (u.fields.length === 1 && (u.fields[0].type === 'search' ||
          /^(q|query|search|s)$/i.test(u.fields[0].name || ''))),
      // What sending it would do, for the opt-in "send empty forms": a real
      // <form>, where it goes and how, whether it opens another window, and
      // whether every field a person can see is empty (nothing typed,
      // ticked or chosen).
      isForm: r.tagName === 'FORM',
      action: r.tagName !== 'FORM' ? '' :
        (u.submit && u.submit.hasAttribute('formaction') ? u.submit.formAction : r.action),
      method: r.tagName !== 'FORM' ? '' : ((u.submit && u.submit.getAttribute('formmethod')) ||
        r.getAttribute('method') || 'get').toUpperCase(),
      newWindow: r.tagName === 'FORM' && !!((u.submit && u.submit.getAttribute('formtarget')) ||
        r.getAttribute('target')),
      allEmpty: u.fields.every(isEmpty),
      changed: u.fields.some(changed),
    };
  });
}
"""
)

# Shared by the snapshot and the watcher: each visible piece of text in scope,
# with the fields it belongs to and whether it sits in an announced region.
_TEXT_HELPERS = r"""
  // Open shadow roots. A web component keeps its fields and messages in its
  // own part of the page, which querySelectorAll, contains and closest do
  // not enter, so its forms were never judged (case f21; Shoelace, Lion,
  // Spectrum and Material Web pages had no form at all). A page with no
  // shadow root keeps the native lookups.
  const SHADOW = [...document.querySelectorAll('*')].some(e => e.shadowRoot);
  const deepAll = (root, cap = 1e9) => {
    if (!SHADOW) return [...root.querySelectorAll('*')].slice(0, cap);
    const out = [];
    const walk = r => {
      for (const el of r.querySelectorAll('*')) {
        if (out.length >= cap) return;
        out.push(el);
        if (el.shadowRoot) walk(el.shadowRoot);
      }
    };
    if (root.shadowRoot) walk(root.shadowRoot);
    walk(root);
    return out;
  };
  const deepQuery = (root, sel) =>
    SHADOW ? deepAll(root).filter(el => el.matches(sel)) : [...root.querySelectorAll(sel)];
  const up = n => n.parentElement || (n.parentNode && n.parentNode.host) || null;
  const deepContains = (a, b) => {
    if (!SHADOW) return a.contains(b);
    for (let n = b; n; n = up(n)) if (n === a) return true;
    return false;
  };
  const deepClosest = (el, sel) => {
    if (!SHADOW) return el.closest(sel);
    for (let n = el; n; n = up(n)) if (n.matches && n.matches(sel)) return n;
    return null;
  };
  // An id is looked up in the element's own part of the page first.
  const byId = (from, id) => {
    const r = from.getRootNode && from.getRootNode();
    return (r && r.getElementById && r.getElementById(id)) || document.getElementById(id);
  };
  const u = window.__axcessForms[index];
  const squash = s => (s || '').replace(/\s+/g, ' ').trim();
  const seen = el => {
    if (!el || !el.getClientRects().length) return false;
    if (el.checkVisibility &&
        !el.checkVisibility({opacityProperty: true, visibilityProperty: true})) return false;
    const r = el.getBoundingClientRect();
    if (r.width <= 1 || r.height <= 1) return false;  // visually hidden
    const s = getComputedStyle(el);
    return !(s.clip === 'rect(0px, 0px, 0px, 0px)' || s.clipPath === 'inset(50%)');
  };
  const pseudo = (el, which) => {
    const c = getComputedStyle(el, which).content;
    return c && c !== 'none' && c !== 'normal' && /^["']/.test(c) ? c.slice(1, -1) : '';
  };
  const ownText = el => squash([pseudo(el, '::before'),
    ...[...el.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent),
    pseudo(el, '::after')].join(' '));
  // A field's links, and its group's when the group is not the field itself:
  // Parsley links a radio group's message from the element that holds it.
  const links = el => (el.getAttribute('aria-describedby') || '') + ' ' +
    (el.getAttribute('aria-errormessage') || '');
  const describedBy = u.fields.map((f, k) => (links(f) + ' ' +
    (u.groups[k] !== f ? links(u.groups[k]) : '')).split(/\s+/).filter(Boolean)
    .map(id => byId(f, id)).filter(Boolean));
  // The element right after a field (or after its group) when it holds no
  // field itself: where a message goes when fields have no wrapper.
  // Not when it holds a control: then it is the next part of the form (the
  // submit button's row, another step), not a note about this field.
  const nextTo = k => {
    const n = u.groups[k].nextElementSibling;
    const control = 'input, select, textarea, button, a[href], [role=button]';
    return n && !n.matches(control) && !n.querySelector(control) ? n : null;
  };
  // Text tied to a field only by coming right after it, in a form with
  // several fields, that speaks of fields in general ("A required field is
  // missing.") is about the form, not the field before it: independent case
  // i07 put that banner after its last field and passed. "This field is
  // required." there is still about that field.
  const GENERAL = new RegExp('\\b(?:a|an|one|some|all|any|several|these|the following)' +
    '\\s+(?:\\w+\\s+)?fields?\\b|\\bfields\\b', 'i');
  const fieldsOf = (el, text) => {
    const general = u.fields.length > 1 && GENERAL.test(text || '');
    const keys = [];
    u.fields.forEach((f, k) => {
      const next = !general && nextTo(k);
      if (deepContains(u.groups[k], el) || describedBy[k].some(d => deepContains(d, el)) ||
          [...(f.labels || [])].some(l => deepContains(l, el)) ||
          (next && deepContains(next, el))) keys.push(k);
    });
    return keys;
  };
  const linkedTo = el => describedBy.some(ds => ds.some(d => deepContains(d, el)));
  const announced = el =>
    !!deepClosest(el, '[role=alert],[role=status],[aria-live]:not([aria-live=off])');
  // Text in an element that was on the page but hidden just before the press
  // (``_ARM_JS``) and is shown now: the page revealed it, so it is new even
  // when the same words were already visible elsewhere.
  // Read when each entry is made: ``_ARM_JS`` sets it after these helpers run.
  // Text inside another form on the page is about that form, not this one.
  // atlassian.design puts a live region under every field of every example;
  // their hint text ("Must contain an @ symbol.") counted as an announced
  // error for the form pressed (a false pass, and on another page a false
  // failure).
  const others = window.__axcessForms.filter((o, i) => i !== index).map(o => o.root);
  const elsewhere = el => !deepContains(u.root, el) && others.some(r => deepContains(r, el));
  const entry = el => {
    const text = ownText(el);
    if (!text || !seen(el) || elsewhere(el)) return null;
    const hidden = window.__axcessHidden;
    return {text, fields: fieldsOf(el, text), linked: linkedTo(el), announced: announced(el),
      colour: getComputedStyle(el).color, revealed: !!hidden && hidden.has(el),
      inForm: deepContains(u.root, el)};
  };
"""

_SNAPSHOT_JS = (
    r"""
(index) => {
"""
    + _TEXT_HELPERS
    + r"""
  const colours = el => {
    if (!el) return [];
    const s = getComputedStyle(el);
    const out = [s.borderTopColor, s.borderBottomColor, s.borderLeftColor,
      s.backgroundColor, s.color, s.stroke, s.fill];
    if (s.outlineStyle !== 'none') out.push(s.outlineColor);
    out.push(...(s.boxShadow.match(/rgba?\([^)]*\)/g) || []));
    return out;
  };
  const fields = u.fields.map((f, key) => {
    const label = f.labels && f.labels[0];
    const wrap = up(f) && up(f) !== u.root ? up(f) : null;
    // A radio or checkbox group is often marked on its fieldset and legend,
    // and a required mark (an asterisk) inside the field's own group. The
    // group holds this field (or this set of radio buttons) and no other, so
    // a colour that turns red anywhere in it is about this field. Its first
    // 200 elements: W3C's BAD survey turns its question red in a row above
    // the answers, past the 16th element of nested layout tables, and the
    // first 12 missed it (report #41).
    const set = deepClosest(f, 'fieldset');
    const next = nextTo(key);
    const extra = [set, set && set.querySelector('legend'),
      ...deepAll(u.groups[key], 200),
      next, ...(next ? deepAll(next, 6) : [])];
    return {
      key,
      ariaInvalid: f.getAttribute('aria-invalid') === 'true',
      colours: [...colours(f), ...colours(wrap), ...colours(label), ...extra.flatMap(colours)],
      classes: [f.className, wrap ? wrap.className : '', label ? label.className : ''].join(' '),
    };
  });
  const texts = [];
  const scope = new Set([u.root,
    ...deepQuery(document, '[role=alert],[role=status],[aria-live]'),
    ...describedBy.flat()]);
  for (const root of scope) {
    for (const el of [root, ...deepAll(root, 2999)]) {
      const e = entry(el);
      if (e) texts.push(e);
    }
  }
  // Every visible text on the page, so text that only moved or re-rendered
  // is not taken for a new message.
  const all = [];
  // The whole page, not its first 6000 elements: on a long page (19,000 on
  // atlassian.design) text past the cap read as new after the press.
  for (const el of deepAll(document.body, 60000)) {
    const t = ownText(el);
    if (t && seen(el)) all.push(t);
  }
  // What tells the four kinds of page an expert has yet to decide apart from
  // a clear failure (docs/internal/form-error-check.md): text a screen reader
  // reads but the eye cannot see, each field's placeholder, and pictures
  // with alt text. A failure with any of them new is reported Not sure.
  const heard = el => {
    if (seen(el) || !el.getClientRects().length) return false;
    const st = getComputedStyle(el);
    return st.display !== 'none' && st.visibility !== 'hidden' &&
      !deepClosest(el, '[aria-hidden=true], [hidden]');
  };
  const unseen = [];
  const alts = [];
  for (const root of scope) {
    for (const el of [root, ...deepAll(root, 2999)]) {
      if (elsewhere(el)) continue;
      const text = ownText(el);
      if (text && heard(el)) unseen.push(text);
      if (el.tagName === 'IMG' && seen(el) && squash(el.alt)) alts.push(squash(el.alt));
    }
  }
  const placeholders = u.fields.map(f => squash(f.placeholder));
  return {fields, texts, all, unseen, alts, placeholders};
}
"""
)

_ARM_JS = (
    r"""
(index) => {
"""
    + _TEXT_HELPERS
    + r"""
  // Every element in the form's scope that holds text but is hidden now, just
  // before the press. Bootstrap writes each field's message into the page at
  // load, hidden, and shows it with a class on submit; the same words can be
  // visible elsewhere on the page (its documentation shows a second copy of
  // the form, already in error), and judging by the words alone threw the
  // revealed messages away as old (a false failure on getbootstrap.com).
  const hiddenNow = new WeakSet();
  const scope = new Set([u.root,
    ...deepQuery(document, '[role=alert],[role=status],[aria-live]'),
    ...describedBy.flat()]);
  for (const root of scope) {
    for (const el of [root, ...deepAll(root, 2999)]) {
      if (ownText(el) && !seen(el)) hiddenNow.add(el);
    }
  }
  window.__axcessHidden = hiddenNow;
  const logged = {invalid: [], texts: []};
  // Changed elements are read in batches, every 50 ms, each once per batch,
  // and an element is logged again only when its text or colour changed.
  // Read on every change, a page that redraws all the time (mantine.dev's
  // live demos) kept its own main thread busy for over 20 seconds and
  // piled up a list too long to hand back, so the check ran out of time
  // before it reached the page's other forms. Each entry keeps the time of
  // the change itself, not of the batch, so "shown before the first blocked
  // request" means what it did.
  const MAX_TEXTS = 2000;
  const last = new WeakMap();
  const pending = new Map();
  let timer = 0;
  const scan = (node, t) => {
    for (const el of [node, ...deepAll(node, 399)]) {
      const e = entry(el);
      if (!e) continue;
      const key = e.text + '|' + e.colour;
      if (last.get(el) === key) continue;
      last.set(el, key);
      if (logged.texts.length < MAX_TEXTS) logged.texts.push({...e, t});
    }
  };
  const flush = () => {
    clearTimeout(timer);
    timer = 0;
    const batch = [...pending];
    pending.clear();
    for (const [node, t] of batch) if (node.isConnected) scan(node, t);
  };
  const queue = node => {
    if (!node || node.nodeType !== 1) return;
    if (!pending.has(node)) pending.set(node, Date.now());
    if (!timer) timer = setTimeout(flush, 50);
  };
  const observer = new MutationObserver(records => {
    for (const r of records) {
      if (r.type === 'childList') {
        r.addedNodes.forEach(n => queue(n.nodeType === 3 ? n.parentElement : n));
      }
      else queue(r.type === 'characterData' ? r.target.parentElement : r.target);
    }
  });
  const watch = {subtree: true, childList: true, characterData: true, attributes: true,
    attributeFilter: ['class', 'style', 'hidden', 'aria-hidden', 'aria-invalid']};
  observer.observe(document.documentElement, watch);
  // Changes inside a component are not seen from the page: watch each one.
  if (SHADOW) {
    for (const el of deepAll(document)) if (el.shadowRoot) observer.observe(el.shadowRoot, watch);
  }
  // The browser's own message: an "invalid" event on a field. It does not
  // leave a web component's shadow root, so a listener on the page missed
  // it for Shoelace's fields (a false failure: the browser's message was the
  // description). Listen on each field, and on each component it sits in,
  // which receives the event for a form-associated custom element.
  const listened = [];
  u.fields.forEach((f, k) => {
    const on = () => logged.invalid.push(k);
    for (let n = f; n; n = n.getRootNode().host) {
      n.addEventListener('invalid', on);
      listened.push([n, on]);
      if (n.getRootNode() === document) break;
    }
  });
  window.__axcessFormWatch = {logged, stop: () => {
    observer.disconnect();
    for (const [n, on] of listened) n.removeEventListener('invalid', on);
    flush();
  }};
}
"""
)

_DISARM_JS = """
() => {
  const w = window.__axcessFormWatch;
  if (!w) return {invalid: [], texts: []};
  w.stop();
  return w.logged;
}
"""


@dataclass
class ErrorIdentificationProbe:
    """Submits each form once, empty and guarded, and reads what it said.

    One per scan: ``_seen`` remembers the forms already checked, so a form
    repeated on every page is checked once.
    """

    max_forms: int = DEFAULT_MAX_FORMS
    settle_ms: int = DEFAULT_SETTLE_MS
    timeout_s: float = DEFAULT_TIMEOUT_S
    # Let a form the site checks only on its server be sent, empty, and judge
    # the page the site sends back (``_may_send``). Off unless the person
    # starting the scan chose it.
    send_empty: bool = False
    max_sends: int = DEFAULT_MAX_SENDS
    # A sign-in scan's probe: its log lines leave out the page address, the
    # form's text and the reply's title, which can hold the signed-in
    # person's details (the rule every sign-in scan log follows).
    private: bool = False
    _seen: set[str] = field(default_factory=set)
    _sent: int = 0

    def _not_run(self, page: Any, what: str, exc: BaseException) -> None:
        """Log, as ``check.not_run``, a step that left forms unchecked, and why."""
        check_log.not_run(
            "forms",
            scope="page",
            url=None if self.private else check_log.url_of(page),
            protected=self.private,
            reason=check_log.failure(what, exc, protected=self.private),
        )

    async def run(
        self, page: Page, *, capture: Capture | None = None, opened: Opened | None = None
    ) -> ProbeResult[FormResult]:
        """Check the page's forms, whatever each one's outcome. ``capture``,
        when given, photographs each form pressed, before and after the press
        (``FormResult.before_png``, ``after_png``). ``opened``: the page is in a
        state a click opened, and this opens it again after the page is loaded."""
        results: list[FormResult] = []
        waiting: set[str] = set()
        complete = False
        try:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(self.timeout_s):
                    complete = await self._run(page, results, waiting, capture, opened)
        finally:
            # The forms it did not get to are not checked yet, whatever ended it: its
            # time limit, or the tab or the scan that stopped. Until 2026-12-25 they
            # counted as checked, and no other page, nor this one when it was tried
            # again, looked at them.
            self._seen -= waiting
        return ProbeResult(results, checked=complete)

    async def _run(
        self,
        page: Page,
        results: list[FormResult],
        waiting: set[str],
        capture: Capture | None,
        opened: Opened | None,
    ) -> bool:
        """Check the forms. False when it could not get to all of them. ``waiting`` holds
        the ones it has planned and not got to yet."""
        pinned = page.url
        attempted = 0
        plan = await self._plan(page, waiting)
        if any(info.get("changed") or self._skip(info) is None for _, _, info in plan):
            # The check runs last, on the page the other checks already used,
            # and it judges a press against the page as it loaded. Before its
            # first press, reload once, as between forms, and plan again.
            # Earlier checks leave the page changed in ways a field's value
            # does not show: the keyboard and focus checks move focus through
            # every field, and a page that checks a field when it loses focus
            # marks it then, so the press changed nothing (Section 508's
            # TF10/10.D-2-fail-2, reports #48 and #49). Click-Through ticks
            # radio buttons and checkboxes (W3C's BAD survey, report #39), and
            # a form on a timer may have locked itself. Only when a form will
            # be pressed, or a field was changed, which can turn a form that
            # looked filled in back into one to press.
            if not await self._reload(page, pinned, opened):
                return False
            # The forms just planned are this page's own: plan them again,
            # once the page has built them again.
            planned = {self._key(info) for _, _, info in plan}
            await self._wait_for_forms(page, planned)
            plan = await self._plan(page, waiting, again=planned)
            # One that is gone after the reload has nothing left to check.
            waiting.intersection_update(self._key(info) for _, _, info in plan)
        for frame_index, form_index, info in plan:
            key = self._key(info)
            reason = self._skip(info)
            if reason:
                waiting.discard(key)
                results.append(self._result("skipped", reason, info, page, frame_index))
                continue
            if attempted >= self.max_forms:
                waiting.discard(key)
                results.append(
                    self._result(
                        "skipped",
                        f"more than {self.max_forms} forms on the page",
                        info,
                        page,
                        frame_index,
                    )
                )
                continue
            if attempted:
                # Start from the page as it first loaded, not as the last
                # attempt left it. Outside the guard, which blocks navigation.
                if not await self._reload(page, pinned, opened):
                    return False
                await self._wait_for_forms(page, {self._key(info)})
            attempted += 1
            frame = self._frame(page, frame_index)
            if frame is None:
                waiting.discard(key)
                continue
            try:
                outcome = await self._attempt(
                    page, frame, form_index, info, capture, may_send=opened is None
                )
            except Exception as exc:
                self._not_run(page, "Pressing one form's submit control", exc)
                waiting.discard(key)
                # Counted, not dropped: shoelace.style covers its forms with
                # an announcement dialog, the press timed out, and the form
                # vanished from the scan's counts.
                results.append(
                    self._result(
                        "skipped",
                        "the submit control could not be pressed (something covers it, "
                        "or the page did not respond)",
                        info,
                        page,
                        frame_index,
                    )
                )
                continue
            if outcome is not None:
                results.append(outcome)
                # Only counts reach the report for a form that does not fail;
                # this line is how a scan's answer for each form is found.
                if self.private:
                    log.info(
                        "forms.result",
                        outcome=outcome.outcome,
                        reason=outcome.reason,
                        sent=outcome.sent,
                        reply_status=outcome.reply_status,
                        protected_context=True,
                    )
                else:
                    log.info(
                        "forms.result",
                        outcome=outcome.outcome,
                        reason=outcome.reason,
                        form=outcome.form[:60],
                        page=pinned,
                        sent=outcome.sent,
                        reply_status=outcome.reply_status,
                        reply_title=outcome.reply_title[:80],
                    )
            waiting.discard(key)
        return True

    async def _reload(self, page: Page, address: str, opened: Opened | None = None) -> bool:
        """Load the page as it first was, and open the state being checked again.

        False, and noted in the log, if that fails."""
        try:
            await open_page(page, address, timeout_ms=15000)
        except Exception as exc:
            self._not_run(page, "Reloading the page before the next form", exc)
            return False
        return opened is None or await opened()

    async def _wait_for_forms(self, page: Page, keys: Set[str]) -> None:
        """After a reload, wait until the page has built ``keys`` again.

        A script can build a form after the load event: web components (
        Shoelace's controls appear 0.27 s after "load") and many single-page
        apps. Planned at once, such a page had no form, and the check said
        nothing about it. Up to ``RELOAD_WAIT_S``; then the plan sees what
        is there.
        """
        deadline = time.monotonic() + RELOAD_WAIT_S
        while True:
            found: set[str] = set()
            for frame in page.frames:
                with contextlib.suppress(Exception):
                    found.update(self._key(info) for info in await frame.evaluate(_COLLECT_JS))
            if keys <= found or time.monotonic() >= deadline:
                return
            await page.wait_for_timeout(200)

    async def _plan(
        self, page: Page, waiting: set[str], *, again: Set[str] = frozenset()
    ) -> list[tuple[int, int, dict[str, Any]]]:
        """The forms on the page not yet checked in this scan, marked as
        checked, and as ``waiting`` until each is done. ``again``: forms this page
        already marked, planned anew."""
        plan: list[tuple[int, int, dict[str, Any]]] = []
        planned: set[str] = set()
        for frame_index, frame in enumerate(page.frames):
            if frame is not page.main_frame:
                try:
                    if not await (await frame.frame_element()).is_visible():
                        continue
                except Exception as exc:
                    log.debug("forms.frame_skipped", error_type=type(exc).__name__)
                    continue
            try:
                forms = await frame.evaluate(_COLLECT_JS)
            except Exception as exc:
                if frame is page.main_frame:
                    raise  # Then nothing is known of the page's forms.
                self._not_run(page, f"Reading the forms in frame {frame_index}", exc)
                continue
            for form_index, info in enumerate(forms):
                key = self._key(info)
                if key in planned or (key in self._seen and key not in again):
                    continue
                planned.add(key)
                self._seen.add(key)
                waiting.add(key)
                plan.append((frame_index, form_index, info))
        return plan

    @staticmethod
    def _key(info: dict[str, Any]) -> str:
        fields = ",".join(f"{f['type']}:{f['label']}" for f in info["fields"])
        return f"{info['submit']}|{fields}"

    @staticmethod
    def _skip(info: dict[str, Any]) -> str | None:
        reason = skip_reason(
            has_password=info["hasPassword"],
            has_card=info["hasCard"],
            has_captcha=info["hasCaptcha"],
            is_search=info["isSearch"],
            has_submit=bool(info["submit"]),
            words=info["words"],
        )
        if reason is None and not any(f["empty"] for f in info["fields"]):
            # Submitting it would send values, which this check never does.
            reason = "nothing in the form is empty"
        return reason

    @staticmethod
    def _frame(page: Page, frame_index: int) -> Frame | None:
        frames = page.frames
        return frames[frame_index] if frame_index < len(frames) else None

    def _result(
        self, outcome: Any, reason: str, info: dict[str, Any], page: Page, frame_index: int
    ) -> FormResult:
        frame = self._frame(page, frame_index)
        return FormResult(
            outcome=outcome,
            reason=reason,
            form=info["label"][:120],
            selector=info["selector"],
            frame_url="" if frame is None or frame is page.main_frame else frame.url,
            submit=info["submit"][:300],
            snippet=info["snippet"],
        )

    async def _attempt(
        self,
        page: Page,
        frame: Frame,
        form_index: int,
        info: dict[str, Any],
        capture: Capture | None = None,
        *,
        may_send: bool = True,
    ) -> FormResult | None:
        # Collect again: a reload replaced the elements the plan described.
        forms = await frame.evaluate(_COLLECT_JS)
        if form_index >= len(forms) or self._key(forms[form_index]) != self._key(info):
            return None
        # Screenshots only of a form in the page itself: the capture finds the
        # element by selector on the page, and a form's selector is only good
        # within its own frame. Before the record and the watchers, so the
        # scroll it may need is not mistaken for anything the press did.
        shoot = capture if capture is not None and frame is page.main_frame else None
        before_png = await self._shot(shoot, page, info["selector"])
        before = await frame.evaluate(_SNAPSHOT_JS, form_index)
        await frame.evaluate(_ARM_JS, form_index)
        requests: list[float] = []
        dialogs: list[tuple[str, float]] = []
        submission = (
            Submission(info["action"], info["method"])
            if may_send and self._may_send(page, frame, info)
            else None
        )

        def on_request(request: Request) -> None:
            with contextlib.suppress(Exception):
                if request.frame.page != page:
                    return
                if submission is not None and (
                    submission.sent_at is not None or submission.matches(request)
                ):
                    # The submission let through, and the reply page's own
                    # requests (still guarded), are not the form trying to
                    # send itself some other way.
                    return
                if (
                    request.method not in {"GET", "HEAD", "OPTIONS"}
                    or request.is_navigation_request()
                ):
                    requests.append(time.time() * 1000)

        def on_dialog(dialog: Dialog) -> None:
            dialogs.append((dialog.message, time.time() * 1000))

        reply_status: list[int] = []
        reply_title = ""

        def on_response(response: Response) -> None:
            with contextlib.suppress(Exception):
                if (
                    submission is not None
                    and submission.sent_at is not None
                    and not reply_status
                    and response.request.is_navigation_request()
                    and response.frame == page.main_frame
                ):
                    reply_status.append(response.status)

        page.on("request", on_request)
        page.on("response", on_response)
        page.on("dialog", on_dialog)
        await self._hold_sends(page)
        try:
            async with exploration_guard(
                page, set(), DEFAULT_BLOCKED_LABELS, strict=True, submission=submission
            ):
                submit = await frame.evaluate_handle(
                    "i => window.__axcessForms[i].submit", form_index
                )
                element = submit.as_element()
                if element is None:
                    return None
                await element.click(timeout=3000)
                if submission is not None and submission.sent_at is not None:
                    self._sent += 1
                    with contextlib.suppress(Exception):
                        await page.wait_for_load_state("load", timeout=_REPLY_TIMEOUT_MS)
                await page.wait_for_timeout(self.settle_ms)
                # Hover and focus styles are not error marks.
                with contextlib.suppress(Exception):
                    await page.mouse.move(0, 0)
                    await frame.evaluate(
                        "() => document.activeElement && document.activeElement.blur()"
                    )
                    await page.wait_for_timeout(100)
                watched = await frame.evaluate(_DISARM_JS)
                after_selector = info["selector"]
                if submission is not None and submission.sent_at is not None:
                    # A new page: the site's reply. Find the form on it again
                    # by its fields and submit control, and record that copy.
                    with contextlib.suppress(Exception):
                        reply_title = await page.title()
                    replies = await frame.evaluate(_COLLECT_JS)
                    reply = next(
                        (i for i, r in enumerate(replies) if self._key(r) == self._key(info)),
                        None,
                    )
                    if reply is None:
                        result = self._result(
                            "not_applicable",
                            "Axcess sent the empty form, and the page the site sent back "
                            "does not show the form again",
                            info,
                            page,
                            0,
                        )
                        result.sent = True
                        result.reply_status = reply_status[0] if reply_status else None
                        result.reply_title = reply_title
                        result.before_png = before_png
                        return result
                    after = await frame.evaluate(_SNAPSHOT_JS, reply)
                    after_selector = replies[reply]["selector"]
                else:
                    await frame.evaluate("i => window.__axcessRebind(i)", form_index)
                    after = await frame.evaluate(_SNAPSHOT_JS, form_index)
                # Still inside the guard: nothing the page does meanwhile can
                # send or navigate.
                after_png = await self._shot(shoot, page, after_selector)
        finally:
            page.remove_listener("request", on_request)
            page.remove_listener("response", on_response)
            page.remove_listener("dialog", on_dialog)
            # A held send is the form trying to send itself, as a write is.
            requests.extend(await self._release_sends(page))

        attempt = _attempt_from(info, before, after, watched, requests, dialogs)
        outcome, reason, undescribed = classify(attempt)
        labels = {f["key"]: f["label"] or f"field {f['key'] + 1}" for f in info["fields"]}
        result = self._result(
            outcome, reason, info, page, page.frames.index(frame) if frame in page.frames else 0
        )
        # Once each: a set of radio buttons is one question with one name.
        result.fields_in_error = list(
            dict.fromkeys(labels[k] for k in (undescribed or attempt.marked))
        )
        result.messages = [m.text for m in attempt.messages][:10]
        result.unclear = list(attempt.unclear)
        result.sent = submission is not None and submission.sent_at is not None
        result.reply_status = reply_status[0] if reply_status else None
        result.reply_title = reply_title
        result.before_png = before_png
        result.after_png = after_png
        return result

    def _may_send(self, page: Page, frame: Frame, info: dict[str, Any]) -> bool:
        """Whether this form may be sent to the site, empty.

        Only when the person starting the scan allowed it, for a real form in
        the page itself (not a frame) whose every visible field is empty, that
        goes to this same site, by GET or POST, in this window, and within the
        scan's limit. The skip rules (sign-in, payment, CAPTCHA, search,
        delete) were already applied before any press.
        """
        if not self.send_empty or self._sent >= self.max_sends or frame is not page.main_frame:
            return False
        if not info.get("isForm") or not info.get("allEmpty") or info.get("newWindow"):
            return False
        if info.get("method") not in {"GET", "POST"}:
            return False
        try:
            action, here = urlsplit(info.get("action") or ""), urlsplit(page.url)
        except ValueError:
            return False
        return action.scheme in {"http", "https"} and (action.scheme, action.netloc) == (
            here.scheme,
            here.netloc,
        )

    @staticmethod
    async def _hold_sends(page: Page) -> None:
        """Hold socket sends and new sockets in every frame (``_HOLD_JS``)."""
        for frame in page.frames:
            with contextlib.suppress(Exception):
                await frame.evaluate(_HOLD_JS)

    @staticmethod
    async def _release_sends(page: Page) -> list[float]:
        """Undo the hold in every frame; when each send was tried, in ms."""
        tried: list[float] = []
        for frame in page.frames:
            with contextlib.suppress(Exception):
                tried.extend(float(t) for t in await frame.evaluate(_RELEASE_JS))
        return tried

    @staticmethod
    async def _shot(capture: Capture | None, page: Page, selector: str) -> bytes | None:
        """One screenshot of the form, or None; a failed capture never stops the check."""
        if capture is None or not selector:
            return None
        try:
            return await capture(page, selector)
        except Exception as exc:
            log.debug("forms.capture_failed", error_type=type(exc).__name__)
            return None


def _is_error_colour(colour: str) -> bool:
    """Red or orange, saturated enough to read as an error mark."""
    parts = colour[colour.find("(") + 1 : colour.rfind(")")].replace("/", ",").split(",")
    try:
        r, g, b = (float(p) for p in parts[:3])
        alpha = float(parts[3]) if len(parts) > 3 else 1.0
    except ValueError:
        return False
    if alpha < 0.3:
        return False
    hi, lo = max(r, g, b) / 255, min(r, g, b) / 255
    light = (hi + lo) / 2
    if hi == lo or not 0.2 <= light <= 0.94:
        return False
    sat = (hi - lo) / (1 - abs(2 * light - 1))
    # Pale tints (a pink field background) count only when strongly tinted;
    # beige and cream, at hue 40 to 60, are excluded by the hue test below.
    if sat < 0.4 or (light > 0.8 and sat < 0.6):
        return False
    rn, gn, bn = r / 255, g / 255, b / 255
    if hi == rn:
        hue = (60 * ((gn - bn) / (hi - lo))) % 360
    elif hi == gn:
        hue = 60 * ((bn - rn) / (hi - lo)) + 120
    else:
        hue = 60 * ((rn - gn) / (hi - lo)) + 240
    return hue <= 40 or hue >= 340


_ERROR_CLASS = ("error", "invalid", "danger", "has-error", "is-error", "is-invalid")


# A requirement hint ("Required", "* mandatory"), the first undecided kind.
# Not every error word: a radio group's question ("Choose a plan") turning
# red is the group marked in error, a clear failure (case f10).
_REQUIREMENT = re.compile(r"\b(required|mandatory|obligatory)\b", re.IGNORECASE)


def _unclear_signs(before: dict[str, Any], after: dict[str, Any]) -> tuple[str, ...]:
    """Which of the four undecided kinds of page this press showed.

    Each is a failure by the check's rule that an expert may judge
    otherwise (docs/internal/form-error-check.md, "Decide the four
    ambiguous cases"), so a failure with any of them is reported Not sure.
    """
    signs: list[str] = []
    old = {(t["text"], tuple(t.get("fields", []))): t.get("colour", "") for t in before["texts"]}
    for t in after["texts"]:
        was = old.get((t["text"], tuple(t.get("fields", []))))
        if (
            was is not None
            and not _is_error_colour(was)
            and _is_error_colour(t.get("colour", ""))
            and _REQUIREMENT.search(t["text"])
        ):
            signs.append(f'text that was already shown ("{t["text"][:60]}") turned an error colour')
            break
    if set(after.get("unseen", [])) - set(before.get("unseen", [])):
        signs.append("text only screen readers get appeared")
    # The reply page after a send can hold another number of fields.
    placeholders = zip(before.get("placeholders", []), after.get("placeholders", []), strict=False)
    if any(a != b for a, b in placeholders):
        signs.append("a field's placeholder text changed")
    if set(after.get("alts", [])) - set(before.get("alts", [])):
        signs.append("a picture with alt text appeared")
    return tuple(signs)


def _attempt_from(
    info: dict[str, Any],
    before: dict[str, Any],
    after: dict[str, Any],
    watched: dict[str, Any],
    requests: list[float],
    dialogs: list[tuple[str, float]],
) -> Attempt:
    first_request = min(requests) if requests else None
    states: list[FieldState] = []
    marked: list[int] = []
    for meta, old, new in zip(info["fields"], before["fields"], after["fields"], strict=False):
        newly_invalid = new["ariaInvalid"] and not old["ariaInvalid"]
        # Colours present now that were not before, counted as a multiset, so
        # a new red icon inside the field's group counts as well as a border
        # that changed colour.
        appeared = Counter(new["colours"]) - Counter(old["colours"])
        colour = any(_is_error_colour(c) for c in appeared)
        gained = set(new["classes"].lower().split()) - set(old["classes"].lower().split())
        error_class = any(any(word in cls for word in _ERROR_CLASS) for cls in gained)
        states.append(
            FieldState(
                meta["key"],
                meta["label"],
                new["ariaInvalid"],
                error_colour=colour,
                error_class=error_class,
            )
        )
        if newly_invalid or colour or error_class:
            marked.append(meta["key"])

    existing = set(before["all"])
    messages: dict[tuple[str, tuple[int, ...]], Message] = {}

    def add(item: dict[str, Any], when: float | None) -> None:
        text = item["text"]
        # Words already visible before the press are not new, so text that
        # only moved or was redrawn is not taken for a message, unless the
        # page revealed this very element (``revealed``, see ``_ARM_JS``).
        if not text or (text in existing and not item.get("revealed")):
            return
        fields = tuple(sorted(item.get("fields", [])))
        key = (text, fields)
        early = first_request is None or (when is not None and when < first_request)
        old = messages.get(key)
        if old is None or (early and not old.before_request):
            colour = _is_error_colour(item.get("colour", ""))
            messages[key] = Message(
                text,
                fields,
                item.get("announced", False),
                early,
                colour,
                item.get("linked", False),
                item.get("inForm", False),
            )

    for item in watched["texts"]:
        add(item, item["t"])
    for item in after["texts"]:
        # Seen only after settling: before the first request only if the
        # watcher also saw it in time (added above); otherwise unknown.
        add(item, None)
    for text, when in dialogs:
        add({"text": text, "announced": True}, when)

    return Attempt(
        unclear=_unclear_signs(before, after),
        fields=tuple(states),
        marked=tuple(marked),
        messages=tuple(messages.values()),
        # Only a real submit of a form without novalidate shows the browser's
        # message; otherwise the invalid events came from checkValidity().
        native_invalid=() if info["noValidate"] else tuple(sorted(set(watched["invalid"]))),
        blocked_request=bool(requests),
    )
