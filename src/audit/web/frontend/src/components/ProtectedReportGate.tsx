import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Navigate, useParams } from "react-router";
import { api } from "../api/client";
import { useProtectedIdentityContext } from "../hooks/useProtectedIdentityContext";
import { scanQueryKey } from "../hooks/useScanQuery";
import ReportUnavailable from "./ReportUnavailable";

/**
 * Keep protected reports on their separate, permission-aware workflow.
 *
 * The browser API already rejects protected evidence for an unauthenticated
 * caller. This gate is the complementary UX control: it prevents a valid
 * protected user from landing on public-report navigation and export controls
 * that are intentionally unavailable for their report.
 */
export default function ProtectedReportGate({ children }: { children: ReactNode }) {
  const { scanId } = useParams<{ scanId: string }>();
  const id = Number(scanId);
  const validId = Number.isSafeInteger(id) && id > 0;
  const protectedIdentity = useProtectedIdentityContext();
  // This gate has to perform one generic lookup so legacy /scans/:id links
  // can redirect protected reports. Partition even that tiny response by the
  // current opaque proxy identity. A changed proxy session therefore cannot
  // reuse a prior user's cached protection summary to decide this gate.
  const identityPartition =
    protectedIdentity.fingerprint ?? "identity-context-unavailable";
  const scan = useQuery({
    // Same key the report routes use, via scanQueryKey. They render inside
    // this gate, so they read this entry from cache instead of fetching the
    // record a second time.
    queryKey: scanQueryKey(id, identityPartition),
    queryFn: () => api.getScan(id),
    // Wait for a pending identity assertion. If protected identity is not
    // configured at all, its failed response makes this query available so
    // ordinary public reports remain usable. A lookup that has failed stays
    // enabled: turned off and on again by each repeat of the identity check,
    // it would be asked again every 15 seconds (see below).
    enabled: (query) =>
      validId && (!protectedIdentity.isChecking || query.state.status === "error"),
    // Asked once for each report and identity, not again after every identity
    // check. The check repeats every 15 seconds, and with the app's usual 5
    // seconds each repeat also fetched the report again for every screen that
    // shares this entry. So "Pause live updates" on a running scan did not
    // pause: the numbers kept moving, Orca broke into the reading with "42%
    // checked", and the page left for the report when the scan ended (heard
    // 2026-12-08; SC 2.2.2 Pause, Stop, Hide, Level A). A screen that wants
    // fresh numbers asks for them itself (ScanDetail). A new identity is a
    // new key, and an invalidated entry is still fetched again.
    staleTime: Infinity,
  });
  const isKnownPublicReport = scan.data !== undefined && scan.data.protection === undefined;

  if (!validId) return <>{children}</>;
  // A background identity refresh must continue to hide an authorized
  // protected report, but it must not unmount a report already established
  // as public. Unmounting every public report on the 15-second identity poll
  // collapsed long issue tables and reset the reader's scroll position. Nor
  // may it unmount "Report not found", which holds nothing to protect: the
  // card was read out again every 15 seconds and its button lost focus (heard
  // with Orca, 2026-12-08; SC 2.4.3 Focus Order, Level A). A new identity is a
  // new key, so it is still looked up afresh.
  if (
    scan.isLoading ||
    (protectedIdentity.isChecking && !isKnownPublicReport && !scan.error)
  ) {
    return <p className="text-sm text-fg-muted" aria-live="polite">Loading report…</p>;
  }
  if (scan.error) {
    return <ReportUnavailable error={scan.error} />;
  }
  if (scan.data?.protection?.mode === "protected") {
    if (protectedIdentity.error || !protectedIdentity.isReady) {
      return <ReportUnavailable error={protectedIdentity.error} access />;
    }
    return <Navigate to={`/scans/${id}/protected`} replace />;
  }
  return <>{children}</>;
}
