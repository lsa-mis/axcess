import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { useLocation } from "react-router";
import { useModalDialog } from "../hooks/useModalDialog";
import { cn } from "../lib/cn";
import { STATUS_LABEL, STATUS_REASON_HINT } from "../lib/terms";
import {
  answerStatusQuestion,
  MAX_RATIONALE_LENGTH,
  unsavedReasons,
  useStatusQuestion,
  type StatusQuestion,
} from "../statusDecision";
import { Button } from "./ui";

/**
 * Asks why, before a status that needs a reason is saved. Every screen that
 * sets a status asks here (``requestStatusRationale`` in statusDecision.ts).
 *
 * Where. One dialog for the whole app, in App.tsx, so the question looks and
 * works the same on every screen (SC 3.2.4 Consistent Identification, Level
 * AA), in a browser and in the desktop app, and a screen only awaits the
 * answer. Rejected: a dialog in each screen, four copies to keep in step, one
 * of them in every row of a table; and the browser's own prompt where there
 * is one, which would be two ways to do one thing (W3C COGA, "Making Content
 * Usable", https://www.w3.org/TR/coga-usable/, paraphrased). It is new because
 * the app's other dialogs that ask something belong to one place:
 * ContinueScanButton's to its button, UnsavedReviewsGuard's to leaving the
 * inspector. TextField does not fit the box: one line, no spelling check.
 *
 * Words. The heading asks about the change in the words of the button that
 * led here ("Change status of all 4"), with how many and which, so a person
 * can stop one they did not mean. The hint says what a good reason holds for
 * this status.
 *
 * It closes with the reason, and then the screen saves and says so, as for a
 * status that needs no reason. Rejected: staying open until the server has
 * answered, for which each screen would have to hand over its save. What was
 * typed is kept instead: the same question opens with it again after a save
 * that failed, and after Cancel or Escape, because the dialog covers the
 * evidence a reason is about (SC 3.3.7 Redundant Entry, Level A).
 *
 * Accessibility. A native modal ``<dialog>`` (useModalDialog), as the app's
 * other dialogs: the WAI-ARIA APG Dialog (Modal) pattern
 * (https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/). Focus starts in
 * the text box, Escape cancels, and focus goes back to the control that
 * asked (SC 2.4.3 Focus Order, Level A). It opens above the sticky top bar,
 * so nothing covers the focus (SC 2.4.11 Focus Not Obscured (Minimum), Level
 * AA), and the box stops growing at 40% of the window, so the buttons stay
 * in view under a long reason. The label and the hint are always visible (SC
 * 3.3.2 Labels or Instructions, Level A). A reason that is missing or too
 * long is said in words under the box, as part of its description, and focus
 * goes to the box (SC 3.3.1 Error Identification, Level A). That is after a
 * try, as in the app's other forms: "too long" while typing would be seen and
 * not heard (SC 4.1.3 Status Messages, Level AA). The form is ``noValidate``,
 * or the browser's own bubble would say it again, and there is no
 * ``maxLength``, which cuts a long paste short without a word.
 */
export default function StatusReasonDialog() {
  const question = useStatusQuestion();
  const titleId = useId();
  const dialogRef = useModalDialog(question !== null, () => answerStatusQuestion(null));
  // The question belongs to the screen that asked it: Back, or a shortcut to
  // another place, closes it and changes nothing.
  const { pathname, search } = useLocation();
  useEffect(() => () => answerStatusQuestion(null), [pathname, search]);
  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      className="w-[min(92vw,32rem)] rounded-xs border border-edge bg-surface-raised p-0 text-fg shadow-raised backdrop:bg-scrim"
    >
      {question && <ReasonForm question={question} titleId={titleId} />}
    </dialog>
  );
}

function ReasonForm({ question, titleId }: { question: StatusQuestion; titleId: string }) {
  const { status, subject } = question;
  const [typed, setTyped] = useState(unsavedReasons.get(question.id) ?? "");
  const [tried, setTried] = useState(false);
  const box = useRef<HTMLTextAreaElement>(null);
  const boxId = useId();
  const hintId = `${boxId}-hint`;
  const problemId = `${boxId}-problem`;
  const reason = typed.trim();
  // Characters as the server counts them: an emoji is one, not two.
  const over = [...reason].length - MAX_RATIONALE_LENGTH;
  const wrong = !reason
    ? "Type a reason. The status has not changed."
    : over > 0
      ? `The reason is ${over.toLocaleString()} ${over === 1 ? "character" : "characters"} too long. ` +
        `The limit is ${MAX_RATIONALE_LENGTH.toLocaleString()} characters.`
      : null;
  const problem = tried ? wrong : null;
  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setTried(true);
    if (wrong) box.current?.focus();
    else answerStatusQuestion(reason);
  };
  return (
    <form noValidate onSubmit={onSubmit} className="flex flex-col gap-4 px-5 py-4">
      <h2 id={titleId} className="section-title break-words">
        Change status of {subject} to {STATUS_LABEL[status]}?
      </h2>
      <div className="flex flex-col gap-1">
        <label htmlFor={boxId} className="text-sm font-semibold">
          Reason (required)
        </label>
        <p id={hintId} className="text-sm text-fg-muted">
          {STATUS_REASON_HINT[status]}
        </p>
        {/* Four lines at first, then as tall as its text (``field-sizing``).
            A browser that cannot do that lets the reader drag it taller. */}
        <textarea
          ref={box}
          id={boxId}
          value={typed}
          rows={4}
          required
          aria-invalid={problem !== null}
          aria-describedby={problem ? `${hintId} ${problemId}` : hintId}
          onChange={(event) => {
            setTyped(event.target.value);
            unsavedReasons.set(question.id, event.target.value);
          }}
          className={cn(
            "field my-1 max-h-[40vh] min-h-[6.375rem] resize-y [field-sizing:content] supports-[field-sizing:content]:resize-none",
            problem && "border-sev-critical",
          )}
        />
        {problem && (
          <p id={problemId} className="text-sm font-semibold text-sev-critical">
            {problem}
          </p>
        )}
      </div>
      <div className="flex flex-wrap gap-3">
        <Button type="submit" variant="primary">
          Change status to {STATUS_LABEL[status]}
        </Button>
        <Button type="button" variant="secondary" onClick={() => answerStatusQuestion(null)}>
          Cancel status change
        </Button>
      </div>
    </form>
  );
}
