import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { api } from "../api/client";
import type { ScanQueue, WaitingScan } from "../api/types";

/**
 * The scan running now and the scans waiting to start after it
 * (audit/web/scan_queue.py), for every screen that shows them: Reports,
 * New scan, Continue scan and a running scan's page.
 *
 * Under the "scans" prefix, so every change to the scan list (a scan
 * started, stopped, deleted) refreshes it too. It refreshes itself only
 * while a scan runs or waits, as the Reports list does: nothing running,
 * nothing polled.
 */
export function useScanQueue() {
  return useQuery({
    queryKey: SCAN_QUEUE_KEY,
    queryFn: api.getScanQueue,
    refetchInterval: (query) => (queueIsBusy(query.state.data) ? QUEUE_REFRESH_MS : false),
    retry: false,
  });
}

export const SCAN_QUEUE_KEY = ["scans", "queue"] as const;

/** How often the line refreshes while a scan runs or waits. */
const QUEUE_REFRESH_MS = 3_000;

/** Whether a scan started now would wait in line: one runs, or some wait. */
export function queueIsBusy(queue: ScanQueue | undefined): boolean {
  return Boolean(queue && (queue.running_scan_id !== null || queue.waiting.length > 0));
}

/** What Reports is told when it opens on a scan just put in line. */
export interface ReportsArrival {
  waitingAdded?: number;
}

/**
 * After a scan was put in line, go to Reports, where the waiting scans are
 * listed, and let it say that this one was added. New scan, Continue scan
 * and a failed scan's "Scan again" all end here, so the three say it one
 * way (SC 3.2.4 Consistent Identification, Level AA).
 */
export function useShowWaitingScan() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  return (waiting: WaitingScan) => {
    void queryClient.invalidateQueries({ queryKey: ["scans"] });
    navigate("/scans", { state: { waitingAdded: waiting.id } satisfies ReportsArrival });
  };
}
