import { useEffect, useState } from "react";
import { useRouteError } from "react-router";
import { FRAMED } from "../lib/framed";
import { Button, Disclosure, EmptyState, LinkButton, StatusMessage } from "./ui";

const TITLE = "This page did not open";
const MESSAGE =
  "Reload the page to try again. Axcess may have been updated or stopped since you opened this window. " +
  "Your saved reports have not changed.";

/** After the shell has moved focus to the new page, or a screen reader drops the message. */
const SAY_AFTER_MS = 500;

/**
 * What stands where a screen should be when it cannot be drawn: its code did
 * not arrive, or it failed while drawing.
 *
 * Why. React Router put its own page for developers there, "Unexpected
 * Application Error!" over a stack trace, in place of the whole window: no
 * menu, nothing to press. It comes to anyone who has a window open while
 * Axcess is updated or stopped: any change to the app gives the code of every
 * screen a new file name, so the first screen not opened yet is not there.
 *
 * What happened, what to do, one main button. The menu, Search and Back still
 * work, and the message goes as soon as the address changes. "Reload this
 * page" is the way to get code that did not arrive: React keeps a failed
 * `lazy` until the page is loaded again, so a "Try again" that does not
 * reload could only fail again. Rejected: reloading without asking. With
 * Axcess stopped it ends on the browser's "cannot connect", and with a fault
 * that stays it would never end. Notes that are not saved yet are asked about
 * before this shows: they hold the way out of their page
 * (UnsavedReviewsGuard). W3C COGA, "Making Content Usable"
 * (https://www.w3.org/TR/coga-usable/), patterns "Provide Feedback" and "Let
 * Users Go Back".
 *
 * Focus goes to the start of the page, as on every new page (AppShell): what
 * had it may be gone (SC 2.4.3 Focus Order, Level A). The shell says "… page
 * loaded" of every address, so this says, after that, that it did not (SC
 * 4.1.3 Status Messages, Level AA). Rejected: the card as an alert, which is
 * for a short message, not for a heading and buttons.
 *
 * The error's own words are for a developer, so they come last and closed. They
 * stay in reach, because a person can send them along with a question.
 */
export default function ScreenProblem() {
  const error = useRouteError();
  const [said, setSaid] = useState("");
  useEffect(() => {
    if (!FRAMED || document.hasFocus()) document.getElementById("main")?.focus({ preventScroll: true });
    const timer = window.setTimeout(() => setSaid(`${TITLE}. ${MESSAGE}`), SAY_AFTER_MS);
    return () => window.clearTimeout(timer);
  }, []);
  return (
    <>
      <EmptyState
        level={1}
        title={TITLE}
        message={MESSAGE}
        action={
          <div className="flex flex-wrap justify-center gap-2">
            <Button type="button" variant="primary" onClick={() => window.location.reload()}>
              Reload this page
            </Button>
            <LinkButton to="/scans">Go to Reports</LinkButton>
          </div>
        }
      />
      <Disclosure id="screen-problem" title="Details for developers" className="mt-4">
        <pre className="whitespace-pre-wrap break-words font-mono text-2xs leading-relaxed text-fg">
          {errorText(error)}
        </pre>
      </Disclosure>
      <StatusMessage className="sr-only">{said}</StatusMessage>
    </>
  );
}

/** The error in its own words, then where it happened. Not every browser puts the words in `stack`. */
function errorText(error: unknown): string {
  const words = String(error);
  const stack = error instanceof Error ? (error.stack ?? "") : "";
  return stack.includes(words) ? stack : `${words}\n${stack}`.trim();
}
