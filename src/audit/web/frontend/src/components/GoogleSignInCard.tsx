import { useEffect, useRef } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ApiError, api } from "../api/client";
import type { GoogleSignInState, NewScanPayload } from "../api/types";
import { Button, Card, StatusMessage } from "./ui";
import { GOOGLE_SIGN_IN, GOOGLE_SIGN_IN_CONTINUE } from "./newScan/copy";
import type { SignInEnd } from "./LocalLoginScan";

const ENDED = new Set<GoogleSignInState["status"]>(["cancelled", "expired", "failed"]);

const ERROR_BOX =
  "mt-4 rounded-xs border border-edge bg-sev-critical-bg p-3 text-sm text-sev-critical";

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/**
 * A Google sign-in in progress, before a public scan with "Sign in to
 * Google for Google files" starts (the developer's request, 2026-11-26).
 *
 * A sibling of `LocalSignInCard`, not a mode of it. That card keeps a copy
 * of a site's sign-in, states the limits of a kept site sign-in, and lists
 * what happens to the scan's browser; this one has none of those, talks to
 * other endpoints, and starts a public scan. A `kind` prop would have
 * branched every part of it. What carries over is kept the same, so the
 * two read as one pattern (SC 3.2.4 Consistent Identification, Level AA):
 * the `Card`, the three faces (opening, window open, window closed), focus
 * moving to the heading when the face changes (SC 2.4.3 Focus Order, Level
 * A), the face's explanation in a polite live region (SC 4.1.3 Status
 * Messages, Level AA), errors as text in an alert, and one primary button
 * beside the secondary ones.
 *
 * A closed window works like a closed site sign-in window (the developer's
 * request, 2026-11-26: "There should be a button to open the window again,
 * just exactly like how sign in scan handles this situation"). It offers,
 * in the site card's order and roles: start (primary), "Reopen Google
 * window", and Cancel. The Google sign-in is kept in the browser's profile
 * on this computer, so the start checks it in a hidden browser and the
 * reopen opens a new window from it. This replaces an earlier closed face
 * with Cancel only, whose comment said the developer had asked for that;
 * they had not. Reopen exists only in this face: with the window open it
 * would be a second control for a window already in front of the person
 * (W3C COGA, "Making Content Usable": one way to do one thing,
 * https://www.w3.org/TR/coga-usable/). A closed window's sign-in is signed
 * out and deleted after the stated minutes, which the card says rather
 * than leaving it to be discovered (docs/plain-language.md: never drop a
 * limit). The window's state is said in the heading and the text, never by
 * colour alone (SC 1.4.1 Use of Color, Level A).
 *
 * `purpose="continue"` (2026-12-19) is the same card in Continue scan's
 * dialog, before a run signed in to Google: the same faces and buttons, with
 * "continue" for "start" (GOOGLE_SIGN_IN_CONTINUE). The start route knows
 * from the sign-in itself which report it continues. In the dialog the card
 * drops its own frame and takes a level 3 heading under the dialog's title,
 * so the headings stay in order (SC 1.3.1 Info and Relationships, Level A)
 * and the dialog does not hold a card inside a box.
 */
export function GoogleSignInCard({
  signInId,
  alreadyWaiting,
  onEnded,
  onStarted,
  purpose = "scan",
}: {
  signInId: string;
  alreadyWaiting: boolean;
  onEnded: (reason: SignInEnd, settings: NewScanPayload | null, keepMinutes: number) => void;
  onStarted: (scanId: number) => void;
  /** "continue": in Continue scan's dialog, for a run of a report. */
  purpose?: "scan" | "continue";
}) {
  const words = purpose === "continue" ? GOOGLE_SIGN_IN_CONTINUE : GOOGLE_SIGN_IN;
  const inDialog = purpose === "continue";
  const Heading = inDialog ? "h3" : "h2";
  const SubHeading = inDialog ? "h4" : "h3";
  const status = useQuery({
    queryKey: ["google-sign-in", signInId],
    queryFn: () => api.getGoogleSignIn(signInId),
    refetchInterval: 1000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
    retry: false,
  });
  const last = useRef<{ settings: NewScanPayload | null; minutes: number }>({
    settings: null,
    minutes: 30,
  });
  useEffect(() => {
    if (!status.data) return;
    last.current = {
      settings: status.data.settings ?? last.current.settings,
      minutes: status.data.keep_minutes,
    };
  }, [status.data]);

  const ended = useRef(false);
  const end = (reason: SignInEnd) => {
    if (ended.current) return;
    ended.current = true;
    onEnded(reason, last.current.settings, last.current.minutes);
  };
  const serverStatus = status.data?.status;
  const gone = status.error instanceof ApiError && status.error.status === 404;
  useEffect(() => {
    if (serverStatus && ENDED.has(serverStatus)) end(serverStatus as SignInEnd);
    else if (gone) end("gone");
    // `end` reads refs only; re-running it for a new identity changes nothing.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [serverStatus, gone]);

  const start = useMutation({
    mutationFn: () => api.startGoogleSignInScan(signInId),
    onSuccess: ({ scan_id }) => onStarted(scan_id),
  });
  const reopen = useMutation({
    mutationFn: () => api.reopenGoogleSignIn(signInId),
    onSettled: () => void status.refetch(),
  });
  const cancel = useMutation({
    mutationFn: () => api.cancelGoogleSignIn(signInId),
    onSuccess: () => end("cancelled"),
  });
  const busy = start.isPending || reopen.isPending || cancel.isPending;

  const data = status.data;
  const face: "opening" | "open" | "closed" =
    !data || data.status === "opening_browser" ? "opening" : data.window_open ? "open" : "closed";
  const copy = words[face];

  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus();
  }, [face]);
  // A refusal ("not signed in yet", "a scan is already running", "could not
  // reopen") belongs to the face it was given in.
  const { reset: resetStart } = start;
  const { reset: resetReopen } = reopen;
  useEffect(() => {
    resetStart();
    resetReopen();
  }, [face, resetStart, resetReopen]);

  const body = (
    <>
      <p className="text-xs font-semibold text-umich-blue">{words.eyebrow}</p>
      <Heading
        ref={heading}
        tabIndex={-1}
        className={`mt-1 ${inDialog ? "text-lg" : "text-xl"} font-bold text-fg focus:outline-none focus-visible:ring-2 focus-visible:ring-umich-blue`}
      >
        {copy.title}
      </Heading>
      {alreadyWaiting && <p className="mt-2 text-sm text-fg-muted">{words.alreadyWaiting}</p>}
      <StatusMessage className="mt-2 text-sm text-fg-muted">
        {copy.detail}
      </StatusMessage>

      {status.error && !gone && (
        <p className={ERROR_BOX} role="alert">
          {errorText(status.error)}
        </p>
      )}

      {face === "closed" && (
        <p className="mt-4 rounded-xs border border-edge bg-surface-subtle p-4 text-sm text-fg-muted">
          {words.forget(data?.keep_minutes ?? 30)}
        </p>
      )}

      {face === "open" && (
        <div className="ax-panel mt-4 p-3">
          <SubHeading className="text-sm font-semibold text-fg">{words.whatHappens}</SubHeading>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-fg-muted">
            {words.steps.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ul>
        </div>
      )}

      {start.error && (
        <p className={ERROR_BOX} role="alert">
          {errorText(start.error)}
        </p>
      )}
      {reopen.error && (
        <p className={ERROR_BOX} role="alert">
          {errorText(reopen.error)}
        </p>
      )}
      {cancel.error && (
        <p className={ERROR_BOX} role="alert">
          {errorText(cancel.error)}
        </p>
      )}

      {/* Start, the likely next step, is the primary button, as on the
          sign-in card, in the open and the closed face; "Reopen Google
          window" sits between it and Cancel in the closed face, as "Reopen
          sign-in window" does on the sign-in card. "Cancel Google sign-in"
          names what it cancels, since no scan exists yet (repo rule: a verb
          and an object). Each keeps its place in each face (SC 3.2.3
          Consistent Navigation, Level AA, applied within the card). */}
      <div className="mt-5 flex flex-wrap gap-3">
        {face !== "opening" && (
          <Button variant="primary" onClick={() => start.mutate()} disabled={busy}>
            {start.isPending ? words.starting : words.start}
          </Button>
        )}
        {face === "closed" && (
          <Button onClick={() => reopen.mutate()} disabled={busy}>
            {reopen.isPending ? words.reopening : words.reopen}
          </Button>
        )}
        <Button onClick={() => cancel.mutate()} disabled={busy}>
          {cancel.isPending ? words.cancelling : words.cancel}
        </Button>
      </div>
    </>
  );
  return inDialog ? (
    <section className="[overflow-anchor:none]">{body}</section>
  ) : (
    <Card className="max-w-3xl p-6 [overflow-anchor:none]">{body}</Card>
  );
}
