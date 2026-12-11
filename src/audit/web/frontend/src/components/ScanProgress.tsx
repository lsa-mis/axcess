/**
 * A running scan's page: how far it has got, and where each page stands.
 *
 * It wears the report pages' header, so a scan in progress reads as the
 * report it will become. The progress card leads with one bar, the three
 * steps a scan goes through, the time left and Stop scan, and keeps the
 * rest (live updates, each check's totals) behind "Show details": the page
 * used to open on six panels of equal weight, and the one question most
 * readers bring, "how far along is it?", had no single answer on screen.
 *
 * Under it, one table: a row per page and a column per check, each cell
 * done, checking, waiting or not run. The cells come from the crawl's own
 * process (see ``audit.crawler.live_progress``). A page it has no record of
 * says only what the queue knows, and never claims a check ran.
 */
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Check, CircleDot, Clock3, Minus, Pause, Play, Square, WifiOff } from "lucide-react";
import type {
  PageCheckState,
  ScanConnectionWait,
  ScanDetail,
  ScanMethodCoverage,
  ScanMethodState,
  ScanPageChecks,
  ScanProgress,
} from "../api/types";
import ReportHeader from "./ReportHeader";
import { siteLabel, withoutUserinfo } from "./ReportCrumb";
import { Cell, ColumnHeader, Row, RowHeader, Table, TableHead, TableRegion } from "./table/Table";
import { Button, Card, ChangeMessage, relativeTime } from "./ui";
import { useAddressFlag } from "../hooks/useAddressFlag";
import { cn } from "../lib/cn";
import { CLICK_THROUGH } from "../lib/labels";
import { checkedCountText, checkedShare, formatScanEta, type CheckedShare } from "../lib/scanProgress";
import { exactTime } from "../lib/serverTime";
import { CHECK_LABEL } from "../lib/terms";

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
  cancel: { mutate: () => void; isPending: boolean; error: Error | null };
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
  const discovered = progress?.discovered ?? 0;
  const completed = progress?.completed ?? 0;
  const share = checkedShare(progress, scan.coverage.page_limit);
  const percent = share.percent;
  const checks = scan.methods_used.filter((method) => method.enabled && method.key in CHECK_NAME);
  // The pages table's columns: those checks, then the document check. It is
  // not one of the report's methods (it fills the Documents tab, not
  // Issues), so its column comes from the pages' own records: a scan that
  // looks for documents marks "documents" on each page it reads.
  const rows = pageRows(progress);
  const documents = rows.some((row) => "documents" in row.checks);
  const columns = [...checks.map((method) => method.key), ...(documents ? ["documents"] : [])];
  const site = siteLabel(scan.seed_url);

  // Progress is said each time it has moved by 10 points or more since it was
  // last said, and when the report is being prepared, in the words the bar and
  // the steps show. It was said once per refresh, so after almost every page,
  // over whatever the reader was reading (heard with Orca, 2026-12-08; the
  // developer chose every 10%). The numbers on the page are always current.
  // SC 4.1.3 Status Messages (Level AA); W3C COGA, "Making Content Usable"
  // (https://www.w3.org/TR/coga-usable/, paraphrased): avoid interruptions.
  // The scan pausing because its site stopped answering, and going on again,
  // are said at once, whatever the percent: nothing else on the page moves
  // while it waits, and a reader waiting for the next 10% would not learn
  // that none is coming until the connection is back. While it waits,
  // nothing more is said. Like every change here it is not said on arrival:
  // a reader who opens the page then finds the paused note in the card.
  const paused = held !== null;
  const now = preparing
    ? "All pages are checked. Preparing the report."
    : held
      ? `Scan paused: Axcess cannot reach ${held.host}. It goes on by itself when the connection is back. ${percent}% checked: ${checkedCountText(share)}.`
      : `${percent}% checked: ${checkedCountText(share)}. ${progress?.leased ?? 0} being checked now.`;
  const [spoken, setSpoken] = useState(now);
  const said = useRef({ percent, preparing, paused });
  useEffect(() => {
    const last = said.current;
    if (
      preparing === last.preparing &&
      paused === last.paused &&
      (preparing || paused || Math.abs(percent - last.percent) < 10)
    )
      return;
    said.current = { percent, preparing, paused };
    setSpoken(now);
  }, [now, percent, preparing, paused]);

  return (
    <>
      <ReportHeader
        scanId={scan.id}
        canCompare={false}
        title="Scan in progress"
        meta={
          <>
            <span className="font-semibold text-fg">{site}</span>
            {/* Drawn dots, not "·" characters, for the same reason as the line in
                ReportHeader's meta: light text separators fail contrast checks
                though they are decoration. */}
            <span aria-hidden className="mx-2 inline-block h-1 w-1 rounded-full bg-border-strong align-middle" />
            Report #{scan.id}
            <span aria-hidden className="mx-2 inline-block h-1 w-1 rounded-full bg-border-strong align-middle" />
            <span title={exactTime(scan.started_at)}>Started {relativeTime(scan.started_at)}</span>
          </>
        }
      />

      <ChangeMessage text={spoken} />

      <ProgressCard
        progress={progress}
        preparing={preparing}
        held={held}
        stage={stage}
        discovered={discovered}
        completed={completed}
        share={share}
        cancel={cancel}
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

function ProgressCard({
  progress,
  preparing,
  held,
  stage,
  discovered,
  completed,
  share,
  cancel,
  details,
}: {
  progress: ScanProgress | null;
  preparing: boolean;
  held: ScanConnectionWait | null;
  stage: ScanProgress["stage"];
  discovered: number;
  completed: number;
  share: CheckedShare;
  cancel: { mutate: () => void; isPending: boolean; error: Error | null };
  details: ReactNode;
}) {
  // Whether the details are shown is in the address (`?details=shown`), so a
  // reload, a link or `axcess open` shows them as they were (useAddressFlag;
  // plan step 11).
  const [open, setOpen] = useAddressFlag("details", "shown");
  const detailsId = useId();
  // While the scan waits for its site, finding and checking both stop, so
  // both steps say "Paused" rather than "In progress", and the second keeps
  // the current-step mark: it is where the scan will go on.
  const steps: { title: string; status: StepStatus; detail: string }[] = [
    {
      title: "Find pages",
      status: preparing ? "done" : held ? "paused" : "active",
      detail: `${discovered.toLocaleString()} found · ${(progress?.pending ?? 0).toLocaleString()} waiting`,
    },
    {
      title: "Check pages",
      status: preparing ? "done" : held ? "paused" : stage === "starting" ? "waiting" : "active",
      detail: held
        ? `${completed.toLocaleString()} checked · paused until the connection is back`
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
  const currentStep = held ? 1 : steps.map((step) => step.status).lastIndexOf("active");

  return (
    <Card className="p-5 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 flex-1">
          <h2 className="text-lg font-semibold text-fg">
            {preparing ? "Preparing your report" : held ? "Waiting for the connection" : "Finding and checking pages"}
          </h2>
          {/* The percent leads; the counts it comes from follow, since the
              total grows as the scan finds links. The total is the page
              limit when that is smaller than the pages found, and the words
              say so (checkedShare). */}
          <p className="mt-2 flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <span className="text-4xl font-semibold leading-none tabular-nums text-umich-blue">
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
            if (confirm("Stop this scan? Axcess will not check the pages that are still waiting."))
              cancel.mutate();
          }}
          busy={cancel.isPending}
        >
          <Square className="h-4 w-4 fill-current" aria-hidden />
          {cancel.isPending ? "Stopping…" : "Stop scan"}
        </Button>
      </div>
      {/* A refused stop showed and said nothing, so the scan seemed to ignore
          the button (heard with Orca, 2026-12-08). It goes while a new try is
          under way, so the same answer is said again. SC 4.1.3 Status
          Messages (Level AA). */}
      {cancel.error && (
        <p className="mt-3 text-sm text-sev-critical" role="alert">
          Axcess could not stop this scan. Try again. Details: {cancel.error.message}
        </p>
      )}

      {held && <ConnectionWait held={held} />}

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
          <span className="font-semibold text-fg">Time left:</span> {formatScanEta(progress?.eta)}
        </span>
      </p>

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
    <div className="mt-4 flex items-start gap-3 rounded-xs border border-sev-major/40 bg-sev-major-bg p-3 text-sm text-fg">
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
          ? "border-umich-blue/40 bg-umich-blue/5"
          : status === "paused"
            ? "border-sev-major/40 bg-sev-major-bg"
            : "border-border bg-surface",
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
        {/* Shown, not live: it changes twice every 2 seconds, and as a status
            Orca read "Checking for new scan activity… On. This page checks
            every 2 seconds." over and over while these details were open
            (heard 2026-12-08). Only the reader's own change is said, below:
            paused, or on again (SC 4.1.3 Status Messages, Level AA). */}
        <p className="mt-1 text-sm text-fg-muted">
          {!liveUpdates
            ? "Live updates paused. The scan continues in the background."
            : isFetching
              ? "Checking for new scan activity…"
              : "On. This page checks every 2 seconds."}
        </p>
        <ChangeMessage
          text={
            liveUpdates
              ? "Live updates are on."
              : "Live updates are paused. The scan continues in the background."
          }
        />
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
          ? "border-ok/30 bg-ok-bg text-ok"
          : tone === "running"
            ? "border-umich-maize/60 bg-umich-maize/15 text-fg"
            : "border-border bg-surface text-fg-muted",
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
        <h2 id="progress-pages-title" className="text-base font-semibold text-fg">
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
