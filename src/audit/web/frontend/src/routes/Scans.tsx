import { Link, useLocation, useNavigate, useSearchParams } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, Play, PlusCircle, RotateCw, Trash2 } from "lucide-react";
import { memo, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useBriefMessage } from "../hooks/useBriefMessage";
import { api } from "../api/client";
import {
  protectedQueryKey,
  useProtectedIdentityContext,
} from "../hooks/useProtectedIdentityContext";
import {
  Button,
  Card,
  EmptyState,
  LinkButton,
  PageHeader,
  ScanStatusBadge,
  ScanTag,
  buttonClasses,
  relativeTime, StatusMessage, ChangeMessage } from "../components/ui";
import { withoutUserinfo } from "../components/ReportCrumb";
import { cn } from "../lib/cn";
import { RULE_CHECK_HELP } from "../lib/labels";
import { isReport, ruleChecksText } from "../lib/terms";
import { liveSearchParams } from "../lib/liveSearchParams";
import { exactTime } from "../lib/serverTime";
import { useRememberedParams } from "../hooks/useRememberedParams";
import { PagedTable, usePagedRows } from "../components/TablePagination";
import type { ProtectedScanStatus, ProtectedScanSummary, ScanSummary, SiteGroup } from "../api/types";
import { confirmDestructive } from "../hooks/usePreferences";
import BreakableUrl from "../components/BreakableUrl";
import RunningScanNotice from "../components/RunningScanNotice";
import ScanAgainLink, { SCAN_AGAIN_LINK_CLASS } from "../components/ScanAgainLink";
import ContinueScanButton, { CONTINUE_SCAN_CLASS } from "../components/ContinueScanButton";
import LinkMenu, { LINK_MENU_TRIGGER_CLASS } from "../components/LinkMenu";
import {
  Cell,
  ColumnHeader,
  PINNED,
  Row,
  RowHeader,
  SortHeader,
  Table,
  TableHead,
  TableRegion,
  TableSearch,
  TableBar,
} from "../components/table/Table";
import { parseSortParam, sortParam, sortWords, type Sort, type SortKind } from "../components/table/sort";

/** A sign-in scan's progress, in the same words as the public scan badges. */
const PROTECTED_STATUS_LABEL: Record<ProtectedScanStatus, string> = {
  awaiting_authentication: "Waiting for sign-in",
  authentication_required: "Sign-in needed",
  running: "Scanning",
  completed: "Complete",
  failed: "Failed",
  interrupted: "Stopped",
};

/**
 * Reports list, one row per site. A site is a normalized seed scope, the
 * same key "compare to previous report" uses, and the server does the
 * grouping so the two can never disagree.
 *
 * A row shows one scan: the site's most recent report, any scan that ended
 * with pages saved, however it ended. A stopped scan is not set aside: one
 * stopped after 100 pages covers more of the site than one that completed
 * at a 10-page limit (the developer's decision, 2026-11-14). Its status
 * ("Stopped") and its report's pages found and visited say how far it got.
 * A running scan, and one that saved no page, are listed with every other
 * scan when the site is expanded.
 *
 * Expanding a site lists all of its scans, each a link to its report, with
 * the per-report actions (Compare with, Delete) the flat list used to carry.
 *
 * Why the table looks the way it does (keep these when you change it):
 *
 * - One header row. The table used to have a second row, "Most recent
 *   completed scan", over six of its columns. The W3C WAI Tables Tutorial
 *   (https://www.w3.org/WAI/tutorials/tables/) calls that a table with
 *   multi-level headers, which needs `scope="colgroup"` or `headers` and
 *   `id` on every cell (WCAG technique H43); a table with one header row
 *   needs only `scope="col"` (technique H63). Screen readers support the
 *   simple form best, and it is the one sighted readers scan fastest. The
 *   group existed only because one column (Scans) was not about the latest
 *   scan. Scans now sits under the site's name, so every column is about the
 *   same scan, and the caption says so once, in words.
 * - The caption (technique H39, the table's accessible name) says where a
 *   site row's numbers come from. A sentence over the table said it too,
 *   and was removed after user testing (2026-10-28): testers read it as
 *   noise, and "2 scans" under each site name already shows that a row is
 *   one scan of several. A visible caption was not the
 *   answer either: it scrolls sideways with the table and was cut off at
 *   320 pixels (WCAG 2.2 SC 1.4.10 Reflow, Level AA).
 * - No visible "Sorted by" line. The sorted header already shows the order
 *   in words (the chip), and `aria-sort` gives it to a screen reader, as in
 *   the WAI-ARIA Authoring Practices sortable table
 *   (https://www.w3.org/WAI/ARIA/apg/patterns/table/examples/sortable-table/).
 *   A change of `aria-sort` is not announced reliably, so the new order is
 *   still said in a live region that is visually hidden. WCAG 2.2 SC 4.1.3
 *   Status Messages (Level AA): "In content implemented using markup
 *   languages, status messages can be programmatically determined through
 *   role or properties such that they can be presented to the user by
 *   assistive technologies without receiving focus." It asks for status
 *   messages to be announced, not shown. Other tables keep the visible
 *   line because it carries more there (filters, "Back to recommended
 *   order"); here it only repeated the chip.
 * - The search count sits beside the search box, visibly and in its own
 *   live region, shown only while there is a search: the result of an
 *   action next to the action (W3C COGA, "Making Content Usable",
 *   https://www.w3.org/TR/coga-usable/: one idea per chunk, and help people
 *   see what just happened).
 * - Rows expand with a disclosure button (`aria-expanded`, `aria-controls`)
 *   in the row header, which adds one row per scan under it, not a
 *   `treegrid` and not columns that open and close. Hidden columns change a
 *   table's shape under a screen reader, and `treegrid` needs grid keyboard
 *   handling that screen readers support unevenly. See Adrian Roselli,
 *   "Table with Expando Rows"
 *   (https://adrianroselli.com/2019/09/table-with-expando-rows.html).
 * - A site's scans are rows of this table, under its own column headers,
 *   not a second table nested in one wide cell. The nested table had its
 *   own header row and columns that did not line up with the ones above
 *   it, so testers (2026-10-28) could not read a scan's Pages under the
 *   site's Pages; they asked for the columns aligned and the second header
 *   row gone. Shared headers give both: each scan cell is announced with
 *   the column header above it (technique H63; SC 1.3.1 Info and
 *   Relationships, Level A), with no headers to repeat. That is why the
 *   date column is "Scanned", not "Completed": it now heads a stopped or
 *   running scan too. The scan rows still look like the separate box they
 *   were (`scanCardCell`): framed, raised on the open site's shade and
 *   indented under the site's name, so they read as belonging to it.
 * - Thin lines between columns (Table's `ruled`), asked for in the same
 *   test, so a number can be followed up to its header across a site and
 *   its scans. Every table has them since 2026-11-02 (Table).
 * - A scan's status shows only when it is not Complete ("Stopped",
 *   "Failed", "Scanning"), beside its report number. A Status column that
 *   read "Complete" on nearly every row was noise to testers; the
 *   exception is what needs the eye (W3C COGA, "Making Content Usable":
 *   only what helps the task).
 * - Columns: the site that names the row, when its latest report
 *   finished, its Issue types, Issue occurrences and Pages, the Rule
 *   check it ran, then Actions. Issue types counts the rows of that
 *   report's Issues table; Issue occurrences counts every place a problem
 *   appears. They are the words and the order the Issues page summary
 *   uses (ReportSummary), so the list and the report name the same
 *   numbers the same way (SC 3.2.4 Consistent Identification, Level AA).
 *   Both count what the Issues table shows when it opens, with "plus N
 *   hidden" under the number (ShownCount, 2026-11-10).
 *   The developer set this order and these words on 2026-10-30: what was
 *   found, then how much of the site it came from. History: these columns
 *   were "Issues" (the rows) and "Occurrences" (the places) until
 *   2026-10-26, then "Issues" (the places) and "Kinds of issues" (the
 *   rows), with Pages first and the places leading. On 2026-10-28 user
 *   testing with Siteimprove users, who know Siteimprove's "issues" and
 *   "occurrences", led the developer to bring back "Occurrences" for the
 *   places and keep "Kinds of issues" for the rows; on 2026-10-30 they
 *   became "Issue occurrences" and "Issue types". See
 *   docs/plain-language.md, "Why "occurrence" and "issue type"".
 * - Rule check says which rule checks tested pages in that scan: "axe",
 *   "Alfa", "axe and Alfa" or "None". Testers who use Siteimprove asked
 *   (2026-10-28) whether a report came from axe or from Siteimprove, so
 *   the header's hint names who makes each tool (RULE_CHECK_HELP). It
 *   counts what ran, not what was chosen: a check that never reached a
 *   page is not listed. Just before Actions, after the numbers it
 *   qualifies; the Issues table names the check for each issue type.
 * - The Issue types and Issue occurrences counts are plain numbers, in the
 *   site row as in its scan rows. The Occurrences count was a link into
 *   the report, "476 occurrences", until the developer removed it
 *   (2026-10-30): it opened the same report as "Open latest scan" in the
 *   same row, two controls for one job (W3C COGA, "Making Content Usable",
 *   https://www.w3.org/TR/coga-usable/: one way to do one thing,
 *   paraphrased); its word repeated the column header in every cell; and
 *   it made the site row's numbers look unlike its scan rows' (SC 3.2.4
 *   Consistent Identification, Level AA). The header names the number.
 * - "Images with text" and "Page states opened by clicking" were columns
 *   here and were removed (Oct 2026): the first counted every image with
 *   text, fine alt text or not, and read like a second count of problems;
 *   the second measured how far the scan reached, where a 0 cannot say
 *   whether clicking was off or there was nothing to click. Both are about
 *   how the scan ran, not how the site is doing, and the report itself
 *   still shows them (Issues page summary, ReportSummary). Fewer columns
 *   also means less sideways scrolling on a narrow screen (W3C COGA,
 *   "Making Content Usable", https://www.w3.org/TR/coga-usable/: only what
 *   helps the task).
 * - A site's scan rows fill the same Issue types and Issue occurrences columns,
 *   so a site's past scans can be compared by the same numbers. They are
 *   fetched when the scans are shown (one request per
 *   report, `/api/scans/{id}/issue-counts`), not with the site
 *   list, because counting builds the issue list and the site list is
 *   fetched every few seconds while a scan runs. A scan that saved no page
 *   (or is still running) says "Not counted": there is nothing to count yet.
 * - Column order: Actions stays last, the usual place for a row's
 *   actions: the row is read (by eye or, cell by cell, by a screen reader)
 *   as "this site, as of then, with these results", and only then offers
 *   what to do with it. Opening the report was considered as the second
 *   column; that split the site from its date and numbers. The Site
 *   column is sticky, so the row keeps its name when a narrow screen
 *   scrolls the table sideways to Actions.
 * - Actions shows both of a site's actions as links, side by side: "Open
 *   latest scan", then "Scan again". Both are always visible and one click
 *   away, laid out side by side as the scan rows' actions are, so the
 *   site rows and scan rows share one pattern (W3C COGA: the same
 *   pattern for the same kind of thing). Stacking them was built and set
 *   aside for this.
 * - Side by side costs width. The dropped columns once left room for two
 *   links, but the Rule check column and the longer word "Occurrences"
 *   took it back: at 1280 pixels with the sidebar open the table scrolls
 *   sideways (the developer measured about 113 pixels), which the
 *   developer accepted (2026-10-28). Sideways scrolling is allowed here:
 *   SC 1.4.10 Reflow (Level AA) excepts content that needs
 *   two-dimensional layout, and its Understanding document names data
 *   tables as such content (paraphrased). The Site column is sticky, so a
 *   row keeps its name while the table scrolls.
 * - Comparing starts from a scan row: each report row of an open
 *   site has "Compare with", beside "Delete" (ScanRow).
 *   The developer chose this place (2026-10-29), so any report can be
 *   compared with any other of its site in one step, without opening a
 *   report first; a "Compare reports" link on the site row was built the
 *   day before and dropped. "Compare with" opens a short list of the
 *   site's other reports, "Report #20" and so on; each opens
 *   Compare reports for the pair, side by side (routes/CompareReports.tsx):
 *   the newer report in the address, so in the first panel, and the older
 *   as `compare_to`, in the second. Always that order, so the same pair has
 *   one address whichever row it was chosen from, and it is the order What
 *   changed requires too (the baseline must be the earlier report,
 *   src/audit/web/comparison.py). It is a
 *   button that shows links, not a select that goes somewhere when a value
 *   is chosen (SC 3.2.2 On Input, Level A); LinkMenu says how it opens and
 *   closes. It shows only on a report with at least one other report of
 *   the site: a disabled control would be one that does nothing. A site's
 *   reports are its public scans that saved pages (sites.py), the ones the
 *   comparison accepts.
 *   A row "Actions" dropdown holding the two links was built first and
 *   removed (Oct 2026): it put opening a report, this screen's main task,
 *   one click further away and hid "Scan again" until opened (W3C COGA:
 *   make the main task easy to find); its button, "Actions", named no verb
 *   or object (docs/plain-language.md rule 8); and it closed on scroll,
 *   which caught screen-magnifier users who pan by scrolling. "Compare
 *   with" is a dropdown again, but it holds one task and names it, the
 *   main links stay outside it, and it never closes on scroll. Leaving
 *   "Scan again" to the Issues page alone was also tried; the request was
 *   to rescan from this list, and the same link with the same name on both
 *   screens is consistent (SC 3.2.4). The "Actions" column header is a
 *   label, not a control.
 * - Both are links, styled as links, because they go to a page; a button
 *   acts on this one. Quiet links rather than an outlined button in every
 *   row, which outweighed the numbers. Each accessible name starts with
 *   its visible words (WCAG 2.2 SC 2.5.3 Label in Name, Level A: "the name
 *   contains the text that is presented visually"), then screen-reader-only
 *   text that names the site (technique C7), not an `aria-label`, so the
 *   words are real text (AGENTS.md, Interface language rule 8).
 * - A site with no report (no scan that completed or saved a page) has
 *   nothing to open, so it shows only
 *   "Scan again", from its latest scan.
 * - "Continue scan" takes the place of "Scan again" when that scan is not
 *   finished: Axcess closed mid-scan and the pages it had still to visit
 *   are waiting (the developer's decision, 2026-11-20). Its status reads
 *   "Not finished", not "Stopped": a scan a person stopped is over, and
 *   keeps "Scan again". Before, "Scan again" quietly continued such a
 *   report; see ContinueScanButton for why that became its own action. A
 *   new report of the site is still on New scan.
 */
type SortKey = "site" | "completed" | "pages" | "issues" | "kinds" | "checks";

const SORT_COLUMNS = ["site", "completed", "kinds", "issues", "pages", "checks"] as const satisfies readonly SortKey[];
const DEFAULT_SORT: Sort<SortKey> = { column: "completed", direction: "desc" };

const SORT_KINDS: Record<SortKey, SortKind> = {
  site: "text",
  pages: "number",
  issues: "number",
  kinds: "number",
  checks: "text",
  completed: "date",
};

/**
 * Each column's width, the wider of its width with every site closed and with
 * one open (measured on the developer's data, 2026-11-16). Without it every
 * column took its share of the table's spare width by what its cells held
 * (the table's columns size automatically), so opening a site moved every
 * column line by up to 15px. With a width on each column but Site, the spare
 * width goes to Site and the others stay put. A width is a preference, not a
 * minimum: on a narrow window the columns still shrink toward their longest
 * word, as they did, so nothing scrolls sideways sooner than before (SC 1.4.10
 * Reflow, Level AA). Two columns also have a minimum, the width each had
 * with a site open: Site 241px (15.0625rem, from 768px wide; see
 * SizerRows for why not on a phone; a closed row's long address
 * wraps, an open site's "Report #N" and badge do not) and Issue types 109px
 * (6.8125rem; "Not counted" does not wrap), so they do not jump when a site
 * opens in a window too narrow for the widths above (the developer's
 * request, 2026-11-16). Rejected: a fixed table layout, which cuts words off
 * where a narrow window gives a column less than its longest word.
 */
const COLUMN_WIDTHS: Partial<Record<SortKey, string>> = {
  completed: "w-[10.5rem]",
  kinds: "w-[9.25rem] min-w-[6.8125rem]",
  issues: "w-[12rem]",
  pages: "w-[7.5rem]",
  checks: "w-[8.5rem]",
};

const SORT_LABELS: Record<SortKey, string> = {
  site: "Site",
  pages: "Pages",
  // The key stays "issues" for saved `?sort=issues_desc` links; the column
  // it sorts counts occurrences (see "Columns" above).
  issues: "Issue occurrences",
  kinds: "Issue types",
  checks: "Rule check",
  completed: "Scanned",
};

const TOTAL_COLUMNS = 7;

/**
 * `https://a.example/docs/` reads as `a.example/docs`; other schemes stay
 * visible. Any `user:password@` is dropped, as everywhere an address shows.
 */
export function siteLabel(siteUrl: string): string {
  return withoutUserinfo(siteUrl).replace(/^https:\/\//, "").replace(/\/$/, "");
}

/** The sortable value; null sorts last in either direction. */
function sortValue(site: SiteGroup, key: SortKey): number | string | null {
  const completed = site.most_recent_report;
  switch (key) {
    case "site":
      return siteLabel(site.site_url).toLowerCase();
    case "pages":
      return completed ? completed.page_count : null;
    case "issues":
      return site.most_recent_report_shown_occurrence_count ?? site.most_recent_report_occurrence_count;
    case "kinds":
      return site.most_recent_report_shown_issue_count ?? site.most_recent_report_issue_count;
    case "checks":
      return completed?.rule_checks ? ruleChecksText(completed.rule_checks).toLowerCase() : null;
    case "completed":
      // Report ids increase with creation, so they order runs without a
      // start time too.
      return completed ? completed.id : null;
  }
}

/** A site matches when its address, or any of its scans' start address,
 *  contains the query. Case-insensitive; `query` is already lower case. */
function matchesSearch(site: SiteGroup, query: string): boolean {
  if (site.site_url.toLowerCase().includes(query)) return true;
  return site.scans.some((scan) => scan.seed_url.toLowerCase().includes(query));
}

function sortSites(sites: SiteGroup[], { column, direction }: Sort<SortKey>): SiteGroup[] {
  return [...sites].sort((a, b) => {
    const left = sortValue(a, column);
    const right = sortValue(b, column);
    if (left === null || right === null) {
      if (left === right) return b.most_recent.id - a.most_recent.id;
      return left === null ? 1 : -1;
    }
    const diff = left < right ? -1 : left > right ? 1 : 0;
    if (diff !== 0) return direction === "asc" ? diff : -diff;
    return b.most_recent.id - a.most_recent.id;
  });
}

// One empty list, so the memoized views below do not recompute while loading.
const NO_SITES: SiteGroup[] = [];

/** The view parameters Reports keeps for the tab (see ScansRoute). */
const REMEMBERED_VIEW = ["open", "sort"] as const;

/** How often Reports refreshes while a scan is running. */
const RUNNING_REFRESH_MS = 5_000;

/** After AppShell's "Reports page loaded" (said 250 ms after the page opens). */
const SAID_AFTER_PAGE_MS = 1_000;

export default function ScansRoute() {
  // The view lives in the URL, not in component state: the order
  // (`?sort=`), the search (`?q=`), the sites opened (`?open=`, one per
  // site) and the page (`?page=`, usePagedRows). Going to a report and
  // pressing Back used to bring the table back sorted by date, unsearched
  // and with every site closed, so the reader had to find their place
  // again: a cost that falls hardest on keyboard and screen reader users,
  // who find it by moving through the rows (W3C COGA, "Making Content
  // Usable", https://www.w3.org/TR/coga-usable/: do not make people redo
  // steps). Every change replaces the history entry rather than adding
  // one, so Back leaves the page instead of undoing a sort or a click; and
  // a copied link opens the same view. The Issues table keeps its view the
  // same way.
  //
  // The sites opened and the order are also remembered for the tab, so
  // coming back by the navigation's "Reports", which carries no view,
  // finds them as they were (useRememberedParams says why). Not the search:
  // arriving at Reports from the navigation, the reader expects every site,
  // and a remembered search would hide some without being asked. Not the
  // page either: which sites are on it depends on the search.
  useRememberedParams("axcess-reports-view", REMEMBERED_VIEW);
  const [params, setParams] = useSearchParams();
  const rawSort = params.get("sort");
  const sort = useMemo(() => parseSortParam(rawSort, SORT_COLUMNS) ?? DEFAULT_SORT, [rawSort]);
  const search = params.get("q") ?? "";
  const openKey = params.getAll("open").join("\n");
  const expanded = useMemo<ReadonlySet<string>>(() => new Set(openKey ? openKey.split("\n") : []), [openKey]);
  // Against the live query string, as on Issues: the search publishes on a
  // debounce, so a snapshot taken at render could drop a pending keystroke
  // or a site just opened (liveSearchParams says why `previous` cannot).
  const updateParams = useCallback(
    (change: (next: URLSearchParams) => void) =>
      setParams(
        () => {
          const next = liveSearchParams();
          change(next);
          return next;
        },
        { replace: true },
      ),
    [setParams],
  );
  const setSort = (next: Sort<SortKey>) =>
    updateParams((p) => {
      if (next.column === DEFAULT_SORT.column && next.direction === DEFAULT_SORT.direction) p.delete("sort");
      else p.set("sort", sortParam(next));
    });
  const setSearch = (next: string) =>
    updateParams((p) => {
      if (next) p.set("q", next);
      else p.delete("q");
    });
  // Under the "scans" prefix so every existing invalidation of the scan
  // list (create, cancel, delete) refreshes the grouped view as well.
  const { data: sites = NO_SITES, isLoading, isError } = useQuery({
    queryKey: ["scans", "sites"],
    queryFn: api.listSites,
    // While a scan runs, refresh so the list and the Last scanned card move on
    // by themselves when it finishes; the desktop app gets no focus event to
    // refetch on. Nothing running, nothing polled.
    refetchInterval: (query) =>
      query.state.data?.some((site) => site.scans.some((scan) => scan.status === "running"))
        ? RUNNING_REFRESH_MS
        : false,
  });
  const protectedIdentity = useProtectedIdentityContext();
  const protectedReports = useQuery({
    queryKey: protectedQueryKey("reports", protectedIdentity.fingerprint),
    queryFn: api.listProtectedScans,
    enabled: protectedIdentity.isReady,
    staleTime: 0,
    gcTime: 0,
    refetchOnMount: "always",
    refetchOnWindowFocus: "always",
    // A 403/404 simply means this browser is not in a protected deployment;
    // public report browsing remains fully usable and does not surface a
    // misleading error card.
    retry: false,
  });
  const protectedList = protectedReports.data?.reports;
  const protectedShown = protectedIdentity.isReady && !protectedReports.isFetching;
  // The same array until the data changes, so the pager does not re-measure
  // its table on every render.
  const protectedScans = useMemo(
    () => (protectedShown ? protectedList ?? [] : []),
    [protectedShown, protectedList],
  );

  const query = search.trim().toLowerCase();
  // Filtered and sorted only when the sites, the search or the sort change,
  // not on every render (expanding a site, a refetch that changed nothing).
  const matchingSites = useMemo(
    () => (query ? sites.filter((site) => matchesSearch(site, query)) : sites),
    [sites, query],
  );
  const sortedSites = useMemo(() => sortSites(matchingSites, sort), [matchingSites, sort]);

  // A new search or sort starts the table over at page 1.
  const sitePages = usePagedRows(sortedSites, { resetKey: `${query}|${sort.column}|${sort.direction}` });
  const protectedPages = usePagedRows(protectedScans, { param: "protectedPage" });

  // After a report is deleted, say so, and put focus on its site's row. The
  // button that was pressed is gone with its row, so focus fell to the top of
  // the page, and nothing was said: Orca read only "Reports, document web"
  // (heard 2026-12-08). A reader who cannot see the row go had to search for
  // it to find out. The site's row is the closest thing still there; when its
  // last report went, the page itself. Focus moves before the list is drawn
  // again: a button that goes while it has focus is still described, as
  // "invalid grayed". It is set again afterwards, because the site's row may
  // have moved. Then the message: moving focus cuts off what is being said.
  // SC 2.4.3 Focus Order (Level A); SC 4.1.3 Status Messages (Level AA).
  const queryClient = useQueryClient();
  const [deletedNote, sayDeleted] = useBriefMessage();
  // A report deleted from its own page ("Delete report" at the end of
  // Issues) opens Reports, and this line says which one went, on screen and
  // to a screen reader. Nothing did: the report was simply not in the list,
  // which a reader learns only by looking for it (heard 2026-12-08; the
  // developer's choice, 2026-12-09). It is said after "Reports page loaded"
  // (AppShell), and stays on screen, since the reader did not see the row
  // go. The address's state is cleared once it is shown, so a reload does
  // not say it again. SC 4.1.3 Status Messages (Level AA).
  const location = useLocation();
  const navigate = useNavigate();
  const deletedElsewhere = (location.state as { deletedReport?: number } | null)?.deletedReport;
  const [elsewhereNote, setElsewhereNote] = useState("");
  useEffect(() => {
    if (deletedElsewhere === undefined) return;
    const timer = window.setTimeout(() => {
      setElsewhereNote(`Report #${deletedElsewhere} deleted.`);
      navigate({ pathname: location.pathname, search: location.search }, { replace: true, state: null });
    }, SAID_AFTER_PAGE_MS);
    return () => window.clearTimeout(timer);
  }, [deletedElsewhere, location.pathname, location.search, navigate]);
  // Why a report was not deleted, above the table. It was beside the button,
  // in the last column, where the table's edge cut it off ("The rep"; the
  // developer asked for this place, 2026-12-08). It names the report, since it
  // is no longer in its row, and comes into view when a long table has
  // scrolled it away. Focus stays on the button, to try again.
  const [deleteError, setDeleteError] = useState<{ scanId: number; message: string } | null>(null);
  const deleteErrorRef = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    if (deleteError) deleteErrorRef.current?.scrollIntoView({ block: "nearest" });
  }, [deleteError]);
  const reportDeleted = useCallback(
    async (scanId: number, siteUrl: string, wasLast: boolean) => {
      const focusSite = () => {
        const toggles = document.querySelectorAll<HTMLElement>("[data-site-toggle]");
        const row = [...toggles].find((toggle) => toggle.dataset.siteToggle === siteUrl);
        ((!wasLast && row) || document.getElementById("main"))?.focus();
      };
      focusSite();
      await queryClient.invalidateQueries({ queryKey: ["scans", "sites"] });
      window.requestAnimationFrame(() => {
        focusSite();
        window.requestAnimationFrame(() => sayDeleted(`Report #${scanId} deleted.`));
      });
    },
    [queryClient, sayDeleted],
  );
  // Stable, so a site row that did not change skips re-rendering.
  const toggleSite = useCallback(
    (siteUrl: string) =>
      updateParams((p) => {
        const open = p.getAll("open");
        p.delete("open");
        const next = open.includes(siteUrl) ? open.filter((url) => url !== siteUrl) : [...open, siteUrl];
        for (const url of next) p.append("open", url);
      }),
    [updateParams],
  );
  const sortProps = { sort, onSort: setSort };

  return (
    <>
      {/* No header "New scan" action, the topbar carries the single
          global CTA. The empty state below keeps its contextual one. */}
      {/* The heading alone. "11 sites · 27 scans" under it and a "Last
          scanned" card with "Open latest scan" above the table were removed
          at the developer's request (2026-10-30): the table's first row is
          the latest site, its "Open latest scan" is in the row, and the
          pager says how many sites there are, so both repeated what the
          table already shows (W3C COGA, "Making Content Usable": only what
          helps the task; no two controls for one job). A scan that is
          running still gets its banner here, the one thing the table does
          not show. No help paragraph above the table either: as the
          table's description a screen reader read all of it on every
          entry. */}
      <PageHeader title="Reports" />
      {/* Always here, so a report's deletion is a change to its text. */}
      <StatusMessage className="sr-only">{deletedNote}</StatusMessage>
      {/* Takes no room while it has nothing to say, which is nearly always. Its
          empty line and margin left 37px more between the title and the table
          (the developer, 2026-12-17). Still in the page, so its first words
          are a change that is said (StatusMessage; SC 4.1.3 Status Messages,
          Level AA). */}
      <StatusMessage className="mb-4 text-sm text-fg has-[>:empty]:sr-only">{elsewhereNote}</StatusMessage>

      {!isLoading && !isError && <RunningScanNotice sites={sites} />}

      {isError ? (
        <p role="alert" className="mb-4 text-sm text-sev-critical">
          Could not load reports. Refresh the page to try again.
        </p>
      ) : isLoading ? (
        <StatusMessage>Loading reports…</StatusMessage>
      ) : sites.length === 0 && protectedScans.length === 0 ? (
        <EmptyState
          title="No reports yet"
          message="Start a scan to check a website. Axcess makes a report when the scan finishes."
          action={
            <LinkButton to="/scans/new" variant="primary">
              <PlusCircle className="h-4 w-4" aria-hidden /> Start a new scan
            </LinkButton>
          }
        />
      ) : (
        <Card>
          {/* One small search, in the table's own bar: it filters the rows
              below by site address. The ⌘K palette still finds anything
              anywhere; this is for narrowing a long list in place. */}
          <PagedTable
            pagination={{ label: "Public reports", noun: "sites", ...sitePages }}
            top={(pager) => (
              <TableBar pager={pager}>
                <TableSearch label="Search sites" id="site-search" value={search} onChange={setSearch} />
                {/* Always mounted, so the count is announced when it changes;
                    empty, and so invisible, while there is no search. */}
                <StatusMessage className="text-xs text-fg-muted">
                  {query &&
                    `${matchingSites.length} of ${sites.length} ${sites.length === 1 ? "site matches" : "sites match"} “${search.trim()}”.`}
                </StatusMessage>
              </TableBar>
            )}
          >
            {/* The order, for screen readers only: the sorted header's chip
                shows it (SC 4.1.3, see the comment on this route). */}
            <ChangeMessage
              text={`Sorted by ${SORT_LABELS[sort.column]}, ${sortWords(SORT_KINDS[sort.column], sort.direction)}.`}
            />
            {deleteError && (
              <p ref={deleteErrorRef} role="alert" className="scroll-mt-24 px-4 py-2 text-sm text-sev-critical">
                Report #{deleteError.scanId} was not deleted. Try again. Details: {deleteError.message}
              </p>
            )}
            <TableRegion label="Public reports table">
              <Table
                ruled
                className="min-w-[48rem]"
                caption="Public reports by site. A site’s row shows its most recent report. Open a site to list each of its scans under it."
              >
                <TableHead>
                  {/* One header row (H63): see the comment on this route. */}
                  <tr>
                    {/* "Site" starts where the site's name does, not where its
                        row's button does: the name follows the expand arrow,
                        a target-wide box (min-w-target, which Settings >
                        Target size can raise) and a 4px gap (gap-1), inside
                        the cell's 16px (SiteRows). The heading names the
                        words under it, so it lines up with them (the
                        developer's request, 2026-11-16; the rows are
                        unchanged). */}
                    <SortHeader
                      column="site"
                      kind="text"
                      wrap="words"
                      data-pinned
                      className={cn(
                        PINNED,
                        "z-[2] bg-surface-muted md:min-w-[15.0625rem] pl-[calc(1rem+var(--target,44px)+0.25rem)]",
                      )}
                      {...sortProps}
                    >
                      {SORT_LABELS.site}
                    </SortHeader>
                    {/* The columns after Site, in the order the cells are drawn
                        (SiteRows, ScanRow): SORT_COLUMNS without "site". */}
                    {SORT_COLUMNS.filter((column) => column !== "site").map((column) => (
                      <SortHeader
                        key={column}
                        column={column}
                        kind={SORT_KINDS[column]}
                        wrap="words"
                        className={COLUMN_WIDTHS[column]}
                        hint={column === "checks" ? RULE_CHECK_HELP : undefined}
                        {...sortProps}
                      >
                        {SORT_LABELS[column]}
                      </SortHeader>
                    ))}
                    {/* w-px: the column is only as wide as its widest row of
                        links or buttons (whitespace-nowrap keeps each row on
                        one line), so a site's links get the same space on
                        both sides (SiteRows). It was 22rem, which left wide,
                        uneven space around them (the developer's request,
                        2026-11-20: smaller, equal space each side). Any
                        extra width in a wide window goes to the other
                        columns instead. */}
                    <ColumnHeader className="w-px whitespace-nowrap px-3 py-1.5">
                      {/* The height of a sort button, words in its middle like theirs,
                          so its label lines up with them. */}
                      <span className="inline-flex min-h-target items-center px-1">Actions</span>
                    </ColumnHeader>
                  </tr>
                </TableHead>
                <tbody>
                  {sortedSites.length === 0 && (
                    <tr className="border-t border-border">
                      <td colSpan={TOTAL_COLUMNS} className="p-6 text-center text-fg-muted">
                        {query ? `No sites match “${search.trim()}”.` : "No public reports yet."}
                      </td>
                    </tr>
                  )}
                  {sitePages.pageRows.map((site, index) => {
                    const position = (sitePages.page - 1) * sitePages.pageSize + index;
                    return (
                      <SiteRows
                        key={site.site_url}
                        site={site}
                        index={position}
                        rowId={`site-row-${position}`}
                        expanded={expanded.has(site.site_url)}
                        onToggle={toggleSite}
                        onDeleted={reportDeleted}
                        onDeleteError={setDeleteError}
                      />
                    );
                  })}
                </tbody>
                <SizerRows sites={sortedSites} />
              </Table>
            </TableRegion>
          </PagedTable>
        </Card>
      )}

      {/* The first check only, or a repeat that hides the sign-in scans below
          until it has an answer. The check repeats every 15 seconds. Where
          there is no sign-in there is nothing to hide, and the sentence came
          and went, spoken and flashing, four times a minute, whatever the
          reader was doing (heard with Orca, 2026-12-08). A repeat is shown
          but not spoken. SC 4.1.3 Status Messages (Level AA) is about news;
          W3C COGA, "Making Content Usable"
          (https://www.w3.org/TR/coga-usable/, paraphrased): avoid
          interruptions. The privacy rule is unchanged: the list is still
          drawn only once the check has passed (isReady). */}
      {(protectedIdentity.isFirstCheck ||
        (protectedIdentity.isChecking && protectedIdentity.fingerprint !== null)) && (
        <p
          className="mt-4 text-sm text-fg-muted"
          aria-live={protectedIdentity.isFirstCheck ? "polite" : undefined}
        >
          Checking access to sign-in scans…
        </p>
      )}

      {protectedIdentity.isReady && (
        <section className="mt-6" aria-labelledby="protected-reports-heading">
          <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
            <div>
              <h2 id="protected-reports-heading" className="section-title">
                Sign-in scans
              </h2>
              <p className="mt-1 text-sm text-fg-muted">
                This list shows only the reports you are allowed to see. It does not show site addresses or detailed evidence.
              </p>
            </div>
            <LinkButton to="/scans/new?mode=login" variant="secondary">
              <PlusCircle className="h-4 w-4" aria-hidden /> New sign-in scan
            </LinkButton>
          </div>
          {protectedReports.isFetching ? (
            <p className="text-sm text-fg-muted" aria-live="polite">
              Loading your sign-in scans…
            </p>
          ) : protectedScans.length === 0 ? (
            <Card className="p-5 text-sm text-fg-muted">
              No sign-in scans yet. Before you start one, the site owner must approve which
              pages you scan. You also need a test account with only the access the scan
              needs (least privilege).
            </Card>
          ) : (
            <Card>
              <PagedTable pagination={{ label: "Sign-in scans", noun: "sign-in scans", ...protectedPages }}>
                <TableRegion label="Sign-in scans table">
                  <Table className="min-w-[58rem]" caption="Your sign-in scans, most recently updated first">
                    <TableHead>
                      <tr>
                        <ColumnHeader>Report</ColumnHeader>
                        <ColumnHeader>Status</ColumnHeader>
                        <ColumnHeader>Environment and data classification</ColumnHeader>
                        <ColumnHeader numeric>Pages</ColumnHeader>
                        <ColumnHeader numeric>Issue occurrences</ColumnHeader>
                        <ColumnHeader>Updated</ColumnHeader>
                        <ColumnHeader>Open</ColumnHeader>
                      </tr>
                    </TableHead>
                    <tbody>
                      {protectedPages.pageRows.map((report, index) => (
                        <ProtectedReportRow
                          key={report.scan_id}
                          report={report}
                          index={(protectedPages.page - 1) * protectedPages.pageSize + index}
                        />
                      ))}
                    </tbody>
                  </Table>
                </TableRegion>
              </PagedTable>
            </Card>
          )}
        </section>
      )}
    </>
  );
}

/**
 * One site's summary row, plus a row per scan when expanded. The scan rows
 * sit under the table's own column headers (see "A site's scans are rows of
 * this table" in the comment on this route). Memoized: expanding one site
 * re-renders that site's rows, not every row on the page.
 */
const SiteRows = memo(function SiteRows({ site, index, rowId, expanded, onToggle, onDeleted, onDeleteError }: {
  site: SiteGroup;
  /** Position across pages, for the row stripe. */
  index: number;
  rowId: string;
  expanded: boolean;
  onToggle: (siteUrl: string) => void;
  onDeleted: (scanId: number, siteUrl: string, wasLast: boolean) => Promise<void>;
  onDeleteError: (error: { scanId: number; message: string } | null) => void;
}) {
  const label = siteLabel(site.site_url);
  const completed = site.most_recent_report;
  const scanRowId = (scan: ScanSummary) => `${rowId}-scan-${scan.id}`;
  // Newest first, as the scan rows are: what "Compare with" offers. Every
  // report, however its scan ended (isReport).
  const reportScans = site.scans.filter(isReport);
  return (
    <>
      {/* An open site takes one shade whatever its place, so its scan
          rows' box stands out from it on every row (OPEN_SITE_SHADE). */}
      <Row index={index} className={cn(expanded && OPEN_SITE_SHADE)}>
        <RowHeader id={rowId} sticky className={SITE_ROW_HEADER}>
          {/* The site's name toggles its scans too, not only the chevron:
              the whole block is one button. Its name starts with what it
              does and then reads the visible text, so a voice-control user
              can say what they see (SC 2.5.3). The address is whole in the
              hidden sentence, and the shown one is hidden from screen
              readers: it has places to break (<wbr>) after each dot and
              slash, and Chromium puts a space at each one in a button's
              name, so Orca read "http:/ / 127. 0. 0. 1:8795" at the start of
              every row (heard 2026-12-08; SC 4.1.2 Name, Role, Value, Level
              A). The count is not in the hidden sentence: the line under the
              address gives it, and it was heard twice in every row. */}
          {/* eslint-disable-next-line react/forbid-elements -- Keep: the whole row header is the disclosure button (site name and chevron) */}
          <button
            type="button"
            data-site-toggle={site.site_url}
            aria-expanded={expanded}
            aria-controls={expanded ? site.scans.map(scanRowId).join(" ") : undefined}
            onClick={() => onToggle(site.site_url)}
            className="group flex w-full items-start gap-1 rounded-xs text-left hover:bg-surface-muted focus-visible:outline-none focus-visible:shadow-focus"
          >
            <span className="inline-flex min-h-target min-w-target shrink-0 items-center justify-center text-fg-muted group-hover:text-fg">
              <ChevronRight
                className={cn("h-4 w-4 transition-transform motion-reduce:transition-none", expanded && "rotate-90")}
                aria-hidden
              />
            </span>
            <span className="min-w-0 py-2">
              <span className="sr-only">
                {`${expanded ? "Hide" : "Show"} scans for ${label}, `}
              </span>
              <SiteNameLines site={site} label={label} />
            </span>
          </button>
        </RowHeader>
        {completed ? (
          <>
            <Cell
              className="whitespace-nowrap text-fg"
              title={exactTime(completed.finished_at ?? completed.started_at)}
            >
              {relativeTime(completed.finished_at ?? completed.started_at)}
            </Cell>
            <Cell numeric className="text-fg">
              <ShownCount
                shown={site.most_recent_report_shown_issue_count}
                total={site.most_recent_report_issue_count ?? 0}
              />
            </Cell>
            <Cell numeric className="text-fg">
              <ShownCount
                shown={site.most_recent_report_shown_occurrence_count}
                total={site.most_recent_report_occurrence_count ?? 0}
              />
            </Cell>
            <Cell numeric className="text-fg">
              {completed.page_count.toLocaleString()}
            </Cell>
            <RuleChecksCell scan={completed} />
            {/* px-3, not the cell's 16px, and the links spread to the
                cell's edges (justify-between), not centred: with each
                link's own 4px (px-1), "Open latest scan" starts 16px in,
                where the "Actions" heading's words do (its px-3 and px-1),
                and "Scan again" (or "Continue scan", also px-1) ends 16px
                from the column's right edge, so
                the space is the same on both sides (the developer's
                request, 2026-11-20). The column fits its widest row (the
                header's w-px), which is not always this one: an open
                site's "Compare with" and Delete can be wider in some fonts
                and text sizes. Left-aligning the pair was tried first and
                left the extra width on the right only; spreading puts it
                between the two links instead, so the edges stay even.
                gap-2 is the least space between them. */}
            <Cell className="whitespace-nowrap px-3">
              {/* Both actions shown side by side, as in the scan rows: see
                  "Actions" in the comment above. */}
              <div className="flex items-center justify-between gap-2">
                <Link to={`/scans/${completed.id}`} className={OPEN_LATEST_CLASS}>
                  Open latest scan
                  <span className="sr-only"> of {label}, the most recent report</span>
                </Link>
                {completed.can_continue ? (
                  <ContinueScanButton
                    scanId={completed.id}
                    site={label}
                    signInNeeded={completed.start_address_sign_in}
                  />
                ) : (
                  <ScanAgainLink scanId={completed.id} site={label} look="link" />
                )}
              </div>
            </Cell>
          </>
        ) : (
          <>
            <Cell colSpan={5} className="text-fg-muted">
              No report yet. Expand the site to open its other scans.
            </Cell>
            <Cell className="whitespace-nowrap">
              {site.most_recent.can_continue ? (
                <ContinueScanButton
                  scanId={site.most_recent.id}
                  site={label}
                  signInNeeded={site.most_recent.start_address_sign_in}
                />
              ) : (
                <ScanAgainLink scanId={site.most_recent.id} site={label} look="link" />
              )}
            </Cell>
          </>
        )}
      </Row>
      {expanded &&
        site.scans.map((scan, position) => (
          <ScanRow
            key={scan.id}
            id={scanRowId(scan)}
            scan={scan}
            reportScans={reportScans}
            first={position === 0}
            last={position === site.scans.length - 1}
            onDeleted={() => onDeleted(scan.id, site.site_url, site.scan_count === 1)}
            onDeleteError={onDeleteError}
          />
        ))}
    </>
  );
});

/** A site row's header cell (SiteRows), shared with its sizing row. */
const SITE_ROW_HEADER = "min-w-52 max-w-xs py-1 font-normal";
/** A site row's "Open latest scan" link (SiteRows), shared with its sizing row. */
const OPEN_LATEST_CLASS = "report-link inline-flex min-h-target items-center px-1 font-semibold";

/**
 * A site's name and how many scans it has, in its row header (SiteRows)
 * and in its sizing row (SizerRows), so the two are always the same width.
 * The shown address is hidden from screen readers: the row's button says it
 * whole in its hidden sentence (see SiteRows for why).
 */
function SiteNameLines({ site, label }: { site: SiteGroup; label: string }) {
  return (
    <>
      <span
        aria-hidden
        className="block break-words font-semibold text-fg underline-offset-2 group-hover:underline"
        title={withoutUserinfo(site.site_url)}
      >
        <BreakableUrl text={label} />
      </span>
      {/* All the site's scans, here rather than in a column: every
          column is about the latest report (one header row). */}
      <span className="block text-xs text-fg-muted">
        {`${site.scan_count.toLocaleString()} ${site.scan_count === 1 ? "scan" : "scans"}`}
      </span>
    </>
  );
}

/**
 * The shade an open site and its scan rows share. In light it is the stripe's
 * own colour. In dark it is darker than the card, so the box of scans stands
 * out on it (see --c-surface-well in styles.css).
 */
const OPEN_SITE_SHADE = "bg-surface-well";

/**
 * One cell's share of the box drawn around a site's scan rows, so the rows
 * keep the look of the separate, framed list they were (see "A site's scans
 * are rows of this table" in the comment on this route) while their cells
 * stay in the table's columns.
 *
 * A box cannot wrap table rows, so each cell paints its piece in a
 * `::before` layer behind its content: white (in dark, lighter
 * than the shade round it, because there a thing that stands up is lighter;
 * once it was darker than the shade and read as a hole), with the
 * frame's edge on the sides it touches, rounded at the box's four corners, and inset from the
 * table's edges so the open site's shade shows round it: 60px on the left,
 * so the box starts under the site's name like a nested list; 16px on the
 * right and at the foot; 8px at the top. The left inset was 16px, the same
 * as the right, until user testing (2026-10-29) asked for the box to sit
 * further in, so it reads as the site's own (W3C COGA, "Making Content
 * Usable": group related content). Only the box moves: its cells stay in
 * the table's columns, so the numbers still line up under the site's. A line on the right of each piece is
 * the column line inside the box (Table's `ruled` draws it outside); a line
 * on top of each later row parts one scan from the next. The first and last
 * rows take the inset in extra padding, so their content stays centred in
 * the white part.
 *
 * The cell becomes a stacking context (`isolate`, or the sticky header's own
 * `z-index`) so the layer's `-z-10` puts it over the cell's background and
 * under its content.
 */
/** A scan row's "Report #N" cell (ScanRow), shared with its sizing row. */
const SCAN_ROW_HEADER = "whitespace-nowrap py-1 pl-[4.75rem] text-xs font-normal tabular-nums text-fg-muted";
/**
 * A scan row's actions ("Compare with", Delete), shared with its sizing row.
 *
 * Left-aligned, in a cell with 7px on the left (SCAN_ACTIONS_CELL), so the
 * words "Compare with" start 16px into the column (7px cell + the button's
 * 1px border + 8px padding), where "Open latest scan" starts on the site
 * row above (12px cell + 4px link padding) and the "Actions" heading's
 * words do (the developer's request, 2026-11-20). Centred was rejected: the
 * words moved with the column's width, so they lined up in no font. The
 * developer chose lining up the words over lining up the buttons' hover
 * fill, which now starts 7px from the column line.
 */
const SCAN_ACTIONS = "flex items-center";
const SCAN_ACTIONS_CELL = "pl-[0.4375rem]";
/**
 * Delete's padding: 8px each side, not the shared button's 20px, so the
 * row is narrower and "Compare with" can start where "Open latest scan"
 * does (the developer's request, 2026-11-20; it was 14px from 2026-11-16).
 * The button is still 44px tall and wider than 44px (SC 2.5.5 Target Size
 * (Enhanced), Level AAA).
 */
const DELETE_PADDING = "px-2";

function scanCardCell({ first, last, edge }: { first: boolean; last: boolean; edge?: "start" | "end" }): string {
  return cn(
    "before:absolute before:-z-10 before:border-border before:bg-surface before:content-[''] dark:before:bg-surface-muted",
    edge === "start" ? "before:left-[3.75rem] before:border-l" : "before:left-0",
    edge === "end" ? "before:right-4" : "before:right-0",
    "before:border-r",
    first ? "before:top-2 pt-[1.375rem]" : "before:top-0",
    "before:border-t",
    last ? "before:bottom-4 before:border-b before:shadow-sm pb-[1.875rem]" : "before:bottom-0",
    first && edge === "start" && "before:rounded-tl-xs",
    first && edge === "end" && "before:rounded-tr-xs",
    last && edge === "start" && "before:rounded-bl-xs",
    last && edge === "end" && "before:rounded-br-xs",
    edge !== "start" && "relative isolate",
  );
}

/**
 * One scan of an open site, as a row of the reports table. Pulled out so the
 * delete mutation's loading state is local to the row that owns it.
 */
function ScanRow({
  id,
  scan,
  reportScans,
  first,
  last,
  onDeleted,
  onDeleteError,
}: {
  id: string;
  scan: ScanSummary;
  /** The site's reports (scans that saved pages), newest first. */
  reportScans: readonly ScanSummary[];
  first: boolean;
  last: boolean;
  onDeleted: () => Promise<void>;
  onDeleteError: (error: { scanId: number; message: string } | null) => void;
}) {
  const piece = (edge?: "start" | "end") => scanCardCell({ first, last, edge });
  // "Compare with" on a report, with every other report of the site: see
  // "Comparing starts from a scan row" in the comment on this route.
  const others =
    isReport(scan) ? reportScans.filter((other) => other.id !== scan.id) : [];
  return (
    // The open site's shade, and no rule above: it reads as part of the site row.
    <tr id={id} className={OPEN_SITE_SHADE}>
      {/* Indented into the box, which starts under the site's name (see
          scanCardCell). "Report #" had 44px inside the box's left edge
          (6.25rem in all, 2026-10-29); it is now 16px (4.75rem in all,
          the developer's request, 2026-11-16). The 100px made this column
          about 20px wider when a site was open, which moved every column
          line (the table's columns size to their widest row). The rows
          read as the site's own (W3C COGA, "Making Content Usable": group
          related content).

          "Report #N" is the one way into a scan's report. A scan that saved
          pages goes straight to its Issues page, however it ended; any other
          goes to its scan page, which shows progress or says why nothing was
          saved (ScanDetail). An "All issues" link
          sat in Actions until user testing (2026-10-29): for a completed
          scan it opened the same page as this link, two controls for one
          job (W3C COGA, "Making Content Usable": one way to do one thing).
          The visible words stay "Report #N", the place it goes, as an
          image is "Image #12" (docs/plain-language.md rule 8); "Open" is
          screen-reader-only. Shown, "Open" would be repeated down the
          column and read with every cell of the row, since this is the
          row's header. */}
      <RowHeader
        sticky
        className={cn(SCAN_ROW_HEADER, piece("start"))}
      >
        <Link
          to={isReport(scan) ? `/scans/${scan.id}/issues` : `/scans/${scan.id}`}
          className="report-link inline-flex min-h-target items-center px-1 font-semibold"
          title={withoutUserinfo(scan.seed_url)}
        >
          <span className="sr-only">Open </span>Report #{scan.id}
        </Link>
        {/* Only a scan that did not complete says so: see "A scan's status"
            in the comment on this route. A word, not a colour (SC 1.4.1). */}
        {scan.status !== "completed" && (
          <span className="ml-2 font-sans">
            <ScanStatusBadge value={scan.status} canContinue={scan.can_continue} waiting={scan.waiting_for_connection} />
          </span>
        )}
      </RowHeader>
      <Cell
        className={cn("whitespace-nowrap text-xs text-fg-muted", piece())}
        title={exactTime(scan.finished_at ?? scan.started_at)}
      >
        {relativeTime(scan.finished_at ?? scan.started_at)}
      </Cell>
      <ScanCountCells scan={scan} className={piece()} />
      <Cell numeric className={cn("text-fg", piece())}>
        {scan.page_count.toLocaleString()}
      </Cell>
      <RuleChecksCell scan={scan} className={piece()} />
      {/* While "Compare with" is open, its cell rises over the rows after
          it: each cell here is its own layer (`isolate`, for the box drawn
          behind it), so a later row would otherwise paint over the list.
          Still under the top bar (z-20). */}
      {/* Delete on its own (no other report to compare with) is centred,
          not left-aligned (the developer's request, 2026-11-20): there are
          no words in this row to line up with "Open latest scan", and a
          lone button at the left edge looked out of place. Centred in the
          white box's part of the column: no left padding, and the cell's
          16px on the right is the box's inset from the column's right edge
          (scanCardCell), so the space each side of Delete is the same. */}
      <Cell
        className={cn(
          "whitespace-nowrap py-1 has-[[data-menu-open]]:z-10",
          others.length > 0 ? SCAN_ACTIONS_CELL : "pl-0",
          piece("end"),
        )}
      >
        {/* Default `md` size (44px tall): destructive controls in
            particular must be a real target (SC 2.5.5). In reading order:
            compare this report, then delete it. */}
        {/* No gap between "Compare with" and Delete: each button's own
            padding already separates them (the developer's request,
            2026-11-16). */}
        <div className={cn(SCAN_ACTIONS, others.length === 0 && "justify-center")}>
          {others.length > 0 && (
            <LinkMenu
              label="Compare with"
              labelContext={` another report, for Report #${scan.id}`}
              intro={`Compare Report #${scan.id} with:`}
              items={others.map((other) => {
                // Report ids increase with creation, so the higher id is the
                // newer report: it goes in the address (the first panel),
                // the older one is `compare_to` (the second).
                const [newer, older] = other.id > scan.id ? [other.id, scan.id] : [scan.id, other.id];
                return {
                  key: String(other.id),
                  to: `/scans/${newer}/compare?compare_to=${older}`,
                  label: `Report #${other.id}`,
                  context: ` (compare with Report #${scan.id})`,
                };
              })}
            />
          )}
          <DeleteScanButton scan={scan} onDeleted={onDeleted} onDeleteError={onDeleteError} />
        </div>
      </Cell>
    </tr>
  );
}

/**
 * Which rule checks tested pages in a scan: "axe", "Alfa", "axe and Alfa",
 * or "None"; "Not recorded" when the scan did not record it. See "Rule
 * check" in the comment on this route.
 */
function RuleChecksCell({ scan, className }: { scan: ScanSummary; className?: string }) {
  const checks = scan.rule_checks;
  return (
    <Cell className={cn("whitespace-nowrap", checks?.length ? "text-fg" : "text-fg-muted", className)}>
      {checks ? ruleChecksText(checks) : "Not recorded"}
    </Cell>
  );
}

/**
 * Hidden rows that size the columns as if every site in the list were on
 * the page and open, so neither opening a site nor turning to another page
 * moves the column lines (the developer's requests: 2026-11-16, the grid an
 * open site needs is the grid from the start; 2026-12-18, the columns stay
 * the same from page to page).
 *
 * Every site, not only the page's: with the page's sites alone, each page
 * sized its columns by its own words (a long address, "Continue scan"
 * against "Scan again", "axe and Alfa"), so Site and the columns beside it
 * moved by up to 35px from one page to the next, and the reader lost their
 * place in the grid (W3C COGA "Making Content Usable",
 * https://www.w3.org/TR/coga-usable/, paraphrased: keep the layout
 * predictable). So each site has a row here for its own row (its name and
 * count, its latest report's numbers and actions) as well as one per scan.
 * A search or a new sort can still change the widths: the list itself
 * changed. Rejected: a fixed table layout, for the reason on COLUMN_WIDTHS.
 *
 * A table's columns take their width from their widest cell, and a closed
 * site's scan rows are not drawn, so the columns grew the moment a site
 * opened: Site for "Report #N" and its status badge, which do not wrap,
 * Issue types and Issue occurrences for "Not counted", Actions for "Compare
 * with" and Delete. One row here per scan, with the same words and the same
 * classes as its ScanRow (SCAN_ROW_HEADER, SCAN_ACTIONS, DELETE_PADDING,
 * LINK_MENU_TRIGGER_CLASS), sets those widths before the rows are shown,
 * whatever the font. The counts are left out: they are fetched only when a
 * site opens, and a number is narrower than its column's heading.
 *
 * In a ``tfoot``, not the body, so a row count of the body is the rows a
 * reader sees. Zero height (``py-0`` and an empty-height box around each
 * cell's words; the box is ``relative`` so it also clips the badge's
 * screen-reader-only words, which are positioned absolutely: without it they
 * were placed against the scrolling region, 14px below the table, and gave
 * the region a scroll bar of its own, up and down), hidden (``invisible``, which also keeps it out of the tab
 * order) and ``aria-hidden``, so it is never seen, heard or reached. Its
 * stand-ins for links and buttons are plain text with their classes, not
 * controls.
 *
 * From 768px wide (md) only, as is Site's minimum width. Site is the column
 * that stays put while the table scrolls, and on a phone a Site column wide
 * enough for "Report #N" and its badge covered most of the table, with the
 * sort buttons under it (CI, 2026-11-17: a click on "Pages" at 320px landed
 * on Site). A phone's table scrolls sideways anyway, so there the columns
 * still grow when a site opens, as they did before.
 *
 * The minimum widths on Site and Issue types (COLUMN_WIDTHS) came
 * first and stay; alone they held only for the fonts and report numbers they
 * were measured with.
 */
function SizerRows({ sites }: { sites: readonly SiteGroup[] }) {
  const sized = (children: ReactNode) => <div className="relative h-0 overflow-hidden">{children}</div>;
  // The site row's second action (SiteRows): Continue scan for a scan that
  // can go on, else Scan again, each with its icon.
  const nextAction = (scan: ScanSummary) =>
    scan.can_continue ? (
      <span className={cn(buttonClasses("ghost"), CONTINUE_SCAN_CLASS)}>
        <Play className="h-4 w-4 shrink-0" aria-hidden />
        Continue scan
      </span>
    ) : (
      <span className={SCAN_AGAIN_LINK_CLASS}>
        <RotateCw className="h-4 w-4 shrink-0" aria-hidden />
        Scan again
      </span>
    );
  return (
    <tfoot aria-hidden="true" className="invisible hidden md:table-footer-group">
      {sites.flatMap((site) => {
        const reports = site.scans.filter(isReport);
        const completed = site.most_recent_report;
        // The site's own row (SiteRows), with the same words and classes:
        // its row header's padding (RowHeader's px-4 and SITE_ROW_HEADER),
        // the expand arrow's target-wide box and 4px gap, then the name.
        const siteRow = (
          <tr key={`${site.site_url}-site`}>
            <td className={cn("px-4 leading-6", SITE_ROW_HEADER, "py-0")}>
              {sized(
                <span className="flex items-start gap-1">
                  <span className="min-w-target shrink-0" />
                  <span className="min-w-0">
                    <SiteNameLines site={site} label={siteLabel(site.site_url)} />
                  </span>
                </span>,
              )}
            </td>
            {completed ? (
              <>
                <Cell className="whitespace-nowrap py-0">
                  {sized(relativeTime(completed.finished_at ?? completed.started_at))}
                </Cell>
                <Cell numeric className="py-0">
                  {sized(
                    <ShownCount
                      shown={site.most_recent_report_shown_issue_count}
                      total={site.most_recent_report_issue_count ?? 0}
                    />,
                  )}
                </Cell>
                <Cell numeric className="py-0">
                  {sized(
                    <ShownCount
                      shown={site.most_recent_report_shown_occurrence_count}
                      total={site.most_recent_report_occurrence_count ?? 0}
                    />,
                  )}
                </Cell>
                <Cell numeric className="py-0">
                  {sized(completed.page_count.toLocaleString())}
                </Cell>
                <Cell className="whitespace-nowrap py-0">
                  {sized(completed.rule_checks ? ruleChecksText(completed.rule_checks) : "Not recorded")}
                </Cell>
                <Cell className="whitespace-nowrap px-3 py-0">
                  {sized(
                    <div className="flex items-center justify-between gap-2">
                      <span className={OPEN_LATEST_CLASS}>Open latest scan</span>
                      {nextAction(completed)}
                    </div>,
                  )}
                </Cell>
              </>
            ) : (
              <>
                <Cell colSpan={5} className="py-0">
                  {sized("No report yet. Expand the site to open its other scans.")}
                </Cell>
                <Cell className="whitespace-nowrap py-0">{sized(nextAction(site.most_recent))}</Cell>
              </>
            )}
          </tr>
        );
        return [siteRow, ...site.scans.map((scan) => {
          const compare = isReport(scan) && reports.length > 1;
          const counted = isReport(scan) ? null : "Not counted";
          return (
            <tr key={`${site.site_url}-${scan.id}`}>
              <td className={cn("px-4", SCAN_ROW_HEADER, "py-0")}>
                {sized(
                  <>
                    <span className="inline-flex items-center px-1 font-semibold">Report #{scan.id}</span>
                    {scan.status !== "completed" && (
                      <span className="ml-2 font-sans">
                        <ScanStatusBadge value={scan.status} canContinue={scan.can_continue} waiting={scan.waiting_for_connection} />
                      </span>
                    )}
                  </>,
                )}
              </td>
              <Cell className="whitespace-nowrap py-0 text-xs">
                {sized(relativeTime(scan.finished_at ?? scan.started_at))}
              </Cell>
              <Cell className="whitespace-nowrap py-0 text-right">{sized(counted)}</Cell>
              <Cell className="whitespace-nowrap py-0 text-right">{sized(counted)}</Cell>
              <Cell numeric className="py-0">
                {sized(scan.page_count.toLocaleString())}
              </Cell>
              <Cell className="whitespace-nowrap py-0">
                {sized(scan.rule_checks ? ruleChecksText(scan.rule_checks) : "Not recorded")}
              </Cell>
              <Cell className={cn("whitespace-nowrap py-0", SCAN_ACTIONS_CELL)}>
                {/* pr-2: the Actions column is 8px wider than its buttons, so
                    Delete's hover fill clears the box's right edge (the
                    developer's request, 2026-11-16: make the column wider).
                    Here, not on the real cells: the extra width follows the
                    buttons in any font, and these rows hold no real buttons
                    whose spacing a touch-target check would measure. It
                    replaces a 17rem minimum, which overshot in some fonts. */}
                {sized(
                  <div className={cn(SCAN_ACTIONS, "pr-2")}>
                    {compare && (
                      <span className={cn(buttonClasses("ghost"), LINK_MENU_TRIGGER_CLASS)}>
                        Compare with
                        <ChevronDown className="h-4 w-4 shrink-0" aria-hidden />
                      </span>
                    )}
                    <span className={cn(buttonClasses("ghost"), DELETE_PADDING)}>
                      <Trash2 className="h-4 w-4" aria-hidden />
                      Delete
                    </span>
                  </div>,
                )}
              </Cell>
            </tr>
          );
        })];
      })}
    </tfoot>
  );
}

/**
 * Occurrences and Issue types for one scan row of an open site, fetched
 * when the rows are shown (see "A site's scan rows" in the comment on this
 * route). Every scan that saved pages is counted, however it ended; the
 * others say "Not counted", since there is nothing to count yet. While a count loads,
 * the cells say "Counting" rather than showing an empty cell or a 0, which
 * would read as a result.
 */
function ScanCountCells({ scan, className }: { scan: ScanSummary; className?: string }) {
  const completed = isReport(scan);
  const counts = useQuery({
    queryKey: ["scans", "issue-counts", scan.id],
    queryFn: () => api.getScanIssueCounts(scan.id),
    enabled: completed,
    // An ended report's counts change only if its evidence is rebuilt.
    staleTime: 5 * 60 * 1000,
  });
  if (!completed || counts.isError) {
    return (
      <>
        <Cell className={cn("whitespace-nowrap text-right text-fg-muted", className)}>Not counted</Cell>
        <Cell className={cn("whitespace-nowrap text-right text-fg-muted", className)}>Not counted</Cell>
      </>
    );
  }
  if (!counts.data) {
    return (
      <>
        <Cell className={cn("whitespace-nowrap text-right text-fg-muted", className)}>Counting</Cell>
        <Cell className={cn("whitespace-nowrap text-right text-fg-muted", className)}>Counting</Cell>
      </>
    );
  }
  return (
    <>
      <Cell numeric className={cn("text-fg", className)}>
        <ShownCount shown={counts.data.shown_issue_count} total={counts.data.issue_count} />
      </Cell>
      <Cell numeric className={cn("text-fg", className)}>
        <ShownCount shown={counts.data.shown_occurrence_count} total={counts.data.occurrence_count} />
      </Cell>
    </>
  );
}

/**
 * A report's count as its Issues page shows it when it opens. Since
 * 2026-11-13 that is every issue type, so the count is the whole report and
 * the second line never shows. (From 2026-11-10 the page opened on Mostly
 * sure and Measured only.) If the default view leaves rows out again, a
 * second line ("plus 12 hidden") counts them, in the Issues page's words:
 * one number for one thing on both screens (SC 3.2.4 Consistent
 * Identification, Level AA), and a held-back count is never dropped
 * (Interface language rule 4). Rejected then: the total alone, which would
 * not match the table a reader lands on; and the shown number alone, which
 * hides a limitation.
 *
 * `shown` is absent from a response cached before the field existed; the
 * total then stands alone, as it did before, until the next fetch.
 */
function ShownCount({ shown, total }: { shown: number | null | undefined; total: number }) {
  const visible = shown ?? total;
  const hidden = total - visible;
  return (
    <>
      {visible.toLocaleString()}
      {hidden > 0 && (
        <span className="block text-xs font-normal text-fg-muted">plus {hidden.toLocaleString()} hidden</span>
      )}
    </>
  );
}

function ProtectedReportRow({ report, index }: { report: ProtectedScanSummary; index: number }) {
  return (
    <Row index={index}>
      <RowHeader className="whitespace-nowrap text-xs font-normal text-fg-muted"><ScanTag id={report.scan_id} /></RowHeader>
      <Cell><span className="font-medium text-fg">{PROTECTED_STATUS_LABEL[report.protection_status] ?? report.protection_status.replaceAll("_", " ")}</span></Cell>
      <Cell className="text-fg-muted">{report.environment} · {report.data_classification}</Cell>
      <Cell numeric className="text-fg">{report.page_count.toLocaleString()}</Cell>
      <Cell numeric className="text-fg">{report.issue_occurrences.toLocaleString()}</Cell>
      <Cell className="text-xs text-fg-muted" title={exactTime(report.updated_at)}>{relativeTime(report.updated_at)}</Cell>
      <Cell className="py-1">
        <LinkButton to={`/scans/${report.scan_id}/protected`} variant="ghost" aria-label={`Open sign-in scan ${report.scan_id}`}>
          Open sign-in scan
        </LinkButton>
      </Cell>
    </Row>
  );
}

/**
 * Delete button with a window.confirm gate. We use the native confirm()
 * intentionally, it's keyboard-accessible by default, screen-reader
 * friendly, and adds zero UI surface. The cost is a slightly utilitarian
 * dialog, which is appropriate for an internal a11y tool and avoids the
 * trap of building a custom modal that itself fails axe.
 *
 * Running scans show a disabled button with a tooltip explaining why,
 * the user shouldn't have to discover the constraint by clicking.
 */
function DeleteScanButton({
  scan,
  onDeleted,
  onDeleteError,
}: {
  scan: ScanSummary;
  onDeleted: () => Promise<void>;
  /** Shown above the table; null takes the last one away. */
  onDeleteError: (error: { scanId: number; message: string } | null) => void;
}) {
  const queryClient = useQueryClient();
  const isRunning = scan.status === "running";

  const mutation = useMutation({
    mutationFn: () => api.deleteScan(scan.id),
    onSuccess: async () => {
      // The table moves focus and refreshes itself; then everything else.
      await onDeleted();
      void queryClient.invalidateQueries({
        queryKey: ["scans"],
        predicate: (query) => query.queryKey[1] !== "sites",
      });
    },
    onError: (err: unknown) => {
      onDeleteError({ scanId: scan.id, message: err instanceof Error ? err.message : String(err) });
    },
  });

  if (isRunning) {
    return (
      <Button
        variant="ghost"
        disabled
        title="Stop the scan before you delete this report."
        className={cn(DELETE_PADDING, "text-fg-subtle")}
        aria-label={`Delete report ${scan.id} (not available while the scan is running)`}
      >
        <Trash2 className="h-4 w-4" aria-hidden />
        Delete
      </Button>
    );
  }

  return (
    <>
      <Button
        variant="ghost"
        busy={mutation.isPending}
        // px-3.5: 2px less each side than the shared button's 16px (the
        // developer's request, 2026-11-16).
        className={cn(DELETE_PADDING, "text-sev-critical hover:bg-sev-critical-bg")}
        aria-label={`Delete report ${scan.id}`}
        onClick={() => {
          // confirm() blocks; it's the right primitive for "are you sure".
          // Message includes the scan ID and seed URL so the user knows
          // exactly which scan they're about to remove.
          const ok = confirmDestructive(
            `Delete report #${scan.id} (${siteLabel(scan.seed_url)})?\n\n` +
              "This deletes the report for good, with its pages, issues, and " +
              "history. You cannot undo this. Axcess keeps the saved image " +
              "files, because other reports may use them.",
          );
          if (!ok) return;
          // Away first, so the same error is said again if this fails too.
          onDeleteError(null);
          mutation.mutate();
        }}
      >
        <Trash2 className="h-4 w-4" aria-hidden />
        {mutation.isPending ? "Deleting…" : "Delete"}
      </Button>
    </>
  );
}
