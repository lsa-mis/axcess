"""The part of a page that a click opened, and which checks have work to do there.

Click-Through opens page states: a menu, a dialog, a panel. The page's other
checks run in those states too (``audit.analyzer.state_checks``), and three
questions decide how:

- **What did this click open?** Elements that can be seen now and could not be
  seen just before the click. ``note_shown`` remembers the before,
  ``look_at_revealed`` compares. An element the click merely changed (its
  ``aria-expanded``, say) is not part of it.
- **Does a check have anything to do there?** (:class:`Needs`) A panel with
  nothing to focus needs no keyboard check, and one with no video or sound no
  motion check. This look costs a few milliseconds; the checks it saves cost
  hundreds. It only ever rules a check out when that check could find nothing:
  each rule here is at least as wide as what its check reads.
- **How does a check stay inside that part?** ``only_revealed`` turns a filter
  on for the block, and each check's page script asks ``inScope(el)``
  (``SCOPE_JS``). Without it, a check with a limit of five results spends them
  on the page around the dialog, which the check of the loaded page has already
  reported, and the focus check reports everything a dialog rightly covers.

The marks live on ``window`` and go when the page is loaded again.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from playwright.async_api import Page

# For the inside of a check's own page script.
#   inScope(el)   whether the check may report ``el``: always, except inside
#                 ``only_revealed``, where it must be in the part a click opened.
#   scoped(list)  the elements of ``list`` it may report, as an array.
SCOPE_JS = r"""
  const inScope = (el) => {
    if (!window.__axcessOnlyRevealed) return true;
    const parts = window.__axcessRevealed || [];
    for (let n = el; n; n = n.parentNode || n.host) if (parts.includes(n)) return true;
    return false;
  };
  const scoped = (list) => Array.from(list).filter(inScope);
"""

# Every element that can be seen, open shadow roots included, in page order.
# Not only ``checkVisibility``: a closed panel is often a box of no height
# that cuts off its content, and a closed side menu one that is moved out
# past the page's left or top edge. Neither can be scrolled to.
_SEEN_JS = r"""
  const seen = () => {
    const out = [];
    const walk = (el) => {
      if (['SCRIPT', 'STYLE', 'TEMPLATE', 'NOSCRIPT', 'HEAD'].includes(el.tagName)) return;
      const style = getComputedStyle(el);
      if (style.display === 'none') return;
      const box = el.getBoundingClientRect();
      if (style.display !== 'contents') {
        if (parseFloat(style.opacity) === 0) return;
        const cuts = style.overflowX !== 'visible' && style.overflowY !== 'visible';
        if (cuts && (box.width <= 1 || box.height <= 1)) return;
        const away = box.width > 0 && box.height > 0 &&
          (box.right + scrollX <= 0 || box.bottom + scrollY <= 0);
        if (away && style.position !== 'static') return;
        if (box.width > 0 && box.height > 0 && style.visibility === 'visible') out.push(el);
      }
      if (el.shadowRoot) for (const child of el.shadowRoot.children) walk(child);
      for (const child of el.children) walk(child);
    };
    if (document.body) walk(document.body);
    return out;
  };
"""

_NOTE_JS = (
    "() => {"
    + _SEEN_JS
    + """
  window.__axcessShown = new WeakSet(seen());
  window.__axcessRevealed = null;
}"""
)

# What a keyboard can reach, and a frame or a web component, whose inside
# cannot be read from here and may hold such a thing.
_FOCUSABLE = (
    "a[href], area[href], button, input:not([type=hidden]), select, textarea, summary, "
    "[tabindex], [contenteditable], audio[controls], video[controls], iframe, object, embed"
)
_MEDIA = "video, audio, marquee"
_FIELDS = "input:not([type=hidden]), select, textarea, [contenteditable]"

_LOOK_JS = (
    "([focusable, media, fields]) => {"
    + _SEEN_JS
    + r"""
  const before = window.__axcessShown;
  if (!before) return null;
  const opened = seen().filter((el) => !before.has(el));
  const all = new Set(opened);
  const roots = opened.filter((el) => !all.has(el.parentNode) && !all.has(el.parentNode?.host));
  window.__axcessRevealed = roots;
  const component = (el) => el.tagName.includes('-');
  const words = (el) => [...el.childNodes].some((n) => n.nodeType === 3 && n.nodeValue.trim());
  // Media can be there without a box: a sound without controls has none.
  const holds = (sel) => roots.some((el) => el.matches(sel) || el.querySelector(sel));
  const sheets = [...document.styleSheets].map((s) => s.href || '').join(' ');
  const digest = (text) => {
    let hash = 0;
    for (let i = 0; i < text.length; i++) hash = ((hash << 5) - hash + text.charCodeAt(i)) | 0;
    return hash + ':' + text.length;
  };
  return {
    parts: roots.length,
    focusable: opened.some((el) => el.matches(focusable) || component(el)),
    media: holds(media),
    text: opened.some((el) => words(el) || component(el)),
    fields: opened.some((el) => el.matches(fields) || component(el)),
    fingerprint: digest(sheets + roots.map((el) => el.outerHTML).join('\n')),
    shape: digest(opened.map((el) => [el.tagName, el.getAttribute('class'),
      el.getAttribute('role'), el.getAttribute('type')].join(' ')).join('\n')),
  };
}"""
)

_STILL_OPEN_JS = (
    "() => {"
    + _SEEN_JS
    + """
  const parts = window.__axcessRevealed || [];
  const now = new Set(seen());
  return parts.length > 0 && parts.every((el) => now.has(el));
}"""
)

_PAGE_FOCUSABLE_JS = r"""
(focusable) => !!document.querySelector(focusable) ||
  [...document.querySelectorAll('*')].some((el) => el.shadowRoot || el.tagName.includes('-'))
"""


@dataclass(frozen=True)
class Needs:
    """What a click opened holds, so which checks could find something in it."""

    #: Something Tab can stop at: the keyboard and focus checks.
    focusable: bool = False
    #: A video, a sound or a marquee: the motion check.
    media: bool = False
    #: Text: the zoom and layout check.
    text: bool = False
    #: A field: the form error check.
    fields: bool = False
    #: The same for two states that hold the same page code under the same
    #: style sheets, on whichever page of the site they are.
    fingerprint: str = ""
    #: The same for two states built alike, whatever their words: the "Edit"
    #: dialog of each row in a table.
    shape: str = ""


async def page_has_focusable(page: Page) -> bool:
    """Whether Tab may stop anywhere on the loaded page. True when unsure."""
    try:
        return bool(await page.evaluate(_PAGE_FOCUSABLE_JS, _FOCUSABLE))
    except Exception:
        return True


async def note_shown(page: Page) -> None:
    """Remember what can be seen now, right before a click. Never raises."""
    with contextlib.suppress(Exception):
        await page.evaluate(_NOTE_JS)


async def note_nothing_shown(page: Page) -> None:
    """Call all of the page new: a click opened it in the tab. Never raises."""
    with contextlib.suppress(Exception):
        await page.evaluate("() => { window.__axcessShown = new WeakSet(); }")


async def look_at_revealed(page: Page) -> Needs | None:
    """What can be seen now and could not at ``note_shown``.

    None when the click opened nothing, or the page could not say.
    """
    try:
        raw: Any = await page.evaluate(_LOOK_JS, [_FOCUSABLE, _MEDIA, _FIELDS])
    except Exception:
        return None
    if not isinstance(raw, dict) or not raw.get("parts"):
        return None
    return Needs(
        focusable=bool(raw.get("focusable")),
        media=bool(raw.get("media")),
        text=bool(raw.get("text")),
        fields=bool(raw.get("fields")),
        fingerprint=str(raw.get("fingerprint") or ""),
        shape=str(raw.get("shape") or ""),
    )


async def still_open(page: Page) -> bool:
    """Whether everything the click opened can still be seen."""
    try:
        return bool(await page.evaluate(_STILL_OPEN_JS))
    except Exception:
        return False


@contextlib.asynccontextmanager
async def only_revealed(page: Page) -> AsyncIterator[None]:
    """For the block, checks on ``page`` report only what the click opened."""
    await page.evaluate("() => { window.__axcessOnlyRevealed = true; }")
    try:
        yield
    finally:
        with contextlib.suppress(Exception):
            await page.evaluate("() => { delete window.__axcessOnlyRevealed; }")
