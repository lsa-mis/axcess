import { useEffect, useLayoutEffect, useRef, type RefObject } from "react";

/**
 * Keep a native ``<dialog>`` open as a modal while ``open`` is true.
 *
 * ``showModal()`` is what makes the dialog modal: the browser traps focus in
 * it, makes the page behind inert, and puts focus back on the control that
 * opened it once it closes.
 *
 * ``onDismiss`` sets ``open`` to false. Escape goes through it: the dialog's
 * ``cancel`` event (fired on Escape, before the browser closes the dialog) is
 * stopped, and the effect below closes it once ``open`` is false. So ``open``
 * is the one source of truth, and Escape and a close button end in the same
 * state. Focus still goes back to the opener: ``close()`` restores it as
 * Escape does.
 *
 * The dialog sets no ``onClose`` of its own. The hook hears the ``close``
 * event too, only while ``open`` is true, for a dialog something else shut.
 * The browser reports every close late, up to 70 ms after it. A press on the
 * opener in between opened the dialog, and that report then shut it again:
 * Escape then Enter left it shut now and then (first found 2026-11-30 by the
 * image viewer's UI test; measured and fixed for every dialog 2026-12-17).
 * ``onDismiss`` was optional until then, and three dialogs that left it out
 * had the same fault. Rejected: opening only once the report has come, which
 * would make the reader's press wait.
 */
export function useModalDialog(open: boolean, onDismiss: () => void): RefObject<HTMLDialogElement | null> {
  const ref = useRef<HTMLDialogElement>(null);
  const dismiss = useRef(onDismiss);
  useLayoutEffect(() => {
    dismiss.current = onDismiss;
  });
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (!open) {
      if (dialog.open) dialog.close();
      return;
    }
    if (!dialog.open) dialog.showModal();
    const onCancel = (event: Event) => {
      event.preventDefault();
      dismiss.current();
    };
    // Open again by now: the report is of the close before.
    const onClosed = () => {
      if (!dialog.open) dismiss.current();
    };
    dialog.addEventListener("cancel", onCancel);
    dialog.addEventListener("close", onClosed);
    return () => {
      dialog.removeEventListener("cancel", onCancel);
      dialog.removeEventListener("close", onClosed);
    };
  }, [open]);
  return ref;
}
