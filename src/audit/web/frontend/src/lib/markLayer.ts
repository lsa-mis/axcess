/**
 * The marks on every flagged element in the saved copy but the one the reader
 * is on: the check mark on a checked one, and the yellow ring round a group
 * (``markLook`` says what each means). And which element a press is for.
 *
 * Drawn over the page, in one layer, not on the elements. A part of the page
 * that cuts off what does not fit (``overflow: hidden``) would cut the ring off
 * too, an image cannot hold a check mark, and the page is dimmed round the
 * element the reader is on. The line itself stays on the element, in the saved
 * copy's own page code, so it shows even when this cannot run.
 *
 * The rings are under all the lines: in a menu, one element's ring reaches over
 * the next one's edge, and would hide its line.
 *
 * Nothing in the layer makes the page larger (``contain: layout``). A ring round
 * a link at the page's right edge made it 3px wider, so a scroll bar came at the
 * bottom of the saved copy whenever Manual review was opened.
 *
 * It is in a shadow root, which the page's own rules do not reach. One for every
 * ``div``, such as a white background or a largest width, would hide the text
 * under a ring, or the ring.
 *
 * It is hidden from screen readers, as the numbered box is: what the look says,
 * Manual review says in words for the element the reader is on.
 */

import {
  drawLine,
  FOCUSABLE,
  HIGHLIGHT_CLASS,
  isWholePage,
  onPage,
  shownParts,
  type Shown,
  type ShownPart,
} from "./highlightTargets";
import {
  BOX_OUT,
  CHECKED,
  CHECKED_LINE,
  checkMark,
  CHECK_SIZE,
  CURRENT,
  CURRENT_LINE,
  FLAGGED_LINE,
  LAYER,
  type MarkLook,
  POINTED,
  RING,
  RING_WIDTH,
  setStyles,
  WHITE_IN_GAPS,
  WHITE_ROUND,
} from "./markLook";

/** What is drawn for one element, and where the element was then. */
type Drawn = { look: string; at: ShownPart; shown: Shown; rings: HTMLElement[]; lines: HTMLElement[]; check?: HTMLElement };

type Layer = {
  marks: HTMLElement[];
  looks: MarkLook[];
  drawn: Map<HTMLElement, Drawn>;
  /** The inspector's next look at it, or 0 when there is nothing to follow. */
  frame: number;
  follow: () => void;
};

const layers = new WeakMap<Document, Layer>();
/** Each element is measured in full once in so many frames, about a second,
 *  even when it has not moved: what cuts it off can have. */
const FULL_LOOK = 60;
/** How wide the line is, inside the element's edge, and the ring's navy edge. */
const LINE = 2;
const EDGE = 1;

/** The flagged elements in the saved copy, in its order: the stepper's. */
export function flaggedIn(doc: Document): HTMLElement[] {
  return layers.get(doc)?.marks ?? Array.from(doc.querySelectorAll<HTMLElement>(`.${HIGHLIGHT_CLASS}`));
}

/**
 * Give every flagged element in the saved copy its look, in its order, and keep
 * what is drawn over them with them as the page moves.
 */
export function showLooks(doc: Document, looks: MarkLook[]): void {
  if (!doc.defaultView) return;
  const layer = layers.get(doc) ?? startLayer(doc);
  layer.looks = looks;
  layer.marks.forEach((mark, i) => {
    const checked = looks[i]?.checked ?? false;
    if (mark.hasAttribute(CHECKED) === checked) return;
    mark.toggleAttribute(CHECKED, checked);
    drawLine(mark);
  });
  if (layer.frame === 0) layer.follow();
}

function startLayer(doc: Document): Layer {
  const root = doc.createElement("div");
  root.id = "axcess-marks";
  root.setAttribute("aria-hidden", "true");
  setStyles(root, {
    all: "initial",
    display: "block",
    position: "absolute",
    left: "0",
    top: "0",
    width: "0",
    height: "0",
    contain: "layout",
    "pointer-events": "none",
    "z-index": LAYER.marks,
  });
  const shadow = root.attachShadow({ mode: "open" });
  const rings = shadow.appendChild(doc.createElement("div"));
  const lines = shadow.appendChild(doc.createElement("div"));
  doc.documentElement.appendChild(root);

  const layer: Layer = { marks: flaggedIn(doc), looks: [], drawn: new Map(), frame: 0, follow: () => undefined };
  if (doc.defaultView) showOnAnyColor(layer.marks, doc.defaultView);
  let turn = 0;
  // Every frame, not on events, as the numbered box does, and for its reasons
  // (``spotlight``). The frames are the inspector's own, and stop with the
  // saved copy: one that was replaced or closed has no window. An element that
  // has not moved costs one measurement, and only those in or near the view
  // have one in every frame. The others have theirs with their full look, or
  // when a panel inside the page is scrolled or the page gets a new size: that
  // can bring them into view. Scrolling the page itself moves none of them on it.
  let moved = false;
  const measureAll = (event: Event) => {
    if (event.target !== doc) moved = true;
  };
  doc.addEventListener("scroll", measureAll, true);
  doc.defaultView?.addEventListener("resize", measureAll);
  layer.follow = () => {
    layer.frame = 0;
    const view = doc.defaultView;
    if (!view || !root.isConnected) return;
    turn += 1;
    const all = moved;
    moved = false;
    const near = nearView(view);
    let following = false;
    layer.marks.forEach((mark, i) => {
      const look = layer.looks[i];
      const was = layer.drawn.get(mark);
      if (mark.hasAttribute(CURRENT) || !(look?.checked || look?.grouped)) {
        if (was) erase(was);
        layer.drawn.delete(mark);
        return;
      }
      following = true;
      const now = `${look.checked} ${look.grouped} ${mark.hasAttribute(POINTED)}`;
      const asBefore = was?.look === now && (turn + i) % FULL_LOOK !== 0;
      if (asBefore && !all && !near(was.at)) return;
      const at = place((was?.shown.on ?? mark).getBoundingClientRect(), view);
      if (asBefore && samePlace(was.at, at)) return;
      const shown = shownParts(mark, was?.shown);
      const next: Drawn = was ?? { look: now, at, shown, rings: [], lines: [] };
      layer.drawn.set(mark, Object.assign(next, { look: now, at, shown }));
      draw(next, look, mark.hasAttribute(POINTED), view);
    });
    if (following) layer.frame = requestAnimationFrame(layer.follow);
  };

  const erase = (one: Drawn) => {
    for (const el of [...one.rings, ...one.lines, one.check]) el?.remove();
  };

  const draw = (one: Drawn, look: MarkLook, pointed: boolean, view: Window) => {
    const parts = one.shown.parts.map((part) => onPage(part, view));
    const pieces = (list: HTMLElement[], into: HTMLElement, wanted: number) => {
      while (list.length > wanted) list.pop()?.remove();
      while (list.length < wanted) list.push(into.appendChild(doc.createElement("div")));
      return list;
    };
    const fixed = { position: "absolute", "box-sizing": "border-box" };
    // The ring covers the element's own line, which the page's dimming dims,
    // so the line is drawn again over it.
    pieces(one.rings, rings, look.grouped ? parts.length : 0).forEach((ring, i) =>
      setStyles(ring, {
        ...fixed,
        ...box(parts[i], RING_WIDTH),
        border: `${RING_WIDTH + LINE}px solid ${RING}`,
        "border-radius": "4px",
        outline: `${EDGE}px solid ${CURRENT_LINE}`,
      }),
    );
    pieces(one.lines, lines, look.grouped ? parts.length : 0).forEach((line, i) =>
      setStyles(line, {
        ...fixed,
        // Thicker under the pointer: over the ring, not into the element.
        ...box(parts[i], pointed ? LINE : 0),
        border: `${pointed ? LINE * 2 : LINE}px ${look.checked ? `solid ${CHECKED_LINE}` : `dashed ${FLAGGED_LINE}`}`,
      }),
    );
    if (!look.checked || parts.length === 0) {
      one.check?.remove();
      one.check = undefined;
      return;
    }
    one.check ??= lines.appendChild(checkMark(doc));
    const [first] = parts;
    // The page's own edge, not the view's: on a page wider than the view, the
    // check mark of an element further right was left alone at the view's edge.
    const edge = doc.documentElement.scrollWidth - CHECK_SIZE - 2;
    setStyles(one.check, {
      left: `${Math.min(first.left + first.width - 4, edge)}px`,
      top: `${Math.max(first.top - CHECK_SIZE + 4, 2)}px`,
    });
  };

  layers.set(doc, layer);
  return layer;
}

/**
 * White beside the line of each element (``markLook`` says why and where). Once for a
 * saved copy, and only here: it is added to the shadows that the page gives the
 * element, which are known once the copy is on the screen. All are read before any is
 * set, or the browser would work out the page's styles again for each.
 */
function showOnAnyColor(marks: HTMLElement[], view: Window): void {
  const lined = marks.filter((mark) => !isWholePage(mark));
  const shadows = lined.map((mark) => {
    const { backgroundColor, backgroundImage, boxShadow, display } = view.getComputedStyle(mark);
    const plain = backgroundColor === "rgba(0, 0, 0, 0)" && backgroundImage === "none";
    const inGaps = display === "inline" && plain ? "none" : WHITE_IN_GAPS;
    return [WHITE_ROUND, inGaps, boxShadow].filter((shadow) => shadow !== "none").join(", ");
  });
  lined.forEach((mark, i) => setStyles(mark, { "box-shadow": shadows[i] }));
}

/** ``part`` with ``out`` pixels more on every side, as styles. */
function box(part: ShownPart, out: number): Record<string, string> {
  return {
    left: `${part.left - out}px`,
    top: `${part.top - out}px`,
    width: `${part.width + out * 2}px`,
    height: `${part.height + out * 2}px`,
  };
}

function place(rect: DOMRect, view: Window): ShownPart {
  return { left: rect.left + view.scrollX, top: rect.top + view.scrollY, width: rect.width, height: rect.height };
}

/** Whether a place on the page is in the view, or less than another view away from it. */
function nearView({ scrollX, scrollY, innerWidth, innerHeight }: Window): (at: ShownPart) => boolean {
  return ({ left, top, width, height }) =>
    left < scrollX + innerWidth * 2 &&
    left + width > scrollX - innerWidth &&
    top < scrollY + innerHeight * 2 &&
    top + height > scrollY - innerHeight;
}

function samePlace(a: ShownPart, b: ShownPart): boolean {
  return (
    Math.abs(a.left - b.left) < 0.5 &&
    Math.abs(a.top - b.top) < 0.5 &&
    Math.abs(a.width - b.width) < 0.5 &&
    Math.abs(a.height - b.height) < 0.5
  );
}

/** The smallest a press can hit, in pixels: SC 2.5.5 Target Size (Enhanced), Level AAA. */
const TARGET = 44;

/** What still works in the saved copy, though it runs no scripts: fields, list
 *  boxes, ``<details>``, players, and what opens a popover. Not a link, which
 *  would replace the copy with the live site, nor any other button, which does
 *  nothing there. */
const WORKS = [
  "input:not([type=button], [type=submit], [type=reset], [type=image])",
  "select, textarea, label, summary, audio, video",
  "[contenteditable]:not([contenteditable=false])",
  "[popovertarget], [commandfor]",
].join();

/** The page's own link or control that a press on ``target`` is on, and the same
 *  as ``working`` when it still works. A link without an address looks like one. */
function controlAt(target: EventTarget | null): { control: HTMLElement | null; working: HTMLElement | null } {
  const control = closest(target, `a, ${FOCUSABLE}, ${WORKS}`);
  return { control, working: control?.matches(WORKS) ? control : null };
}

/** Whether ``control`` is in ``mark``, and is not ``mark`` itself. */
function isIn(control: HTMLElement | null, mark: HTMLElement): boolean {
  return control !== null && control !== mark && mark.contains(control);
}

/**
 * Which flagged element a press on ``target``, at this point of the frame's
 * view, is for, by its place among them, or null for none. What is drawn round
 * one is part of it: the box of the one the reader is on, or a ring. A small one
 * takes presses round it too, up to 44px across. Neither takes one that lands on
 * another link or control. Where several could take it, the one it is on wins,
 * then the nearest, then the smallest: the inner one of two that are nested.
 *
 * A control that still works in the copy keeps its press when it is in a flagged
 * part of the page, such as a form, or on one, such as a picture with a search
 * field over it. One under a smaller flagged element does not: that is a label
 * that a page lays over its field.
 */
export function flaggedAt(doc: Document, x: number, y: number, target: EventTarget | null): number | null {
  const { control, working } = controlAt(target);
  const room = working?.getBoundingClientRect();
  const itsSize = room ? room.width * room.height : Infinity;
  const looks = layers.get(doc)?.looks ?? [];
  let best: { index: number; away: number; size: number } | null = null;
  flaggedIn(doc).forEach((mark, index) => {
    if (isIn(working, mark)) return;
    const out = mark.hasAttribute(CURRENT) ? BOX_OUT + RING_WIDTH : looks[index]?.grouped ? RING_WIDTH + EDGE : 0;
    // Most are nowhere near, and one measurement says so. One without a box of
    // its own is marked somewhere else (``boxPlace``).
    const own = mark.getBoundingClientRect();
    if (own.width > 0 && own.height > 0 && mark.tagName.toLowerCase() !== "area" && reach(own, x, y, out) === null) return;
    const onAnother = control !== null && !control.contains(mark) && !mark.contains(control);
    for (const part of shownParts(mark).parts) {
      const away = reach(part, x, y, out);
      if (away === null || (away > 0 && onAnother)) continue;
      const size = part.width * part.height;
      if (onAnother && size > itsSize) continue;
      if (!best || away < best.away || (away === best.away && size < best.size)) best = { index, away, size };
    }
  });
  return (best as { index: number } | null)?.index ?? null;
}

/** How far the point is from ``part``, or null when it is too far for a press:
 *  outside what is drawn round it (``out`` pixels) and outside its 44px. */
function reach(part: ShownPart, x: number, y: number, out: number): number | null {
  const beside = Math.max(part.left - x, x - part.left - part.width, 0);
  const above = Math.max(part.top - y, y - part.top - part.height, 0);
  if (beside > Math.max(out, (TARGET - part.width) / 2) || above > Math.max(out, (TARGET - part.height) / 2)) return null;
  return Math.hypot(beside, above);
}

/** The flagged element that ``target`` is, or is in: for a press by keyboard.
 *  Not the whole page: it has no outline to press, and everything is in it. Nor
 *  one with a control in it that still works, as in ``flaggedAt``. */
export function flaggedAround(doc: Document, target: EventTarget | null): number | null {
  const mark = closest(target, `.${HIGHLIGHT_CLASS}`);
  if (!mark || isWholePage(mark) || isIn(controlAt(target).working, mark)) return null;
  const index = flaggedIn(doc).indexOf(mark);
  return index === -1 ? null : index;
}

/** The nearest such element that ``target`` is, or is in. Checked by its method:
 *  the element is the frame's, whose Element is not this one. */
function closest(target: EventTarget | null, selector: string): HTMLElement | null {
  return (target as Element | null)?.closest?.<HTMLElement>(selector) ?? null;
}

/**
 * Let the outlines in the saved copy be pressed: ``press.current`` gets the
 * element's place among them. It is null while a press would do nothing.
 *
 * - A click, not the press down, so moving away before letting go takes it back
 *   (SC 2.5.2 Pointer Cancellation, Level A). Text can still be selected: the
 *   click at the end of that goes nowhere, nor does one with a modifier key.
 *   Text that was selected before does not stop a press.
 * - Enter works on a flagged element with focus, also on one that is no link or
 *   button: focus comes to it from the app (``focusInCopy``). A click made by
 *   keyboard or by a screen reader has no place, so the element it is on counts.
 * - What the page itself would do with the press is left out: following a link
 *   would replace the saved copy with the live site. Not so for a control that
 *   still works in the copy and is only in, or on, a flagged part of the page
 *   (``WORKS``): it keeps its press, and Enter. In a flagged form, a press on a
 *   field and Enter in a text box went to the form's review (2026-12-23). The
 *   links and the other buttons in such a part still do.
 * - The line under the pointer is thicker and the pointer is a hand, over all
 *   that a press takes, so it shows which one that is. Not on a touch screen.
 *
 * The listeners are the inspector's. The saved copy runs no scripts of its own,
 * and its own tab order and names stay as they are: it is evidence, so nothing
 * in it is made a button.
 */
export function letPress(doc: Document, press: { readonly current: ((index: number) => void) | null }): void {
  const plain = (event: MouseEvent | KeyboardEvent) =>
    !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey;
  const selectedText = () => doc.getSelection()?.toString() ?? "";
  // What was selected when the pointer went down. It is still selected at the
  // click on a list box, or on text that cannot be selected.
  let before = "";

  doc.addEventListener(
    "click",
    (event) => {
      if (!press.current || !plain(event)) return;
      const { target, clientX, clientY } = event;
      const index = event.detail === 0 ? flaggedAround(doc, target) : flaggedAt(doc, clientX, clientY, target);
      if (index === null) return;
      event.preventDefault();
      // The second of a double press, or the end of selecting text. One made by
      // keyboard or by a screen reader (0) is neither.
      const text = selectedText();
      if (event.detail > 1 || (event.detail === 1 && text && text !== before)) return;
      press.current(index);
    },
    true,
  );
  doc.addEventListener("keydown", (event) => {
    if (!press.current || event.key !== "Enter" || event.repeat || event.isComposing || !plain(event)) return;
    const index = flaggedAround(doc, event.target);
    if (index === null) return;
    event.preventDefault();
    press.current(index);
  });
  doc.addEventListener(
    "mousedown",
    (event) => {
      before = selectedText();
      // A list box (``<select>``) opens on the press down, before the click.
      const { target, clientX, clientY } = event;
      if (press.current && closest(target, "select") && flaggedAt(doc, clientX, clientY, target) !== null) {
        event.preventDefault();
      }
    },
    true,
  );

  let pointed: HTMLElement | null = null;
  let hand: { on: HTMLElement; value: string; priority: string } | null = null;
  const point = (mark: HTMLElement | null, under: HTMLElement | null) => {
    if (mark !== pointed) {
      for (const one of [pointed, mark]) {
        one?.toggleAttribute(POINTED, one === mark);
        if (one) drawLine(one);
      }
      pointed = mark;
    }
    const on = mark && under?.style ? under : null;
    if (on === (hand?.on ?? null)) return;
    hand?.on.style.setProperty("cursor", hand.value, hand.priority);
    hand = on && { on, value: on.style.getPropertyValue("cursor"), priority: on.style.getPropertyPriority("cursor") };
    on?.style.setProperty("cursor", "pointer", "important");
  };
  // Once a frame: the pointer moves more often than the screen shows it.
  let frame = 0;
  doc.addEventListener("pointermove", (event) => {
    cancelAnimationFrame(frame);
    if (event.pointerType === "touch") return;
    const { target, clientX, clientY } = event;
    frame = requestAnimationFrame(() => {
      const index = press.current && doc.defaultView ? flaggedAt(doc, clientX, clientY, target) : null;
      point(index === null ? null : (flaggedIn(doc)[index] ?? null), target as HTMLElement | null);
    });
  });
  doc.documentElement.addEventListener("pointerleave", () => {
    cancelAnimationFrame(frame);
    point(null, null);
  });
}
