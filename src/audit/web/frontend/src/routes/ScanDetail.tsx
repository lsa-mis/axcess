/**
 * A report's own URL: progress while it runs, why it stopped if it failed,
 * and the report itself once it finishes.
 *
 * This route has three faces. Running shows the progress panel and a cancel
 * control. A scan that saved pages redirects to its Issues table, however it
 * ended: completed, stopped or failed. A scan stopped after 100 pages is as
 * much a report as one that completed at a 10-page limit, so it is no longer
 * held on a "Partial report" card (the developer's decision, 2026-11-14);
 * the report says how it ended and how many pages it found and visited
 * (ReportSummary). A scan that ended before saving any page shows why and
 * offers a retry. The Issues table is where a report opens: it used to have an Overview tab of its own here; its
 * numbers now sit above the table (``ReportSummary``) and what was checked
 * under it (``ReportCoverageNote``). The
 * redirect keeps every existing ``/scans/:id`` link working, and a scan that
 * finishes while the reader watches lands them on its report.
 *
 * The mutations here are the scan's lifecycle actions -- cancel, retry --
 * and each has to reconcile the cache by hand afterwards, since they change
 * records other screens are already showing.
 */
import { Navigate, useNavigate, useParams } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import { RETRY } from "../components/newScan/copy";
import { PUBLIC_DEFAULTS, quickRetrySettings } from "../components/newScan/scanPolicy";
import { BlockedScanNotice } from "../components/ReportSummary";
import { SignInScanNote } from "../components/LocalLoginScan";
import ScanProgressView from "../components/ScanProgress";
import {
  Button,
  Card,
  LinkButton,
  PageHeader,
} from "../components/ui";
import { withoutUserinfo } from "../components/ReportCrumb";
import { scanStatusLabel, isReport } from "../lib/terms";
import { useAddressFlag } from "../hooks/useAddressFlag";
import { useScanQuery } from "../hooks/useScanQuery";
import { useShowWaitingScan } from "../hooks/useScanQueue";

export default function ScanDetailRoute() {
  const { scanId } = useParams<{ scanId: string }>();
  const id = Number(scanId);
  const qc = useQueryClient();
  const navigate = useNavigate();
  // Paused updates are in the address (`?updates=paused`), so a reload, a
  // link or `axcess open` keeps them paused rather than starting them again
  // behind the reader's back (useAddressFlag; plan step 11). On is the bare
  // address, the way a scan opens.
  const [paused, setPaused] = useAddressFlag("updates", "paused");
  const liveUpdates = !paused;

  // Polls only while the scan is actually running, and only in a visible
  // tab. Shares the report summary cache entry with the gate and every
  // other report route; see useScanQuery.
  const { data, isLoading, error, isFetching } = useScanQuery(id, {
    refetchInterval: (query) =>
      liveUpdates && query.state.data?.status === "running" ? 2000 : false,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: false,
  });
  // Invalidating on the `["scan", id]` prefix reaches the identity-
  // partitioned key the shared hook actually uses. Do not narrow it to an
  // exact key here without reading useScanQuery first.
  const cancel = useMutation({
    mutationFn: () => api.cancelScan(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["scan", id] }),
  });
  // Two ways back from a scan that failed or was stopped, each saying what
  // it does ("Retry with balanced settings" left readers asking whether
  // their settings were kept; they were not):
  //
  // - "Change settings first" opens New scan with this scan's own
  //   settings filled in (`from=`), the path that keeps what they chose.
  // - "Scan again with faster settings" re-submits the same address at
  //   once with the default profile and Click-Through off
  //   (`quickRetrySettings`), which finishes
  //   quickly enough to show whether the site can be scanned at all. It
  //   keeps the WCAG version the report was audited against. A login scan
  //   has no quick retry: it cannot run without someone signing in.
  //
  // The settings query also says which tab the scan belongs to. A report it
  // cannot describe (a protected report, an older row) still gets an edit
  // link, prefilled with the address only.
  const previousSettings = useQuery({
    queryKey: ["scan-settings", id],
    queryFn: () => api.getScanSettings(id),
    enabled: Boolean(data) && data?.status !== "running",
    retry: false,
    staleTime: Infinity,
  });
  const loginScan = previousSettings.data?.mode === "login";
  const showWaitingScan = useShowWaitingScan();
  // A retry may produce a new scan id. When it does, navigate to it,
  // replacing history so Back does not return to a report that is now
  // superseded.
  const quickRetry = useMutation({
    mutationFn: () =>
      api.createScan(
        // A report loaded without a version falls back to the new-scan default.
        quickRetrySettings(data?.seed_url ?? "", data?.wcag_version ?? PUBLIC_DEFAULTS.wcag_version),
      ),
    onSuccess: async (result) => {
      // Another scan runs: the retry waits in line, with no report yet,
      // and Reports lists it, as for New scan (useShowWaitingScan).
      if (result.waiting) {
        showWaitingScan(result.waiting);
        return;
      }
      setPaused(false);
      qc.removeQueries({ queryKey: ["issues", id] });
      await qc.invalidateQueries({ queryKey: ["scan", id] });
      await qc.invalidateQueries({ queryKey: ["scans"] });
      if (result.scan_id !== id) navigate(`/scans/${result.scan_id}`, { replace: true });
    },
  });

  if (error) {
    return (
      <Card className="p-4 text-sm text-sev-critical" role="alert">
        {error instanceof Error ? error.message : String(error)}
      </Card>
    );
  }
  if (isLoading || !data) return <div className="text-fg-muted">Loading the scan…</div>;

  if (data.status === "running") {
    // A sign-in scan's note sits above its progress (SignInScanNote): where
    // its browser is and what keeps it going. Nothing for any other scan.
    return (
      <>
        <SignInScanNote scanId={data.id} />
        <ScanProgressView
        scan={data}
        cancel={cancel}
        liveUpdates={liveUpdates}
        isFetching={isFetching}
        onToggleLiveUpdates={() => setPaused(liveUpdates)}
        />
      </>
    );
  }

  if (isReport(data)) {
    // The status may be a copy saved before the scan went on (Continue scan,
    // or a scan that carried on by itself): leaving on it opened Issues in
    // the middle of a run, where nothing says that it runs (2026-12-24). So
    // the report opens only once the server has said that the scan ended.
    if (isFetching) return <div className="text-fg-muted">Loading the scan…</div>;
    return <Navigate replace to={`/scans/${data.id}/issues`} />;
  }

  return (
    <>
      <PageHeader title={`Report #${data.id}`} subtitle={withoutUserinfo(data.seed_url)} />

      {data.blocked && (
        <BlockedScanNotice scanId={data.id} blocked={data.blocked} />
      )}

      <Card className="p-5">
        <h2 className="font-semibold text-fg">No report was produced</h2>
        <p className="mt-1 text-sm text-fg-muted">
          This scan ended with the status{" "}
          <strong>{scanStatusLabel(data.status, data.can_continue)}</strong> before any page
          finished. Axcess did not create a report.
        </p>
        {data.failure_reason && (
          <p className="mt-3 rounded-xs border border-edge bg-sev-critical-bg p-3 text-sm text-sev-critical">
            <strong>Why it failed:</strong> {data.failure_reason}
          </p>
        )}
        {quickRetry.error && (
          <p className="mt-3 text-sm text-sev-critical" role="alert">
            Axcess could not start this scan again: {quickRetry.error.message}
          </p>
        )}
        {/* Each action is one row of the same shape: a button of one width
            and, beside it, what it does, so the choice is made on the words
            and not on a guess at "balanced" (W3C COGA, "Making Content
            Usable": the same kind of thing looks and works the same way).
            One primary button per card, the likeliest next step: with no
            report there is nothing to review, so changing the settings
            leads, and the quick retry follows as a secondary button. */}
        <ul className="mt-4 flex flex-col gap-4">
          <li className="flex flex-col gap-1.5 sm:flex-row sm:items-start sm:gap-4">
            <LinkButton
              to={
                previousSettings.data
                  ? `/scans/new?${loginScan ? "mode=login&" : ""}from=${data.id}`
                  : `/scans/new?url=${encodeURIComponent(data.seed_url)}`
              }
              variant="primary"
              aria-describedby="retry-edit-hint"
              className="shrink-0 sm:w-56"
            >
              {RETRY.edit}
            </LinkButton>
            <p id="retry-edit-hint" className="text-sm text-fg-muted sm:pt-2">
              {RETRY.editHint}
            </p>
          </li>
          {!loginScan && (
            <li className="flex flex-col gap-1.5 sm:flex-row sm:items-start sm:gap-4">
              <Button
                type="button"
                onClick={() => quickRetry.mutate()}
                disabled={quickRetry.isPending}
                aria-describedby="retry-quick-hint"
                className="shrink-0 sm:w-56"
              >
                {quickRetry.isPending ? RETRY.quickPending : RETRY.quick}
              </Button>
              <p id="retry-quick-hint" className="text-sm text-fg-muted sm:pt-2">
                {RETRY.quickHint}
              </p>
            </li>
          )}
        </ul>
      </Card>
    </>
  );
}
