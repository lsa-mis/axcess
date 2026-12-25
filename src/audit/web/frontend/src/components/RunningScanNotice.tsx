import { Link } from "react-router";
import { checkedCountText, checkedShare } from "../lib/scanProgress";
import type { ScanSummary, SiteGroup } from "../api/types";
import { siteLabel } from "./ReportCrumb";
import { Card, StatusMessage } from "./ui";
import { cn } from "../lib/cn";
import { useScanQuery } from "../hooks/useScanQuery";

/**
 * The Reports page's notice of a scan that is running now, with how far it
 * has got, above the table. Nothing when no scan is running.
 *
 * Until 2026-10-30 this was the "Last scanned" card, with the newest
 * completed site in large type and "Open latest scan", and this banner above
 * it. The developer removed the card: the table's first row is that site,
 * with the same link (routes/Scans.tsx). The running scan stays, since the
 * table shows a running scan only once its site is opened.
 *
 * It can come while the reader is on the page: the `axcess` command, an AI
 * agent or another window can start a scan, and Reports loads its list again
 * every few seconds (LIST_REFRESH_MS there). So a screen reader hears of it,
 * politely and once for each scan (WCAG 2.2 SC 4.1.3 Status Messages, Level
 * AA). That status is always here, empty while nothing runs, because one that
 * comes together with its words may not be read. The report's number is in it
 * so that the words are new for each scan: when one scan of a site follows
 * another within those seconds, the same words would be read once for both.
 * Rejected: the banner itself as the status. Its page count changes every few
 * seconds, and each change would be read out.
 */
export default function RunningScanNotice({ sites }: { sites: SiteGroup[] }) {
  const running = sites.flatMap((site) => site.scans).find((scan) => scan.status === "running");
  return (
    <>
      <StatusMessage className="sr-only">
        {running &&
          `A scan of ${siteLabel(running.seed_url)} is running. It makes report #${running.id}.`}
      </StatusMessage>
      {running && (
        <div className="mb-6">
          <RunningScanBanner scan={running} />
        </div>
      )}
    </>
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
 * the banner stays one line.
 */
function RunningScanBanner({ scan }: { scan: ScanSummary }) {
  const { data } = useScanQuery(scan.id, { refetchInterval: PROGRESS_REFRESH_MS });
  const progress = data?.progress;
  // Out of the page limit when that is smaller than the pages found, as on
  // the scan's own page (checkedShare).
  const share = checkedShare(progress, data?.coverage.page_limit);
  const { found, percent } = share;
  const held = progress ? progress.stage === "waiting_for_connection" : Boolean(scan.waiting_for_connection);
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
            {held ? "Waiting for the connection to" : "Scanning"} <strong>{siteLabel(scan.seed_url)}</strong>
            {found > 0 && (
              <>
                {" · "}
                <strong className="tabular-nums">{percent}%</strong> checked
                <span className="text-fg-muted"> ({checkedCountText(share)})</span>
              </>
            )}
          </span>
        </p>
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
        View progress<span className="sr-only"> of the scan of {siteLabel(scan.seed_url)}</span>
      </Link>
    </Card>
  );
}

/** How often the banner refreshes its count while the scan runs. */
const PROGRESS_REFRESH_MS = 3_000;
