import { type ReactNode, useEffect, useId, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Clock3, Sparkles } from "lucide-react";
import { ApiError, api } from "../api/client";
import type { AltCheckAllStatus } from "../api/types";
import { useAiSetup } from "../hooks/useAiSetup";
import { formatDuration } from "../lib/scanProgress";
import { ALT_CHECK_ALL_BLOCKED_LABEL, ALT_CHECK_ALL_END_LABEL } from "../lib/terms";
import { AiStatus } from "./AiStatus";
import { AI_PANEL, Button, LinkButton } from "./ui";

/**
 * "Suggest alt text for all images": the Images tab's card that asks the
 * local AI model about every image in the report, one at a time (the
 * developer's request, 2026-12-08: "generate all alt text button inside
 * images tab").
 *
 * **What it does.** One button starts a run in the Axcess server
 * (src/audit/web/alt_check_all.py). The run covers every image of the report
 * that has no suggestion yet and that the model can look at, worst verdict
 * first, the table's own order. The card shows how far it is, lets a person
 * stop it, and says how it ended. Pressing the button again carries on with
 * the images that are left; a run never writes over a suggestion.
 *
 * **Why its own card, there from the start.** One image can take a minute
 * or more, so a report of a thousand images is hours of work: the control
 * needs room for progress, a Stop button and a result. Rejected: a bare
 * button beside the ZIP download that grows into a panel when pressed,
 * which FixSuggestion.tsx records as rejected for the AI suggestion ("One
 * card from the start": the layout jumps, and the wait and the caution are
 * said only after the press). Rejected: the table's bar, which TableBar
 * keeps for what narrows the rows, and the pager. The card sits above the
 * group buttons because it acts on the whole report, like the numbers above
 * it; the group buttons and the table under them show one group.
 *
 * **Its words.** The developer said "generate all alt text". The tab
 * already says "Suggest alt text" (the row's button) and "Suggested alt
 * text" (the column), so the card uses those words: one name for one thing
 * (docs/plain-language.md; W3C COGA "Making Content Usable",
 * https://www.w3.org/TR/coga-usable/). Every button says a verb and its
 * object, with the number of images it will ask about (AGENTS.md, Interface
 * language rule 8).
 *
 * **No confirm dialog.** The sentences above the button say what will
 * happen before the press, stopping costs nothing, and nothing that exists
 * is written over (W3C COGA "Making Content Usable", paraphrased: say what
 * will happen before an action, and let people stop it).
 *
 * **One control, one job** (AGENTS.md; recorded 2026-12-08). A row's
 * "Suggest alt text" button and this card's button both ask the model for
 * a suggestion. They are two jobs: one image now, with the person waiting
 * on it; and all of them, over minutes or hours, in the background. Neither
 * holds a setting to reset. The developer asked for the second one by name.
 *
 * **Its look.** The AI suggestion panel's look (AI_PANEL in ui.tsx: tint,
 * thick left border, sparkle icon) on a section named by its heading, so
 * areas the AI writes in are identified the same way everywhere (SC 3.2.4
 * Consistent Identification, Level AA). The start button is the secondary
 * button with the sparkle, as "Suggest a fix (AI)" is. "Stop suggesting alt
 * text" is the secondary button too, not the red one the scan page uses for
 * "Stop scan": stopping here loses nothing, as "Stop this suggestion" does.
 *
 * **Progress.** A native <progress> named by a <label> with the count in
 * words ("34 of 114 suggestions written"), so the number is never only a
 * bar's length (SC 1.4.1 Use of Color, Level A; W3C "Using ARIA", rule 1,
 * https://www.w3.org/TR/using-aria/#rule1, paraphrased: use the native
 * element when it has what you need). "Time left" uses the scan page's
 * words and whole minutes, and appears once three images are timed. The
 * card asks the server again every five seconds while a run works, and the
 * Stop button is there the whole time (SC 2.2.2 Pause, Stop, Hide, Level A).
 * The count and the time are not live regions: a line that changed every
 * few seconds would talk over everything else a screen reader user does.
 *
 * **Announcements.** Through the tab's one polite live region (``announce``;
 * SC 4.1.3 Status Messages, Level AA), not a second one: the start, each
 * quarter, waiting for a scan and carrying on, the end, and when the card
 * can start after it said it could not: another report's run has ended, or
 * the AI service is ready. Not every image.
 *
 * **Focus** (SC 2.4.3 Focus Order, Level A). Start and Stop replace the
 * button that was pressed, so focus moves to the card's heading, the start
 * of the new content, as the AI suggestion panel does. Only if focus is
 * still where the press left it when the answer comes: a person who moved
 * on while the request was out, to a row's button or to another control
 * of this card, keeps their place (review of 2026-12-15). When a run ends by
 * itself, focus moves there only if it was inside this card, on the Stop
 * button that has just gone. The same holds when the AI service comes back
 * and "Start AI again" leaves the card: focus goes to the heading only if
 * it was on that button or its state line. A person reading the table
 * keeps their place: moving them would be a change they did not start
 * (SC 3.2.5 Change on Request, Level AAA, paraphrased: a change of context
 * happens only when the person asks for it).
 *
 * **When it cannot start.** The card says why in a sentence and shows no
 * disabled button: a disabled button cannot be focused or explain itself
 * (W3C COGA "Making Content Usable", paraphrased: do not offer controls
 * that cannot work). While a start or a stop is on its way the button keeps
 * focus and says so (aria-disabled, not disabled). With the private AI
 * service not ready (stopped, or still starting when the app opens), the
 * shared AI state (AiStatus.tsx) is shown here, with its "Start AI again"
 * button when the service has stopped: the same state and action as
 * everywhere else. With the local AI check off, or for a protected report,
 * there is no card: the table's own notice already says the check is off,
 * and a protected report's images are never sent to a model.
 *
 * **New rather than extended.** FixSuggestion was considered: it is one
 * request for one occurrence, with a saved record, two views and a rule
 * check, and it has no progress across many items. The parts that fit are
 * reused: its look (AI_PANEL), its heading and focus pattern, Button,
 * LinkButton and AiStatus. The progress bar is the third <progress> written
 * by hand (two are in routes/AiSetup.tsx); a shared one is owed if a fourth
 * comes.
 *
 * The standard for the card's buttons' size is the shared Button's 44px
 * (SC 2.5.5 Target Size (Enhanced), Level AAA). The card is one column of
 * text that wraps, so it reflows at 320px (SC 1.4.10 Reflow, Level AA).
 */

/** How often the card asks where a run stands, in milliseconds. */
const POLL_MS = 5_000;
/** Slower while another report's run has the model: that can last hours. */
const BUSY_POLL_MS = 15_000;

/**
 * Under a row's button when the last run could not get an answer for its
 * image, so "ask again" in the card has somewhere to point.
 */
export const RUN_FAILED_NOTE =
  "The local AI model could not answer for this image. Ask again, or write its alt text by hand.";

export function altCheckAllKey(scanId: number) {
  return ["alt-check-all", scanId] as const;
}

/**
 * Where "Suggest alt text for all images" stands for one report. The Images
 * route and this card read the same record: the route shows "Checking…" on
 * the row the run is on and refreshes the table as suggestions arrive.
 */
export function useAltCheckAll(scanId: number, enabled: boolean) {
  return useQuery({
    queryKey: altCheckAllKey(scanId),
    queryFn: () => api.getAltCheckAll(scanId),
    enabled,
    staleTime: 0,
    // Asks again only while something can change without the person: a run
    // working, another report's run ending, or the AI service starting.
    // The browser stops the timer while the page is hidden, and coming back
    // asks at once.
    refetchInterval: (query) => {
      const status = query.state.data;
      if (!status) return false;
      if (status.state === "running" || status.state === "waiting") return POLL_MS;
      if (status.blocked === "service_stopped") return POLL_MS;
      if (status.blocked === "busy") return BUSY_POLL_MS;
      return false;
    },
    refetchOnWindowFocus: true,
  });
}

function count(n: number, one: string, many: string): string {
  return `${n.toLocaleString()} ${n === 1 ? one : many}`;
}

function isWorking(status: AltCheckAllStatus): boolean {
  return status.state === "running" || status.state === "waiting";
}

const WAITING = "Waiting: a scan is running. This carries on when the scan ends.";

/** "34 of 114 suggestions written": the progress bar's name, and a quarter's announcement. */
function progressWords(status: AltCheckAllStatus): string {
  return `${status.written.toLocaleString()} of ${count(status.total, "suggestion", "suggestions")} written`;
}

/** How a run ended, in the sentences the card shows and the live region says. */
function endedWords(status: AltCheckAllStatus): string[] {
  const done = status.written + status.failed;
  const lines: string[] = [];
  if (status.end_reason === "finished") {
    lines.push(
      status.written > 0
        ? `Done. The local AI model wrote alt text for ${count(status.written, "image", "images")}. Check each one before you use it.`
        : "Done. The local AI model could not answer for any image.",
    );
  } else {
    const saved =
      status.written > 0
        ? `${count(status.written, "suggestion is", "suggestions are")} saved.`
        : "No suggestion was written.";
    const reason = status.end_reason ? ALT_CHECK_ALL_END_LABEL[status.end_reason] : "";
    lines.push(
      `Stopped at ${done.toLocaleString()} of ${count(status.total, "image", "images")}. ${saved}${reason ? ` ${reason}` : ""}`,
    );
  }
  if (status.failed > 0) {
    // "Their rows say so" only when every one of them is marked: the status
    // carries the first 200 failed images.
    const marked = status.failed_image_ids.length >= status.failed;
    const one = status.failed === 1;
    lines.push(
      `${count(status.failed, "image", "images")} could not be answered${
        marked ? (one ? ", and its row in the table says so" : ", and their rows in the table say so") : ""
      }. You can ask again, or write ${one ? "its" : "their"} alt text by hand.`,
    );
  }
  return lines;
}

/** Images with no suggestion that a run cannot cover, and what to do about them. */
function leftOutWords(status: AltCheckAllStatus, starting: boolean): string | null {
  if (status.left_out <= 0) return null;
  const one = status.left_out === 1;
  const why = one
    ? "it is drawn in the page code (SVG) or was not saved"
    : "they are drawn in the page code (SVG) or were not saved";
  return starting
    ? `It leaves out ${count(status.left_out, "image", "images")} the model cannot look at: ${why}.`
    : `The model cannot look at ${count(status.left_out, "image", "images")}: ${why}. Check ${one ? "its" : "their"} alt text by hand.`;
}

function timeLeftWords(status: AltCheckAllStatus): string {
  if (status.seconds_left == null) return "the estimate appears after three images";
  if (status.seconds_left < 60) return "less than a minute";
  return `about ${formatDuration(status.seconds_left)}`;
}

/**
 * The shared AI state and its "Start AI again" button, for the one state
 * that needs them: the desktop app's own AI service is not ready. That is
 * true when it has stopped, and for the first seconds after the app opens,
 * while it loads the model ("AI is starting", no button). The card's own
 * sentence above it is worded to be true in both (lib/terms.ts,
 * ALT_CHECK_ALL_BLOCKED_LABEL).
 *
 * Its own component so the AI setup is asked for only in that state. Asked
 * for by the card itself, every visit to the Images tab on a shared server
 * made a request that answers 404 there (useAiSetup says why), for a state
 * a shared server never has: its AI belongs to whoever runs it.
 */
function StoppedAiService() {
  const aiSetup = useAiSetup();
  if (!aiSetup) return null;
  return (
    <div className="mt-2">
      <AiStatus />
    </div>
  );
}

export default function SuggestAllAltText({
  scanId,
  status,
  announce,
}: {
  scanId: number;
  /** From ``useAltCheckAll``, which the route also reads. */
  status: AltCheckAllStatus;
  /** Says a message in the tab's one polite live region. */
  announce: (message: string) => void;
}) {
  const queryClient = useQueryClient();
  const headingId = useId();
  const progressId = useId();
  const sectionRef = useRef<HTMLElement>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const focusHeading = useRef(false);
  const queryKey = altCheckAllKey(scanId);

  // Where focus was when Start or Stop was pressed: on that button, or on
  // the page when a mouse press focused nothing (Safari does that).
  const pressedFrom = useRef<Element | null>(null);
  const settle = (next: AltCheckAllStatus) => {
    // Read before the new content replaces the button. The button keeps
    // focus while its request is out (aria-disabled, not disabled), so
    // focus anywhere else means the person moved on: they keep their place.
    focusHeading.current = document.activeElement === pressedFrom.current;
    pressedFrom.current = null;
    queryClient.setQueryData(queryKey, next);
  };
  // Why the last press did nothing, in the server's words. A refused start
  // or stop also means the card's picture is out of date (another report's
  // run began, the report changed), so it asks again.
  const [errorText, setErrorText] = useState<string | null>(null);
  const pressing = () => {
    pressedFrom.current = document.activeElement;
    setErrorText(null);
  };
  const refused = (error: unknown) => {
    pressedFrom.current = null;
    setErrorText(
      error instanceof ApiError ? error.message : "Axcess could not reach the server. Try again.",
    );
    void queryClient.invalidateQueries({ queryKey });
  };
  const start = useMutation({
    mutationFn: () => api.startAltCheckAll(scanId),
    onMutate: pressing,
    onSuccess: settle,
    onError: refused,
  });
  const stop = useMutation({
    mutationFn: () => api.stopAltCheckAll(scanId),
    onMutate: pressing,
    onSuccess: settle,
    onError: refused,
  });

  // Whether keyboard focus is inside the card, read while React still shows
  // the controls that are about to change. After the change the Stop button
  // is gone and focus has fallen to the page, which looks the same as focus
  // that was never here.
  const focusWasInside = useRef(false);
  focusWasInside.current = Boolean(sectionRef.current?.contains(document.activeElement));

  // Where keyboard focus last landed: in this card or not. It stays as it is
  // while focus sits on the page itself, which is where a control that was
  // removed leaves it. The shared AI state needs this, not the reading above:
  // its "Start AI again" button goes as soon as the service says it is
  // starting, by that component's own change, seconds before this card has
  // anything new to show. By then focus is already on the page (seen with
  // the real service, 2026-12-08).
  const lastFocusInCard = useRef(false);
  useEffect(() => {
    const landed = (event: FocusEvent) => {
      lastFocusInCard.current =
        event.target instanceof Node && Boolean(sectionRef.current?.contains(event.target));
    };
    document.addEventListener("focusin", landed);
    return () => document.removeEventListener("focusin", landed);
  }, []);

  // Runs after the new content exists, so the move is to real content.
  useEffect(() => {
    if (focusHeading.current && headingRef.current) {
      focusHeading.current = false;
      headingRef.current.focus();
    }
  });

  // What changed since the last look: said once in the live region. The
  // first look says nothing: opening the tab is not news.
  const last = useRef<AltCheckAllStatus | null>(null);
  const quarter = useRef(0);
  useEffect(() => {
    const was = last.current;
    last.current = status;
    const quarterNow =
      status.total > 0 ? Math.floor(((status.written + status.failed) * 4) / status.total) : 0;
    if (!was || was.scan_id !== status.scan_id) {
      quarter.current = quarterNow;
      return;
    }
    const wasWorking = isWorking(was);
    const working = isWorking(status);
    if (!wasWorking && working) {
      quarter.current = 0;
      announce(
        `Started. The local AI model is writing alt text for ${count(status.total, "image", "images")}, one at a time.`,
      );
      return;
    }
    if (wasWorking && !working) {
      if (status.state === "ended") announce(endedWords(status).join(" "));
      const active = document.activeElement;
      if (focusWasInside.current && (!active || active === document.body)) {
        headingRef.current?.focus();
      }
      return;
    }
    if (!working) {
      // The card said "you can start here when that ends": say when it has.
      if (was.blocked === "busy" && status.can_start) {
        announce("The other report has ended. You can suggest alt text for this report now.");
      }
      // The AI service was not ready and now is: the shared AI state has
      // just left the card. A person who pressed its "Start AI again" was
      // on that button, which went when the service began to start, or on
      // the state line it moves focus to; either way their focus is on the
      // page now. It goes to the heading, as after Start and Stop, and the
      // card says that it can start. Focus that landed anywhere else since
      // stays where it is.
      if (was.blocked === "service_stopped" && status.blocked !== "service_stopped") {
        if (status.can_start) {
          announce("The AI service is ready. You can suggest alt text for this report now.");
        }
        // Either sign will do: focus was in the card when this change
        // began, or it last landed there. The second is an event, and a
        // window that is not in front sends none.
        const active = document.activeElement;
        if (
          (focusWasInside.current || lastFocusInCard.current) &&
          (!active || active === document.body)
        ) {
          headingRef.current?.focus();
        }
      }
      return;
    }
    if (was.state === "running" && status.state === "waiting") {
      announce(WAITING);
    } else if (was.state === "waiting" && status.state === "running") {
      announce("The scan has ended. Suggesting alt text again.");
    } else if (quarterNow > quarter.current && quarterNow < 4) {
      announce(`${progressWords(status)}.`);
    }
    quarter.current = Math.max(quarter.current, quarterNow);
  }, [status, announce]);

  // The table's own notice says the check is off; a protected report's
  // images are never sent to a model. Nothing to offer, so no card.
  if (status.blocked === "check_off" || status.blocked === "protected") return null;

  const working = isWorking(status);
  const line = "mt-1 max-w-measure text-sm text-fg";

  let body: ReactNode;
  if (working) {
    body = (
      <>
        <div className="mt-2 max-w-measure">
          <label htmlFor={progressId} className="block text-sm font-semibold text-fg">
            {progressWords(status)}
          </label>
          <progress
            id={progressId}
            max={Math.max(1, status.total)}
            value={status.written}
            className="mt-1 h-3 w-full accent-umich-blue"
          />
        </div>
        {status.state === "waiting" ? (
          <p className={line}>{WAITING}</p>
        ) : (
          <p className="mt-1 flex max-w-measure items-start gap-1.5 text-sm text-fg-muted">
            <Clock3 className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
            <span>
              <span className="font-semibold text-fg">Time left:</span> {timeLeftWords(status)}
            </span>
          </p>
        )}
        {status.failed > 0 && (
          <p className={line}>
            {count(status.failed, "image", "images")} could not be answered so far.
          </p>
        )}
        <p className={line}>You can leave this page. It keeps going while Axcess is open.</p>
        {/* aria-disabled, not disabled, while the stop is on its way: a
            disabled button drops keyboard focus to the page (SC 2.4.3). */}
        <Button
          key="stop"
          className="mt-3"
          type="button"
          aria-disabled={stop.isPending || undefined}
          onClick={() => {
            if (!stop.isPending) stop.mutate();
          }}
        >
          {stop.isPending ? "Stopping…" : "Stop suggesting alt text"}
        </Button>
      </>
    );
  } else {
    const ended = status.state === "ended";
    // Said where a run is on offer or has nothing left to do. While
    // something else is in the way, that is the one thing to say.
    const leftOut =
      status.can_start || status.blocked === "nothing_left"
        ? leftOutWords(status, status.can_start && !ended)
        : null;
    // After a run that finished, "Done" has already said nothing is left.
    const saidByDone = ended && status.end_reason === "finished" && status.blocked === "nothing_left";
    const blocked = status.blocked && !saidByDone ? ALT_CHECK_ALL_BLOCKED_LABEL[status.blocked] : null;
    body = (
      <>
        {ended && endedWords(status).map((words) => (
          <p key={words} className={line}>
            {words}
          </p>
        ))}
        {status.can_start && !ended && (
          <>
            <p className={line}>
              The local AI model can write alt text for the{" "}
              {count(status.remaining, "image", "images")} in this report that{" "}
              {status.remaining === 1 ? "has" : "have"} none suggested yet.
            </p>
            <p className={line}>
              It looks at one image at a time, and one image can take a minute or more. You can
              stop it and carry on later.
            </p>
          </>
        )}
        {status.blocked === "busy" && status.busy_scan_id != null ? (
          <p className={line}>
            The local AI model is suggesting alt text for report #{status.busy_scan_id}. You can
            start here when that ends.
          </p>
        ) : (
          blocked && <p className={line}>{blocked}</p>
        )}
        {leftOut && <p className={line}>{leftOut}</p>}
        {status.blocked === "service_stopped" && <StoppedAiService />}
        {status.blocked === "busy" && status.busy_scan_id != null && (
          <LinkButton className="mt-3" to={`/scans/${status.busy_scan_id}/images`}>
            Images in report #{status.busy_scan_id}
          </LinkButton>
        )}
        {status.can_start && (
          <Button
            key="start"
            className="mt-3"
            type="button"
            aria-disabled={start.isPending || undefined}
            onClick={() => {
              if (!start.isPending) start.mutate();
            }}
          >
            <Sparkles className="h-4 w-4" aria-hidden />
            {start.isPending
              ? "Starting…"
              : ended
                ? `Suggest alt text for the ${count(status.remaining, "image", "images")} left`
                : `Suggest alt text for ${status.remaining === 1 ? "the" : "all"} ${count(status.remaining, "image", "images")}`}
          </Button>
        )}
      </>
    );
  }

  return (
    <section ref={sectionRef} aria-labelledby={headingId} className={`mb-6 ${AI_PANEL}`}>
      <h2
        id={headingId}
        ref={headingRef}
        tabIndex={-1}
        className="flex items-center gap-1.5 text-sm font-semibold text-fg"
      >
        <Sparkles className="h-4 w-4" aria-hidden />
        Suggested alt text
      </h2>
      {body}
      {errorText && (
        <p role="alert" className="mt-2 max-w-measure text-sm text-sev-critical">
          {errorText}
        </p>
      )}
    </section>
  );
}
