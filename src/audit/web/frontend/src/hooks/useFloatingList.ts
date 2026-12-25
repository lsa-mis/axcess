import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { useDismiss } from "./useDismiss";

/**
 * A short list that floats beside the button that shows it: where it goes,
 * its keys, and how it closes. LinkMenu's links and ProblemMenu's answers use
 * it, so the two open, move and close the same way (SC 3.2.4 Consistent
 * Identification, Level AA). LinkMenu's comment has the reasons; in short:
 *
 * - It is a disclosure (WAI-ARIA APG,
 *   https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/): the list comes
 *   right after its button in the page, so Tab goes into it in the reading
 *   order. Down on the button opens it on its first item, and the arrow keys,
 *   Home and End move between items, because it looks like a drop-down.
 * - It is fixed to the window, so nothing around it cuts it off, and follows
 *   its button as the page scrolls. It opens under the button, or over it when
 *   there is more room above, and never behind the 72px top bar (SC 2.4.11
 *   Focus Not Obscured (Minimum), Level AA). A long list scrolls inside, and so
 *   does any list in a low window, such as one at 400% zoom: it is never taller
 *   than the room beside its button. Until 2026-12-24 it took at least 132px, and
 *   the arrow keys could move the focus to an item outside the window (SC 2.4.7
 *   Focus Visible, Level AA).
 * - It closes as every panel here does (``useDismiss``), never on scroll.
 */
export function useFloatingList({
  items,
  hang = "right",
  tallest = Infinity,
  topLayer = false,
}: {
  /** The list's items, as a selector: "a" or "button". */
  items: string;
  /** Which edge of the button the list hangs from. */
  hang?: "left" | "right";
  /** The most room it takes before it scrolls inside, in pixels. */
  tallest?: number;
  /**
   * The list is a ``popover="manual"``, drawn over everything. For a button in
   * a part that sizes itself by its own width (``container-type``): in some
   * browsers such a part holds what is ``fixed`` inside it, and what comes
   * after it in the page is drawn over the list.
   */
  topLayer?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const container = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const wantsFirst = useRef(false);
  const [place, setPlace] = useState<{ top: number; left: number; maxHeight: number } | null>(null);

  // Where the panel goes, measured before it is painted, and again whenever
  // anything scrolls (the page, or a table region sideways), the window
  // changes size or the list does, so it stays with its button.
  useLayoutEffect(() => {
    const node = panel.current;
    if (!open || !node) {
      setPlace(null);
      return;
    }
    if (topLayer) node.togglePopover(true);
    const update = () => {
      const anchor = button.current?.getBoundingClientRect();
      if (!anchor) return;
      const gap = 6;
      const edge = 8;
      // The sticky top bar is 72px tall; 16px more, as the page's scroll
      // padding leaves (styles.css).
      const topLimit = 88;
      const width = node.offsetWidth;
      // Its whole height, borders too, even while a smaller window caps it.
      const height = Math.min(tallest, node.scrollHeight + (node.offsetHeight - node.clientHeight));
      const below = window.innerHeight - anchor.bottom - gap - edge;
      const above = anchor.top - gap - topLimit;
      const up = height > below && above > below;
      // One item always shows. It fits beside a 44px button in a window 256px
      // high, which is 1024px at 400% zoom.
      const maxHeight = Math.min(tallest, Math.max(44, up ? above : below));
      const shown = Math.min(height, maxHeight);
      const left = hang === "left" ? anchor.left : anchor.right - width;
      setPlace({
        top: up ? anchor.top - gap - shown : anchor.bottom + gap,
        // Kept inside the window.
        left: Math.max(edge, Math.min(left, window.innerWidth - width - edge)),
        maxHeight,
      });
    };
    update();
    const resized = new ResizeObserver(update);
    resized.observe(node);
    window.addEventListener("scroll", update, true);
    window.addEventListener("resize", update);
    return () => {
      resized.disconnect();
      window.removeEventListener("scroll", update, true);
      window.removeEventListener("resize", update);
      if (topLayer && node.isConnected) node.togglePopover(false);
    };
  }, [open, hang, tallest, topLayer]);

  // Down arrow on the button goes to the first item, once that can take focus: the
  // list has its place (until then it is hidden) and the item is there. ProblemMenu's
  // can come a moment after the list, so this looks after every render. It looked
  // once, and the choices then came with the focus still on the button (2026-12-24).
  const goToFirst = () => {
    const first = panel.current?.querySelector<HTMLElement>(items);
    if (!wantsFirst.current || !place || !first) return;
    wantsFirst.current = false;
    // Not when the reader has gone on meanwhile.
    if (document.activeElement === button.current) first.focus();
  };
  useEffect(goToFirst);
  // Nor in a list that was closed before they came.
  useEffect(() => {
    if (!open) return;
    return () => {
      wantsFirst.current = false;
    };
  }, [open]);

  // Escape, a press outside or focus moving out closes it, as every panel
  // in the app closes (``useDismiss``).
  useDismiss(open, container, button, () => setOpen(false));

  const all = () => Array.from(panel.current?.querySelectorAll<HTMLElement>(items) ?? []);

  const onButtonKey = (event: ReactKeyboardEvent<HTMLElement>) => {
    if (event.key !== "ArrowDown") return;
    event.preventDefault();
    wantsFirst.current = true;
    if (open) goToFirst();
    else setOpen(true);
  };

  const onItemKey = (event: ReactKeyboardEvent<HTMLElement>) => {
    const list = all();
    const at = list.indexOf(event.currentTarget);
    const next =
      event.key === "ArrowDown"
        ? Math.min(at + 1, list.length - 1)
        : event.key === "ArrowUp"
          ? Math.max(at - 1, 0)
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? list.length - 1
              : null;
    if (next === null || at === -1) return;
    event.preventDefault();
    list[next]?.focus();
  };

  // Out of sight until it has a place, so it never flashes at the window's corner.
  const style: CSSProperties = place ?? { top: 0, left: 0, visibility: "hidden" };

  return { open, setOpen, container, button, panel, style, onButtonKey, onItemKey };
}
