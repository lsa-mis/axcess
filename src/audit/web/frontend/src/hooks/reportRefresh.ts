import { useCallback, useSyncExternalStore } from "react";
import { notifyManager, useQueryClient, type Query, type QueryClient } from "@tanstack/react-query";
import { ApiError } from "../api/client";
import type { ScanDetail } from "../api/types";
import { isIdentityContextKey, NO_IDENTITY_PARTITION } from "./useProtectedIdentityContext";
import { scanQueryKey } from "./useScanQuery";

/**
 * What the screens of a report, and the list of reports, are drawn from, by the
 * first part of each query's key. The query of a new report screen belongs here.
 */
const REPORT_QUERIES = [
  "a11y-by-rule",
  "a11y-drill",
  "a11y-rollup",
  "comparison",
  "finding",
  "findings",
  "grouped-findings",
  "issue-detail",
  "issues",
  "page-evidence",
  "report-image",
  "report-images",
  "scan",
  "scan-document",
  "scan-documents",
  "scan-pages",
  "scans",
  "site-history",
];

/**
 * The page in the page inspector. It stays too, but Axcess does not load it
 * again by itself: without a saved copy, every try opens the live site. The
 * notice then says only that it could not be loaded again.
 */
const INSPECTED_PAGE = "page-inspection";

const TRY_AGAIN_MS = 15_000;

/**
 * An open report outlives a refresh that fails, and so does the list of reports.
 *
 * A report is loaded again while it is open: every few seconds while its scan
 * runs, after a status changes, on the way back to a tab, when the computer
 * wakes up. When that fails, the query library keeps what it had and sets
 * `error`, and every screen draws its error first. So one failed refresh took
 * the whole report away and showed "Failed to fetch". The reader lost their
 * place, the focus, and notes that were not saved yet, and the screen that came
 * back up to 15 seconds later started from the top.
 *
 * So, for these queries, `error` means that there is nothing to show:
 *
 * - A refresh that failed leaves the screen as it is. Axcess tries again every
 *   15 seconds, or sooner where a screen has a timer of its own (Reports), and
 *   says so once for all screens (RefreshFailedNotice).
 * - When the server says no (401, 403 or 404: the person may not see the
 *   report, or it was deleted), the error takes the screen's place at once,
 *   without a second try. What was there before never comes back (`forget`),
 *   also when the next try fails for another reason.
 * - A protected report (ProtectedReportGate) is as it was: any failure hides
 *   it.
 *
 * In one place, for every screen. Rejected: a check for data beside each
 * screen's error, which the next screen would forget, and which cannot tell a
 * failure from a no. Also rejected: this for every query. The sign-in cards and
 * the protected screens rely on their errors.
 *
 * SC 3.2.5 Change on Request (Level AAA): a screen changes when the reader asks
 * for it. W3C COGA, "Making Content Usable", https://www.w3.org/TR/coga-usable/:
 * people do not lose their work, and content does not move unexpectedly. (Both
 * paraphrased.)
 */
export function keepOpenReports(client: QueryClient): void {
  for (const name of REPORT_QUERIES) {
    client.setQueryDefaults([name], {
      retry: (failures, error) => failures < 1 && !isRefusal(error),
      refetchInterval: nextTry,
    });
  }
  client.getQueryCache().subscribe((event) => {
    if (event.type !== "updated" || event.action.type !== "error") return;
    const { query } = event;
    if (!isReportQuery(query) && !isInspectedPage(query)) return;
    if (isRefusal(event.action.error)) forget(client, query);
    else if (hasPublicData(query)) query.setState({ status: "success", error: null });
  });
  keepRecordBetweenChecks(client);
}

/**
 * After a no, nothing that was loaded before is shown again.
 *
 * What was refused is dropped, not only marked as old: some screens read a
 * query's data and not its error, and went on showing it.
 *
 * A no to a report's record is a no to the whole report, so everything that was
 * loaded from it goes: its record as it was kept for another person or for
 * nobody (keepRecordBetweenChecks), its issues in Search, the names in the
 * breadcrumb. The report's number is second in all these keys. What is on screen
 * is asked for again, and gets its own no.
 *
 * Only the record that got the no keeps its data, marked as never loaded.
 * Without it, ProtectedReportGate would take the error away and say "Loading
 * report…" each time the server is asked again. So what names the report
 * outside that gate has to look at the error too (ReportCrumb).
 */
function forget(client: QueryClient, refused: Query): void {
  const [name, report] = refused.queryKey;
  if (name !== "scan") {
    refused.setState({ data: undefined, dataUpdatedAt: 0 });
    return;
  }
  refused.setState({ dataUpdatedAt: 0 });
  void client.resetQueries({
    predicate: (query) => query !== refused && query.queryKey[1] === report && query.state.data !== undefined,
  });
}

/**
 * The same, where people sign in to Axcess itself (docs/hosting.md).
 *
 * There, a report's record is kept apart for each person (scanQueryKey), and
 * who is asking is checked every 15 seconds. When one check failed, nobody was
 * known, and nobody had a record: a report that had been open for some minutes
 * was taken away and built again from the top. So the record goes along when a
 * check fails, and back when the same person is confirmed. It is loaded again
 * at once, as after every check.
 *
 * Only a public report's record, which the server gives everybody alike. Never
 * a protected one, and never to another person. It may take the place of an
 * error: a no removes every copy (`forget`), so a record that is here was given
 * after it.
 */
function keepRecordBetweenChecks(client: QueryClient): void {
  const cache = client.getQueryCache();
  let person: string | undefined;
  const carry = (from: string | undefined, to: string) => {
    for (const record of cache.findAll({ queryKey: ["scan"] })) {
      if (record.queryKey[3] !== from || !hasPublicData(record)) continue;
      const { data, dataUpdatedAt } = record.state;
      const key = scanQueryKey(Number(record.queryKey[1]), to);
      if ((client.getQueryState(key)?.dataUpdatedAt ?? 0) >= dataUpdatedAt) continue;
      client.setQueryData(key, data, { updatedAt: dataUpdatedAt });
    }
  };
  // Heard before React draws, so no screen is drawn without its record.
  cache.subscribe((event) => {
    if (event.type !== "updated" || !isIdentityContextKey(event.query.queryKey)) return;
    if (event.action.type === "error") carry(person, NO_IDENTITY_PARTITION);
    if (event.action.type !== "success") return;
    const confirmed: string = event.query.state.data.subject_fingerprint;
    if (confirmed === person) carry(NO_IDENTITY_PARTITION, confirmed);
    else if (person) client.removeQueries({ queryKey: ["scan"], predicate: isNobodys });
    person = confirmed;
  });
}

/**
 * What on screen could not be loaded again: something of a report, which Axcess
 * tries again, or only the live page in the page inspector, which it does not.
 */
export function useRefreshFailed(): "report" | "live page" | null {
  const cache = useQueryClient().getQueryCache();
  return useSyncExternalStore(
    // In a batch, as the library's own hooks do: a screen makes its queries
    // while it is drawn, and another component may not be drawn again then.
    useCallback((changed: () => void) => cache.subscribe(notifyManager.batchCalls(changed)), [cache]),
    () => {
      const failed = cache.findAll({ type: "active", predicate: refreshFailed });
      return failed.some(isReportQuery) ? "report" : failed.some(isInspectedPage) ? "live page" : null;
    },
  );
}

/** When to load it again by itself, for a query without a timer of its own. */
const nextTry = (query: Pick<Query, "state">) => (refreshFailed(query) ? TRY_AGAIN_MS : false);

const isReportQuery = (query: Query) => REPORT_QUERIES.includes(String(query.queryKey[0]));

const isInspectedPage = (query: Query) => query.queryKey[0] === INSPECTED_PAGE;

/** It has something to show, and the last try to load it again failed. */
const refreshFailed = ({ state }: Pick<Query, "state">) =>
  state.status === "success" && state.errorUpdatedAt > state.dataUpdatedAt;

const isRefusal = (error: unknown) => error instanceof ApiError && [401, 403, 404].includes(error.status);

const isNobodys = ({ queryKey }: Query) => queryKey[3] === NO_IDENTITY_PARTITION;

/** It was loaded, the server has not said no since, and it is not protected. */
const hasPublicData = ({ state }: Query) =>
  state.dataUpdatedAt > 0 && (state.data as Partial<ScanDetail>).protection === undefined;
