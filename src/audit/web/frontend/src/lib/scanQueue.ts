/**
 * The words for scans that wait in line (audit/web/scan_queue.py), in one
 * place, so Reports, New scan, Continue scan and a running scan's page say
 * the same thing the same way (SC 3.2.4 Consistent Identification, Level
 * AA; docs/plain-language.md, "Waiting to start").
 *
 * The term is "waiting", never "queued" or "pending": plain words (WCAG
 * 3.1.5 Reading Level, Level AAA), and the server's own error messages and
 * the `axcess` command use them too ("waits in line").
 */
import type { ScanQueue, WaitingScan } from "../api/types";
import { siteLabel } from "../components/ReportCrumb";

/**
 * The limitation the line carries: it lives in memory only, so quitting
 * Axcess forgets it (docs/plain-language.md rule 12: never drop a limit).
 */
export const WAITING_FORGOTTEN = "If you quit Axcess, it forgets the scans that are waiting.";

/** Where a waiting scan stands: "starts next" or "number 3 in line". */
export function waitingPlace(place: number): string {
  return place === 1 ? "starts next" : `number ${place} in line`;
}

/** "Waiting to scan" a new report, "Waiting to continue" a report. */
export function waitingVerb(scan: WaitingScan): string {
  return scan.continues_report === null ? "Waiting to scan" : "Waiting to continue";
}

/** What Reports says when it opens on a scan just put in line. */
export function waitingAddedText(scan: WaitingScan): string {
  const what =
    scan.continues_report === null
      ? `The scan of ${siteLabel(scan.address)}`
      : `Report #${scan.continues_report} (${siteLabel(scan.address)})`;
  return `${what} is waiting to start, because another scan is running. It ${waitingPlace(scan.place)}.`;
}

/**
 * What a scan form says beside its start button while a scan runs or
 * waits: what pressing it will do now. `signIn`: the scan uses a sign-in
 * (a sign-in scan, or "Sign in to Google for Google files"), which does
 * not wait in line. Null when nothing runs or waits: the button starts the
 * scan at once, as it always did.
 */
export function startWaitNote(queue: ScanQueue | undefined, { signIn = false } = {}): string | null {
  if (!queue || (queue.running_scan_id === null && queue.waiting.length === 0)) return null;
  const running = queue.running_address ? `A scan of ${siteLabel(queue.running_address)} is running` : "A scan is running";
  const others = queue.waiting.length;
  const now = others > 0 ? `${running}, and ${others} more ${others === 1 ? "is" : "are"} waiting.` : `${running}.`;
  if (signIn) {
    return `${now} A scan that uses a sign-in does not wait in line. You can start it when no scan is running or waiting.`;
  }
  if (others >= queue.max_waiting) {
    return `${now} That is the most that can wait. Cancel one on Reports, or wait for one to start.`;
  }
  return `${now} This scan will wait in line and start by itself ${
    others > 0 ? "after them" : "when that one ends"
  }. ${WAITING_FORGOTTEN}`;
}
