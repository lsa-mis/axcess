import { useEffect, useId } from "react";
import { useBlocker } from "react-router";
import { useModalDialog } from "../hooks/useModalDialog";
import { FRAMED } from "../lib/framed";
import { Button } from "./ui";

/**
 * Asks before the page inspector is left while a review on it is not saved
 * yet, so typed notes and a chosen decision are not lost without a word.
 *
 * What it does. While ``count`` is above zero:
 * - a link or Back that leaves the inspector (another address, not a new
 *   page state or view of this page) stops, and a dialog asks "Leave
 *   without saving your review?" with "Stay on this page" and "Leave
 *   without saving" (a Compare reports panel's "Go back" excepted; the
 *   blocker below says why);
 * - a reload, a closed tab or a link to another site gets the browser's own
 *   "Leave site?" question (``beforeunload``). Its words are the browser's;
 *   a page cannot set them. In the desktop app, Electron would cancel the
 *   unload without asking, so its window asks instead
 *   (``will-prevent-unload`` in desktop/src/main.cjs).
 *
 * Why. The inspector keeps each element's unsaved review only while the
 * page is open, and until 2026-12-15 leaving it dropped them silently. The
 * developer chose a warning (2026-12-15). It rests on Nielsen's heuristic
 * "Error prevention" (https://www.nngroup.com/articles/ten-usability-heuristics/)
 * and on NN/g's advice to keep confirmation dialogs for actions that lose
 * work, so they are not dismissed out of habit (paraphrased;
 * https://www.nngroup.com/articles/confirmation-dialog/): this one opens
 * only when something would be lost. W3C COGA, "Making Content Usable"
 * (https://www.w3.org/TR/coga-usable/), asks the same: help people avoid
 * mistakes and recover from them (paraphrased).
 * Rejected: keeping drafts in browser storage when the page is left, which
 * would bring old edits back on a later visit without the reader knowing
 * why; and saving on its own, which the review cannot do, since saving
 * changes the report's record.
 *
 * Accessibility. A native modal ``<dialog>`` (useModalDialog, as the app's
 * other dialogs): focus moves into it, the page behind is inert, Escape
 * means stay, and focus returns where it was (WAI-ARIA APG Dialog (Modal)
 * pattern, https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/). Focus
 * starts on "Stay on this page", the choice that loses nothing (the APG
 * pattern's advice for a dialog whose other action cannot be undone,
 * paraphrased). The dialog is named by its heading and described by the
 * sentence under it, so a screen reader hears the question and what is at
 * stake together. Each button says what it does in its own words (repo rule
 * 8). A new component, not ContinueScanButton's dialog: that one is a form
 * tied to its button; this one opens on its own when a navigation is held.
 */
export default function UnsavedReviewsGuard({ count }: { count: number }) {
  const titleId = useId();
  const textId = useId();
  // Only a move to another address: a new page state or view of this page
  // changes the query string and keeps the reviews in place. In a Compare
  // reports panel, the panel's "Go back" is not held: the panel keeps its
  // own history (lib/framed.ts), and holding a Back undoes it with
  // history.go, which in a frame would step the outer page instead. Links
  // in the panel still ask.
  const blocker = useBlocker(
    ({ currentLocation, nextLocation, historyAction }) =>
      count > 0 &&
      currentLocation.pathname !== nextLocation.pathname &&
      !(FRAMED && historyAction === "POP"),
  );
  useEffect(() => {
    if (count === 0) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      // Older browsers ask only when returnValue is set.
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [count]);
  const held = blocker.state === "blocked";
  const stay = () => {
    if (blocker.state === "blocked") blocker.reset();
  };
  const dialogRef = useModalDialog(held, stay);

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      aria-describedby={textId}
      onClose={stay}
      className="w-[min(92vw,32rem)] rounded-xs border border-border bg-surface-raised p-0 text-fg shadow-raised backdrop:bg-black/40"
    >
      <div className="flex flex-col gap-4 px-5 py-4">
        <h2 id={titleId} className="text-base font-semibold">
          Leave without saving your review?
        </h2>
        <p id={textId} className="text-sm">
          {count === 1
            ? "A review on this page is not saved yet. If you leave, it is lost. To keep it, stay and select Save review."
            : `${count} reviews on this page are not saved yet. If you leave, they are lost. To keep them, stay and select Save review for each.`}
        </p>
        <div className="flex flex-wrap gap-3">
          <Button type="button" variant="primary" onClick={stay}>
            Stay on this page
          </Button>
          <Button type="button" variant="secondary" onClick={() => blocker.proceed?.()}>
            Leave without saving
          </Button>
        </div>
      </div>
    </dialog>
  );
}
