/**
 * A running scan's page: how far it has got, and where each page stands.
 *
 * It wears the report pages' header, so a scan in progress reads as the
 * report it will become. The progress card leads with one bar, the three
 * steps a scan goes through, the time left, the scan waiting to start
 * next, if any, and Stop scan, and keeps the
 * rest (live updates, each check's totals) behind "Show details": the page
 * used to open on six panels of equal weight, and the one question most
 * readers bring, "how far along is it?", had no single answer on screen.
 *
 * Under it, one table: a row per page and a column per check, each cell
 * done, checking, waiting or not run. The cells come from the crawl's own
 * process (see ``audit.crawler.live_progress``). A page it has no record of
 * says only what the queue knows, and never claims a check ran.
 */
import { useId, useRef, type ReactNode } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";
import { Check, CircleDot, Clock3, ListOrdered, Minus, Pause, Play, Square, UserRound, WifiOff } from "lucide-react";
import type {
  WaitingScan,
  PageCheckState,
  ScanBotCheckWait,
  ScanConnectionWait,
  ScanDetail,
  ScanMethodCoverage,
  ScanMethodState,
  ScanPageChecks,
  ScanProgress,
} from "../api/types";
import { api } from "../api/client";
import ReportHeader from "./ReportHeader";
import { siteLabel, withoutUserinfo } from "./ReportCrumb";
import { Cell, ColumnHeader, Row, RowHeader, Table, TableHead, TableRegion } from "./table/Table";
import { Button, Card, LinkButton, relativeTime, StatusMessage } from "./ui";
import { useAddressFlag } from "../hooks/useAddressFlag";
import { cn } from "../lib/cn";
import { CLICK_THROUGH } from "../lib/labels";
import { BOT_CHECK_NAMES } from "../lib/pageLabels";
import {
  checkedCountText,
  checkedShare,
  formatScanEta,
  pageLimitOf,
  scanHold,
  type CheckedShare,
} from "../lib/scanProgress";
import { CHECK_LABEL } from "../lib/terms";
import { useScanQueue } from "../hooks/useScanQueue";

/**
 * The document check's column, by the check's own name (the glossary's
 * "Document check", the New scan summary's too). On each page it finds the
 * links to PDF, Word and other files and checks the PDFs among them that
 * no earlier page had checked (audit/linked_files/tracker.py, queue_page).
 * So "Done" means the page's documents are found and each of its PDFs is
 * checked. A PDF is never a row of its own: the scan does not open a
 * document link as a page. The page does not wait for its PDFs: its row
 * can read "Checked" while this column still reads "Checking", and the
 * line over the table says so, so the two are not read as a
 * contradiction. It was "Document links" while PDFs on other sites were
 * checked only after the last page (until 2026-11-14), when "Done" under a
 * check's name would have claimed more than was done.
 */
const DOCUMENT_CHECK_COLUMN = "Document check";

/** Each check a page goes through, by its interface name, keyed as the API keys methods. */
const CHECK_NAME: Record<string, string> = {
  axe: CHECK_LABEL.axe,
  alfa: CHECK_LABEL.alfa,
  markup: CHECK_LABEL.markup,
  keyboard: CHECK_LABEL.keyboard,
  // The focus, motion and reading-order, and form error checks have their
  // columns since 2026-11-30: without them a page busy in one of them read
  // as finished but for the document check (report 96).
  focus: CHECK_LABEL.focus,
  visual: CHECK_LABEL.visual,
  responsive: CHECK_LABEL.responsive,
  interaction: CLICK_THROUGH,
  forms: CHECK_LABEL.forms,
  image: CHECK_LABEL.image,
  semantic: CHECK_LABEL.semantic,
  documents: DOCUMENT_CHECK_COLUMN,
};


type StepStatus = "done" | "active" | "paused" | "waiting";

export default function ScanProgressView({
  scan,
  cancel,
  liveUpdates,
  isFetching,
  onToggleLiveUpdates,
}: {
  scan: ScanDetail;
  cancel: { mutate: () => void; isPending: boolean };
  liveUpdates: boolean;
  isFetching: boolean;
  onToggleLiveUpdates: () => void;
}) {
  const progress = scan.progress;
  const stage = progress?.stage ?? "starting";
  const preparing = stage === "preparing_report";
  // Set while the site does not answer, usually because the internet
  // connection was lost: the scan is held and goes on by itself when the
  // site answers again (audit/crawler/connection.py).
  const held = stage === "waiting_for_connection" ? (progress?.connection ?? null) : null;
  // Set while a bot check needs a person: the scan waits for them, as long as
  // it takes (audit/crawler/bot_check_pause.py).
  const botCheck = scanHold(scan, progress) === "bot_check" ? (progress?.bot_check ?? null) : null;
  const discovered = progress?.discovered ?? 0;
  const completed = progress?.completed ?? 0;
  // Set while no page is being checked and the crawl reads the site's
  // sitemaps for more pages, which it goes on doing past the page limit
  // (_read_folder_sitemaps in audit/crawler/orchestrator.py).
  const sitemaps = stage === "reading_sitemaps";
  const pageLimit = pageLimitOf(scan.coverage);
  const limitReached = pageLimit != null && completed >= pageLimit;
  const share = checkedShare(progress, pageLimit);
  const percent = share.percent;
  const checks = scan.methods_used.filter((method) => method.enabled && method.key in CHECK_NAME);
  // The pages table's columns: those checks, then the document check. It is
  // not one of the report's methods (it fills the Documents tab, not
  // Issues), so its column comes from the pages' own records: a scan that
  // looks for documents marks "documents" on each page it reads.
  const rows = pageRows(progress);
  const documents = rows.some((row) => "documents" in row.checks);
  const columns = [...checks.map((method) => method.key), ...(documents ? ["documents"] : [])];
  const site = siteLabel(scan.address);
  // The scans waiting to start when this one ends (audit/web/scan_queue.py).
  const queue = useScanQueue();
  const waitingAfter = queue.data?.running_scan_id === scan.id ? queue.data.waiting : [];

  return (
    <>
      <ReportHeader
        scanId={scan.id}
        canCompare={false}
        progressPage
        title="Scan in progress"
        // The report so far, for a person who does not want to wait for the
        // end: a scan opens here from every link, because its numbers still
        // change (the developer's choice, 2026-12-24), and the report's
        // pages say so (StillScanningNote). In the header's action place,
        // where the report's own pages keep theirs, and not beside Stop
        // scan, where a slip would end the scan. Only once a page is saved:
        // before that the report is empty.
        actions={
          scan.page_count > 0 && (
            <LinkButton to={`/scans/${scan.id}/issues`}>See the issues found so far</LinkButton>
          )
        }
        meta={
          <>
            <span className="font-semibold text-fg">{site}</span>
            {/* Drawn dots, not "·" characters, for the same reason as the line in
                ReportHeader's meta: light text separators fail contrast checks
                though they are decoration. */}
            <span aria-hidden className="mx-2 inline-block h-1 w-1 rounded-full bg-border-strong align-middle" />
            Report #{scan.id}
            <span aria-hidden className="mx-2 inline-block h-1 w-1 rounded-full bg-border-strong align-middle" />
            <span title={scan.started_at ?? undefined}>Started {relativeTime(scan.started_at)}</span>
          </>
        }
      />

      {/* Said once per refresh, politely, in the words the bar and the
          steps show. A live region speaks only when its text changes, so
          the paused sentence is said once when the connection is lost, not
          every 2 seconds while the scan waits. */}
      <StatusMessage className="sr-only" aria-live="polite" aria-atomic="true">
        {preparing
          ? "All pages are checked. Preparing the report."
          : sitemaps
            ? sitemapSentence(limitReached)
            : held
            ? `Scan paused: Axcess cannot reach ${held.host}. It goes on by itself when the connection is back. ${percent}% checked: ${checkedCountText(share)}.`
            : botCheck
            ? `Scan paused: a bot check needs you. Pass it in the scan’s browser window. ${percent}% checked: ${checkedCountText(share)}.`
            : `${percent}% checked: ${checkedCountText(share)}. ${progress?.leased ?? 0} being checked now.`}
      </StatusMessage>

      <ProgressCard
        progress={progress}
        preparing={preparing}
        held={held}
        botCheck={botCheck}
        scanId={scan.id}
        sitemaps={sitemaps}
        limitReached={limitReached}
        stage={stage}
        discovered={discovered}
        completed={completed}
        share={share}
        cancel={cancel}
        waitingAfter={waitingAfter}
        details={
          <ProgressDetails
            checks={checks}
            liveUpdates={liveUpdates}
            isFetching={isFetching}
            onToggleLiveUpdates={onToggleLiveUpdates}
          />
        }
      />

      <PagesTable
        rows={rows}
        columns={columns}
        documents={documents}
        preparing={preparing}
        seedUrl={scan.seed_url}
      />
    </>
  );
}

/**
 * What the scan does while it reads the site's sitemaps with no page being
 * checked, in one sentence for the card and its announcement. Without it the
 * card said "Preparing your report" for the minute or two the crawl still
 * reads sitemaps after the page limit, which was not true (plain-language
 * rule 5: text matches what the code does). With the page limit reached it
 * says the pages found are not checked now, and that Continue scan can check
 * them, so a reader does not wait for them (W3C COGA, "Making Content
 * Usable", https://www.w3.org/TR/coga-usable/, paraphrased: say what is
 * happening and what comes next).
 */
function sitemapSentence(limitReached: boolean): string {
  return limitReached
    ? "The page limit is reached, so no more pages are checked. Axcess is reading the site’s sitemaps to count the pages left, which Continue scan can check later."
    : "Axcess is reading the site’s sitemaps for pages no link led to. It checks the ones it finds next.";
}

function ProgressCard({
  progress,
  preparing,
  held,
  botCheck,
  scanId,
  sitemaps,
  limitReached,
  stage,
  discovered,
  completed,
  share,
  cancel,
  waitingAfter,
  details,
}: {
  progress: ScanProgress | null;
  preparing: boolean;
  held: ScanConnectionWait | null;
  botCheck: ScanBotCheckWait | null;
  scanId: number;
  sitemaps: boolean;
  limitReached: boolean;
  stage: ScanProgress["stage"];
  discovered: number;
  completed: number;
  share: CheckedShare;
  cancel: { mutate: () => void; isPending: boolean };
  /** The scans that start, in order, when this one ends. */
  waitingAfter: WaitingScan[];
  details: ReactNode;
}) {
  // Whether the details are shown is in the address (`?details=shown`), so a
  // reload, a link or `axcess open` shows them as they were (useAddressFlag;
  // plan step 11).
  const [open, setOpen] = useAddressFlag("details", "shown");
  const detailsId = useId();
  // "Skip bot checks" goes away once pressed, so focus moves to the card's
  // heading, which then says what the scan does (SC 2.4.3 Focus Order, Level
  // A): left alone it would fall back to the top of the page.
  const headingRef = useRef<HTMLHeadingElement>(null);
  const paused = Boolean(held || botCheck);
  // While the scan waits for its site or for a person, finding and checking both stop, so
  // both steps say "Paused" rather than "In progress", and the second keeps
  // the current-step mark: it is where the scan will go on.
  const steps: { title: string; status: StepStatus; detail: string }[] = [
    {
      title: "Find pages",
      status: preparing ? "done" : paused ? "paused" : "active",
      detail: sitemaps
        ? `${discovered.toLocaleString()} found · reading the site’s sitemaps`
        : `${discovered.toLocaleString()} found · ${(progress?.pending ?? 0).toLocaleString()} waiting`,
    },
    {
      title: "Check pages",
      // While the sitemaps are read no page is being checked: done when the
      // page limit is reached, otherwise waiting for the pages they list.
      status: preparing
        ? "done"
        : paused
          ? "paused"
          : sitemaps
            ? limitReached
              ? "done"
              : "waiting"
            : stage === "starting"
              ? "waiting"
              : "active",
      detail: held
        ? `${completed.toLocaleString()} checked · paused until the connection is back`
        : botCheck
        ? `${completed.toLocaleString()} checked · paused until the bot check is passed`
        : sitemaps
          ? `${completed.toLocaleString()} checked${limitReached ? " · page limit reached" : ""}`
          : `${completed.toLocaleString()} checked · ${(progress?.leased ?? 0).toLocaleString()} now`,
    },
    {
      title: "Prepare report",
      status: preparing ? "active" : "waiting",
      detail: preparing ? "Grouping occurrences into issue types" : "After every page is checked",
    },
  ];
  // Finding and checking run together, so two steps can be in progress at
  // once; the later one is the step the scan is on.
  const currentStep = paused ? 1 : steps.map((step) => step.status).lastIndexOf("active");

  return (
    <Card className="p-5 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 flex-1">
          <h2 ref={headingRef} tabIndex={-1} className="section-title focus:outline-none focus-visible:shadow-focus">
            {preparing
              ? "Preparing your report"
              : held
                ? "Waiting for the connection"
                : botCheck
                  ? "Waiting for you at a bot check"
                  : sitemaps
                    ? "Reading the site’s sitemaps"
                    : "Finding and checking pages"}
          </h2>
          {/* The percent leads; the counts it comes from follow, since the
              total grows as the scan finds links. The total is the page
              limit when that is smaller than the pages found, and the words
              say so (checkedShare). */}
          <p className="mt-2 flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <span className="big-number">
              {share.percent}%
            </span>
            <span className="text-sm text-fg-muted">
              <span className="font-semibold text-fg">checked</span> · {checkedCountText(share)}
            </span>
          </p>
        </div>
        <Button
          variant="danger"
          onClick={() => {
            // Stopping starts the next waiting scan, so the question says so.
            const next = waitingAfter[0];
            const then = next ? ` The next waiting scan, of ${siteLabel(next.address)}, starts then.` : "";
            if (confirm(`Stop this scan? Axcess will not check the pages that are still waiting.${then}`))
              cancel.mutate();
          }}
          disabled={cancel.isPending}
        >
          <Square className="h-4 w-4 fill-current" aria-hidden />
          {cancel.isPending ? "Stopping…" : "Stop scan"}
        </Button>
      </div>

      {held && <ConnectionWait held={held} />}
      {botCheck && (
        <BotCheckWait scanId={scanId} wait={botCheck} onSkipped={() => headingRef.current?.focus()} />
      )}
      {sitemaps && <p className="mt-3 text-sm text-fg">{sitemapSentence(limitReached)}</p>}

      {/* The count above is the accessible version of this bar. */}
      <div aria-hidden className="mt-4 h-3 overflow-hidden rounded-full bg-surface-muted ring-1 ring-inset ring-border">
        <div
          className="h-full rounded-full bg-umich-blue transition-[width] duration-500 motion-reduce:transition-none"
          style={{ width: `${share.percent}%` }}
        />
      </div>
      <p className="mt-2 flex items-center gap-1.5 text-sm text-fg-muted">
        <Clock3 className="h-4 w-4 shrink-0" aria-hidden />
        <span>
          <span className="font-semibold text-fg">Time left:</span> {formatScanEta(progress?.eta, botCheck ? "bot_check" : null)}
        </span>
      </p>
      {/* What starts when this scan ends, in the same shape as Time left:
          a scan waiting in line starts by itself, so the reader should not
          be surprised by it, or by Stop scan starting it (Nielsen Norman
          Group, "Visibility of System Status",
          https://www.nngroup.com/articles/visibility-system-status/). The
          link goes to Reports, which lists them all and cancels them. */}
      {waitingAfter.length > 0 && (
        <p className="mt-2 flex items-center gap-1.5 text-sm text-fg-muted">
          <ListOrdered className="h-4 w-4 shrink-0" aria-hidden />
          <span>
            <span className="font-semibold text-fg">Next scan:</span>{" "}
            <span className="break-all">{siteLabel(waitingAfter[0].address)}</span>
            {waitingAfter.length > 1 && <>, then {waitingAfter.length - 1} more</>}. It starts when this scan ends.{" "}
            <Link to="/scans" className="report-link font-semibold">
              View waiting scans
            </Link>
          </span>
        </p>
      )}

      <ol className="mt-5 grid gap-3 sm:grid-cols-3" aria-label="Scan steps">
        {steps.map((step, index) => (
          <ScanStep key={step.title} number={index + 1} current={index === currentStep} {...step} />
        ))}
      </ol>

      <div className="mt-5 border-t border-border pt-3">
        {/* eslint-disable-next-line react/forbid-elements -- Convert: a text disclosure button, Button variant="ghost" */}
        <button
          type="button"
          aria-expanded={open}
          aria-controls={detailsId}
          onClick={() => setOpen(!open)}
          className="inline-flex min-h-target items-center gap-1.5 rounded-xs px-1 text-sm font-semibold text-umich-blue underline underline-offset-2 hover:bg-surface-muted focus-visible:outline-none focus-visible:shadow-focus"
        >
          {open ? "Hide details" : "Show details"}
        </button>
        <div id={detailsId} hidden={!open} className="mt-3">
          {open && details}
        </div>
      </div>
    </Card>
  );
}

const STEP_WORD: Record<StepStatus, string> = {
  done: "Done",
  active: "In progress",
  paused: "Paused",
  waiting: "Waiting",
};

/**
 * Why the scan is held and what happens next, under the percent, while the
 * scan's site does not answer (audit/crawler/connection.py).
 *
 * It says what Axcess knows, that it cannot reach the site, and only then
 * the likely cause, the internet connection: from here a site that is down
 * looks the same (Interface language rule 5, accurate to the code). Then
 * what the reader needs to know to wait or leave: it goes on by itself,
 * how often it checks (from the API, so the number follows the code), and
 * that nothing it was loading is lost: pages, and the images and documents
 * pages were downloading, are all tried again (audit/crawler/connection.py). Stop scan above stays the one way to end it; no
 * "Try again now" button, which would be a second way to do what the scan
 * already does every few seconds (W3C COGA, "Making Content Usable",
 * https://www.w3.org/TR/coga-usable/, paraphrased: one way to do one thing).
 *
 * Plain text, not a live region: the visually hidden status above already
 * says it once when the scan pauses, and a second region would say it
 * twice. Amber like the "Waiting for connection" badge, with the words
 * carrying the meaning (SC 1.4.1 Use of Color, Level A). Both lines in the
 * full text colour: the muted one is not checked for 7:1 on amber (SC
 * 1.4.6 Contrast (Enhanced), Level AAA, which this repo meets).
 *
 * Not ``BlockedScanNotice``: that is a page-level card over a finished
 * report; this is one line of state inside the progress card, beside the
 * percent it explains.
 */
function ConnectionWait({ held }: { held: ScanConnectionWait }) {
  return (
    <div className="mt-4 flex items-start gap-3 rounded-xs border border-edge bg-sev-major-bg p-3 text-sm text-fg">
      <WifiOff className="mt-0.5 h-4 w-4 shrink-0 text-sev-major" aria-hidden />
      <div className="min-w-0 space-y-1">
        <p>
          Axcess cannot reach <strong className="break-all">{held.host}</strong>, so the scan is paused. The
          internet connection may be lost.
        </p>
        <p>
          Axcess checks every {held.check_every_seconds.toLocaleString()} seconds and goes on by itself when the
          site answers. Pages, images and documents that did not load will be tried again.{" "}
          <span title={held.since}>The connection was lost {relativeTime(held.since)}.</span>
        </p>
      </div>
    </div>
  );
}

/**
 * What the person has to do while the scan waits for them at a bot check
 * (audit/crawler/bot_check_pause.py), in ConnectionWait's place and look:
 * both say why the scan is held (SC 3.2.4 Consistent Identification, Level
 * AA). It leads with the one thing to do and where, the scan's browser
 * window, and says the scan goes on by itself, so nobody looks for a button
 * that says "I passed it" (the page itself tells; W3C COGA, "Making Content
 * Usable", https://www.w3.org/TR/coga-usable/, paraphrased: say what is
 * happening and what comes next).
 *
 * "Skip bot checks" is the way out when the check cannot be passed: some
 * refuse a browser a program controls, whoever answers, and without it Stop
 * scan would be the only choice. One job: this scan stops asking. It does
 * not stop the scan, and the sentence before it says what it costs. A
 * secondary button, not a danger one: nothing is lost, Continue scan tries
 * the pages again. Rejected: "Skip this page", since a site that checks one
 * page usually checks the next, and the person would press it page after
 * page.
 *
 * Not a live region, for ConnectionWait's reason: the hidden status above
 * says it once. No sound and no `alert` role: the window itself comes up.
 */
function BotCheckWait({
  scanId,
  wait,
  onSkipped,
}: {
  scanId: number;
  wait: ScanBotCheckWait;
  onSkipped: () => void;
}) {
  const queryClient = useQueryClient();
  const skip = useMutation({
    mutationFn: () => api.skipBotChecks(scanId),
    onSuccess: () => {
      onSkipped();
      return queryClient.invalidateQueries({ queryKey: ["scan", scanId] });
    },
  });
  const name = wait.service ? BOT_CHECK_NAMES[wait.service] : null;
  return (
    <div className="mt-4 flex items-start gap-3 rounded-xs border border-edge bg-sev-major-bg p-3 text-sm text-fg">
      <UserRound className="mt-0.5 h-4 w-4 shrink-0 text-sev-major" aria-hidden />
      <div className="min-w-0 space-y-2">
        <p>
          <strong>Go to the scan’s browser window and pass the bot check{name ? ` (${name})` : ""}.</strong> The
          scan is paused, and goes on by itself when the page opens.
        </p>
        <p>
          The check stopped <span className="break-all">{wait.url}</span>{" "}
          <span title={wait.since}>{relativeTime(wait.since)}</span>. Axcess does not answer it for you.
        </p>
        <p>
          Some checks do not accept a browser that a program controls, even when a person answers. If you cannot
          pass this one, skip bot checks. The scan then goes on and does not wait at another. The report lists the
          pages they stopped, and Continue scan can try them again.
        </p>
        {skip.error && (
          <p className="text-sev-critical" role="alert">
            {skip.error instanceof Error ? skip.error.message : String(skip.error)}
          </p>
        )}
        <Button
          variant="secondary"
          aria-disabled={skip.isPending || undefined}
          onClick={() => {
            if (!skip.isPending) skip.mutate();
          }}
        >
          {skip.isPending ? "Skipping bot checks…" : "Skip bot checks"}
        </Button>
      </div>
    </div>
  );
}

/** One step: a numbered circle, a green tick once done; the word says it too. */
function ScanStep({
  number,
  title,
  status,
  detail,
  current,
}: {
  number: number;
  title: string;
  status: StepStatus;
  detail: string;
  current: boolean;
}) {
  return (
    <li
      aria-current={current ? "step" : undefined}
      className={cn(
        "flex items-start gap-3 rounded-xs border p-3",
        status === "active"
          ? "border-edge bg-umich-blue/5"
          : status === "paused"
            ? "border-edge bg-sev-major-bg"
            : "border-edge bg-surface-subtle",
      )}
    >
      <span
        aria-hidden
        className={cn(
          "flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-sm font-semibold",
          status === "done"
            ? "bg-ok-bg text-ok ring-1 ring-inset ring-ok/30"
            : status === "active"
              ? "bg-umich-blue text-fg-inverse"
              : "bg-surface-muted text-fg-muted ring-1 ring-inset ring-border",
        )}
      >
        {status === "done" ? <Check className="h-4 w-4" strokeWidth={3} /> : number}
      </span>
      <div className="min-w-0">
        <p className="text-sm font-semibold text-fg">
          {title}
          <span className="sr-only">: </span>
          <span className="ml-2 text-xs font-semibold text-fg-muted">{STEP_WORD[status]}</span>
        </p>
        <p className="mt-0.5 text-xs text-fg-muted">{detail}</p>
      </div>
    </li>
  );
}

function ProgressDetails({
  checks,
  liveUpdates,
  isFetching,
  onToggleLiveUpdates,
}: {
  checks: ScanMethodCoverage[];
  liveUpdates: boolean;
  isFetching: boolean;
  onToggleLiveUpdates: () => void;
}) {
  return (
    <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(16rem,20rem)]">
      <section aria-labelledby="progress-checks-title">
        <h3 id="progress-checks-title" className="text-sm font-semibold text-fg">
          Checks you chose
        </h3>
        <ul className="mt-2 divide-y divide-border rounded-xs border border-border">
          {checks.map((method) => (
            <li key={method.key} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 px-4 py-3">
              <span className="text-sm font-semibold text-fg">{CHECK_NAME[method.key] ?? method.label}</span>
              <span className="flex items-center gap-3 text-sm text-fg-muted">
                <span className="tabular-nums">{method.result}</span>
                <MethodChip state={method.state} />
              </span>
            </li>
          ))}
        </ul>
        <p className="mt-2 text-xs text-fg-muted">Totals count a page once Axcess saves its results.</p>
      </section>
      <section aria-labelledby="progress-live-title">
        <h3 id="progress-live-title" className="text-sm font-semibold text-fg">
          Live updates
        </h3>
        <StatusMessage className="mt-1 text-sm text-fg-muted" aria-live="polite">
          {!liveUpdates
            ? "Live updates paused. The scan continues in the background."
            : isFetching
              ? "Checking for new scan activity…"
              : "On. This page checks every 2 seconds."}
        </StatusMessage>
        <Button variant="secondary" className="mt-2" onClick={onToggleLiveUpdates}>
          {liveUpdates ? <Pause className="h-4 w-4" aria-hidden /> : <Play className="h-4 w-4" aria-hidden />}
          {liveUpdates ? "Pause live updates" : "Resume live updates"}
        </Button>
      </section>
    </div>
  );
}

const METHOD_WORD: Record<ScanMethodState, string> = {
  not_selected: "Not chosen",
  waiting: "Waiting",
  running: "Checking",
  checked: "Done",
  partial: "Partly done",
  not_run: "Did not run",
  coverage_unknown: "Not recorded",
};

function MethodChip({ state }: { state: ScanMethodState }) {
  const tone: PageCheckState =
    state === "checked" || state === "partial"
      ? "done"
      : state === "running"
        ? "running"
        : state === "waiting"
          ? "waiting"
          : "not_run";
  return <Chip tone={tone}>{METHOD_WORD[state]}</Chip>;
}

const CELL_WORD: Record<PageCheckState, string> = {
  done: "Done",
  running: "Checking",
  waiting: "Waiting",
  not_run: "Not run",
};

/**
 * A state in words with an icon as its second signal, colour the third: a
 * tick on green for done, a dot on yellow for checking, a clock for
 * waiting, a dash for not run.
 */
function Chip({ tone, children }: { tone: PageCheckState; children: ReactNode }) {
  const Icon = tone === "done" ? Check : tone === "running" ? CircleDot : tone === "waiting" ? Clock3 : Minus;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 whitespace-nowrap rounded-full border px-2 py-0.5 text-2xs font-semibold",
        tone === "done"
          ? "border-edge bg-ok-bg text-ok"
          : tone === "running"
            ? "border-umich-maize/60 bg-umich-maize/15 text-fg"
            : "border-edge bg-surface-muted text-fg-muted",
      )}
    >
      <Icon className="h-3 w-3 shrink-0" strokeWidth={3} aria-hidden />
      {children}
    </span>
  );
}

const PAGE_WORD: Record<ScanPageChecks["state"], string> = {
  checking: "Being checked",
  checked: "Checked",
  waiting: "Waiting",
};

/**
 * The table's rows. A server that predates ``page_checks`` still sends the
 * pages in progress and the latest checked, so those make rows with the
 * page's own state and no per-check detail.
 */
function pageRows(progress: ScanProgress | null): ScanPageChecks[] {
  if (!progress) return [];
  if (progress.page_checks) return progress.page_checks;
  return [
    ...progress.in_flight_pages.map((page) => ({ url: page.url, state: "checking" as const, checks: {} })),
    ...progress.recent_pages.map((page) => ({ url: page.url_normalized, state: "checked" as const, checks: {} })),
  ];
}

/**
 * The address without the site, which the header already names. The part
 * after "#" stays: a single-page app's pages differ only there
 * ("/#/about", "/#/projects"), and without it every row read "/". A page
 * on another host (a subdomain) keeps its host.
 */
function pagePath(url: string, seedUrl: string): string {
  try {
    const parsed = new URL(url);
    const path = `${parsed.pathname}${parsed.search}${parsed.hash}` || "/";
    return parsed.host === new URL(seedUrl).host ? path : `${parsed.host}${path}`;
  } catch {
    return url;
  }
}

function PagesTable({
  rows,
  columns: chosen,
  documents,
  preparing,
  seedUrl,
}: {
  rows: ScanPageChecks[];
  /** Each check's key, one column each, in order (CHECK_NAME names them). */
  columns: string[];
  /** Whether the scan looks for documents, which the line over the table explains. */
  documents: boolean;
  preparing: boolean;
  seedUrl: string;
}) {
  // Per-check states exist only while the scan runs in the process serving
  // this page (see audit.crawler.live_progress). A scan run from the command
  // line, one that was running when Axcess restarted, or a server older than
  // this table has none; then the check columns would only repeat "no
  // record" on every row, so the table drops them and says why once.
  const tracked = rows.some((row) => Object.keys(row.checks).length > 0);
  const checks = tracked ? chosen : [];
  return (
    <Card className="mt-5 overflow-hidden">
      <div className="px-5 pb-3 pt-4">
        <h2 id="progress-pages-title" className="section-title">
          {tracked ? "Pages and checks" : "Pages"}
        </h2>
        <p className="mt-1 text-sm text-fg-muted">
          The pages being checked now, the latest finished, and the next few waiting.
          {/* What the Document check column does on a page, and why a page
              that links only to PDFs checked before is quick (see
              DOCUMENT_CHECK_COLUMN). */}
          {tracked && documents && (
            <> {DOCUMENT_CHECK_COLUMN} finds the documents each page links to and checks its PDFs, each PDF once. The next page starts while a page&rsquo;s PDFs download, so a page marked Checked can still show Checking under {DOCUMENT_CHECK_COLUMN}.</>
          )}
          {!tracked && rows.length > 0 && (
            <> Each check&rsquo;s progress on a page is not available for this scan, so each page shows its status only.</>
          )}
        </p>
      </div>
      {rows.length === 0 ? (
        <p className="border-t border-border px-5 py-6 text-sm text-fg-muted">
          {preparing ? "All pages are checked. Axcess is putting the report together." : "Starting the first page…"}
        </p>
      ) : (
        <TableRegion label="Pages and checks">
          <Table
            caption={tracked ? "Each page and where each check stands on it" : "Each page and its status"}
            className={cn("border-t border-border", checks.length > 3 ? "min-w-[56rem]" : "min-w-[28rem]")}
          >
            <TableHead>
              <tr>
                <ColumnHeader>Page</ColumnHeader>
                <ColumnHeader>Status</ColumnHeader>
                {checks.map((key) => (
                  <ColumnHeader key={key}>{CHECK_NAME[key]}</ColumnHeader>
                ))}
              </tr>
            </TableHead>
            <tbody>
              {rows.map((row, index) => (
                <Row key={`${row.state}-${row.url}`} index={index}>
                  {/* min-w-[10rem]: Page is at least 160px wide, close to
                      Status and the check columns (the developer's request,
                      2026-11-20). `break-all` lets an address break between
                      any two letters, so without a minimum a narrow screen
                      squeezed this column to one or two letters a line
                      ("/pl", "atf", "orm") while the other columns, whose
                      words do not break, kept their width. 160px leaves
                      about 18 letters a line, so most addresses take one or
                      two lines; the column still grows to 22rem on a wider
                      screen. The table already
                      scrolls sideways on a narrow screen, which SC 1.4.10
                      Reflow (Level AA) allows for a data table. */}
                  <RowHeader className="min-w-[10rem] max-w-[22rem] font-normal">
                    <span className="block break-all font-mono text-xs text-fg" title={withoutUserinfo(row.url)}>
                      {pagePath(row.url, seedUrl)}
                    </span>
                  </RowHeader>
                  <Cell className="whitespace-nowrap text-sm font-semibold text-fg">{PAGE_WORD[row.state]}</Cell>
                  {checks.map((key) => {
                      // A waiting page has started no check; any other page
                      // without a state for a check was not tracked for it
                      // (checked before a restart, say), which says so.
                      const state = row.checks[key] ?? (row.state === "waiting" ? "waiting" : undefined);
                      return (
                        <Cell key={key}>
                          {state ? (
                            <Chip tone={state}>{CELL_WORD[state]}</Chip>
                          ) : (
                            <span className="text-xs text-fg-muted">Not recorded</span>
                          )}
                        </Cell>
                      );
                    })}
                </Row>
              ))}
            </tbody>
          </Table>
        </TableRegion>
      )}
    </Card>
  );
}
