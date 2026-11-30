import { useEffect, useLayoutEffect, useRef, type RefObject } from "react";

/**
 * Keep a native ``<dialog>`` open as a modal while ``open`` is true.
 *
 * ``showModal()`` is what makes the dialog modal: the browser traps focus in
 * it, makes the page behind inert, closes it on Escape, and puts focus back on
 * the control that opened it. The dialog's own ``onClose`` should set ``open``
 * back to false, so Escape and the close button end in the same state.
 *
 * ``onDismiss``, when given, makes Escape go through it instead of the
 * browser closing the dialog by itself: the dialog's ``cancel`` event (fired
 * on Escape, before the browser closes it) is stopped and ``onDismiss`` sets
 * ``open`` to false, so the effect below closes it. Then ``open`` is the one
 * source of truth. Without it, Escape closed the dialog at once but told
 * React only later, in the ``close`` event: a press on the opener in between
 * set ``open`` to true while it already was, so nothing reopened it, and the
 * late ``close`` then set it false (found 2026-11-30 by the image viewer's
 * UI test on a slow CI runner: Escape then Enter left the viewer shut).
 * Focus still goes back to the opener: ``close()`` restores it as Escape
 * does.
 */
export function useModalDialog(open: boolean, onDismiss?: () => void): RefObject<HTMLDialogElement | null> {
  const ref = useRef<HTMLDialogElement>(null);
  const dismiss = useRef(onDismiss);
  useLayoutEffect(() => {
    dismiss.current = onDismiss;
  });
  const handlesEscape = onDismiss !== undefined;
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog || !handlesEscape) return;
    const onCancel = (event: Event) => {
      event.preventDefault();
      dismiss.current?.();
    };
    dialog.addEventListener("cancel", onCancel);
    return () => dialog.removeEventListener("cancel", onCancel);
  }, [handlesEscape]);
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);
  return ref;
}
