import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Play } from "lucide-react";
import { useId, useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { api } from "../api/client";
import type { ContinueOptions, ContinueScanChoices, ContinueScanSignIn, ScanDetail } from "../api/types";
import { useModalDialog } from "../hooks/useModalDialog";
import { useScanQuery } from "../hooks/useScanQuery";
import { serverDate } from "../lib/serverTime";
import { ALL_DOCUMENTS, ALL_PAGES, NUMBERS } from "./newScan/copy";
import NumberField from "./newScan/NumberField";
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
 * - A button, not a link: it acts here instead of opening a form. Starting
 *   a crawl of a real site must not follow from one stray click (the rule
 *   ScanAgainLink records), so it always opens a dialog first.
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
 * - Quiet look: no border, the link colour, and no underline, which in the
 *   Reports table marks a link (a button that looked like a link would
 *   promise to go somewhere). Real text in the name: the visible words
 *   first, then screen-reader-only words naming the report and site
 *   (technique C7; SC 2.5.3 Label in Name, Level A). No `aria-label`.
 * - An error loading the dialog's data, or from the server, shows as text
 *   inside the dialog with role="alert" (SC 3.3.1 Error Identification,
 *   Level A).
 */
/**
 * The button's own classes over the ghost look, shared with the Reports
 * table's sizing rows (routes/Scans.tsx, SizerRows), whose stand-in must be
 * as wide as the button.
 */
export const CONTINUE_SCAN_CLASS = "whitespace-nowrap px-1 text-umich-blue";

export default function ContinueScanButton({ scanId, site }: { scanId: number; site: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button variant="ghost" className={CONTINUE_SCAN_CLASS} onClick={() => setOpen(true)}>
        <Play className="h-4 w-4 shrink-0" aria-hidden />
        Continue scan
        <span className="sr-only">: report #{scanId}, {site}</span>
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

/** Documents the report did not get to. */
function documentsNotChecked(options: ContinueOptions): number {
  const { limit, not_checked, timed_out, waiting } = options.documents;
  return limit + not_checked + timed_out + waiting;
}

/** Whether the report missed anything Continue scan can visit or check. */
function missedAnything(options: ContinueOptions): boolean {
  return pagesNotVisited(options) + options.pages_failed + documentsNotChecked(options) > 0;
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
 * which are not "Could not check" yet. Pages that could not be loaded are
 * not repeated: "3 pages could not be loaded" is already on the line above,
 * and the dialog says they are tried again.
 *
 * Nothing shows while the scan runs, or when it missed nothing. A report
 * made with a sign-in cannot be continued (its signed-in browser closed
 * with the scan), so it gets a sentence saying so in place of the button:
 * a disabled button could not be reached by Tab or say why (SC 2.1.1
 * Keyboard and SC 3.3.2 Labels or Instructions, Level A).
 */
export function ContinueMissed({ scan, part }: { scan: ScanDetail; part: "pages" | "documents" }) {
  const options = scan.continuing;
  if (!options || !missedAnything(options)) return null;
  const pages = pagesNotVisited(options);
  const documents = documentsNotChecked(options);
  const couldNotCheck = documents - options.documents.waiting;
  if (part === "documents" && couldNotCheck === 0) return null;
  const facts =
    part === "documents"
      ? [`${couldNotCheck.toLocaleString()} not checked yet`]
      : [
          pages > 0 ? `${plural(pages, "page", "pages")} not visited yet` : null,
          documents > 0 ? `${plural(documents, "document", "documents")} not checked yet` : null,
        ].filter((fact): fact is string => fact !== null);
  return (
    <span className="block">
      {facts.length > 0 && <span className="block">{facts.join(", ")}</span>}
      {options.can_continue ? (
        <ContinueScanButton scanId={scan.id} site={siteName(scan.seed_url)} />
      ) : (
        <span className="block text-fg-muted">
          A report made with a sign-in cannot be continued. Scan again makes a new report.
        </span>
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
          ) : !scanQuery.data ? (
            <StatusMessage className="text-sm text-fg-muted">Loading the pages and documents left to check…</StatusMessage>
          ) : !options || !options.can_continue ? (
            <>
              <p className="text-sm">
                {options
                  ? "A report made with a sign-in cannot be continued. Scan again makes a new report."
                  : "This report cannot be continued while it is scanning."}
              </p>
              <div className="flex justify-end">
                <Button type="button" variant="secondary" onClick={onClose}>
                  Close continuing
                </Button>
              </div>
            </>
          ) : (
            <ContinueScanForm scan={scanQuery.data} options={options} onClose={onClose} />
          )}
        </div>
      )}
    </dialog>
  );
}

type Errors = Partial<Record<"max_pages" | "max_depth" | "max_documents" | "choice", string>>;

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
 *   the button says.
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
 */
function ContinueScanForm({
  scan,
  options,
  onClose,
}: {
  scan: ScanDetail;
  options: ContinueOptions;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const caps = PUBLIC_POLICY.caps;
  const pagesMissed = pagesNotVisited(options) + options.pages_failed;
  const documentsMissed = documentsNotChecked(options);
  const [visitPages, setVisitPages] = useState(pagesMissed > 0);
  const [checkDocuments, setCheckDocuments] = useState(options.documents_checked && documentsMissed > 0);
  const [allPages, setAllPages] = useState(options.max_pages === null);
  const [maxPages, setMaxPages] = useState(options.max_pages ?? PUBLIC_DEFAULTS.max_pages);
  const [maxDepth, setMaxDepth] = useState(options.max_depth);
  const [allDocuments, setAllDocuments] = useState(options.max_documents === null);
  const [maxDocuments, setMaxDocuments] = useState(options.max_documents ?? PUBLIC_DEFAULTS.max_documents);
  const [userName, setUserName] = useState("");
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [serverError, setServerError] = useState<string | null>(null);
  // In the order the fields are on screen, for focus on the first problem.
  const ids = { max_pages: useId(), max_depth: useId(), max_documents: useId(), choice: useId() };

  const mutation = useMutation({
    mutationFn: (sent: { signIn?: ContinueScanSignIn; choices: ContinueScanChoices }) =>
      api.continueScan(scan.id, sent.signIn, sent.choices),
    onSuccess: async () => {
      setPassword("");
      onClose();
      await queryClient.invalidateQueries({ queryKey: ["scans"] });
      await queryClient.invalidateQueries({ queryKey: ["scan", scan.id] });
      navigate(`/scans/${scan.id}`);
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
      : "No document is waiting. Documents the run finds on new pages are checked.";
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
      ...(visitPages ? { max_depth: maxDepth, ...(allPages ? { all_pages: true } : { max_pages: maxPages }) } : {}),
      ...(checkDocuments ? (allDocuments ? { all_documents: true } : { max_documents: maxDocuments }) : {}),
    };
    mutation.mutate({
      choices,
      signIn: options.sign_in_needed ? { user_name: userName, password } : undefined,
    });
  };

  return (
    <form onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
      <p className="text-sm">
        Axcess visits the pages this report found but did not visit, checks the documents it did not check, and adds
        them to this report. It uses the settings the report started with. Only the limits below can change for this
        run.
      </p>

      <fieldset className="flex flex-col gap-2">
        <legend className="mb-1 font-semibold">Pages</legend>
        <SwitchRow
          checked={visitPages}
          onChange={setVisitPages}
          label="Visit the pages found but not visited"
          hint={pagesHint}
        />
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
                    : `This run stops after it adds this many pages, or sooner when it has no more pages to visit. Enter a whole number from ${LIMIT_MIN} to ${caps.max_pages.toLocaleString()}.`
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

      {serverError && (
        <p className="text-sm font-semibold text-sev-critical" role="alert">
          {serverError}
        </p>
      )}

      <div className="flex flex-wrap justify-end gap-2">
        <Button type="button" variant="secondary" onClick={onClose}>
          Cancel continuing
        </Button>
        <Button type="submit" variant="primary" disabled={mutation.isPending}>
          <Play className="h-4 w-4 shrink-0" aria-hidden />
          {mutation.isPending ? "Continuing…" : "Continue scan"}
        </Button>
      </div>
    </form>
  );
}
