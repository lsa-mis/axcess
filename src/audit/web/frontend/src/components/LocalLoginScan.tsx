import { useEffect, useRef } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ApiError, api } from "../api/client";
import type {
  LocalSignInState,
  NewScanPayload,
} from "../api/types";
import { Button, Card, StatusMessage } from "./ui";
import { SIGN_IN, SIGN_IN_CONTINUE } from "./newScan/copy";

/** Why a sign-in ended: the server's word for it, or "gone" when the server no longer knows it. */
export type SignInEnd = "cancelled" | "expired" | "failed" | "gone";

const ENDED = new Set<LocalSignInState["status"]>(["cancelled", "expired", "failed"]);

const ERROR_BOX =
  "mt-4 rounded-xs border border-edge bg-sev-critical-bg p-3 text-sm text-sev-critical";

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/**
 * A sign-in in progress, before any scan exists.
 *
 * "Open browser to sign in" no longer creates a scan. Until the person
 * presses "I'm signed in, start scan" this is a sign-in with its own ID, so
 * Reports shows nothing for it and an abandoned attempt leaves no stopped,
 * empty report behind. "Sign-in scan #N" appears only once the scan exists
 * and has a number.
 *
 * The card says only what to do next (the developer's request, 2026-12-25).
 * Removed: a "Sign-in" label over a heading that says "Sign in" already, and
 * the line "You have a sign-in in progress for (site)" (W3C COGA, "Making
 * Content Usable", https://www.w3.org/TR/coga-usable/, paraphrased: keep to
 * what the person needs for the step they are on).
 *
 * The card has three faces, chosen by what the server reports:
 *
 * - opening: the window is on its way;
 * - window open: sign in there, then start or cancel;
 * - window closed: Axcess kept the sign-in, so the person can start from
 *   the kept copy, reopen the window, or cancel. Reopen exists only in this
 *   face: with the window open it would be a second control for a window
 *   already in front of them (W3C COGA, "Making Content Usable": one way to
 *   do one thing, https://www.w3.org/TR/coga-usable/).
 *
 * With "Sign in to Google for Google files" on (2026-11-26, the developer's
 * decision: "one flow, two separate browsers, one after another"), the
 * same card has two steps, and says which in words over the heading:
 * "Step 1 of 2: sign in to the site", then "Step 2 of 2:
 * sign in to Google", so the two windows are never confused (W3C COGA,
 * "Making Content Usable": help users know where they are in a process,
 * paraphrased). Step 1 is the three faces above, with the primary button
 * "I'm signed in to the site, next: sign in to Google": it opens a second,
 * separate Google window and starts nothing. Step 2 has the Google card's
 * faces (GoogleSignInCard): opening; open, with "I'm signed in to Google,
 * start scan"; and closed, with that start, "Reopen Google window" and
 * Cancel, in the order and roles of step 1's closed face (the developer's
 * request, 2026-11-26: a closed Google window behaves "just exactly like"
 * a closed sign-in window). The Google sign-in is kept in its browser's
 * profile, so the start checks it in a hidden browser and the reopen opens
 * a new Google window from it; the site's window is left as it is. One
 * card, not the site card followed by the Google card:
 * both windows belong to one sign-in, and "Cancel sign-in" ends both, so a
 * second card with its own cancel would be two controls for one job (one
 * control, one job). Not a shared sub-component with GoogleSignInCard
 * either: what the two share is this file's pattern (the `Card`, one
 * heading per face, focus on it, the polite live region, errors as text,
 * one primary button beside Cancel), while their buttons, endpoints and
 * faces differ; the Google wording is reused from `GOOGLE_SIGN_IN`, so the
 * same thing has the same words (SC 3.2.4 Consistent Identification, Level
 * AA). A Google window that could not open, or whose sign-in could not be
 * moved to the scan, returns the card to step 1 with the reason as text.
 *
 * The window's state is said in the heading and the text, never by colour
 * or an icon alone (SC 1.4.1 Use of Color, Level A).
 *
 * Focus moves to the card heading when the face or the step changes, and
 * when the card first appears. The button the person pressed (the form's
 * submit button, Reopen, "next: sign in to Google") is gone after the
 * change, and focus left on a removed element falls back to the page top,
 * so the next Tab would restart the page (SC 2.4.3 Focus Order, Level A).
 * Moving to the heading puts the reader where the new content starts. A
 * polite live region carries the face's one-line explanation, so a change
 * that happens while the person is in a sign-in window, such as the window
 * closing, is still announced (SC 4.1.3 Status Messages, Level AA).
 * Rejected: an assertive alert. A closed window is news, not an error, and
 * an alert would interrupt whatever the reader was doing.
 *
 * `purpose="continue"` (2026-12-22) is the same card in Continue scan's
 * dialog, for a report a sign-in scan made: the same faces and buttons, with
 * "continue" for "start" (SIGN_IN_CONTINUE), as GoogleSignInCard does there.
 * It drops its own frame and its headings start one level lower, under the
 * dialog's title (SC 1.3.1 Info and Relationships, Level A). The start
 * route knows from the sign-in itself which report it continues.
 */
export function LocalSignInCard({
  signInId,
  alreadyWaiting,
  onEnded,
  onStarted,
  purpose = "scan",
}: {
  signInId: string;
  alreadyWaiting: boolean;
  onEnded: (
    reason: SignInEnd,
    settings: NewScanPayload | null,
    keepMinutes: number,
    hadGoogle: boolean,
  ) => void;
  onStarted: (scanId: number) => void;
  /** "continue": in Continue scan's dialog, for a run of a report. */
  purpose?: "scan" | "continue";
}) {
  const inDialog = purpose === "continue";
  const words = inDialog ? SIGN_IN_CONTINUE : SIGN_IN;
  const Heading = inDialog ? "h3" : "h2";
  const SubHeading = inDialog ? "h4" : "h3";
  const InnerHeading = inDialog ? "h5" : "h4";
  const whatHappens = inDialog ? "What happens when you continue" : "What happens when you start";
  const status = useQuery({
    queryKey: ["local-sign-in", signInId],
    queryFn: () => api.getLocalSignIn(signInId),
    refetchInterval: 1000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
    retry: false,
  });
  // The settings and limit from the last answer, so the form can be refilled
  // and the message worded even after the server has forgotten the sign-in.
  // `hadGoogle`: a Google window was opened, so the ended notice also says
  // Axcess signed out of Google and deleted that browser's data.
  const last = useRef<{ settings: NewScanPayload | null; minutes: number; hadGoogle: boolean }>({
    settings: null,
    minutes: 30,
    hadGoogle: false,
  });
  useEffect(() => {
    if (!status.data) return;
    last.current = {
      settings: status.data.settings ?? last.current.settings,
      minutes: status.data.keep_minutes,
      hadGoogle: last.current.hadGoogle || Boolean(status.data.google),
    };
  }, [status.data]);

  const ended = useRef(false);
  const end = (reason: SignInEnd) => {
    if (ended.current) return;
    ended.current = true;
    onEnded(reason, last.current.settings, last.current.minutes, last.current.hadGoogle);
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
    mutationFn: () => api.startLocalSignInScan(signInId),
    onSuccess: ({ scan_id }) => onStarted(scan_id),
  });
  const reopen = useMutation({
    mutationFn: () => api.reopenLocalSignIn(signInId),
    onSettled: () => void status.refetch(),
  });
  const openGoogle = useMutation({
    mutationFn: () => api.openLocalSignInGoogle(signInId),
    onSettled: () => void status.refetch(),
  });
  const reopenGoogle = useMutation({
    mutationFn: () => api.reopenSignInGoogle(signInId),
    onSettled: () => void status.refetch(),
  });
  const cancel = useMutation({
    mutationFn: () => api.cancelLocalSignIn(signInId),
    onSuccess: () => end("cancelled"),
  });
  const busy =
    start.isPending ||
    reopen.isPending ||
    openGoogle.isPending ||
    reopenGoogle.isPending ||
    cancel.isPending;

  const data = status.data;
  const face: "opening" | "open" | "closed" =
    !data || data.status === "opening_browser"
      ? "opening"
      : data.window_open
        ? "open"
        : "closed";
  // "Sign in to Google for Google files": two steps. Step 2 once a Google
  // window is opening or open; back to step 1 if it failed.
  const withGoogle = data?.settings?.google_sign_in === true;
  const google = data?.google ?? null;
  const step: "site" | "google" = google && google.status !== "failed" ? "google" : "site";
  const googleFace: "opening" | "open" | "closed" =
    !google || google.status === "opening_browser"
      ? "opening"
      : google.window_open
        ? "open"
        : "closed";
  const copy = step === "google" ? words.google[googleFace] : words[face];
  const faceKey = step === "google" ? `google-${googleFace}` : face;
  const keepMinutes = data?.keep_minutes ?? 30;

  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus();
  }, [faceKey]);

  // A start refused because another scan is running leaves the sign-in
  // waiting; the message says so. Clear it once the face changes, so an old
  // refusal does not sit under a new state.
  const { reset: resetStart } = start;
  const { reset: resetReopen } = reopen;
  const { reset: resetOpenGoogle } = openGoogle;
  const { reset: resetReopenGoogle } = reopenGoogle;
  useEffect(() => {
    resetStart();
    resetReopen();
    resetOpenGoogle();
    resetReopenGoogle();
  }, [faceKey, resetStart, resetReopen, resetOpenGoogle, resetReopenGoogle]);

  const content = (
    <>
      {withGoogle && (
        <p className="text-xs font-semibold text-umich-blue">{words.steps[step]}</p>
      )}
      <Heading
        ref={heading}
        tabIndex={-1}
        className={`${withGoogle ? "mt-1 " : ""}${inDialog ? "text-lg" : "text-xl"} font-bold text-fg focus:outline-none focus-visible:ring-2 focus-visible:ring-umich-blue`}
      >
        {copy.title}
      </Heading>
      {/* When the form was submitted while this one waited, say why no
          second window opened: Axcess keeps one sign-in at a time (W3C
          COGA, "Making Content Usable": tell people what happened and why).
          Only then is the site named: the form may have asked for another
          site, and start scans this one. */}
      {alreadyWaiting && (
        <>
          {data?.site && (
            <p className="mt-2 text-sm font-semibold text-fg">{words.site(data.site)}</p>
          )}
          <p className="mt-2 text-sm text-fg-muted">{words.alreadyWaiting}</p>
        </>
      )}
      <StatusMessage className="mt-2 text-sm text-fg-muted">
        {copy.detail}
      </StatusMessage>

      {status.error && !gone && (
        <p className={ERROR_BOX} role="alert">
          {errorText(status.error)}
        </p>
      )}
      {/* A Google window that failed: back on step 1, with why, so the
          person can try "next: sign in to Google" again or cancel. */}
      {step === "site" && google?.status === "failed" && google.error && (
        <p className={ERROR_BOX} role="alert">
          {google.error}
        </p>
      )}

      {step === "site" && face === "closed" && (
        <div className="mt-4 rounded-xs border border-edge bg-surface-subtle p-4 text-sm text-fg-muted">
          {/* The limit and the expiry are stated where the choice is made,
              not left for the person to discover after reopening (rule 12
              in docs/plain-language.md: never drop a limit to save space). */}
          <p>{words.limit}</p>
          <p className="mt-2">{words.keep(keepMinutes)}</p>
        </div>
      )}

      {step === "site" && face === "open" && (
        <div className="mt-6 rounded-xs border-2 border-umich-blue bg-umich-blue/5 p-5">
          <SubHeading className="font-semibold text-fg">Finished signing in?</SubHeading>
          <p className="mt-1 text-sm text-fg-muted">
            Check that the browser window shows the site you signed in to, not
            the U-M or Duo sign-in screen.
          </p>
          <div className="ax-panel mt-4 p-3">
            <InnerHeading className="text-sm font-semibold text-fg">
              {withGoogle ? words.whatHappensNext : whatHappens}
            </InnerHeading>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-fg-muted">
              {withGoogle ? (
                <>
                  {words.nextSteps.map((line) => (
                    <li key={line}>{line}</li>
                  ))}
                  <li>{words.keepOpen(keepMinutes)}</li>
                </>
              ) : (
                <>
                  <li>
                    If &ldquo;Show the scanning browser window&rdquo; is off,
                    Axcess moves your sign-in to a hidden browser and closes the
                    sign-in window.
                  </li>
                  <li>
                    If it is on, the scan runs in this signed-in window. Leave it
                    open. Closing it ends the scan.
                  </li>
                  <li>{words.progress}</li>
                  <li>{words.keepOpen(keepMinutes)}</li>
                </>
              )}
            </ul>
          </div>
        </div>
      )}

      {step === "google" && googleFace === "closed" && data?.forget_in_seconds != null && (
        <p className="mt-4 rounded-xs border border-edge bg-surface-subtle p-4 text-sm text-fg-muted">
          {words.google.forget(keepMinutes)}
        </p>
      )}

      {step === "google" && googleFace === "open" && (
        <div className="ax-panel mt-4 p-3">
          <SubHeading className="text-sm font-semibold text-fg">{whatHappens}</SubHeading>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-fg-muted">
            {words.google.steps.map((line) => (
              <li key={line}>{line}</li>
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
      {reopenGoogle.error && (
        <p className={ERROR_BOX} role="alert">
          {errorText(reopenGoogle.error)}
        </p>
      )}
      {openGoogle.error && (
        <p className={ERROR_BOX} role="alert">
          {errorText(openGoogle.error)}
        </p>
      )}
      {cancel.error && (
        <p className={ERROR_BOX} role="alert">
          {errorText(cancel.error)}
        </p>
      )}

      {/* One primary button, the likeliest next step, as on the stopped-scan
          card (ScanDetail): start, or, in step 1 of a scan with the Google
          sign-in, "next: sign in to Google". "Cancel sign-in" sits next to it
          as a secondary button. It says "sign-in", not "scan", because no
          scan exists yet; it closes the window (both windows, with the
          Google sign-in), erases the kept sign-in and returns to the form
          with every entry kept (SC 3.3.7 Redundant Entry, Level A). The
          buttons keep their place in each face, so a returning reader finds
          them where they were (SC 3.2.3 Consistent Navigation, Level AA,
          applied within the card). Step 2 offers start with the Google
          window open or closed, and "Reopen Google window" only while it
          is closed, in the place "Reopen sign-in window" has in step 1, as
          on the Google card. */}
      <div className="mt-5 flex flex-wrap gap-3">
        {step === "site" && face !== "opening" && withGoogle && (
          <Button variant="primary" onClick={() => openGoogle.mutate()} disabled={busy}>
            {openGoogle.isPending ? words.openingGoogle : words.nextGoogle}
          </Button>
        )}
        {((step === "site" && face !== "opening" && !withGoogle) ||
          (step === "google" && googleFace !== "opening")) && (
          <Button variant="primary" onClick={() => start.mutate()} disabled={busy}>
            {start.isPending
              ? words.starting
              : step === "google"
                ? words.google.start
                : words.start}
          </Button>
        )}
        {step === "site" && face === "closed" && (
          <Button onClick={() => reopen.mutate()} disabled={busy}>
            {reopen.isPending ? words.reopening : words.reopen}
          </Button>
        )}
        {step === "google" && googleFace === "closed" && (
          <Button onClick={() => reopenGoogle.mutate()} disabled={busy}>
            {reopenGoogle.isPending ? words.google.reopening : words.google.reopen}
          </Button>
        )}
        <Button onClick={() => cancel.mutate()} disabled={busy}>
          {cancel.isPending ? words.cancelling : words.cancel}
        </Button>
      </div>
    </>
  );
  return inDialog ? (
    <div className="[overflow-anchor:none]">{content}</div>
  ) : (
    <Card className="max-w-3xl p-6 [overflow-anchor:none]">{content}</Card>
  );
}

/**
 * A short note at the top of a running sign-in scan's progress page: where
 * the scan's browser is and what keeps it going.
 *
 * New scan used to stop on an in-between panel once a sign-in scan started
 * ("Scanning in the background", with its own live page activity, pause
 * button, estimate and a link to "Open full scan progress"). The developer
 * asked to skip it and open the scan's progress page at once, as a public
 * scan does (2026-11-26): one place to watch any scan (W3C COGA, "Making
 * Content Usable", https://www.w3.org/TR/coga-usable/, paraphrased: one way
 * to do one thing). What only that panel said is kept here and on the
 * progress page itself, so nothing a reader needs is lost:
 * - what to leave alone (this note): the signed-in window, while the scan
 *   runs in it. Not said for a scan in a hidden browser: "Keep Axcess
 *   running" is true of every scan and a public scan's page does not say
 *   it either, so the note added nothing there (the developer, 2026-11-26).
 *   Said for "Open but minimized" too (2026-12-14), and that is where the
 *   window is: closing it stops the scan just the same, and a minimized
 *   window is the easiest one to close without thinking of the scan;
 * - why a sign-in scan failed: now saved as the scan's own failure reason
 *   (server ``_finish_local_login_scan``), shown by the scan page's "Why it
 *   failed", and kept after Axcess restarts;
 * - starting again with the same settings: the scan page's "Change settings
 *   first" (``from=``), which already opens the sign-in tab for a sign-in
 *   scan.
 * Shown only while Axcess knows the run (``/api/local-login-scans/{id}``,
 * same computer, held in memory); otherwise nothing, so a public scan or a
 * browser on another computer sees the progress page exactly as before. A
 * polite live region, so the move from preparing to scanning is announced
 * without moving focus (SC 4.1.3 Status Messages, Level AA).
 */
export function SignInScanNote({ scanId }: { scanId: number }) {
  const status = useQuery({
    queryKey: ["local-login-scan", scanId],
    queryFn: () => api.getLocalLoginScan(scanId),
    refetchInterval: (query) =>
      query.state.data?.status === "verifying_authentication" ? 1000 : false,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: false,
    retry: false,
  });
  const state = status.data?.status;
  if (state !== "verifying_authentication" && state !== "scanning") return null;
  if (state === "scanning" && status.data?.browser_backgrounded) return null;
  const text =
    state === "verifying_authentication"
      ? "Axcess is setting up your signed-in session for the scan. Pages appear below once it starts."
      : status.data?.browser_minimized
        ? "Axcess is scanning in your signed-in browser, which it keeps minimized. Leave that window open until the scan finishes."
        : "Axcess is scanning in your signed-in browser. Leave the browser window open until the scan finishes.";
  return (
    <Card className="mb-4 p-4">
      <h2 className="font-semibold text-fg">{SIGN_IN.scanEyebrow(scanId)}</h2>
      <StatusMessage className="mt-1 text-sm text-fg-muted">
        {text}
      </StatusMessage>
    </Card>
  );
}
