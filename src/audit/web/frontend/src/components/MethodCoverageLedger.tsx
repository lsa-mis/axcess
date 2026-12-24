import { Link } from "react-router";
import { Check, ExternalLink, Minus } from "lucide-react";
import { cn } from "../lib/cn";
import { Card } from "./ui";
import { Cell, ColumnHeader, Row, RowHeader, Table, TableHead, TableRegion } from "./table/Table";
import type {
  IssueRow,
  ScanMethodCoverage,
  ScanMethodState,
} from "../api/types";
import { OPENS_NEW_WINDOW } from "../lib/terms";

/**
 * What was checked, as a table: one row per check, with what it ran on,
 * what it found, and one line each on what it does and its limit.
 *
 * It used to be a list of closed rows, each opened to read that check's
 * description and caveat, so reading the whole ledger took a click per
 * check. The limit is the point of it (what a clean result does not
 * prove), so it stays in view, but as one short line: the longer account of
 * each check is on the Axcess website, one link per row. Row headers and
 * column headers let a screen reader name the check and the column for
 * every cell.
 */
const METHOD_STATE_LABEL: Record<ScanMethodState, string> = {
  not_selected: "Not selected",
  waiting: "Waiting",
  running: "Checking",
  checked: "Ran",
  partial: "Partly ran",
  not_run: "Did not run",
  coverage_unknown: "Not recorded",
};

/**
 * Which detector's findings belong to which method, so a row can answer "and
 * what did it find?" rather than only "did it run?". ``rendered`` and
 * ``interaction`` are not detectors, they are how a page is reached, and
 * whatever they expose is then checked by axe and Alfa, so they are counted
 * differently below. ``documents`` is not here either: what it finds is not in
 * the Issues table (see MethodRow).
 */
const METHOD_PIPELINE: Partial<Record<ScanMethodCoverage["key"], IssueRow["pipeline"][]>> = {
  axe: ["axe"],
  alfa: ["alfa"],
  keyboard: ["keyboard"],
  focus: ["focus"],
  responsive: ["responsive"],
  visual: ["visual"],
  image: ["image", "protected_image"],
  semantic: ["semantic"],
  forms: ["forms"],
  markup: ["markup"],
};

/** The methods that actually ran, fully or in part. The report's one-line
 *  coverage summary and this ledger count the same set. */
export function methodsRan(methods: ScanMethodCoverage[]): ScanMethodCoverage[] {
  return methods.filter((method) => method.state === "checked" || method.state === "partial");
}

/** ", 1 not recorded", to follow "6 of 14 checks ran", or nothing. A report
 *  made before Axcess counted a check's pages cannot say how many it ran on.
 *  Rejected: the first number alone. It read as if that check had not run,
 *  also over an Issues table that lists what it found (AGENTS.md, Interface
 *  language, rule 5: "Keep text accurate to the code"). */
export function checksNotRecorded(methods: ScanMethodCoverage[]): string {
  const count = methods.filter((method) => method.state === "coverage_unknown").length;
  return count > 0 ? `, ${count} not recorded` : "";
}

const CAPTION = "What each check ran on, what it found, and its limits.";

/** Each check's section on the Axcess website's "What Axcess checks" page. */
const CHECK_DETAILS = "https://lsa-mis.github.io/axcess/coverage/#check-";

export default function MethodCoverageLedger({
  scanId,
  methods,
  rows,
  embedded = false,
  className = "",
}: {
  scanId: number;
  methods: ScanMethodCoverage[];
  rows: IssueRow[] | undefined;
  /**
   * Inside a disclosure that already names the ledger and shows the count
   * (the report's notes accordion): drop the card and its heading, which
   * would only repeat the disclosure's own, and keep the table.
   */
  embedded?: boolean;
  className?: string;
}) {
  const table = <LedgerTable scanId={scanId} methods={methods} rows={rows} />;

  if (embedded) {
    return <div className={className}>{table}</div>;
  }

  const ran = methodsRan(methods);
  return (
    <Card className={cn("overflow-hidden", className)}>
      <div className="px-4 pb-3 pt-4">
        <h2 className="section-title">
          What was checked
        </h2>
        <p className="mt-1 text-sm text-fg-muted">
          {ran.length} of {methods.length} checks ran{checksNotRecorded(methods)}.
        </p>
      </div>
      {table}
    </Card>
  );
}

/**
 * The ledger itself. Its caption is visible, and is the table's name. At
 * narrow widths the table scrolls inside its own named region rather than
 * pushing the page sideways.
 */
function LedgerTable({
  scanId,
  methods,
  rows,
}: {
  scanId: number;
  methods: ScanMethodCoverage[];
  rows: IssueRow[] | undefined;
}) {
  // What ran leads, so the checks behind this report's evidence are the
  // first rows read; the rest keep the server's order after them.
  const ranKeys = new Set(methodsRan(methods).map((method) => method.key));
  const ordered = [
    ...methods.filter((method) => ranKeys.has(method.key)),
    ...methods.filter((method) => !ranKeys.has(method.key)),
  ];
  return (
    <TableRegion label="Checks in this scan" className="rounded-xs border border-border">
      <Table caption={CAPTION} captionClassName="px-3 py-2 text-left text-sm text-fg-muted" className="min-w-[40rem]">
        <TableHead>
          <tr>
            <ColumnHeader>Check</ColumnHeader>
            <ColumnHeader>Status</ColumnHeader>
            <ColumnHeader>Result</ColumnHeader>
            <ColumnHeader>About this check</ColumnHeader>
          </tr>
        </TableHead>
        <tbody>
          {ordered.map((method, index) => (
            <MethodRow key={method.key} index={index} scanId={scanId} method={method} rows={rows} />
          ))}
        </tbody>
      </Table>
    </TableRegion>
  );
}

function MethodRow({
  index,
  scanId,
  method,
  rows,
}: {
  index: number;
  scanId: number;
  method: ScanMethodCoverage;
  rows: IssueRow[] | undefined;
}) {
  const ran = method.state === "checked" || method.state === "partial";
  const counted = findingsFor(method, rows);
  // Where its pages were not recorded, "no issues" would claim that it ran.
  const found = ran || counted?.count ? counted : null;
  // Top-aligned: the last column holds a paragraph, and every other cell
  // should start on its first line rather than float in the middle of it.
  const top = "align-top";

  return (
    <Row index={index}>
      <RowHeader className={cn(top, "w-[12rem]")}>
        <span className={ran ? "text-fg" : "text-fg-muted"}>{method.label}</span>
      </RowHeader>
      <Cell className={cn(top, "whitespace-nowrap")}>
        <StateChip state={method.state} />
      </Cell>
      {/* What it ran on, then what it found: one column, since a check
          that did not run has neither. A check whose pages were not recorded
          has only the second: "No result" denied the issue types that an
          older report's focus check had found. */}
      <Cell className={cn(top, "w-[14rem] text-sm")}>
        {!ran && !found ? (
          <span className="text-fg-muted">No result</span>
        ) : (
          <>
            {/* What the document check finds is not in the Issues table: its
                result says it, and the link after it goes to the tab that
                lists the files, in the words of the other rows' links (SC
                3.2.4 Consistent Identification, Level AA). It shows with no
                problem found too, because the tab also says which documents
                could not be checked, and why. Rejected: no row for this check,
                as until 2026-12-24, when nothing here said that it had run;
                and the link on a line of its own, where it would need the
                44 px of SC 2.5.5 Target Size (Enhanced), Level AAA, which
                leaves out a link in a sentence. */}
            {ran && (
              <span className="block text-fg-muted">
                {method.result}
                {method.key === "documents" && method.total_count > 0 && (
                  <>
                    . <SeeThem to={`/scans/${scanId}/documents`} place="Documents tab" />
                  </>
                )}
              </span>
            )}
            {found && (
              <span className={cn("block text-fg", ran && "mt-1")}>
                {found.text}
                {found.count > 0 && (
                  <>
                    {" "}
                    <SeeThem to={`/scans/${scanId}/issues`} place="Issues table" />
                  </>
                )}
              </span>
            )}
          </>
        )}
      </Cell>
      {/* Two sentences at most, across the whole column: what the check
          does, then its main limit, with the link to the rest of its
          limits on the website at the end of that line. */}
      <Cell className={cn(top, "min-w-[18rem]")}>
        <p className="text-sm leading-relaxed text-fg">{method.description}</p>
        <p className="mt-1 text-sm leading-relaxed text-fg-muted">
          <span className="font-semibold text-fg">Limit: </span>
          {method.caveat}{" "}
          <a
            href={`${CHECK_DETAILS}${method.key}`}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 whitespace-nowrap font-semibold text-umich-blue underline underline-offset-2"
          >
            More about this check
            <span className="sr-only">
              {" "}
              ({method.label}, on the Axcess website, {OPENS_NEW_WINDOW})
            </span>
            <ExternalLink className="h-3.5 w-3.5 shrink-0" aria-hidden />
          </a>
        </p>
      </Cell>
    </Row>
  );
}

/** The link from what a check found to the place in the report that lists it. */
function SeeThem({ to, place }: { to: string; place: string }) {
  return (
    <Link to={to} className="font-semibold text-umich-blue underline underline-offset-2">
      See them in the {place}
    </Link>
  );
}

/**
 * What one method found, under its result in the Result column.
 *
 * Detector methods answer with their own issue types (rows of the Issues table). ``interaction`` is the
 * exception worth spelling out: Click-Through does not detect
 * anything itself, it just reaches markup that would otherwise be invisible to
 * the scan, so what it "found" is the evidence that only exists after a
 * control was used. Saying "none" there is a real result, not a gap, it means
 * nothing in this report is hiding behind a menu.
 *
 * So Click-Through counts the issue types with at least one occurrence found
 * after a click: the rows whose ``click_through_occurrence_count`` is above 0.
 * The server counts, of every occurrence a row reports, the ones with a
 * ``revealed_by``, and tags a row "After clicking" in the Issues table's
 * "Where it shows" column (``finding_types``) from that same count, so this
 * line and the table name the same issue types. It used to look for
 * ``revealed_by`` in ``row.locations`` instead, but that holds only the first
 * three places, a sample: an issue type whose after-click occurrences all
 * came later was missed, and this line could say that nothing appears only
 * after a click while the table said "After clicking". The rule this rests on
 * is the repo's own (AGENTS.md, Interface language, rule 5): "Keep text
 * accurate to the code."
 */
function findingsFor(
  method: ScanMethodCoverage,
  rows: IssueRow[] | undefined,
): { text: string; count: number } | null {
  const ran = method.state === "checked" || method.state === "partial";
  if (!rows || (!ran && method.state !== "coverage_unknown")) return null;

  if (method.key === "interaction") {
    const revealed = rows.filter((row) => row.click_through_occurrence_count > 0);
    return revealed.length === 0
      ? {
          text: "Found: no occurrence in this report appears only after a click.",
          count: 0,
        }
      : {
          text: `Found: ${revealed.length} ${revealed.length === 1 ? "issue type" : "issue types"} with at least one occurrence that appears only after you use a control, such as a menu.`,
          count: revealed.length,
        };
  }

  const pipelines = METHOD_PIPELINE[method.key];
  if (!pipelines) return null;
  const count = rows.filter((row) => pipelines.includes(row.pipeline)).length;
  return count === 0
    ? { text: "Found: no issues.", count: 0 }
    : {
        text: `Found: ${count} ${count === 1 ? "issue type" : "issue types"}.`,
        count,
      };
}

/**
 * A check's state in words, with an icon as a second signal: a check mark
 * on green for a check that ran, a dash for one that did not. Colour is the
 * third signal, never the only one.
 */
function StateChip({ state }: { state: ScanMethodState }) {
  const ran = state === "checked" || state === "partial";
  const Icon = ran ? Check : Minus;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-2xs font-semibold",
        ran
          ? "border-edge bg-ok-bg text-ok"
          : state === "running"
            ? "border-umich-maize/60 bg-umich-maize/15 text-fg"
            : state === "not_run"
              ? "border-edge bg-sev-major-bg text-sev-major"
              : "border-edge bg-surface-muted text-fg-muted",
      )}
    >
      <Icon className="h-3 w-3 shrink-0" strokeWidth={3} aria-hidden />
      {METHOD_STATE_LABEL[state]}
    </span>
  );
}
