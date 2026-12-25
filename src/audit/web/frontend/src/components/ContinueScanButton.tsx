import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Play } from "lucide-react";
import { useId, useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { api } from "../api/client";
import type {
  BrowserWindowChoice,
  ContinueOptions,
  ContinueScanChoices,
  ContinueScanSignIn,
  NewScanPayload,
  ScanDetail,
} from "../api/types";
import { useModalDialog } from "../hooks/useModalDialog";
import { useScanQuery } from "../hooks/useScanQuery";
import { useScanQueue, useShowWaitingScan } from "../hooks/useScanQueue";
import { cn } from "../lib/cn";
import { startWaitNote } from "../lib/scanQueue";
import { BOT_CHECK_NAMES, notScannedPhrase } from "../lib/pageLabels";
import { serverDate } from "../lib/serverTime";
import { GoogleSignInCard } from "./GoogleSignInCard";
import { LocalSignInCard, type SignInEnd } from "./LocalLoginScan";
import {
  ALL_DOCUMENTS,
  ALL_PAGES,
  BROWSER_WINDOW,
  GOOGLE_SIGN_IN_CONTINUE,
  NUMBERS,
  SIGN_IN_CONTINUE,
  SWITCHES,
  TAB_LOGIN,
} from "./newScan/copy";
import NumberField from "./newScan/NumberField";
import PillGroup from "./newScan/PillGroup";
import { LIMIT_MIN, PUBLIC_DEFAULTS, PUBLIC_POLICY } from "./newScan/scanPolicy";
import SwitchRow from "./newScan/SwitchRow";
import TextField from "./newScan/TextField";
import { Button, StatusMessage } from "./ui";

/**
 * "Continue scan": visits the pages and checks the documents a report
 * missed, and adds them to the same report.
 *
 * - What it is for. Until 2026-12-18 it carried on only a report cut off
 *   when Axcess closed ("Not finished"). Since then (the developer's
 *   decision) it carries on any report that missed pages or documents:
 *   pages over its page limit, pages not reached before it was stopped,
 *   pages beyond its link depth, documents over its document limit, not
 *   checked before it ended, or whose download timed out
 *   (audit/web/continuing.py). It is still its own action with its own
 *   name, apart from "Scan again", which always makes a new report (the
 *   developer's decision, 2026-11-20).
 * - Where it is (the developer's choice, 2026-12-18): under "Pages
 *   visited" in the report summary, and under "Could not check" on the
 *   Documents tab (`ContinueMissed`, below), beside the fact it acts on,
 *   the way a "Retry" sits beside "3 uploads failed". On Reports it still
 *   replaces "Scan again" only for a Not finished report: most reports
 *   stop at a limit, and offering it on every such row would take "Scan
 *   again" off most sites. One control on three screens, with one name and
 *   one dialog (SC 3.2.4 Consistent Identification, Level AA). Rejected: a
 *   second button, "Scan missed pages", which would do this one's job (W3C
 *   COGA, "Making Content Usable", https://www.w3.org/TR/coga-usable/:
 *   one way to do one thing); and a place in the report header, which a
 *   recorded decision keeps to the heading and Export report
 *   (routes/Issues.tsx).
 * - A button: it acts here instead of opening a form at another address.
 *   Starting a crawl of a real site must not follow from one stray click
 *   (the rule ScanAgainLink records), so it always opens a dialog first.
 * - One dialog for every report (`ContinueScanDialog`). It replaced
 *   window.confirm, which cannot hold choices: the person may leave pages
 *   or documents out of the run, and choose its limits ("continue with
 *   different settings", the developer's request, 2026-12-18). Only the
 *   limits can change: every other setting is the report's own, because
 *   its evidence so far was gathered with them, and the dialog says so.
 * - A native `<dialog>` opened with showModal() (useModalDialog): the
 *   browser traps focus, makes the page behind inert, closes it on Escape
 *   and returns focus to this button (WAI-ARIA APG Dialog (Modal) pattern,
 *   https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/). A real
 *   `<form>`, so Enter in a field sends it.
 * - It looks like a link, everywhere (the developer's choice, 2026-12-19):
 *   underlined, in the link colour, with no icon (Button's `link` look,
 *   `report-link`). Under a number it ends the sentence that says what is
 *   left: "131 pages not visited yet, continue scan." On Reports it matches
 *   "Open latest scan" beside it. It stays a `<button>`, because it opens a
 *   dialog here and goes to no other address (WAI-ARIA APG Button pattern,
 *   https://www.w3.org/WAI/ARIA/apg/patterns/button/), so a screen reader
 *   says "button". The tradeoffs, told to the developer before they chose:
 *   a sighted reader may expect a link to go somewhere, and on Reports
 *   "Scan again", which it replaces in some rows, keeps its icon. Until then
 *   it was a quiet button with a play icon and no underline.
 * - Real text in the name. On Reports the visible words come first, then
 *   screen-reader-only words naming the report and site (technique C7; SC
 *   2.5.3 Label in Name, Level A). In a sentence the words are only
 *   "continue scan": the sentence says what it continues, and the screen is
 *   that report's (SC 2.4.4 Link Purpose (In Context), Level A, applied to
 *   a control). No `aria-label`.
 * - An error loading the dialog's data, or from the server, shows as text
 *   inside the dialog with role="alert" (SC 3.3.1 Error Identification,
 *   Level A).
 */
/**
 * The button's own classes over the ghost look, shared with the Reports
 * table's sizing rows (routes/Scans.tsx, SizerRows), whose stand-in must be
 * as wide as the button.
 */
export const CONTINUE_SCAN_CLASS = "whitespace-nowrap";

/**
 * In a sentence the 44px target keeps the line's own height: a negative
 * margin as tall as the extra, as "List the pages visited" has
 * (ReportSummary, PagesVisitedAfter).
 */
const IN_SENTENCE_CLASS = "-my-[calc((var(--target,44px)_-_1.25rem)/2)]";

export default function ContinueScanButton({
  scanId,
  site,
  inSentence = false,
}: {
  scanId: number;
  site: string;
  /** Ends a sentence that says what is left: lower-case words, nothing hidden. */
  inSentence?: boolean;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button
        variant="link"
        className={cn(CONTINUE_SCAN_CLASS, inSentence && IN_SENTENCE_CLASS)}
        onClick={() => setOpen(true)}
      >
        {inSentence ? (
          "continue scan"
        ) : (
          <>
            Continue scan
            <span className="sr-only">: report #{scanId}, {site}</span>
          </>
        )}
      </Button>
      <ContinueScanDialog open={open} scanId={scanId} site={site} onClose={() => setOpen(false)} />
    </>
  );
}

const plural = (n: number, one: string, many: string) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

/** Pages found and not visited, at any depth. */
function pagesNotVisited(options: ContinueOptions): number {
  return options.pages_waiting + options.pages_beyond_depth.reduce((sum, row) => sum + row.pages, 0);
}

/** Pages in the report whose checks the scan stopped in the middle of. */
function pagesHalfChecked(options: ContinueOptions): number {
  return options.pages_half_checked ?? 0;
}

/** Documents the report did not get to. */
function documentsNotChecked(options: ContinueOptions): number {
  const { limit, not_checked, timed_out, waiting } = options.documents;
  return limit + not_checked + timed_out + waiting;
}

/** Google files that need a Google sign-in, which only a run signed in to Google checks. */
function googleFilesWaiting(options: ContinueOptions): number {
  return options.documents.google_sign_in ?? 0;
}

/** Sitemaps the report's pages point to that no run read yet. */
function sitemapsNotRead(options: ContinueOptions): number {
  return options.sitemaps_not_read ?? 0;
}

/** Whether the report missed anything Continue scan can visit or check. */
function missedAnything(options: ContinueOptions): boolean {
  return (
    pagesNotVisited(options) +
      options.pages_failed +
      pagesHalfChecked(options) +
      sitemapsNotRead(options) +
      documentsNotChecked(options) +
      googleFilesWaiting(options) >
    0
  );
}

/** Whether `ContinueMissed` has a line to show for this part. A screen that
 *  wraps it in its own element asks first, so that none is left empty: a
 *  screen reader stops on an empty `<dd>` as on a value (SC 1.3.1 Info and
 *  Relationships, Level A). */
export function showsContinueMissed(scan: ScanDetail, part: "pages" | "documents"): boolean {
  const options = scan.continuing;
  if (!options || !missedAnything(options)) return false;
  return (
    part === "pages" ||
    documentsNotChecked(options) - options.documents.waiting + googleFilesWaiting(options) !== 0
  );
}

/**
 * The line under a report number that says what the report missed, then
 * Continue scan (the developer's placement, 2026-12-18).
 *
 * `part="pages"` is for "Pages visited" in the report summary: it names the
 * pages and the documents, since the one run does both. `part="documents"`
 * is for "Could not check" on the Documents tab: it names only the
 * documents that number counts (over the limit, not checked before the scan
 * ended, no answer in time), not those still waiting when Axcess closed,
 * which are not "Could not check" yet. Google files that need a Google
 * sign-in (2026-12-19) are said apart there, "3 need a Google sign-in",
 * since only a run signed in to Google checks them; under "Pages visited"
 * they are among the documents not checked yet. Pages that could not be
 * loaded are not repeated: "3 pages could not be loaded" is already on the
 * line above, and the dialog says they are tried again.
 *
 * One sentence, the action last (the developer's wording, 2026-12-19): "131
 * pages not visited yet, continue scan." The reader meets what is left,
 * then what to do about it, in one line (W3C COGA, "Making Content
 * Usable": related content together). A report with only pages that could
 * not be loaded has no count here, so its line is "Continue scan" alone.
 *
 * A page the scan stopped in the middle of is said apart, "1 page not fully
 * checked yet" (2026-12-25). It is in the report, so "not visited" would be
 * wrong, and without it the count of pages visited reads as if each one had
 * every check (W3C COGA, "Making Content Usable": say what is left to do).
 *
 * Nothing shows while the scan runs, or when it missed nothing. A report
 * made with a sign-in to the site has the same action (2026-12-22): the
 * dialog opens the sign-in window again. Until then the sentence said it
 * could not be continued.
 */
export function ContinueMissed({ scan, part }: { scan: ScanDetail; part: "pages" | "documents" }) {
  const options = scan.continuing;
  if (!options || !showsContinueMissed(scan, part)) return null;
  const pages = pagesNotVisited(options);
  const documents = documentsNotChecked(options);
  const google = googleFilesWaiting(options);
  const couldNotCheck = documents - options.documents.waiting;
  const facts = (
    part === "documents"
      ? [
          couldNotCheck > 0 ? `${couldNotCheck.toLocaleString()} not checked yet` : null,
          google > 0 ? `${google.toLocaleString()} ${google === 1 ? "needs" : "need"} a Google sign-in` : null,
        ]
      : [
          pages > 0 ? `${plural(pages, "page", "pages")} not visited yet` : null,
          pagesHalfChecked(options) > 0
            ? `${plural(pagesHalfChecked(options), "page", "pages")} not fully checked yet`
            : null,
          sitemapsNotRead(options) > 0
            ? `${plural(sitemapsNotRead(options), "sitemap", "sitemaps")} not read yet`
            : null,
          documents + google > 0 ? `${plural(documents + google, "document", "documents")} not checked yet` : null,
        ]
  ).filter((fact): fact is string => fact !== null);
  const said = facts.join(", ");
  return (
    <span className="block">
      {said ? (
        <>
          {said},{" "}
          <ContinueScanButton scanId={scan.id} site={siteName(scan.address)} inSentence />.
        </>
      ) : (
        <ContinueScanButton scanId={scan.id} site={siteName(scan.address)} />
      )}
    </span>
  );
}

function siteName(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

/** "18 December 2026, 09:10": a report's date and time in the reader's locale. */
export function scanWhen(value: string | null | undefined): string | null {
  const at = serverDate(value);
  if (Number.isNaN(at.getTime())) return null;
  return at.toLocaleString(undefined, {
    day: "numeric",
    month: "long",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

/**
 * The dialog, from the report's own data (`continuing` on the scan
 * detail). It reads the cached report on a report's screens, and asks for
 * it only when opened from Reports (`useScanQuery` with 0 asks nothing).
 *
 * The `<dialog>` stays in the page while closed, so closing it with
 * close() returns focus to the button that opened it; removing an open
 * modal dialog would drop focus to the page. Its content is made fresh each
 * time it opens: the choices start again from the report's own, and a
 * typed password is gone once it closes.
 *
 * A Google sign-in still waiting for this report (the dialog was closed
 * while the Google window was open) comes back when the dialog opens again,
 * as New scan returns to its own (SC 3.3.7 Redundant Entry, Level A). Closing
 * the dialog does not end it: the Google window is still in front of the
 * person, and the card says how long Axcess keeps the sign-in once that
 * window closes.
 */
function ContinueScanDialog({
  open,
  scanId,
  site,
  onClose,
}: {
  open: boolean;
  scanId: number;
  site: string;
  onClose: () => void;
}) {
  const dialogRef = useModalDialog(open, onClose);
  const scanQuery = useScanQuery(open ? scanId : 0);
  // Not answered off this computer (the Google window opens only here): the
  // form then shows as usual.
  const googleQuery = useQuery({
    queryKey: ["google-sign-in", "current"],
    queryFn: api.getCurrentGoogleSignIn,
    enabled: open,
    retry: false,
    staleTime: 0,
    gcTime: 0,
  });
  // The same for a sign-in to the site (2026-12-22).
  const siteQuery = useQuery({
    queryKey: ["local-sign-in", "current"],
    queryFn: api.getCurrentLocalSignIn,
    enabled: open,
    retry: false,
    staleTime: 0,
    gcTime: 0,
  });
  const waitingGoogle = googleQuery.data?.sign_in;
  const waitingSite = siteQuery.data?.sign_in;
  const waitingHere: WaitingSignIn | null =
    waitingSite?.continues_report === scanId
      ? { kind: "site", id: waitingSite.sign_in_id, alreadyWaiting: false }
      : waitingGoogle?.continues_report === scanId
        ? { kind: "google", id: waitingGoogle.sign_in_id, alreadyWaiting: false }
        : null;
  const titleId = useId();
  const options = scanQuery.data?.continuing ?? null;
  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      // whitespace-normal: the dialog can be rendered inside the Reports
      // table's Actions cell, whose no-wrap would otherwise cut its text.
      // max-h and overflow: the form can be taller than a short window,
      // and scrolls inside itself (SC 1.4.10 Reflow, Level AA).
      className="max-h-[90vh] w-[min(92vw,36rem)] overflow-y-auto whitespace-normal rounded-xs border border-edge bg-surface-raised p-0 text-left text-fg shadow-raised backdrop:bg-scrim"
    >
      {open && (
        <div className="flex flex-col gap-4 px-5 py-4">
          <h2 id={titleId} className="section-title">
            Continue report #{scanId} ({site})?
          </h2>
          {scanQuery.isError ? (
            <>
              <p className="text-sm font-semibold text-sev-critical" role="alert">
                Axcess could not load the pages and documents left to check. Close this and try again.
              </p>
              <div className="flex justify-end">
                <Button type="button" variant="secondary" onClick={onClose}>
                  Close continuing
                </Button>
              </div>
            </>
          ) : !scanQuery.data || googleQuery.isPending || siteQuery.isPending ? (
            <StatusMessage className="text-sm text-fg-muted">Loading the pages and documents left to check…</StatusMessage>
          ) : !options ? (
            <>
              <p className="text-sm">This report cannot be continued while it is scanning.</p>
              <div className="flex justify-end">
                <Button type="button" variant="secondary" onClick={onClose}>
                  Close continuing
                </Button>
              </div>
            </>
          ) : (
            <ContinueScanForm scan={scanQuery.data} options={options} waitingSignIn={waitingHere} onClose={onClose} />
          )}
        </div>
      )}
    </dialog>
  );
}

/** A sign-in this dialog waits for: to the site (then to Google too, when
 *  the run asks for it) or, for a public scan's report, to Google only. */
type WaitingSignIn = { kind: "site" | "google"; id: string; alreadyWaiting: boolean };

type Errors = Partial<Record<"max_pages" | "max_depth" | "max_documents" | "choice", string>>;

/** What the dialog says after a sign-in ended without a run. */
function signInEndText(kind: WaitingSignIn["kind"], reason: SignInEnd, minutes: number): string {
  const ended = kind === "site" ? SIGN_IN_CONTINUE.ended : GOOGLE_SIGN_IN_CONTINUE.ended;
  return reason === "expired" ? ended.expired(minutes) : ended[reason];
}

/** A whole number from LIMIT_MIN to `max`, or the message saying so. */
function limitError(label: string, value: number, max: number): string | undefined {
  return Number.isInteger(value) && value >= LIMIT_MIN && value <= max
    ? undefined
    : `${label} must be a whole number from ${LIMIT_MIN} to ${max.toLocaleString()}.`;
}

/**
 * What the run does, and its limits.
 *
 * - The words are the terms table's (docs/plain-language.md): pages are
 *   "found but not visited", documents "not checked yet". "Missed" is a
 *   word that table rules out, so no interface text uses it.
 * - Two groups, Pages and Documents, each a `<fieldset>` with a `<legend>`
 *   (technique H71), in the order the run does them. Each opens with a
 *   switch that keeps that part in the run, with the counts as its hint,
 *   then that part's limits. The switches and the number fields are New
 *   scan's own (SwitchRow, NumberField) with New scan's words where the
 *   setting is the same ("Scan every page it finds", "Maximum link depth",
 *   "Download every document it finds", "Maximum documents to download";
 *   SC 3.2.4 Consistent Identification, Level AA). One differs on purpose:
 *   "Maximum pages to add", because a continued run's page limit counts the
 *   pages it adds, not the report's (the crawl counts one run), and
 *   "Maximum pages" would read as the report's total. A part's limits hide
 *   while its switch is off, as New scan hides the document limit while
 *   the document check is off.
 * - Every switch starts on where there is something to do, and the limits
 *   start at the report's own, so pressing Continue scan at once does what
 *   the button says. One exception: "Maximum pages to add" starts at the
 *   report's page limit raised to the pages waiting within the link depth
 *   (the server's `starting_page_limit`; the developer, 2026-12-19:
 *   "continue scan needs to readjust the page limit"). Started at a 30-page
 *   report's 30, "131 pages not visited yet, continue scan" visited 30 of
 *   them. Its hint says where it starts, because the number no longer
 *   matches the report's limit (SC 3.3.2 Labels or Instructions, Level A).
 *   Raising it on its own when the link depth changes was rejected: a
 *   number that changes in another field goes unnoticed by a screen reader
 *   user. The depth's hint already says how many pages each depth adds.
 * - "Maximum link depth" says how many more pages each depth adds, worked
 *   out from the pages found beyond it, so the reader sees what a higher
 *   number gives before choosing it.
 * - The facts that stay true whatever is chosen come last, before the
 *   buttons: the date the report was made and that pages added now show
 *   the site as it is today (two dates in one report must not be hidden;
 *   AGENTS.md Interface language rule 4), and the pages no run visits.
 * - Problems are checked when Continue scan is pressed, shown beside the
 *   field they are about, and focus goes to the first one (SC 3.3.1 Error
 *   Identification, Level A; SC 3.3.3 Error Suggestion, Level AA). A
 *   disabled Continue scan button while nothing is chosen was rejected: it
 *   could not say why.
 * - A report whose start address had a user name and password asks for
 *   them again (review M5, 2026-12-04): Axcess does not keep them. Their
 *   fields name their purpose for password managers (SC 1.3.5 Identify
 *   Input Purpose, Level AA; SC 3.3.8 Accessible Authentication
 *   (Minimum), Level AA), and the password is dropped when the dialog
 *   closes, sent or not.
 * - The buttons say what they do: "Cancel continuing" and "Continue scan"
 *   (docs/plain-language.md rule 8).
 * - "Sign in to Google for Google files" (the developer's request,
 *   2026-12-19: "the option of sign in scan for documents"): New scan's own
 *   switch, with its words, under the document check and only while that is
 *   on, as on New scan (SC 3.2.4 Consistent Identification, Level AA). Off
 *   by default, as there, because it opens a window and signs in. Its hint
 *   first says how many of this report's Google files need the sign-in,
 *   then what the sign-in does and ends with, and that the report then
 *   counts as made with a sign-in for programs (Settings): a privacy fact
 *   that is not dropped (docs/plain-language.md rule 4). With it on,
 *   Continue scan opens the Google window, and the dialog shows New scan's
 *   Google sign-in card in place of the form (GoogleSignInCard,
 *   purpose="continue"), so the person signs in and continues without
 *   leaving the report. Sending the person to New scan's page was rejected:
 *   that page says it starts a new report. If the sign-in ends without a
 *   run, the form comes back with the choices as they were, under a line
 *   that says what happened (SC 4.1.3 Status Messages, Level AA).
 * - Sitemaps not read yet (the developer, 2026-12-19: "when doing continue
 *   scans, if sitemap is not scanned you need to scan it"): the sitemaps the
 *   report's pages point to that no run read, counted in the Pages switch's
 *   hint, since reading them is part of visiting pages and finds pages the
 *   counts above cannot include yet. Not a switch of its own: the run always
 *   reads them when it visits pages, so a second control would only turn
 *   off half of one job (one control, one job). The summary's Continue
 *   scan sentence counts them too, so a report whose pages were all
 *   visited still offers to read them.
 * - Why pages were not scanned (the developer's request, 2026-12-19: "on
 *   page could not scan we also list a reason somewhere ... maybe in the
 *   continue scan dialogue"): a list in the Pages group, under its switch,
 *   one line per reason with its count, most first, and whether this run
 *   tries those pages again (`load_problems.continue_tries_again`). A list
 *   (`<ul>`, technique H48) and not more sentences in the switch's hint:
 *   the hint is read with the switch each time focus reaches it, and up to
 *   ten reasons would bury the switch's name. The reasons use the words of
 *   the Pages visited list (`pageLoadLabel`, `notScannedPhrase`; SC 3.2.4
 *   Consistent Identification, Level AA). Pages behind a sign-in say what
 *   would check them, a new sign-in scan, named by New scan's tab, since
 *   Continue scan cannot sign in (SC 3.3.3 Error Suggestion, Level AA).
 * - "Scanning browser window" (the developer's decision, 2026-12-19): New
 *   scan's own choice (PillGroup, `list` layout, BROWSER_WINDOW's words and
 *   hints; SC 3.2.4), in the Pages group under the limits, only while
 *   pages are visited, because the window loads pages and nothing else. It
 *   starts at the report's own window, not at "Shown": a window on screen
 *   is a change the person should choose, and the
 *   other settings start at the report's too. When a bot check stopped
 *   pages, the group's hint says so, names the service, and suggests
 *   either choice that opens a window, saying that the scan then waits for
 *   the person to pass the check (audit/crawler/bot_check_pause.py) and that
 *   not every check can be passed, so the suggestion promises no more than
 *   the code does (AGENTS.md Interface language rule 5).
 *   Rejected: a separate "Try again in a shown window" button, a second
 *   control for the same choice (W3C COGA, "Making Content Usable",
 *   https://www.w3.org/TR/coga-usable/: one way to do one thing).
 * - While another scan runs or waits (2026-12-19), the run waits in line
 *   instead of being refused (audit/web/scan_queue.py). A sentence over
 *   the buttons, which is also Continue scan's description, says so
 *   before it is pressed, in New scan's words (`startWaitNote`; SC 3.2.4
 *   Consistent Identification, Level AA), and that a run with a Google
 *   sign-in does not wait. A run given the start address's user name and
 *   password again is forgotten if Axcess quits before it starts, since
 *   Axcess never saves them; the note says so instead of "keeps" (2026-12-22).
 *   The button keeps its name: the server decides
 *   when it is pressed, and "Continue scan" is true either way, now or
 *   by itself later. Once in line, the dialog closes and Reports opens,
 *   where the waiting scans are listed (useShowWaitingScan).
 */
function ContinueScanForm({
  scan,
  options,
  waitingSignIn,
  onClose,
}: {
  scan: ScanDetail;
  options: ContinueOptions;
  /** A sign-in already waiting for this report, to show at once. */
  waitingSignIn: WaitingSignIn | null;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const caps = PUBLIC_POLICY.caps;
  const pagesMissed =
    pagesNotVisited(options) + options.pages_failed + pagesHalfChecked(options) + sitemapsNotRead(options);
  const googleFiles = googleFilesWaiting(options);
  const documentsMissed = documentsNotChecked(options);
  const [visitPages, setVisitPages] = useState(pagesMissed > 0);
  const [checkDocuments, setCheckDocuments] = useState(
    options.documents_checked && documentsMissed + googleFiles > 0,
  );
  // On when the report was signed in to Google and has Google files left, so
  // the run does what the scan did (2026-12-22); the person can turn it off.
  const [googleSignIn, setGoogleSignIn] = useState(
    options.google_sign_in_used && (googleFiles > 0 || Boolean(scan.can_continue)),
  );
  const [signIn, setSignIn] = useState<WaitingSignIn | null>(waitingSignIn);
  const [signInEnded, setSignInEnded] = useState<string | null>(null);
  const [allPages, setAllPages] = useState(options.max_pages === null);
  const [maxPages, setMaxPages] = useState(options.max_pages ?? PUBLIC_DEFAULTS.max_pages);
  const [maxDepth, setMaxDepth] = useState(options.max_depth);
  const [browserWindow, setBrowserWindow] = useState<BrowserWindowChoice>(options.browser_window ?? "hidden");
  const [allDocuments, setAllDocuments] = useState(options.max_documents === null);
  const [maxDocuments, setMaxDocuments] = useState(options.max_documents ?? PUBLIC_DEFAULTS.max_documents);
  const [userName, setUserName] = useState("");
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [serverError, setServerError] = useState<string | null>(null);
  // In the order the fields are on screen, for focus on the first problem.
  const ids = { max_pages: useId(), max_depth: useId(), max_documents: useId(), choice: useId() };
  const queue = useScanQueue();
  const waitNote = startWaitNote(queue.data, {
    signIn: options.site_sign_in || (checkDocuments && googleSignIn),
    addressPassword: Boolean(options.sign_in_needed),
  });
  const waitNoteId = useId();
  const showWaitingScan = useShowWaitingScan();

  const started = async () => {
    onClose();
    await queryClient.invalidateQueries({ queryKey: ["scans"] });
    await queryClient.invalidateQueries({ queryKey: ["scan", scan.id] });
    navigate(`/scans/${scan.id}`);
  };
  const mutation = useMutation({
    mutationFn: (sent: { signIn?: ContinueScanSignIn; choices: ContinueScanChoices }) =>
      api.continueScan(scan.id, sent.signIn, sent.choices),
    onSuccess: async (result) => {
      setPassword("");
      const opened = result.local_sign_in ?? result.google_sign_in;
      if (opened) {
        setSignInEnded(null);
        setSignIn({
          kind: result.local_sign_in ? "site" : "google",
          id: opened.sign_in_id,
          alreadyWaiting: opened.already_waiting,
        });
        return;
      }
      if (result.waiting) {
        // Another scan runs: this run waits in line, and Reports lists it,
        // as for New scan (useShowWaitingScan). The report stays as it is
        // until its turn.
        onClose();
        showWaitingScan(result.waiting);
        return;
      }
      await started();
    },
    onError: (err: unknown) => setServerError(err instanceof Error ? err.message : String(err)),
  });

  const beyond = options.pages_beyond_depth;
  const beyondTotal = beyond.reduce((sum, row) => sum + row.pages, 0);
  const reachedBeyond = beyond.filter((row) => row.depth <= maxDepth).reduce((sum, row) => sum + row.pages, 0);
  const pagesHint = [
    options.pages_waiting > 0
      ? `${plural(options.pages_waiting, "page", "pages")} found and not visited yet: over the page limit, or not reached before the scan ended.`
      : "No page found within the link depth is waiting.",
    options.pages_failed > 0
      ? `${plural(options.pages_failed, "page", "pages")} that could not be loaded ${options.pages_failed === 1 ? "is" : "are"} tried again.`
      : null,
    pagesHalfChecked(options) > 0
      ? `${plural(pagesHalfChecked(options), "page", "pages")} the scan stopped in the middle of ${pagesHalfChecked(options) === 1 ? "is" : "are"} finished: the run does only the checks that are left.`
      : null,
    sitemapsNotRead(options) > 0
      ? `${plural(sitemapsNotRead(options), "sitemap", "sitemaps")} the pages point to ${sitemapsNotRead(options) === 1 ? "was" : "were"} not read yet. The run reads ${sitemapsNotRead(options) === 1 ? "it" : "them"} first and visits the pages ${sitemapsNotRead(options) === 1 ? "it lists" : "they list"}.`
      : null,
    "Pages the run finds on the way are visited too.",
  ]
    .filter(Boolean)
    .join(" ");
  const depthHint =
    beyondTotal > 0
      ? `${plural(beyondTotal, "more page was", "more pages were")} found beyond the link depth (${beyond
          .map((row) => `${row.pages.toLocaleString()} at ${row.depth}`)
          .join(", ")}). At ${Number.isFinite(maxDepth) ? maxDepth : "this depth"}, the run adds ${reachedBeyond.toLocaleString()} of them. ${NUMBERS.max_depth.hint(caps.max_depth)}`
      : NUMBERS.max_depth.hint(caps.max_depth);
  const docs = options.documents;
  const documentsHint =
    documentsMissed > 0
      ? `${plural(documentsMissed, "document", "documents")} not checked yet: ${[
          docs.limit > 0 ? `${docs.limit.toLocaleString()} over the document limit` : null,
          docs.not_checked > 0 ? `${docs.not_checked.toLocaleString()} not checked before the scan ended` : null,
          docs.timed_out > 0 ? `${docs.timed_out.toLocaleString()} whose download got no answer in time` : null,
          docs.waiting > 0 ? `${docs.waiting.toLocaleString()} waiting when Axcess closed` : null,
        ]
          .filter(Boolean)
          .join(", ")}. Documents the run finds on new pages are checked too.`
      : googleFiles > 0
        ? "Only Google files that need a Google sign-in are waiting. Documents the run finds on new pages are checked."
        : "No document is waiting. Documents the run finds on new pages are checked.";
  const googleHint = `${
    googleFiles > 0
      ? `${plural(googleFiles, "Google file", "Google files")} in this report ${googleFiles === 1 ? "needs" : "need"} a Google sign-in. `
      : ""
  }${SWITCHES.google_sign_in.hintContinue}`;
  const notScanned = options.pages_not_scanned ?? [];
  const botChecks = notScanned.filter((row) => row.reason === "bot_check");
  const botChecked = botChecks.reduce((sum, row) => sum + row.pages, 0);
  const botNames = [
    ...new Set(botChecks.map((row) => (row.bot_check ? BOT_CHECK_NAMES[row.bot_check] : null)).filter(Boolean)),
  ];
  const windowHint =
    botChecked > 0
      ? `A bot check${botNames.length > 0 ? ` (${botNames.join(", ")})` : ""} stopped ${plural(botChecked, "page", "pages")}. To try them again, choose “${BROWSER_WINDOW.shown.label}” or “${BROWSER_WINDOW.minimized.label}”. The scan then waits for you to pass the bot check in its window. Some checks cannot be passed this way.`
      : undefined;
  const blocked = scan.coverage.unvisited?.blocked ?? 0;
  const madeOn = scanWhen(scan.started_at);

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setServerError(null);
    const found: Errors = {};
    if (visitPages && !allPages) found.max_pages = limitError("Maximum pages to add", maxPages, caps.max_pages);
    if (visitPages) found.max_depth = limitError(NUMBERS.max_depth.label, maxDepth, caps.max_depth);
    if (checkDocuments && !allDocuments)
      found.max_documents = limitError(NUMBERS.max_documents.label, maxDocuments, caps.max_documents);
    if (!visitPages && !checkDocuments) found.choice = "Choose pages, documents or both to continue the scan.";
    else if (!visitPages && !googleSignIn && documentsMissed === 0 && googleFiles > 0)
      found.choice = `Only Google files that need a Google sign-in are left. Turn on “${SWITCHES.google_sign_in.label}” to check them.`;
    setErrors(found);
    const first = (Object.keys(ids) as (keyof typeof ids)[]).find((key) => found[key]);
    if (first) {
      // After React has drawn the messages, so the field's description
      // already holds its error when focus reaches it.
      requestAnimationFrame(() => document.getElementById(ids[first])?.focus());
      return;
    }
    const choices: ContinueScanChoices = {
      visit_pages: visitPages,
      check_documents: checkDocuments,
      ...(visitPages
        ? {
            max_depth: maxDepth,
            ...(allPages ? { all_pages: true } : { max_pages: maxPages }),
            ...(options.browser_window ? { browser_window: browserWindow } : {}),
          }
        : {}),
      ...(checkDocuments ? (allDocuments ? { all_documents: true } : { max_documents: maxDocuments }) : {}),
      ...(checkDocuments && googleSignIn ? { google_sign_in: true } : {}),
    };
    mutation.mutate({
      choices,
      signIn: options.sign_in_needed ? { user_name: userName, password } : undefined,
    });
  };

  if (signIn) {
    // In place of the form, not inside it: the card's buttons must not send it.
    const SignInCard = signIn.kind === "site" ? LocalSignInCard : GoogleSignInCard;
    return (
      <SignInCard
        key={signIn.id}
        purpose="continue"
        signInId={signIn.id}
        alreadyWaiting={signIn.alreadyWaiting}
        onStarted={() => void started()}
        onEnded={(reason: SignInEnd, _settings: NewScanPayload | null, minutes: number) => {
          setSignIn(null);
          setSignInEnded(signInEndText(signIn.kind, reason, minutes));
        }}
      />
    );
  }

  return (
    <form onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
      {signInEnded && <StatusMessage className="text-sm font-semibold">{signInEnded}</StatusMessage>}
      <p className="text-sm">
        Axcess visits the pages this report found but did not visit, checks the documents it did not check, and adds
        them to this report. It uses the settings the report started with. Only the limits and the scanning browser
        window below can change for this run
        {options.documents_checked ? ", and you can sign in to Google for its Google files" : ""}.
      </p>

      <fieldset className="flex flex-col gap-2">
        <legend className="mb-1 font-semibold">Pages</legend>
        <SwitchRow
          checked={visitPages}
          onChange={setVisitPages}
          label="Visit the pages found but not visited"
          hint={pagesHint}
        />
        {notScanned.length > 0 && (
          <div className="px-2 text-sm">
            <p>Pages this report saved but could not scan, and why:</p>
            <ul className="list-disc pl-6">
              {notScanned.map((row) => (
                <li key={`${row.reason}-${row.bot_check ?? ""}`}>
                  {plural(row.pages, "page", "pages")} {notScannedPhrase(row.reason, row.bot_check)}:{" "}
                  {row.tried_again ? "tried again." : "not tried again."}
                  {row.reason === "sign_in" &&
                    !options.site_sign_in &&
                    ` Continue scan cannot sign in. To check them, start a new scan of the type “${TAB_LOGIN}”.`}
                </li>
              ))}
            </ul>
          </div>
        )}
        {visitPages && (
          <>
            <SwitchRow
              tone="warning"
              checked={allPages}
              onChange={setAllPages}
              label={ALL_PAGES.label}
              hint={ALL_PAGES.hint}
            />
            <div className="flex flex-col gap-3 px-2 py-1">
              <NumberField
                id={ids.max_pages}
                label="Maximum pages to add"
                hint={
                  allPages
                    ? ALL_PAGES.maxPagesOff
                    : `This run stops after it adds this many pages, or sooner when it has no more pages to visit. It starts at the number of pages waiting, or at the report’s page limit when that is higher. Enter a whole number from ${LIMIT_MIN} to ${caps.max_pages.toLocaleString()}.`
                }
                error={allPages ? undefined : errors.max_pages}
                disabled={allPages}
                value={maxPages}
                min={LIMIT_MIN}
                max={caps.max_pages}
                step={1}
                onChange={setMaxPages}
                inputClassName="w-36"
              />
              <NumberField
                id={ids.max_depth}
                label={NUMBERS.max_depth.label}
                hint={depthHint}
                error={errors.max_depth}
                value={maxDepth}
                min={LIMIT_MIN}
                max={caps.max_depth}
                step={1}
                onChange={setMaxDepth}
                inputClassName="w-36"
              />
            </div>
            {options.browser_window && (
              <PillGroup
                name="continue-browser-window"
                layout="list"
                label={BROWSER_WINDOW.label}
                hint={windowHint}
                value={browserWindow}
                onChange={setBrowserWindow}
                options={[
                  { value: "hidden", label: BROWSER_WINDOW.hidden.label, hint: BROWSER_WINDOW.hidden.hint },
                  {
                    value: "shown",
                    label: BROWSER_WINDOW.shown.label,
                    hint: `${BROWSER_WINDOW.shown.hint} ${BROWSER_WINDOW.shown.publicNote}`,
                  },
                  {
                    value: "minimized",
                    label: BROWSER_WINDOW.minimized.label,
                    hint: `${BROWSER_WINDOW.minimized.hint} ${BROWSER_WINDOW.minimized.publicNote}`,
                  },
                ]}
              />
            )}
          </>
        )}
      </fieldset>

      {options.documents_checked && (
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-1 font-semibold">Documents</legend>
          <SwitchRow
            checked={checkDocuments}
            onChange={setCheckDocuments}
            label="Check the documents not checked yet"
            hint={documentsHint}
          />
          {checkDocuments && (
            <>
              <SwitchRow
                checked={googleSignIn}
                onChange={setGoogleSignIn}
                label={SWITCHES.google_sign_in.label}
                hint={googleHint}
              />
              <SwitchRow
                tone="warning"
                checked={allDocuments}
                onChange={setAllDocuments}
                label={ALL_DOCUMENTS.label}
                hint={ALL_DOCUMENTS.hint}
              />
              <div className="px-2 py-1">
                <NumberField
                  id={ids.max_documents}
                  label={NUMBERS.max_documents.label}
                  hint={allDocuments ? ALL_DOCUMENTS.maxDocumentsOff : NUMBERS.max_documents.hint(caps.max_documents)}
                  error={allDocuments ? undefined : errors.max_documents}
                  disabled={allDocuments}
                  value={maxDocuments}
                  min={LIMIT_MIN}
                  max={caps.max_documents}
                  step={1}
                  onChange={setMaxDocuments}
                  inputClassName="w-36"
                />
              </div>
            </>
          )}
        </fieldset>
      )}

      {errors.choice && (
        // Focusable so the check on submit can move focus here, as to a field.
        <p id={ids.choice} tabIndex={-1} className="text-sm font-semibold text-sev-critical" role="alert">
          {errors.choice}
        </p>
      )}

      {options.sign_in_needed && (
        <div className="flex flex-col gap-3">
          <p className="text-sm">
            This report&rsquo;s start address had a user name and password. Axcess does not keep them after a scan,
            so enter them again. They are used for this scan only, sent only to this site, and not saved.
          </p>
          <TextField label="User name" value={userName} onChange={setUserName} autoComplete="username" />
          <TextField
            label="Password"
            type="password"
            value={password}
            onChange={setPassword}
            autoComplete="current-password"
          />
        </div>
      )}

      {options.site_sign_in && (
        // Said before the button opens a window (SC 3.3.2 Labels or
        // Instructions, Level A).
        <p className="text-sm">
          This report was made with a sign-in to the site, which Axcess does not keep. Continue scan opens a browser
          window for you to sign in again, with a test account that has only the access it needs. The scan goes on once
          you say you are signed in.
        </p>
      )}

      <div className="flex flex-col gap-2 text-sm text-fg-muted">
        {madeOn && (
          <p>
            This report was made on {madeOn}. Pages and documents added now show the site as it is today.
            &ldquo;How this scan ran&rdquo; lists each run.
          </p>
        )}
        {blocked > 0 && (
          <p>
            No run visits the {plural(blocked, "page", "pages")} blocked by robots.txt or by links a scan never
            follows, such as Sign out.
          </p>
        )}
      </div>

      {/* While another scan runs or waits: what Continue scan does now,
          next to it and as its description, before it is pressed (the
          same words as New scan's, lib/scanQueue.ts). */}
      {waitNote && (
        <p id={waitNoteId} className="text-sm text-fg">
          {waitNote}
        </p>
      )}

      {serverError && (
        <p className="text-sm font-semibold text-sev-critical" role="alert">
          {serverError}
        </p>
      )}

      <div className="flex flex-wrap justify-end gap-2">
        <Button type="button" variant="secondary" onClick={onClose}>
          Cancel continuing
        </Button>
        <Button
          type="submit"
          variant="primary"
          disabled={mutation.isPending}
          aria-describedby={waitNote ? waitNoteId : undefined}
        >
          <Play className="h-4 w-4 shrink-0" aria-hidden />
          {mutation.isPending ? "Continuing…" : "Continue scan"}
        </Button>
      </div>
    </form>
  );
}
