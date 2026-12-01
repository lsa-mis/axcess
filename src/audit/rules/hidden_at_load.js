// Is an element hidden when the page loads, and can a screen reader still read it?
//
// The one rule for "hidden" in Axcess. Two places run this same file:
//
// * the page inspector (frontend/src/lib/highlightTargets.ts imports it), on
//   the saved copy with its own changes taken off for the moment it measures,
//   for the "Where the box is" note;
// * the server (audit/linked_files/hidden_links.py reads it), on the saved
//   copy drawn offline, for the "How it appears" label on a document's page.
//
// So the table and the inspector can never disagree about which links are
// hidden. Keep it plain browser JavaScript with no imports, and keep the one
// `export { ... }` line at the end: the server removes that line and runs the
// rest as a function body, with the page's own scripts off.
//
// What counts. An element is hidden when a person cannot see it on the page
// as it loaded, whatever the cause. Each cause found is listed, by key:
//
//   display-none       it or an element around it is `display: none`
//   closed-details     it is inside a closed <details> section, not in its summary
//   visibility-hidden  `visibility: hidden` (or `collapse`)
//   clipped            an element around it with `overflow: hidden` (or `clip`)
//                      cuts it off entirely, as a closed menu that is 1 pixel tall
//   off-screen         placed wholly above or left of the page, where no scrolling reaches
//   transparent        it or an element around it has `opacity: 0`
//   tiny               1 pixel or smaller, as the "visually hidden" pattern
//
// Screen readers skip the first three: the browser leaves such an element
// out of what it gives assistive technology. They still read the other four,
// which only stop the element being drawn, and a keyboard can still reach a
// link hidden that way. An element under `aria-hidden="true"` or `inert` is
// skipped by screen readers too.

const HIDDEN_CAUSE_TERMS = {
  "display-none": "display: none",
  "closed-details": "closed <details>",
  "visibility-hidden": "visibility: hidden",
  clipped: "overflow: hidden",
  "off-screen": "off-screen position",
  transparent: "opacity: 0",
  tiny: "1 pixel or smaller",
};

// The causes that also hide an element from screen readers.
const SKIPPED_BY_SCREEN_READERS = ["display-none", "closed-details", "visibility-hidden"];

// Run `measure` with CSS transitions and animations off for the elements
// `selector` matches, then put them back. The page as it loaded is judged by
// its settled styles: a transition still running (a menu fading out) or an
// entrance animation not yet played would report a value the page does not
// keep. The inspector needs this most: putting back the page's own styles
// for the moment it measures starts the page's transitions, and a menu that
// animates `visibility` then still reads `visible`.
function withoutMotion(doc, selector, measure) {
  const off = doc.createElement("style");
  off.textContent = `${selector}{transition:none!important;animation:none!important}`;
  (doc.head || doc.documentElement).appendChild(off);
  try {
    return measure();
  } finally {
    off.remove();
  }
}

function hiddenAtLoad(el) {
  const view = el.ownerDocument.defaultView;
  const style = (node) => view.getComputedStyle(node);
  const causes = [];

  for (let node = el; node; node = node.parentElement) {
    if (style(node).display === "none") {
      causes.push("display-none");
      break;
    }
  }
  for (let node = el.parentElement; node; node = node.parentElement) {
    if (node.tagName === "DETAILS" && !node.hasAttribute("open")) {
      const summary = Array.from(node.children).find((child) => child.tagName === "SUMMARY");
      if (!summary || !summary.contains(el)) {
        causes.push("closed-details");
        break;
      }
    }
  }
  // An element that is not drawn at all has no place or size to judge.
  if (causes.length === 0) {
    const own = style(el);
    if (own.visibility === "hidden" || own.visibility === "collapse") causes.push("visibility-hidden");
    let opacity = 1;
    for (let node = el; node; node = node.parentElement) opacity *= parseFloat(style(node).opacity);
    const area = drawnArea(el);
    if (area && isClipped(el, area, style)) causes.push("clipped");
    if (area && area.right <= -view.scrollX && area.right - area.left > 0) causes.push("off-screen");
    else if (area && area.bottom <= -view.scrollY && area.bottom - area.top > 0) causes.push("off-screen");
    if (opacity === 0) causes.push("transparent");
    if (!area || (area.right - area.left <= 1 && area.bottom - area.top <= 1)) causes.push("tiny");
  }

  let screenReader = !causes.some((cause) => SKIPPED_BY_SCREEN_READERS.includes(cause));
  if (el.closest('[aria-hidden="true"], [inert]')) screenReader = false;
  return { hidden: causes.length > 0, screenReader, causes };
}

// The rectangle the element and its content cover, or null when it covers
// nothing. A link around a block (a card) can have an empty box of its own
// while its content is drawn, so the content counts too.
function drawnArea(el) {
  const rects = Array.from(el.getClientRects());
  const range = el.ownerDocument.createRange();
  range.selectNodeContents(el);
  rects.push(...Array.from(range.getClientRects()));
  const drawn = rects.filter((rect) => rect.width > 0 || rect.height > 0);
  if (drawn.length === 0) return null;
  return {
    left: Math.min(...drawn.map((rect) => rect.left)),
    top: Math.min(...drawn.map((rect) => rect.top)),
    right: Math.max(...drawn.map((rect) => rect.right)),
    bottom: Math.max(...drawn.map((rect) => rect.bottom)),
  };
}

// True when an element around `el` that clips what overflows it leaves none
// of `area` showing. Only the elements `el` is laid out inside are followed
// (its containing blocks): an absolutely placed menu escapes a clipping
// element that is not placed, and a fixed one escapes them all. The page's
// root and body scroll the window, so they never clip.
function isClipped(el, area, style) {
  const root = el.ownerDocument.documentElement;
  const body = el.ownerDocument.body;
  for (let node = containingBlock(el, style); node; node = containingBlock(node, style)) {
    if (node === root || node === body) break;
    const s = style(node);
    if (s.display === "contents" || s.display === "inline") continue;
    const clipX = s.overflowX === "hidden" || s.overflowX === "clip";
    const clipY = s.overflowY === "hidden" || s.overflowY === "clip";
    if (!clipX && !clipY) continue;
    const box = node.getBoundingClientRect();
    const left = box.left + node.clientLeft;
    const top = box.top + node.clientTop;
    const right = left + node.clientWidth;
    const bottom = top + node.clientHeight;
    if (clipX && (area.right <= left || area.left >= right)) return true;
    if (clipY && (area.bottom <= top || area.top >= bottom)) return true;
  }
  return false;
}

function containingBlock(el, style) {
  const position = style(el).position;
  if (position === "fixed") return null;
  let node = el.parentElement;
  if (position === "absolute") {
    while (node && style(node).position === "static" && style(node).transform === "none") {
      node = node.parentElement;
    }
  }
  return node;
}

export { hiddenAtLoad, withoutMotion, HIDDEN_CAUSE_TERMS };
