import { memo, useId, useMemo, useState } from "react";
import { Link } from "react-router";
import { ScanEye } from "lucide-react";
import { PagedTable, usePagedRows } from "./TablePagination";
import {
  Cell,
  ColumnHeader,
  Row,
  RowHeader,
  SortHeader,
  Table,
  TableBar,
  TableEmpty,
  TableHead,
  TableRegion,
  TableSearch,
  TableStatus,
} from "./table/Table";
import { compareText, sortWords, type Sort, type SortKind } from "./table/sort";
import { ChangeMessage, CheckedChip, withReturnTrail } from "./ui";
import type { IssuePage, IssueRow } from "../api/types";
import { STATUS_LABEL, STATUS_OPTIONS } from "../lib/terms";

/** The trail label for the pages view; ReportCrumb shows the same words. */
// "Pages" and not "Pages with this issue type": the trail already names
// the issue type right before it, so the longer label said the same thing
// twice.
export const ISSUE_PAGES_VIEW = "Pages";

/**
 * The in-app inspector for one page, pointed at this issue.
 *
 * ``issue`` is what makes the inspector highlight anything: without it the
 * Rendered page and DOM tabs show the page with nothing outlined. The rest is
 * the orientation the inspector's own trail and context chip read.
 */
export function issueInspectorPath({
  scanId,
  pageId,
  issueKey,
  origin,
  backTo,
}: {
  scanId: number;
  pageId: number;
  issueKey: string;
  origin: string;
  backTo: string;
}): string {
  const params = new URLSearchParams();
  params.set("issue", issueKey);
  params.set("origin", origin);
  params.set("context", issueKey);
  params.set("contextTo", `/scans/${scanId}/issues/${encodeURIComponent(issueKey)}`);
  params.set("back", backTo);
  return `/scans/${scanId}/pages/${pageId}/inspect?${params.toString()}`;
}

type SortColumn =
  | "Page title"
  | "Page URL"
  | "Occurrences"
  | "Issue screenshots"
  | "Status"
  | "Checked by a person";
export type PagesSort = Sort<SortColumn>;

/**
 * What each column sorts as (./table/sort): words open A to Z, counts open
 * with the biggest first. Status counts a page's open occurrences. Checked
 * by a person sorts by the share of a page's occurrences checked, so it
 * opens with the finished pages, and a second press puts the pages not
 * checked yet first: the auditor's list of what is left.
 */
const SORT_KINDS: Record<SortColumn, SortKind> = {
  "Page title": "text",
  "Page URL": "text",
  Occurrences: "number",
  "Issue screenshots": "number",
  Status: "number",
  "Checked by a person": "number",
};
export const DEFAULT_PAGES_SORT: PagesSort = { column: "Occurrences", direction: "desc" };

/** What each column header says. The column keys above stay as they are. */
const COLUMN_LABEL: Record<SortColumn, string> = {
  "Page title": "Page title",
  "Page URL": "Page URL",
  // "Occurrences": each place on the page is one occurrence, as in the
  // Issues table's column. It read "Issues" from 2026-10-26 to 2026-10-28;
  // see docs/plain-language.md, "Why "occurrence" and "issue type"".
  Occurrences: "Issue occurrences",
  "Issue screenshots": "Screenshots",
  Status: "Status",
  "Checked by a person": "Checked by a person",
};

function describeSort(sort: PagesSort): string {
  return `${COLUMN_LABEL[sort.column]}, ${sortWords(SORT_KINDS[sort.column], sort.direction)}`;
}

/** Open work first: how many of a page's occurrences are not yet closed. */
function openCount(page: IssuePage): number {
  return (page.status_summary.new ?? 0)
    + (page.status_summary.reviewing ?? 0)
    + (page.status_summary.in_progress ?? 0);
}

/** How much of a page a person has checked, 0 to 1. */
function checkedShare(page: IssuePage): number {
  return page.occurrence_count > 0 ? page.checked_count / page.occurrence_count : 0;
}

function comparePages(a: IssuePage, b: IssuePage, column: SortColumn): number {
  switch (column) {
    case "Page title":
      return compareText(a.page_title ?? "", b.page_title ?? "");
    case "Page URL":
      return compareText(a.page_url, b.page_url);
    case "Occurrences":
      return a.occurrence_count - b.occurrence_count;
    case "Issue screenshots":
      return a.screenshot_hashes.length - b.screenshot_hashes.length;
    case "Status":
      return openCount(a) - openCount(b);
    case "Checked by a person":
      return checkedShare(a) - checkedShare(b);
  }
}

/** A stable sort: ties keep the server's order. */
function sortPages(pages: IssuePage[], sort: PagesSort): IssuePage[] {
  const sign = sort.direction === "asc" ? 1 : -1;
  return pages
    .map((page, index) => ({ page, index }))
    .sort((a, b) => {
      const primary = comparePages(a.page, b.page, sort.column) * sign;
      if (primary !== 0) return primary;
      return a.index - b.index;
    })
    .map(({ page }) => page);
}

/** Whether the page's title or address contains `needle`, already trimmed and lower case. */
function matches(page: IssuePage, needle: string): boolean {
  return (page.page_title ?? "").toLowerCase().includes(needle)
    || page.page_url.toLowerCase().includes(needle);
}

/**
 * Every page an issue appears on, one page per row, with a search box
 * over title and URL and a sortable header on each fact column. It is the
 * same table whether it is read inline under the issue's evidence or on the
 * pages route the Issues table links to from its page count, so the two
 * never drift apart. Search and sort happen in the browser: the whole page
 * list is already loaded, and a keystroke should not round-trip to the
 * server.
 *
 * Like the Issues table it scrolls inside a named, focusable region at
 * narrow widths instead of pushing the document sideways.
 */
export default function IssuePagesTable({
  scanId,
  issueKey,
  row,
  pages,
  backTo,
  origin = ISSUE_PAGES_VIEW,
}: {
  scanId: number;
  issueKey: string;
  row: IssueRow;
  pages: IssuePage[];
  /** Where links out of the table return to. */
  backTo: string;
  /** The view name those links carry in their trail. */
  origin?: string;
}) {
  const isInformational = row.review_lane === "informational";
  const [sort, setSort] = useState<PagesSort>(DEFAULT_PAGES_SORT);
  const [query, setQuery] = useState("");
  const linkHintId = useId();
  const needle = query.trim().toLowerCase();

  const visible = useMemo(
    () => sortPages(needle ? pages.filter((page) => matches(page, needle)) : pages, sort),
    [pages, needle, sort],
  );
  // A new search or sort starts the table over at page 1.
  const found = `${visible.length} of ${pages.length} page${pages.length === 1 ? "" : "s"} match.`;
  const paged = usePagedRows(visible, { resetKey: `${needle}|${sort.column}|${sort.direction}` });
  const offset = (paged.page - 1) * paged.pageSize;
  const sortProps = { sort, onSort: setSort };

  return (
    <>
      <PagedTable
        pagination={{ label: "Pages with this issue type", noun: "pages", ...paged }}
        top={(pager) => (
          <TableBar pager={pager}>
            <TableSearch label="Search pages" placeholder="Search by page title or URL" value={query} onChange={setQuery} />
          </TableBar>
        )}
      >
        {/* No visible "Sorted by Issue occurrences, highest first." line
            since 2026-11-27 (the developer removed it): the sorted column's
            header already shows the order ("high → low") and carries
            aria-sort. A change of order is still announced, and only a
            change (`ChangeMessage`; SC 4.1.3 Status Messages, Level AA). A search's match count still shows, because nothing else
            says how many rows a search left. */}
        <ChangeMessage text={`Sorted by ${describeSort(sort)}.`} />
        <ChangeMessage text={needle ? found : ""} />
        {needle && <TableStatus announce={false}>{found}</TableStatus>}
        {visible.length === 0 ? (
          <TableEmpty>
            {pages.length === 0
              ? "No pages have this issue type."
              : "No pages match that search."}
          </TableEmpty>
        ) : (
          <TableRegion label="Pages table">
            <span id={linkHintId} hidden>
              Opens the saved copy with this issue type marked.
            </span>
            <Table className="min-w-[44rem]" caption={`Pages with ${row.title}`}>
              <TableHead>
                <tr>
                  <ColumnHeader numeric className="w-10 whitespace-nowrap">
                    <span aria-hidden="true">#</span>
                    <span className="sr-only">Row number</span>
                  </ColumnHeader>
                  <SortHeader column="Page title" kind="text" {...sortProps}>
                    Page title
                  </SortHeader>
                  <SortHeader column="Page URL" kind="text" {...sortProps}>
                    Page URL
                  </SortHeader>
                  <SortHeader column="Occurrences" kind="number" {...sortProps}>
                    {COLUMN_LABEL.Occurrences}
                  </SortHeader>
                  {/* Sorted by a count, shown as words ("3 screenshots"): left. */}
                  <SortHeader column="Issue screenshots" kind="number" align="left" {...sortProps}>
                    {COLUMN_LABEL["Issue screenshots"]}
                  </SortHeader>
                  {!isInformational && (
                    <SortHeader column="Status" kind="number" align="left" {...sortProps}>
                      Status
                    </SortHeader>
                  )}
                  {/* Checked by a person: how far the auditor has got on each
                      page, so this table doubles as their list of what is
                      left. Its own column after Status, not folded into it:
                      a status is where a fix stands, this is whether a person
                      has looked, and one cell holding both would blur them.
                      "Checked" is the word the inspector's review uses
                      ("Checked by a person"), never "verified", so one thing
                      has one name (W3C COGA "Making Content Usable",
                      paraphrased: use the same words for the same thing,
                      https://www.w3.org/TR/coga-usable/; SC 3.2.4 Consistent
                      Identification, Level AA). Shown for every issue, For
                      information too, since any of them can be reviewed. Its
                      label wraps (wrap="words"), so the table still fits a
                      1280 px screen without clipping the column. */}
                  <SortHeader column="Checked by a person" kind="number" align="left" wrap="words" {...sortProps}>
                    Checked by a person
                  </SortHeader>
                </tr>
              </TableHead>
              <tbody>
                {paged.pageRows.map((page, rowIndex) => (
                  <IssuePageRow
                    key={page.page_id}
                    page={page}
                    index={offset + rowIndex}
                    scanId={scanId}
                    issueKey={issueKey}
                    origin={origin}
                    backTo={backTo}
                    isInformational={isInformational}
                    linkHintId={linkHintId}
                  />
                ))}
              </tbody>
            </Table>
          </TableRegion>
        )}
      </PagedTable>
    </>
  );
}

/**
 * One page the issue appears on. Memoized: a parent that re-renders for its
 * own reasons (the issue's evidence above, a query refetch) leaves the rows
 * of an unchanged page as they are.
 */
const IssuePageRow = memo(function IssuePageRow({
  page,
  index,
  scanId,
  issueKey,
  origin,
  backTo,
  isInformational,
  linkHintId,
}: {
  page: IssuePage;
  /** Position across pages: the row number, and the row stripe. */
  index: number;
  scanId: number;
  issueKey: string;
  origin: string;
  backTo: string;
  isInformational: boolean;
  /** The element that says what a page's link opens, once for the table. */
  linkHintId: string;
}) {
  const label = page.page_title?.trim() || page.page_url;
  const shots = page.screenshot_hashes.length;
  const screenshotsPath = withReturnTrail(
    `/scans/${scanId}/issues/${encodeURIComponent(issueKey)}/pages/${page.page_id}/screenshots`,
    origin,
    backTo,
  );
  return (
    <Row index={index}>
      {/* The page's title names the row, not its number: the number was the
          row header, so moving down the Status column Orca said "3 row
          header" and never which page it was (heard 2026-12-08). Technique
          H63, SC 1.3.1 Info and Relationships (Level A). */}
      <Cell numeric className="text-fg-muted">{index + 1}</Cell>
      <RowHeader className="min-w-[12rem] text-fg">
        {/* The title opens the inspector with this issue outlined on the page.
            At least 44 px tall, and laid out as the shared PageLink is (see
            its comment): a link alone in its cell is not in a sentence, so
            the SC 2.5.5 Target Size (Enhanced), Level AAA, inline exception
            does not cover it. The negative margin lets the target's padding
            use the cell's own, so rows are no taller than before.

            What the link opens is its description, not more words in its
            name: the name is now part of the row header, which a screen
            reader says with each row. `SortHeader` does the same, for the
            same reason. */}
        <Link
          to={issueInspectorPath({ scanId, pageId: page.page_id, issueKey, origin, backTo })}
          aria-describedby={linkHintId}
          className="-my-2.5 inline-flex min-h-target items-start gap-1 py-2.5 text-umich-blue underline underline-offset-2"
        >
          <ScanEye className="mt-0.5 h-5 w-5 shrink-0 text-fg-subtle" aria-hidden />
          <PageName title={page.page_title} url={page.page_url} />
        </Link>
      </RowHeader>
      <Cell className="min-w-[14rem] max-w-md break-all text-xs text-fg-muted">{page.page_url}</Cell>
      <Cell numeric>
        {page.occurrence_count}
      </Cell>
      <Cell className="whitespace-nowrap">
        {shots > 0 ? (
          <Link to={screenshotsPath} className="inline-flex min-h-target items-center text-umich-blue underline underline-offset-2">
            {shots} screenshot{shots === 1 ? "" : "s"}
            <span className="sr-only"> of this issue type on {label}</span>
          </Link>
        ) : (
          <span className="text-fg-muted">No screenshots</span>
        )}
      </Cell>
      {!isInformational && (
        <Cell>
          <div className="flex flex-wrap gap-1">
            {STATUS_OPTIONS.filter((s) => page.status_summary[s]).map((s, position) => {
              const isOpen = s === "new" || s === "reviewing" || s === "in_progress";
              return (
                <span
                  key={s}
                  className={
                    isOpen
                      ? "inline-block rounded-xs bg-sev-major-bg/15 px-1.5 py-0.5 text-2xs text-fg"
                      : // fg-muted, not fg-subtle: AAA contrast on a shaded row.
                        "inline-block rounded-xs bg-surface-muted px-1.5 py-0.5 text-2xs text-fg-muted"
                  }
                >
                  {/* Without it, "1 New" and "1 Reviewing" are read as "1 New1 Reviewing". */}
                  {position > 0 && <span className="sr-only">, </span>}
                  {page.status_summary[s]} {STATUS_LABEL[s]}
                </span>
              );
            })}
          </div>
        </Cell>
      )}
      {/* Wide enough that its chip takes two lines at most, as the Status
          chips do; the URL column already wraps, so it gives up the room. */}
      <Cell className="min-w-[8.5rem]">
        <CheckedChip checked={page.checked_count} total={page.occurrence_count} />
      </Cell>
    </Row>
  );
});

/**
 * A page's name in a link to it: its title, or "Untitled" and the end of
 * its address ("Untitled, /products/3") when it has none. Every page with no
 * title was a link called "Untitled", so a list of links, or the row headers,
 * could not tell them apart (heard 2026-12-08; the developer's choice,
 * 2026-12-09). SC 2.4.4 Link Purpose (In Context), Level A. Shared by the
 * issue type's pages and an image's or a document's pages
 * (AppearsOnPagesTable).
 */
export function PageName({ title, url }: { title: string | null | undefined; url: string }) {
  const named = title?.trim();
  if (named) return <span>{named}</span>;
  return (
    <span>
      <span className="font-normal">Untitled</span>, {addressEnd(url)}
    </span>
  );
}

/** The path and query of an address ("/products/3"), or all of it if it does not parse. */
function addressEnd(url: string): string {
  try {
    const { pathname, search } = new URL(url);
    return `${pathname}${search}`;
  } catch {
    return url;
  }
}
