"""One way to name an element with a CSS selector, inside the page.

The markup check, the form error check and Click-Through each built this
selector with their own copy of the same loop, and the copies had drifted:

- The markup and form error checks used an element's ``id`` even when the
  page repeats it, a common real-page mistake. ``#menu`` then names the
  first element with that ``id``, which may not be this one. Click-Through
  used an ``id`` only when it is unique, which is right everywhere.
- The markup and form error checks stop climbing once the selector matches
  this element alone: short, and right for a report, whose saved copy keeps
  the same page code. Click-Through climbs to the top of the page, because it
  looks controls up again after clicks have added elements: a short selector
  that was unique before a click can match a new element after it.

``ELEMENT_PATH_JS`` defines ``elementPath(el, untilUnique)`` with both: an
``id`` only when unique, and ``untilUnique`` for the early stop. It is a
statement for the inside of a script's own function, so the page never
gets a global of Axcess's.
"""

from __future__ import annotations

ELEMENT_PATH_JS = r"""
  const elementPath = (el, untilUnique) => {
    const parts = [];
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
      if (n.id && document.querySelectorAll('#' + CSS.escape(n.id)).length === 1) {
        parts.unshift('#' + CSS.escape(n.id));
        break;
      }
      let i = 1;
      for (let p = n.previousElementSibling; p; p = p.previousElementSibling) {
        if (p.tagName === n.tagName) i++;
      }
      parts.unshift(n.tagName.toLowerCase() + ':nth-of-type(' + i + ')');
      if (untilUnique && n !== el && document.querySelectorAll(parts.join(' > ')).length === 1) {
        break;
      }
    }
    return parts.join(' > ');
  };
"""
