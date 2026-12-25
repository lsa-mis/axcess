import { type RefObject, useEffect } from "react";

/**
 * Close an open panel (a disclosure: a button and the panel right after it)
 * the way every panel in the app closes: on Escape, on a press outside it,
 * and when focus moves out of it. Escape puts focus back on the button.
 *
 * Why one hook: the Filter, Export report and link menus each had their own
 * copy, and each copy had fixed a bug the others still had (2026-12-04):
 * - Focus that moves to something that *contains* the panel is not focus
 *   leaving it. Coming back to the window focuses `<body>`, and pressing an
 *   option's text (not its box) focuses the nearest focusable ancestor,
 *   `<main>`, before the click lands. FilterMenu ignored both (closing on
 *   the second swallowed the click); the link and Export menus ignored only
 *   `<body>`.
 * - A press is `pointerdown`, which a touch screen and a pen send too; the
 *   Export menu listened for `mousedown` only.
 * - Escape is used up here (`preventDefault`), so it does not also close
 *   whatever is behind the panel; the Export menu let it through.
 *
 * Escape returns focus to the button so it is never dropped at the top of
 * the page (SC 2.4.3 Focus Order, Level A), and focus moving out closes the
 * panel so focus never lands behind something still covering the page
 * (SC 2.4.11 Focus Not Obscured (Minimum), Level AA). The pattern is the
 * WAI-ARIA Authoring Practices disclosure
 * (https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/). It never closes on
 * scroll: screen-magnifier users pan by scrolling (see LinkMenu).
 *
 * `container` holds the button and the panel; `button` gets focus back.
 */
export function useDismiss(
  open: boolean,
  container: RefObject<HTMLElement | null>,
  button: RefObject<HTMLElement | null>,
  close: () => void,
): void {
  useEffect(() => {
    if (!open) return;
    const outside = (target: EventTarget | null) => !container.current?.contains(target as Node | null);
    const onPointer = (event: PointerEvent) => {
      if (outside(event.target)) close();
    };
    const onFocus = (event: FocusEvent) => {
      const target = event.target as Node | null;
      if (target?.contains(container.current)) return;
      if (outside(target)) close();
    };
    // A press inside a frame, such as the inspector's saved copy, is not sent
    // to this page. It takes the focus from the window, and the frame has it.
    const onBlur = () => {
      window.setTimeout(() => {
        const now = document.activeElement;
        if (now?.tagName === "IFRAME" && outside(now)) close();
      });
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      close();
      button.current?.focus();
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("focusin", onFocus);
    document.addEventListener("keydown", onKey);
    window.addEventListener("blur", onBlur);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("focusin", onFocus);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("blur", onBlur);
    };
    // The listeners keep the `close` from when the panel opened, so `close`
    // must only set state, as `() => setOpen(false)` does; re-adding them on
    // every render would be waste.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
}
