/**
 * How a flagged element looks in the saved copy, for the three parts that draw
 * it: the line on the element itself (``markElement``), the numbered box round
 * the one the reader is on (``spotlight``), and what is drawn over the page for
 * the others (``markLayer``).
 *
 * - Dashed red line: not checked yet.
 * - Solid green line and a check mark: checked in Manual review.
 * - Yellow ring: goes with the element the reader is on. It is the problem of
 *   that element's answer with all its repeats, or what a "yes" will include.
 * - Navy line, yellow ring and a number: the one the reader is on. Its line is
 *   green once it is checked.
 *
 * Why (the developer's requests, 2026-12-23):
 * - Checked and not checked had one look, so a reviewer who came back to a page
 *   could not see what was left. They differ in the line and by a check mark as
 *   well as in color, so red and green are never the only sign (SC 1.4.1 Use of
 *   Color, Level A). The red and the green are 6.6:1 and 5.3:1 on white, and
 *   5.3:1 and 3.9:1 on a white page while it is dimmed (SC 1.4.11 Non-text
 *   Contrast, Level AA, asks for 3:1).
 * - White beside the line, so it shows on any color. The red is 2.3:1 on navy, and
 *   a red button had no outline that anyone could see (2026-12-24). It goes round
 *   the element and into the gaps of the dashes, where a white page does not show
 *   it. The gaps stay as they are round plain words in a line, such as a link:
 *   those start at the very edge, and white ones would lose part of a letter. A
 *   dark picture on a white page is what is left: a browser draws nothing between
 *   a picture and its outline. Rejected: another color for the line on such parts,
 *   since what is behind it can be a picture, and red is what "not checked" means.
 * - The ring shows a group where it is, on the page, so nobody has to match
 *   names in a list to places. Yellow alone is 1.5:1 on white, so the ring has a
 *   thin navy edge. It is the ring that the current element always had: one
 *   color for "this one, and what goes with it".
 * - Rejected: a color for each problem. A page can have ten, nobody can tell
 *   ten colors apart, and each would need a legend. One group shows at a time.
 * - Rejected: a tint over the element, which changes the very colors that a
 *   contrast problem is about, and stacks where one is inside another.
 */

/** What an element's look says, besides being the one the reader is on. */
export type MarkLook = { checked: boolean; grouped: boolean };

export const FLAGGED_LINE = "#be001e";
export const CHECKED_LINE = "#00796b";
export const CURRENT_LINE = "#00274c";
export const RING = "#ffcb05";
/** White beside the line, as shadows: they take no room, and the page's own stay. */
export const WHITE_ROUND = "0 0 0 1px #ffffff";
export const WHITE_IN_GAPS = "inset 0 0 0 2px #ffffff";
/** How wide the ring is, and how far outside the current element its box is, with
 *  the box's line inside that. A press on them counts too (``flaggedAt``). */
export const RING_WIDTH = 3;
export const BOX_OUT = 4;
export const DIM = "rgba(0, 39, 76, 0.3)";

/** Over everything in the page, in this order: the dimming, the marks on the
 *  other elements, the numbered box. So the marks are never dimmed, and nothing
 *  covers the number. */
export const LAYER = { dim: "2147483645", marks: "2147483646", box: "2147483647" };

/** Set on a flagged element: the one the reader is on, one that is checked, and
 *  the one under the pointer. */
export const CURRENT = "data-axcess-current";
export const CHECKED = "data-axcess-checked";
export const POINTED = "data-axcess-pointed";

/** Styles that the page's own cannot override. */
export function setStyles(el: HTMLElement, styles: Record<string, string>): void {
  for (const [name, value] of Object.entries(styles)) el.style.setProperty(name, value, "important");
}

/** How wide and tall the check mark is. */
export const CHECK_SIZE = 16;

/** The green check mark, for the caller to place. Drawn with borders: the page's
 *  own rules for pictures and letters cannot change it. */
export function checkMark(doc: Document): HTMLElement {
  const mark = doc.createElement("span");
  mark.setAttribute("data-axcess-check", "");
  setStyles(mark, {
    display: "block",
    position: "absolute",
    "box-sizing": "border-box",
    width: `${CHECK_SIZE}px`,
    height: `${CHECK_SIZE}px`,
    margin: "0",
    padding: "0",
    border: "0",
    "border-radius": "50%",
    background: CHECKED_LINE,
    // White round it, so it stands out from a green line and a dark page.
    "box-shadow": "0 0 0 1.5px #ffffff",
    "forced-color-adjust": "none",
  });
  const tick = doc.createElement("span");
  setStyles(tick, {
    display: "block",
    position: "absolute",
    "box-sizing": "border-box",
    left: "5.5px",
    top: "2.5px",
    width: "5px",
    height: "9px",
    margin: "0",
    padding: "0",
    border: "solid #ffffff",
    "border-width": "0 2px 2px 0",
    transform: "rotate(45deg)",
  });
  mark.appendChild(tick);
  return mark;
}
