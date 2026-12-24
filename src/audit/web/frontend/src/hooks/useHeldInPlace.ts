import { useEffect, useLayoutEffect, useRef, type RefObject } from "react";

/** How long what is above may still change after a press, or after the wait for what it opens. */
const SETTLES_MS = 1000;

type Hold = { control: HTMLElement; top: number; until: number };

/** How far down the screen the control is from where it was pressed. */
const movedBy = ({ control, top }: Hold) => control.getBoundingClientRect().top - top;

/**
 * Keep a control where it is on screen while what is above it changes height.
 *
 * For a control that is pressed again and again. In the page inspector an
 * answer opens the next element (ElementReview), and what is above the answers
 * is not the same for each element: a "Where the highlight is" note, or how
 * many lines the drawer buttons take. The answers moved from under the
 * pointer, so the next press closed the drawer, or could have marked all the
 * rest as repeats. W3C
 * COGA asks for this by name: "Ensure Controls and Content Do Not Move
 * Unexpectedly"
 * (https://www.w3.org/TR/coga-usable/#ensure-controls-and-content-do-not-move-unexpectedly-pattern).
 *
 * The page scrolls by as much as the control moved. At its top a page cannot
 * scroll up any further, so ``roomAbove``, an empty element over everything
 * else, takes the rest as height: it looks as if the page had been scrolled.
 * It is only ever what the page cannot scroll, so it goes again when the
 * content above grows.
 *
 * It holds for a second after the press, because the notes about an element
 * come a moment after it, and while ``waiting`` for what the press opens (the
 * next page state's copy) and a second after that. It lets go as soon as the
 * reader scrolls, or closes the section that the control is in: a control that
 * is not shown has no place, and the page made room for it at the top, over
 * 500px of nothing.
 *
 * Room that is left then goes once the reader has scrolled past it, where
 * nobody sees it go. Not at once: at the top of the page everything would move
 * up, also the button that was just pressed to close the section.
 *
 * Rejected: empty room right above the control, which is a hole in the middle
 * of the page; the same sections above for every element, some of them with
 * nothing to say; and scrolling alone, which was here first and could do
 * nothing at the top of the page.
 */
export function useHeldInPlace(
  roomAbove: RefObject<HTMLElement | null>,
  waiting: boolean,
): (control: HTMLElement) => void {
  const held = useRef<Hold | null>(null);
  const waited = useRef(waiting);

  // After every render, before it is painted, so nothing is seen to jump.
  useLayoutEffect(() => {
    if (held.current?.control.getClientRects().length === 0) held.current = null;
    const hold = held.current;
    if (hold && (waiting || waited.current)) hold.until = Date.now() + SETTLES_MS;
    waited.current = waiting;
    if (!hold || Math.abs(movedBy(hold)) < 1) return;
    if (Date.now() > hold.until) {
      held.current = null;
      return;
    }
    const room = roomAbove.current;
    if (room) {
      const had = parseFloat(room.style.height) || 0;
      room.style.height = `${Math.max(0, had - (window.scrollY + movedBy(hold)))}px`;
    }
    // Measured again: some browsers scroll by themselves when what is above
    // changes (scroll anchoring), so the room may have moved nothing.
    window.scrollBy({ top: movedBy(hold), behavior: "instant" });
  });

  // The scrolling above, and a browser's own, leave the control in its place.
  // The reader's does not.
  useEffect(() => {
    const letGo = () => {
      if (held.current && Math.abs(movedBy(held.current)) >= 1) held.current = null;
    };
    // At the end of a scroll, not during it: correcting one stops it.
    const clearRoom = () => {
      const room = roomAbove.current;
      if (held.current || !room?.offsetHeight || room.getBoundingClientRect().bottom > 0) return;
      const top = window.scrollY - room.offsetHeight;
      room.style.height = "";
      window.scrollTo({ top, behavior: "instant" });
    };
    window.addEventListener("scroll", letGo, { passive: true });
    window.addEventListener("scrollend", clearRoom);
    return () => {
      window.removeEventListener("scroll", letGo);
      window.removeEventListener("scrollend", clearRoom);
    };
  }, [roomAbove]);

  return (control) => {
    held.current = { control, top: control.getBoundingClientRect().top, until: Date.now() + SETTLES_MS };
  };
}
