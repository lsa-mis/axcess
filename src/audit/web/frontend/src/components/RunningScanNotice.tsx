import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import { checkedCountText, checkedShare, pageLimitOf, scanHold } from "../lib/scanProgress";
import type { ScanSummary, SiteGroup, WaitingScan } from "../api/types";
import ContinueScanButton from "./ContinueScanButton";
import { siteLabel } from "./ReportCrumb";
import { Button, Card, StatusMessage } from "./ui";
import { cn } from "../lib/cn";
import { useScanQuery } from "../hooks/useScanQuery";
import { useScanQueue, type ReportsArrival } from "../hooks/useScanQueue";
import { confirmDestructive } from "../hooks/usePreferences";
import {
  NEEDS_SIGN_IN,
  RUNNING_AT_QUIT,
  WAITING_KEPT,
  WAITING_SIGN_IN_FORGOTTEN,
  waitingAddedText,
  waitingPlace,
  waitingVerb,
} from "../lib/scanQueue";

/**
 * The Reports page's notice of the scan that is running now, with how far it
 * has got, and of the scans waiting to start after it, above the table.
 * Nothing when no scan is running or waiting.
 *
 * Until 2026-10-30 this was the "Last scanned" card, with the newest
 * completed site in large type and "Open latest scan", and this banner above
 * it. The developer removed the card: the table's first row is that site,
 * with the same link (routes/Scans.tsx). The running scan stays, since the
 * table shows a running scan only once its site is opened.
 *
 * Scans waiting to start (the developer's request, 2026-12-19: a second
 * scan waits in line instead of being refused; audit/web/scan_queue.py)
 * are bars under the running one, one per scan, in the order they will
 * start. Why this design (docs/internal/scan-queue.md has the research):
 *
 * - The same bar as the running scan, so the line reads as one list of
 *   scans, the running one first (SC 3.2.4 Consistent Identification,
 *   Level AA; W3C COGA, "Making Content Usable",
 *   https://www.w3.org/TR/coga-usable/: the same pattern for the same kind
 *   of thing). A waiting scan is not in the table: it has no report yet.
 * - A waiting bar tells itself apart in words first ("Waiting to scan",
 *   "starts next", "number 2 in line") and only then by look: a hollow
 *   ring that does not pulse, no progress bar, a plain card. Colour alone
 *   would not do (SC 1.4.1 Use of Color, Level A), and a pulse would say
 *   it is moving when it is not.
 * - Its place is in its words, not only in the list's order, so it is
 *   heard with the bar and seen at a glance (Nielsen Norman Group,
 *   "Visibility of System Status",
 *   https://www.nngroup.com/articles/visibility-system-status/).
 * - "Cancel scan" on each bar, where "View progress" sits on the running
 *   one: a waiting scan has no progress to view, and a person who changed
 *   their mind must be able to take it back before it starts (Nielsen
 *   Norman Group, "User Control and Freedom",
 *   https://www.nngroup.com/articles/user-control-and-freedom/). A button,
 *   since it acts here, in the link look of the running bar's link
 *   (Button `link`). It asks first, as Delete does (confirmDestructive):
 *   the scan's settings are not kept. Its name carries the site in
 *   screen-reader text (technique C7), after the visible words (SC 2.5.3
 *   Label in Name, Level A). Rejected: moving a scan up or down the line.
 *   Two more controls per bar for a list that is short and rarely
 *   reordered; cancel and start again does it (COGA: one way to do one
 *   thing).
 * - One line under the bars says they start one at a time, in this order,
 *   and what quitting Axcess does (2026-12-22): it keeps them and starts
 *   them when it opens again, and, while a scan runs, that the running
 *   one carries on first, or waits for a sign-in (the developer's
 *   choice). Said where the line is, so nobody keeps Axcess open for it
 *   (docs/plain-language.md rule 12: say what happens, and its limits).
 * - A scan that carried on by itself after Axcess closed says so on the
 *   running bar: it started without anyone pressing anything, so the bar
 *   says why (SC 3.2.5 Change on Request is the principle, Level AAA; Stop
 *   scan is one link away, under "View progress").
 * - A scan cut off when Axcess closed that needs a person to sign in again
 *   (a sign-in scan, one signed in to Google, or one with a password in its
 *   start address) gets a bar with why, and Continue scan (the developer's
 *   request, 2026-12-22). It is the site's latest scan only; an older one
 *   has a newer scan in its place. The table's row has Continue scan too:
 *   the same button in two places, kept because everything else cut off by
 *   the quit starts again by itself, and a row far down the table would
 *   not say that this one is waiting for the person.
 * - A bar whose start address has a user name and password says, under
 *   its title, that quitting forgets that scan: Axcess never saves the
 *   password (review M5). In words on the bar it is about, not only in
 *   the line under them all (SC 1.3.1 Info and Relationships, Level A:
 *   the note belongs to that scan).
 * - Arriving from a scan form that put a scan in line, a status message
 *   above the bars says so and takes focus, as New scan's notices do: the
 *   button pressed is on another page now, and the message is what just
 *   happened (SC 4.1.3 Status Messages, Level AA; SC 2.4.3 Focus Order,
 *   Level A). It is worked out from the line each time, so it never claims
 *   a scan is waiting after it has started. Cancelling a scan says so in
 *   the same place and takes focus there, since the bar that held the
 *   button is gone.
 * - A heading for screen readers only ("Scans waiting to start"), so the
 *   list can be reached by heading; the bars already say it visually.
 */
export default function RunningScanNotice({ sites }: { sites: SiteGroup[] }) {
  const running = sites.flatMap((site) => site.scans).find((scan) => scan.status === "running");
  const queue = useScanQueue();
  const waiting = queue.data?.waiting ?? [];
  const location = useLocation();
  const addedId = (location.state as ReportsArrival | null)?.waitingAdded ?? null;
  const added = addedId === null ? undefined : waiting.find((scan) => scan.id === addedId);
  const [cancelled, setCancelled] = useState<string | null>(null);
  const notice = cancelled ?? (added ? waitingAddedText(added) : null);
  const noticeRef = useRef<HTMLElement>(null);
  const focusedNotice = useRef<string | null>(null);
  useEffect(() => {
    if (!notice || focusedNotice.current === notice) return;
    focusedNotice.current = notice;
    noticeRef.current?.focus();
  }, [notice]);

  const needsPerson = sites.map((site) => site.most_recent).filter((scan) => scan.can_continue && scan.continue_sign_in);

  if (!running && waiting.length === 0 && needsPerson.length === 0 && !notice) return null;
  return (
    <div className="mb-6">
      {/* Always mounted while this shows, so a change is announced. */}
      <StatusMessage
        ref={noticeRef}
        tabIndex={-1}
        className={cn(
          "text-sm text-fg focus:outline-none focus-visible:ring-2 focus-visible:ring-umich-blue",
          notice && "mb-3 rounded-xs border border-edge bg-umich-blue/[0.08] px-4 py-3",
        )}
      >
        {notice}
      </StatusMessage>
      {running && (
        <RunningScanBanner
          scan={running}
          carriedOn={Boolean(queue.data?.running_carried_on) && queue.data?.running_scan_id === running.id}
        />
      )}
      {waiting.length > 0 && (
        <section aria-labelledby="waiting-scans-heading" className={cn(running && "mt-3")}>
          <h2 id="waiting-scans-heading" className="sr-only">
            Scans waiting to start
          </h2>
          <ol className="flex flex-col gap-3">
            {waiting.map((scan) => (
              <li key={scan.id}>
                <WaitingScanBar scan={scan} onCancelled={setCancelled} />
              </li>
            ))}
          </ol>
          <p className="mt-2 text-xs text-fg-muted">
            Waiting scans start one at a time, in this order. {WAITING_KEPT}
            {running && <> {RUNNING_AT_QUIT}</>}
          </p>
        </section>
      )}
      {needsPerson.length > 0 && (
        <section
          aria-labelledby="needs-sign-in-heading"
          className={cn((running || waiting.length > 0) && "mt-3")}
        >
          <h2 id="needs-sign-in-heading" className="sr-only">
            Scans that need you to sign in again
          </h2>
          <ul className="flex flex-col gap-3">
            {needsPerson.map((scan) => (
              <li key={scan.id}>
                <Card className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 p-4">
                  <div className="min-w-0 flex-1 basis-72">
                    <p className="break-words text-sm text-fg">
                      Not finished: <strong>{siteLabel(scan.address)}</strong> (report #{scan.id})
                    </p>
                    <p className="mt-1 text-xs text-fg-muted">
                      {scan.continue_sign_in && NEEDS_SIGN_IN[scan.continue_sign_in]}
                    </p>
                  </div>
                  <ContinueScanButton scanId={scan.id} site={siteLabel(scan.address)} />
                </Card>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

/**
 * One scan waiting to start: what it will scan, its place in line, and
 * Cancel scan. See RunningScanNotice for why it looks like this.
 */
function WaitingScanBar({ scan, onCancelled }: { scan: WaitingScan; onCancelled: (text: string) => void }) {
  const queryClient = useQueryClient();
  const site = siteLabel(scan.address);
  const cancel = useMutation({
    mutationFn: () => api.cancelWaitingScan(scan.id),
    onSuccess: () => onCancelled(`Cancelled the waiting scan of ${site}. It will not start.`),
    // Gone either way (cancelled, or started meanwhile): the line is read again.
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["scans"] }),
  });
  return (
    <Card className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 p-4">
      <div className="min-w-0 flex-1 basis-72">
        <p className="flex items-center gap-2 text-sm text-fg">
          <span className="inline-block h-2 w-2 shrink-0 rounded-full border border-fg-muted" aria-hidden />
          <span className="min-w-0 break-words">
            {waitingVerb(scan)} <strong>{site}</strong>
            {scan.continues_report !== null && <> (report #{scan.continues_report})</>}
            {" · "}
            {waitingPlace(scan.place)}
          </span>
        </p>
        {!scan.kept_if_axcess_quits && <p className="mt-1 text-xs text-fg-muted">{WAITING_SIGN_IN_FORGOTTEN}</p>}
        {cancel.error && (
          <p className="mt-2 text-xs text-sev-critical" role="alert">
            {cancel.error instanceof Error ? cancel.error.message : String(cancel.error)}
          </p>
        )}
      </div>
      <Button
        variant="link"
        className="text-sm font-semibold"
        aria-disabled={cancel.isPending || undefined}
        onClick={() => {
          if (cancel.isPending) return;
          const ok = confirmDestructive(
            `Cancel the waiting scan of ${site}?\n\nIt will not start, and Axcess does not keep its settings.`,
          );
          if (ok) cancel.mutate();
        }}
      >
        {cancel.isPending ? "Cancelling…" : "Cancel scan"}
        <span className="sr-only"> of {site}</span>
      </Button>
    </Card>
  );
}

/**
 * The scan running now, with how far it has got: a percent first, then the page counts it comes from. It refreshes while the
 * scan runs. The bar is decoration: the sentence above says the same in words.
 *
 * While the scan waits for its site to answer, usually because the internet
 * connection was lost (audit/crawler/connection.py), the sentence starts
 * "Waiting for the connection to" instead of "Scanning", and the dot stops
 * pulsing: the pulse says pages are moving, and none are. Read from the
 * scan's progress, which this banner refreshes every few seconds, and from
 * the list's own flag until the first refresh arrives. The reason and what
 * happens next are on the scan's page, one link away ("View progress"), so
 * the banner stays one line. A scan that waits for a person at a bot check
 * (audit/crawler/bot_check_pause.py) starts "Waiting for you at a bot check
 * on": it does not go on by itself, so the banner says who it waits for.
 */
function RunningScanBanner({ scan, carriedOn }: { scan: ScanSummary; carriedOn: boolean }) {
  const { data } = useScanQuery(scan.id, { refetchInterval: PROGRESS_REFRESH_MS });
  const progress = data?.progress;
  // Out of the page limit when that is smaller than the pages found, as on
  // the scan's own page (checkedShare).
  const share = checkedShare(progress, pageLimitOf(data?.coverage));
  const { found, percent } = share;
  const held = scanHold(scan, progress);
  return (
    <Card className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 bg-umich-blue/10 p-4">
      <div className="min-w-0 flex-1 basis-72">
        <p className="flex items-center gap-2 text-sm text-fg">
          <span
            className={cn(
              "inline-block h-2 w-2 shrink-0 rounded-full bg-umich-maize",
              !held && "animate-pulse motion-reduce:animate-none",
            )}
            aria-hidden
          />
          <span className="break-all">
            {held === "bot_check"
              ? "Waiting for you at a bot check on"
              : held
                ? "Waiting for the connection to"
                : "Scanning"}{" "}
            <strong>{siteLabel(scan.address)}</strong>
            {found > 0 && (
              <>
                {" · "}
                <strong className="tabular-nums">{percent}%</strong> checked
                <span className="text-fg-muted"> ({checkedCountText(share)})</span>
              </>
            )}
          </span>
        </p>
        {carriedOn && (
          <p className="mt-1 text-xs text-fg-muted">
            Axcess closed during this scan, so it carried on when Axcess opened again.
          </p>
        )}
        {found > 0 && (
          <div className="mt-2 h-1.5 w-full max-w-md overflow-hidden rounded-full bg-border" aria-hidden>
            <div className="h-full rounded-full bg-umich-blue" style={{ width: `${percent}%` }} />
          </div>
        )}
      </div>
      <Link
        to={`/scans/${scan.id}`}
        className="text-sm font-semibold text-umich-blue underline underline-offset-2"
      >
        View progress<span className="sr-only"> of the scan of {siteLabel(scan.address)}</span>
      </Link>
    </Card>
  );
}

/** How often the banner refreshes its count while the scan runs. */
const PROGRESS_REFRESH_MS = 3_000;
