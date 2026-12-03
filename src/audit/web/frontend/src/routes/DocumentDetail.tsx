import { memo, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useLocation, useParams } from "react-router";
import { ExternalLink, ScanEye } from "lucide-react";
import { ApiError, api } from "../api/client";
import type { DocumentPage, LinkedFileRow, PageHiddenLinks } from "../api/types";
import { HIDDEN_CAUSE_TERMS } from "../../../../rules/hidden_at_load.js";
import {
  DocumentPreview,
  Found,
  HOSTED_COLUMN,
  HowItAppears,
  PAGES_COLUMN,
  RESULT_COLUMN,
  ResultTag,
  SiteCell,
  checkedAsNote,
  documentPath,
} from "../components/DocumentParts";
import { FactTile } from "../components/IssueEvidence";
import ReportHeader from "../components/ReportHeader";
import { PagedTable, usePagedRows } from "../components/TablePagination";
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
} from "../components/table/Table";
import { compareText, sortWords, type Sort, type SortKind } from "../components/table/sort";
import { Card, EmptyState, ExternalLinkButton, LinkButton, StatusMessage } from "../components/ui";
import { useScanQuery } from "../hooks/useScanQuery";
import {
  LINKED_FILE_CHECK_NAME,
  LINKED_FILE_CHECK_WHY,
  LINKED_FILE_STATUS_HELP,
  LINKED_FILE_STATUS_NOTE,
  LINKED_FILE_TYPE_LABEL,
  OPENS_NEW_WINDOW,
} from "../lib/terms";

type SortColumn = "Page title" | "Page URL";
type PagesSort = Sort<SortColumn>;
const SORT_KINDS: Record<SortColumn, SortKind> = { "Page title": "text", "Page URL": "text" };
/** The server's order: by address, A to Z. */
const DEFAULT_SORT: PagesSort = { column: "Page URL", direction: "asc" };

/**
 * One document of a report (``/scans/:id/documents/:fileId``): its facts, a
 * link that opens the file, and every page of the report it appears on.
 *
 * The document's counterpart of an issue type's record (routes/IssueDetail
 * and components/IssueEvidence): the Documents table lists the files, a
 * file's name opens this page, and this page lists its pages, as Issues
 * lists issue types and an issue type's record lists its pages. The same
 * header, fact tiles (FactTile), card with a titled bar, and table parts,
 * search, sort and pager as the issue type's page table
 * (components/IssuePagesTable), so one kind of list looks and works the same
 * on both tabs (SC 3.2.4 Consistent Identification, Level AA). The developer
 * chose this on 2026-11-14 over rows that expand, a "Show more" list in the
 * cell and a side panel; why is on DocumentsRoute.
 *
 * "Open the file" is the header's action, top right, where the page
 * inspector keeps "Open live page": the one action that leaves the app, in
 * the same place on both. Its words name the file in screen-reader text and
 * say it opens a new tab (SC 2.4.9 Link Purpose (Link Only), Level AAA; SC
 * 3.2.5 Change on Request, Level AAA). No ``aria-label``: the visible words
 * plus hidden text are the name (WCAG technique C7; AGENTS.md rule 8).
 *
 * A PDF the scan could draw shows its first page beside the facts
 * (DocumentPreview), as the Images tab shows the image itself.
 *
 * The facts are the Documents row's, as tiles: the "Accessibility problems?"
 * value with its sentence ("Mostly sure" / "it has accessibility
 * problems"), type (with "Has a form to fill in" under it), where it is
 * hosted and how many pages; then what the checks found, as a table of the
 * checks (ChecksTable), in a card with a titled bar like the pages
 * table's.
 *
 * The pages table: one row per page, however many ways it reaches the file
 * (a link and a frame on one page are one row with two lines in "How it
 * appears"). The page title opens the page inspector with the file's links
 * marked, as an issue type's page title opens it with the issue marked. The
 * address has its own column, as on the issue type's pages, so it no longer
 * sits under each title. The link's own words are in "How it appears"; they
 * left the Documents table on 2026-11-13 and come back here, where there is
 * room. Searched, sorted and paged in the browser, as the issue type's page
 * table is: the server sends at most 2,000 pages, and says so when there
 * are more.
 */
export default function DocumentDetailRoute() {
  const { scanId, fileId } = useParams<{ scanId: string; fileId: string }>();
  const id = Number(scanId);
  const file = Number(fileId);
  const location = useLocation();
  const here = `${location.pathname}${location.search}`;

  const scanQuery = useScanQuery(id);
  const documentQuery = useQuery({
    queryKey: ["scan-document", id, file],
    queryFn: () => api.getScanDocument(id, file),
    enabled: Number.isFinite(id) && Number.isFinite(file),
    retry: false,
  });

  const error = scanQuery.error ?? documentQuery.error;
  if (error) {
    if (error instanceof ApiError && error.status === 404) {
      return (
        <EmptyState
          level={1}
          title="Document not found"
          message="This document is not part of this report. The link may be out of date."
          action={
            <LinkButton to={`/scans/${id}/documents`} variant="primary">
              Go to Documents
            </LinkButton>
          }
        />
      );
    }
    return (
      <Card className="p-4 text-sm text-sev-critical" role="alert">
        This document could not load. Nothing in the saved report has changed. Reload the page to
        try again.
      </Card>
    );
  }
  if (!scanQuery.data || !documentQuery.data) {
    return (
      <StatusMessage className="text-sm text-fg-muted">
        Loading this document…
      </StatusMessage>
    );
  }

  const scan = scanQuery.data;
  const { file: row, pages } = documentQuery.data;
  // Only an http(s) address is ever stored; checked again here so a stored
  // value can never become a script link.
  const openable = /^https?:\/\//i.test(row.url);

  return (
    <>
      <ReportHeader
        scanId={scan.id}
        canCompare={scan.has_other_reports}
        title={
          <span className="[overflow-wrap:anywhere]" data-scanned-content>
            {row.name}
          </span>
        }
        actions={
          openable && (
            <ExternalLinkButton href={row.url} variant="secondary">
              <ExternalLink className="h-4 w-4" aria-hidden />
              Open the file
              <span className="sr-only">
                {" "}
                {row.name} ({OPENS_NEW_WINDOW})
              </span>
            </ExternalLinkButton>
          )
        }
      />

      {/* The facts, then the first page when the scan drew one
          (DocumentPreview): on its right on a wide screen, under it on a
          narrow one. The same order on screen and in the page code, so a
          screen reader and the keyboard meet the facts first (SC 2.4.3
          Focus Order, Level A), and nothing scrolls sideways at 320px (SC
          1.4.10 Reflow, Level AA). */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start">
        <dl className="grid flex-1 grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <FactTile
            label={RESULT_COLUMN}
            value={<ResultTag status={row.status} />}
            note={LINKED_FILE_STATUS_NOTE[row.status]}
          />
          <FactTile
            label="Type"
            value={LINKED_FILE_TYPE_LABEL[row.file_type]}
            note={row.is_form ? "Has a form to fill in" : undefined}
          />
          <FactTile label={HOSTED_COLUMN} value={<SiteCell url={row.url} offSite={row.off_site} />} />
          <FactTile label={PAGES_COLUMN} value={row.referring_page_count.toLocaleString()} />
        </dl>
        <DocumentPreview scanId={scan.id} row={row} />
      </div>

      <Card className="mt-8">
        <div className="flex flex-wrap items-baseline justify-between gap-3 rounded-t-[7px] border-b border-border bg-surface-muted px-4 py-3">
          <h2 className="text-base font-semibold">What Axcess found</h2>
        </div>
        <ChecksTable row={row} scanId={scan.id} />
      </Card>

      <Card className="mt-8">
        <div className="flex flex-wrap items-baseline justify-between gap-3 rounded-t-[7px] border-b border-border bg-surface-muted px-4 py-3">
          <h2 className="text-base font-semibold">
            {PAGES_COLUMN}
            <span className="ml-2 text-sm font-normal text-fg-muted">
              {row.referring_page_count.toLocaleString()} page{row.referring_page_count === 1 ? "" : "s"}
            </span>
          </h2>
        </div>
        <DocumentPagesTable
          scanId={scan.id}
          fileId={row.file_id}
          name={row.name}
          pages={pages}
          total={row.referring_page_count}
          backTo={here}
        />
      </Card>
    </>
  );
}

/**
 * What Axcess found, as a table of the machine checks that ran on this file:
 * what each looks at, its result, and why it matters. The checks are the
 * row's ``checks_run``: for a Word or PowerPoint file the server's list for
 * its type (seven for a Word file, six for a PowerPoint file;
 * office_check.checks_for), for a PDF the checks it was given (the five
 * every PDF gets, and those of the seven structure checks that applied;
 * pdf_check.py). So the table shows the checks that apply to this file and
 * no others (the developer's request, 2026-11-17). A check that did not
 * apply is left out rather than shown as "No problem found": a PDF with no
 * form fields was not checked for field names, and saying it had no problem
 * there would claim a check that never ran (plain-language rule 5, keep
 * text accurate to the code); the rejected option, a "Did not apply" row
 * for each, would add rows of nothing to every file. Every check that ran
 * is listed, the ones with no problem too, so a reader sees what was looked
 * at, not only what failed, and a Not sure file shows that its checks
 * passed and what a person must still check (said over the table). The
 * developer chose this on 2026-11-14 over a bullet list of sentences: the
 * table's own cell keeps a short name per problem (Found, DocumentParts.tsx)
 * and the reasons live here, where there is room.
 *
 * Row header the check (technique H63), so the result is heard with the
 * check it belongs to. The result is in words, never colour alone (SC 1.4.1
 * Use of Color, Level A): "Problem found" in bold for a check that proves a
 * barrier; "Possible problem" for a Word or PowerPoint check that does not
 * prove one on its own and never makes the file Mostly sure (table header
 * rows, headings, heading levels, link text, the document title;
 * office_check.COUNTED, the developer's two tiers of 2026-11-20), so the two are
 * told apart by their words, not their weight; "No problem found" muted.
 * Never "Passed": a machine check cannot prove a file is accessible
 * (AGENTS.md, Interface language rule 4). A file Axcess could not check has
 * no table, only why. The same table parts as every table here, so it looks
 * and reads the same.
 */
function ChecksTable({ row, scanId }: { row: LinkedFileRow; scanId: number }) {
  if (row.status === "could_not_check") {
    return (
      <div className="max-w-prose px-4 py-3 text-sm leading-6">
        <Found row={row} />
      </div>
    );
  }
  const possible = row.possible_problems ?? [];
  const checkedAs = checkedAsNote(row);
  return (
    <>
      {/* A copy: the same bytes as an earlier file in the list, at another
          address. Axcess did not read it again; the checks below are that
          file's, so the line says so and links to it (the link's words are
          the place it goes, the file's name; plain-language rule 8). */}
      {row.same_as && (
        <p className="max-w-prose px-4 pt-3 text-sm leading-6">
          Same file as{" "}
          <Link
            to={documentPath(scanId, row.same_as.file_id)}
            className="font-semibold text-umich-blue underline underline-offset-2"
          >
            <span data-scanned-content>{row.same_as.name}</span>
          </Link>
          , at another address. The results below are that file&rsquo;s.
        </p>
      )}
      {/* A Google file has no original: the checks below read the Word or
          PowerPoint file Google exports, and the reader needs that to know
          what the results are about and what to fix. */}
      {checkedAs && <p className="max-w-prose px-4 py-3 text-sm leading-6">{checkedAs}.</p>}
      {row.status === "not_sure" && (
        <p className="max-w-prose px-4 py-3 text-sm leading-6">{LINKED_FILE_STATUS_HELP.not_sure}</p>
      )}
      <TableRegion label="Checks table">
        <Table caption={`Machine checks on ${row.name}`}>
          <TableHead>
            <tr>
              <ColumnHeader>Check</ColumnHeader>
              <ColumnHeader>Result</ColumnHeader>
              <ColumnHeader>Why it matters</ColumnHeader>
            </tr>
          </TableHead>
          <tbody>
            {(row.checks_run ?? []).map((check, index) => (
              <Row key={check} index={index} className="align-top">
                <RowHeader className="min-w-[10rem] align-top">{LINKED_FILE_CHECK_NAME[check]}</RowHeader>
                <Cell className="whitespace-nowrap align-top">
                  {row.failed_checks.includes(check) ? (
                    <span className="font-semibold text-fg">Problem found</span>
                  ) : possible.includes(check) ? (
                    <span className="text-fg">Possible problem</span>
                  ) : (
                    <span className="text-fg-muted">No problem found</span>
                  )}
                </Cell>
                <Cell className="min-w-[16rem] align-top text-sm">{LINKED_FILE_CHECK_WHY[check]}</Cell>
              </Row>
            ))}
          </tbody>
        </Table>
      </TableRegion>
    </>
  );
}

function comparePages(a: DocumentPage, b: DocumentPage, column: SortColumn): number {
  return column === "Page title"
    ? compareText(a.page_title ?? "", b.page_title ?? "")
    : compareText(a.page_url, b.page_url);
}

/** A stable sort: ties keep the server's order. */
function sortPages(pages: DocumentPage[], sort: PagesSort): DocumentPage[] {
  const sign = sort.direction === "asc" ? 1 : -1;
  return pages
    .map((page, index) => ({ page, index }))
    .sort((a, b) => comparePages(a.page, b.page, sort.column) * sign || a.index - b.index)
    .map(({ page }) => page);
}

/**
 * Every page the document appears on: the issue type's page table
 * (components/IssuePagesTable) with this list's own columns. Search, sort
 * and paging work as they do there.
 */
function DocumentPagesTable({
  scanId,
  fileId,
  name,
  pages,
  total,
  backTo,
}: {
  scanId: number;
  fileId: number;
  name: string;
  pages: DocumentPage[];
  /** Every page the file appears on; more than ``pages`` when the list was cut. */
  total: number;
  backTo: string;
}) {
  const [sort, setSort] = useState<PagesSort>(DEFAULT_SORT);
  const [query, setQuery] = useState("");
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
  // Which of the shown pages hide their links to the file (see
  // HiddenLinksChip). Only the rows on screen are asked about: the server
  // draws each saved copy to find out, so it is asked as the reader pages.
  // An answer never changes, so it is never fetched again.
  const shownIds = paged.pageRows.map((page) => page.page_id);
  const hiddenQuery = useQuery({
    queryKey: ["document-hidden-links", scanId, fileId, shownIds.join(",")],
    queryFn: () => api.getDocumentHiddenLinks(scanId, fileId, shownIds),
    enabled: shownIds.length > 0,
    staleTime: Infinity,
    retry: false,
  });
  const hiddenByPage = useMemo(
    () => new Map((hiddenQuery.data?.pages ?? []).map((row) => [row.page_id, row])),
    [hiddenQuery.data],
  );
  const sortProps = { sort, onSort: setSort };
  const cut = total > pages.length;

  if (pages.length === 0) {
    return (
      <TableEmpty>
        No scanned page links to this document. The scan reached it another way, such as the site
        map.
      </TableEmpty>
    );
  }
  return (
    <PagedTable
      pagination={{ label: PAGES_COLUMN, noun: "pages", ...paged }}
      top={(pager) => (
        <TableBar pager={pager}>
          <TableSearch label="Search pages" placeholder="Search by page title or URL" value={query} onChange={setQuery} />
        </TableBar>
      )}
    >
      <TableStatus>
        {cut ? `Showing the first ${pages.length.toLocaleString()} of ${total.toLocaleString()} pages. ` : ""}
        {needle ? `${visible.length} of ${pages.length} page${pages.length === 1 ? "" : "s"} match. ` : ""}
        Sorted by {sort.column}, {sortWords(SORT_KINDS[sort.column], sort.direction)}.
        {hiddenQuery.isFetching ? " Checking which links are hidden…" : ""}
      </TableStatus>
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
                <SortHeader column="Page title" kind="text" {...sortProps}>
                  Page title
                </SortHeader>
                <SortHeader column="Page URL" kind="text" {...sortProps}>
                  Page URL
                </SortHeader>
                <ColumnHeader>How it appears</ColumnHeader>
              </tr>
            </TableHead>
            <tbody>
              {paged.pageRows.map((page, rowIndex) => (
                <DocumentPageRow
                  key={page.page_id}
                  page={page}
                  hidden={hiddenByPage.get(page.page_id)}
                  index={offset + rowIndex}
                  scanId={scanId}
                  fileId={fileId}
                  name={name}
                  backTo={backTo}
                />
              ))}
            </tbody>
          </Table>
        </TableRegion>
      )}
    </PagedTable>
  );
}

/** The page inspector for one page, with the links to this file marked. */
function documentInspectorPath(scanId: number, pageId: number, fileId: number, name: string, backTo: string): string {
  const params = new URLSearchParams();
  params.set("file", String(fileId));
  params.set("origin", name);
  params.set("back", backTo);
  return `/scans/${scanId}/pages/${pageId}/inspect?${params.toString()}`;
}

/** One page the document appears on. */
const DocumentPageRow = memo(function DocumentPageRow({
  page,
  hidden,
  index,
  scanId,
  fileId,
  name,
  backTo,
}: {
  page: DocumentPage;
  /** How many of its links to the file the page's saved copy hides, once checked. */
  hidden: PageHiddenLinks | undefined;
  index: number;
  scanId: number;
  fileId: number;
  name: string;
  backTo: string;
}) {
  return (
    <Row index={index} className="align-top">
      <RowHeader className="text-right font-normal tabular-nums text-fg-muted">{index + 1}</RowHeader>
      <Cell className="min-w-[12rem] font-semibold text-fg">
        {/* Laid out as the issue type's page title link is (IssuePagesTable):
            44 px tall, the negative margin using the cell's own padding. */}
        <Link
          to={documentInspectorPath(scanId, page.page_id, fileId, name, backTo)}
          className="-my-2.5 inline-flex min-h-target items-start gap-1 py-2.5 text-umich-blue underline underline-offset-2"
        >
          <ScanEye className="mt-0.5 h-5 w-5 shrink-0 text-fg-subtle" aria-hidden />
          <span>{page.page_title?.trim() || <span className="font-normal">Untitled</span>}</span>
          <span className="sr-only">, opens the saved copy with the link to {name} marked</span>
        </Link>
      </Cell>
      <Cell className="min-w-[14rem] max-w-md break-all text-xs text-fg-muted">{page.page_url}</Cell>
      <Cell className="min-w-[14rem] max-w-sm text-sm">
        <HowItAppears ways={page.ways} />
        {hidden && <HiddenLinksChip hidden={hidden} />}
      </Cell>
    </Row>
  );
});

/**
 * Says in the "How it appears" cell when the page hides its links to the
 * file, in two sentences: how many are hidden and why (the technical causes
 * in brackets), then what that means for screen readers.
 * - "All 6 links are hidden when the page loads (display: none, visibility:
 *   hidden, overflow: hidden). Screen readers skip them too."
 * - "3 of 6 links are hidden when the page loads (overflow: hidden).
 *   Screen readers can still read 2 of them."
 * - "The link is hidden when the page loads (display: none). Screen readers
 *   skip it too."
 * The inspector says the same for the link it is on, in the same orange
 * (HIDDEN_NOTE_CLASS): both judge "hidden" by one rule, the file
 * ``audit/rules/hidden_at_load.js`` that the server runs for this table and
 * the inspector runs on its saved copy (the developer's decision,
 * 2026-12-01).
 *
 * Every way a link can be hidden counts, not only ``display: none``: the
 * question this answers is why a reader cannot see the link. The first
 * version counted only ``display: none``, and said "3 of 6" on a page where
 * all 6 were out of sight (3 in a closed accordion, 3 in a closed mega menu
 * hidden with ``visibility: hidden``). The second sentence keeps apart what
 * the count mixes: ``display: none``, ``visibility: hidden`` and a closed
 * section hide a link from screen readers too, while clipping, an
 * off-screen place, ``opacity: 0`` or a tiny size hide it only on screen,
 * and a screen reader (and the keyboard) still reach it.
 *
 * The words. Ten wordings were weighed for the case "3 of 6" (the
 * developer's request, 2026-12-01, after "3 of 6 hidden (display: none)",
 * which had no noun and no verb):
 *   1. 3 of 6 hidden (display: none)
 *   2. 3 of 6 links hidden (display: none)
 *   3. 3 of 6 links are hidden (display: none)
 *   4. 3 of 6 links are hidden when the page loads (display: none)
 *   5. Hidden when the page loads: 3 of 6 links (display: none)
 *   6. 3 of 6 links do not show when the page loads (display: none)
 *   7. 3 of 6 links start out hidden (display: none)
 *   8. Not on screen: 3 of 6 links (display: none)
 *   9. 3 of 6 links are hidden, for example in a closed menu (display: none)
 *  10. 3 of 6 links are hidden until someone opens them (display: none)
 * Chosen: 4. It is a whole sentence with the count first, so it is read in
 * one pass (docs/plain-language.md, rules 1 and 2: main point first, short
 * sentences). "When the page loads" keeps the limit: the check reads the
 * page as it was when it loaded, so a link can still show after a click
 * (rule 12: never drop a limit to make text shorter). "Hidden" is the word
 * the inspector uses for the same thing (W3C COGA, "Making Content
 * Usable", https://www.w3.org/TR/coga-usable/, paraphrased: the same word
 * for the same thing), and the technical term stays in brackets for
 * developers (rule 6). Rejected: 1 to 3 drop that limit, and 1 and 2 are
 * not sentences; 5 and 8 put the label before the fact; 6 is a negative;
 * 7 is an idiom (rule 5); 9 and 10 claim why the link is hidden, which the
 * check does not know (Interface language rule 5: keep text accurate).
 *
 * The server works it out from the saved copy and its saved CSS, at the
 * scan's window size, by the inspector's rule (audit.linked_files
 * .hidden_links), and starts as soon as the report opens, so the answers
 * are usually ready before this table is. Nothing is shown for a page it
 * could not check (no saved copy or CSS, a login-protected report, a link
 * that appears only after a click), and nothing while it checks; the
 * table's status line says "Checking which links are hidden…" meanwhile
 * (SC 4.1.3 Status Messages, Level AA). So no label means "not hidden"
 * only once that line is gone, or "not checked".
 *
 * Looks like: the orange severity chip (``sev-chip--major``), the developer's
 * choice of an existing label, after the tradeoff was raised: orange is the
 * "major" severity colour, so it can read as an accessibility problem,
 * while a link hidden with display: none is hidden from everyone, screen
 * readers included, and is not one by itself. The words carry the meaning,
 * so colour is not the only cue (SC 1.4.1 Use of Color, Level A). In
 * sentence case (``normal-case``), not the chip's capitals: it is a
 * sentence, the plain-language rules ask for sentence case everywhere
 * (rule 11), and capitals are harder to read in a long phrase. Its own
 * line under the ways, not beside one of them: the check counts the page's
 * links, and cannot tell which line of "How it appears" each hidden one is.
 */
function HiddenLinksChip({ hidden }: { hidden: PageHiddenLinks }) {
  const words = hiddenLinksWords(hidden);
  if (!words) return null;
  return (
    <span className="mt-1.5 block">
      <span className="sev-chip sev-chip--major normal-case tracking-normal">{words}</span>
    </span>
  );
}

/** The sentences HiddenLinksChip shows; null when no link is hidden or the page was not checked. */
function hiddenLinksWords({ links, hidden, screen_reader, causes }: PageHiddenLinks): string | null {
  if (hidden === null || hidden === 0) return null;
  const terms = causes.map((cause) => HIDDEN_CAUSE_TERMS[cause]).join(", ");
  const when = `hidden when the page loads${terms ? ` (${terms})` : ""}.`;
  const count =
    hidden < links
      ? `${hidden} of ${links} links are ${when}`
      : links === 1
        ? `The link is ${when}`
        : `All ${links} links are ${when}`;
  const readable = screen_reader ?? 0;
  const them = hidden === 1 ? "it" : "them";
  const reader =
    readable === 0
      ? `Screen readers skip ${them} too.`
      : readable >= hidden
        ? `Screen readers can still read ${them}.`
        : `Screen readers can still read ${readable} of them.`;
  return `${count} ${reader}`;
}
