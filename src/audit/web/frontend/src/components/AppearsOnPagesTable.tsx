import { type ReactNode, useMemo } from "react";
import { Link, useSearchParams } from "react-router";
import { ScanEye } from "lucide-react";
import { PagedTable, usePagedRows } from "./TablePagination";
import { PageName } from "./IssuePagesTable";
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
import { compareText, parseSortParam, sortParam, sortWords, type Sort, type SortKind } from "./table/sort";
import { ChangeMessage } from "./ui";
import { liveSearchParams } from "../lib/liveSearchParams";

/** One page a thing appears on: what the table needs of an image's or a document's page row. */
export interface AppearsOnPage {
  page_id: number;
  page_title: string | null;
  page_url: string;
}

/**
 * The last column's cells for the rows on screen, and a status to add to
 * the table's status line while they load (the document page asks the
 * server which of those pages hide their links). A hook, so it may fetch.
 */
export type LastColumn<P> = (shown: P[]) => { cell: (page: P) => ReactNode; status?: string };

/** The columns as the address names them (`?sort=title_asc`). */
const SORT_COLUMNS = ["title", "url"] as const;
type SortColumn = (typeof SORT_COLUMNS)[number];
type PagesSort = Sort<SortColumn>;
const SORT_KINDS: Record<SortColumn, SortKind> = { title: "text", url: "text" };
/** Each column's heading, which the status line repeats ("Sorted by Page URL"). */
const COLUMN_LABEL: Record<SortColumn, string> = { title: "Page title", url: "Page URL" };
const DEFAULT_SORT: PagesSort = { column: "url", direction: "asc" };

function comparePages(a: AppearsOnPage, b: AppearsOnPage, column: SortColumn): number {
  return column === "title"
    ? compareText(a.page_title ?? "", b.page_title ?? "")
    : compareText(a.page_url, b.page_url);
}

/** A stable sort: ties keep the server's order. */
function sortPages<P extends AppearsOnPage>(pages: P[], sort: PagesSort): P[] {
  const sign = sort.direction === "asc" ? 1 : -1;
  return pages
    .map((page, index) => ({ page, index }))
    .sort((a, b) => comparePages(a.page, b.page, sort.column) * sign || a.index - b.index)
    .map(({ page }) => page);
}

/**
 * Every page an image or a document appears on: row number, page title (a
 * link to the page inspector with the thing marked), page URL, and one last
 * column of the page's own (the image's alt text there; how the document is
 * linked there). Search, sort and paging work as they do on an issue type's
 * pages (components/IssuePagesTable).
 *
 * Why one component: the image page and the document page each had their
 * own copy of this table, the same but for the last column, the empty-table
 * sentence and the link's words (until 2026-12-04). One copy keeps the two
 * tables working the same way, as the reader expects of the same table
 * (WCAG 2.2 SC 3.2.4 Consistent Identification, Level AA; W3C COGA, "Making
 * Content Usable", https://www.w3.org/TR/coga-usable/, paraphrased: the
 * same thing works the same way everywhere). IssuePagesTable was considered
 * and not extended: its rows are issue occurrences, with status and counts,
 * not one thing's places.
 *
 * The search and the sort are in the address (`?q=…&sort=title_asc`), with
 * the names and helpers the Documents and Issues tables use, so a link,
 * reload, Back from the page inspector, or `axcess open` shows the table as
 * the reader left it (plan step 11, docs/internal/command-line-and-agents-
 * plan.md). The page number was there already (usePagedRows). Until
 * 2026-12-10 they lived in component state and every return started over.
 * Each screen draws this table once, so the plain names do not collide.
 *
 * The rows are no longer memoized: their last cell is a new element on every
 * render, so a memo would never skip one, and a page shows one page of rows.
 */
export default function AppearsOnPagesTable<P extends AppearsOnPage>({
  name,
  pages,
  total,
  paginationLabel,
  emptyText,
  lastColumnHeader,
  lastColumnWidth,
  useLastColumn,
  inspectorPath,
  linkNote,
}: {
  /** The image's or document's name, for the table's caption. */
  name: string;
  pages: P[];
  /** Every page it appears on; more than ``pages`` when the list was cut. */
  total: number;
  /** The pager's name for this list, as the card's heading says it. */
  paginationLabel: string;
  /** What to say when no scanned page shows it, and why. */
  emptyText: ReactNode;
  lastColumnHeader: string;
  /** The last column's minimum width, each page's own as it was. */
  lastColumnWidth: "min-w-[12rem]" | "min-w-[14rem]";
  /** Called on every render (a hook): the same function every time. */
  useLastColumn: LastColumn<P>;
  /** The page inspector for one page, with this thing marked. */
  inspectorPath: (pageId: number) => string;
  /** Screen-reader-only words after the page title: where the link goes. */
  linkNote: string;
}) {
  const [params, setParams] = useSearchParams();
  const rawSort = params.get("sort");
  const sort = useMemo(() => parseSortParam(rawSort, SORT_COLUMNS) ?? DEFAULT_SORT, [rawSort]);
  const query = params.get("q") ?? "";
  // Built from the live address (liveSearchParams), so a sort chosen while
  // a search keystroke is pending keeps both; replacing the history entry,
  // as every table's view does, so Back leaves the screen.
  const setParam = (key: string, value: string) => {
    setParams(
      () => {
        const next = liveSearchParams();
        if (value) next.set(key, value);
        else next.delete(key);
        return next;
      },
      { replace: true },
    );
  };
  const setSort = (next: PagesSort) => setParam("sort", sortParam(next));
  const setQuery = (next: string) => setParam("q", next);
  const needle = query.trim().toLowerCase();
  const visible = useMemo(
    () =>
      sortPages(
        needle
          ? pages.filter(
              (page) =>
                (page.page_title ?? "").toLowerCase().includes(needle) ||
                page.page_url.toLowerCase().includes(needle),
            )
          : pages,
        sort,
      ),
    [pages, needle, sort],
  );
  const paged = usePagedRows(visible, { resetKey: `${needle}|${sort.column}|${sort.direction}` });
  const offset = (paged.page - 1) * paged.pageSize;
  const last = useLastColumn(paged.pageRows);
  const sortProps = { sort, onSort: setSort };
  const cut = total > pages.length;

  if (pages.length === 0) {
    return <TableEmpty>{emptyText}</TableEmpty>;
  }
  const said =
    (cut ? `Showing the first ${pages.length.toLocaleString()} of ${total.toLocaleString()} pages. ` : "") +
    (needle ? `${visible.length} of ${pages.length} page${pages.length === 1 ? "" : "s"} match. ` : "") +
    `Sorted by ${COLUMN_LABEL[sort.column]}, ${sortWords(SORT_KINDS[sort.column], sort.direction)}.`;
  return (
    <PagedTable
      pagination={{ label: paginationLabel, noun: "pages", ...paged }}
      top={(pager) => (
        <TableBar pager={pager}>
          <TableSearch label="Search pages" placeholder="Search by page title or URL" value={query} onChange={setQuery} />
        </TableBar>
      )}
    >
      {/* The line says the order and the search's count; a screen reader
          hears those when they change. Not the last column's own status
          ("Checking which links are hidden…"): with it in the spoken text,
          its end changed the line, and opening a document said "Sorted by
          Page URL, A to Z." though nobody had sorted (heard 2026-12-09). SC
          4.1.3 Status Messages (Level AA) is about changes. */}
      <TableStatus announce={false}>
        {said}
        {last.status ? ` ${last.status}` : ""}
      </TableStatus>
      <ChangeMessage text={said} />
      {visible.length === 0 ? (
        <TableEmpty>No pages match that search.</TableEmpty>
      ) : (
        <TableRegion label="Pages table">
          <Table className="min-w-[44rem]" caption={`Pages ${name} appears on`}>
            <TableHead>
              <tr>
                <ColumnHeader numeric className="w-10 whitespace-nowrap">
                  <span aria-hidden="true">#</span>
                  <span className="sr-only">Row number</span>
                </ColumnHeader>
                <SortHeader column="title" kind="text" {...sortProps}>
                  Page title
                </SortHeader>
                <SortHeader column="url" kind="text" {...sortProps}>
                  Page URL
                </SortHeader>
                <ColumnHeader>{lastColumnHeader}</ColumnHeader>
              </tr>
            </TableHead>
            <tbody>
              {paged.pageRows.map((page, rowIndex) => {
                const index = offset + rowIndex;
                return (
                  <Row key={page.page_id} index={index} className="align-top">
                    {/* The row is named by its page, as on an issue type's
                        pages (IssuePagesTable). Its number was the row's
                        header, so moving down a column said "2 row header"
                        and moving along a row said "1" before every cell
                        (heard 2026-12-09; round 2's F28 there). SC 1.3.1 Info
                        and Relationships (Level A); technique H63. The two
                        cells look as they did. */}
                    <Cell className="text-right tabular-nums text-fg-muted">{index + 1}</Cell>
                    <RowHeader className="min-w-[12rem] text-fg">
                      {/* Laid out as the issue type's page title link is
                          (IssuePagesTable): 44 px tall, the negative margin
                          using the cell's own padding (SC 2.5.5 Target Size
                          (Enhanced), Level AAA). */}
                      <Link
                        to={inspectorPath(page.page_id)}
                        className="-my-2.5 inline-flex min-h-target items-start gap-1 py-2.5 text-umich-blue underline underline-offset-2"
                      >
                        <ScanEye className="mt-0.5 h-5 w-5 shrink-0 text-fg-subtle" aria-hidden />
                        <PageName title={page.page_title} url={page.page_url} />
                        <span className="sr-only">{linkNote}</span>
                      </Link>
                    </RowHeader>
                    <Cell className="min-w-[14rem] max-w-md break-all text-xs text-fg-muted">{page.page_url}</Cell>
                    <Cell className={`${lastColumnWidth} max-w-sm text-sm`}>{last.cell(page)}</Cell>
                  </Row>
                );
              })}
            </tbody>
          </Table>
        </TableRegion>
      )}
    </PagedTable>
  );
}
