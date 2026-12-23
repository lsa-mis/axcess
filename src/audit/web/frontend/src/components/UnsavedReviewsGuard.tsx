import { useEffect, useId, useState } from "react";
import { useBlocker } from "react-router";
import { useModalDialog } from "../hooks/useModalDialog";
import { FRAMED } from "../lib/framed";
import { Button } from "./ui";

/** How long a save may take before the reader who is leaving is asked. */
const SLOW_MS = 1500;

/**
 * Asks before the page inspector is left while issue notes or the title of a
 * confirmed problem on it are not saved, so what a person wrote is not lost
 * without a word.
 *
 * What it does. A review saves by itself (ElementReview), so ``elements``,
 * the ones with notes not stored yet, and ``titles`` are empty but for a
 * moment after a key, and for as long as a save fails (``failed``). Meanwhile:
 * - a link or Back that leaves the inspector (another address, not a new
 *   page state or view of this page) waits for the save and then goes on by
 *   itself, too soon to notice. Only when Axcess could not save them, or
 *   needs long, does a dialog ask "Leave without saving your notes?" (or
 *   "your title", or both) with "Stay on this page" and "Leave without
 *   saving" (a Compare reports panel's "Go back" excepted; the blocker below
 *   says why);
 * - a reload, a closed tab or a link to another site gets the browser's own
 *   "Leave site?" question (``beforeunload``), since those stop a save. Its
 *   words are the browser's; a page cannot set them. In the desktop app,
 *   Electron would cancel the unload without asking, so its window asks
 *   instead (``will-prevent-unload`` in desktop/src/main.cjs).
 *
 * Why. The inspector keeps notes that are not stored only while the page is
 * open, and until 2026-12-15 leaving it dropped them silently. The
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
 * why; and asking every time, since a question about notes that are saved a
 * moment later teaches people to press "Leave" without reading.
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
export default function UnsavedReviewsGuard({
  elements,
  titles,
  failed,
}: {
  /** The elements with notes not stored yet, by their number on the page. */
  elements: number[];
  /** The titles not stored yet, in quotation marks. */
  titles: string[];
  /** Axcess tried to save some of them and could not. */
  failed: boolean;
}) {
  const count = elements.length + titles.length;
  const what = [
    elements.length > 0 && "notes",
    titles.length > 0 && (titles.length === 1 ? "title" : "titles"),
  ].filter(Boolean);
  const which = [
    elements.length > 0 && `issue notes for ${elements.length === 1 ? "element" : "elements"} ${listed(elements)}`,
    titles.length > 0 && `${titles.length === 1 ? "title" : "titles"} ${listed(titles)}`,
  ].filter(Boolean);
  const one = count === 1 && titles.length === 1;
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
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (!held) return;
    if (count === 0) {
      blocker.proceed();
      return;
    }
    const timer = window.setTimeout(() => setSlow(true), SLOW_MS);
    return () => {
      window.clearTimeout(timer);
      setSlow(false);
    };
  }, [blocker, held, count]);
  const stay = () => {
    if (blocker.state === "blocked") blocker.reset();
  };
  const dialogRef = useModalDialog(held && count > 0 && (failed || slow), stay);

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      aria-describedby={textId}
      className="w-[min(92vw,32rem)] rounded-xs border border-edge bg-surface-raised p-0 text-fg shadow-raised backdrop:bg-scrim"
    >
      <div className="flex flex-col gap-4 px-5 py-4">
        <h2 id={titleId} className="section-title">
          Leave without saving your {what.join(" and ")}?
        </h2>
        <p id={textId} className="text-sm">
          Your {which.join(" and your ")} {one ? "is" : "are"} not saved yet. If you
          leave, {one ? "it is" : "they are"} lost. To keep {one ? "it" : "them"}, stay on this page.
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

/** "3", "3 and 5", "3, 5 and 8". */
function listed(items: (number | string)[]): string {
  return items.length < 2 ? items.join() : `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}
