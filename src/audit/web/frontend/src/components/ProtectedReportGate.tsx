import { useDeferredValue, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Navigate, useParams } from "react-router";
import { api } from "../api/client";
import { useProtectedIdentityContext } from "../hooks/useProtectedIdentityContext";
import { scanQueryKey } from "../hooks/useScanQuery";
import { Card, StatusMessage } from "./ui";

/**
 * Keep protected reports on their separate, permission-aware workflow.
 *
 * The browser API already rejects protected evidence for an unauthenticated
 * caller. This gate is the complementary UX control: it prevents a valid
 * protected user from landing on public-report navigation and export controls
 * that are intentionally unavailable for their report.
 *
 * A public report stays on screen when a refresh fails, or a check of who is
 * asking does: an error here means that there is nothing to show
 * (hooks/reportRefresh.ts).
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
    // ordinary public reports remain usable.
    enabled: validId && !protectedIdentity.isChecking,
  });
  const isKnownPublicReport = scan.data !== undefined && scan.data.protection === undefined;
  // The first report opened in a window waits for two things: its record, and
  // then the code of the screen behind this gate. Deferred, "Loading report…"
  // stays for both, and the screen shows as soon as its code is here. Shown as
  // soon as the record came, the screen had no code yet, so "Loading page…"
  // (App.tsx) took over, and React holds back whatever follows such a message
  // until it has been up for 300 ms: the rows showed after about 380 ms, not 90.
  // One wait, one message (W3C COGA, "Making Content Usable",
  // https://www.w3.org/TR/coga-usable/, paraphrased: do not distract people
  // from what they came to do). Rejected: fetching the report screens' code
  // ahead of time. It loads screens a reader may never open, and when the
  // code is the slower of the two, both messages and the wait are back.
  const mayOpen = useDeferredValue(isKnownPublicReport);
  const loading = <StatusMessage className="text-sm text-fg-muted">Loading report…</StatusMessage>;

  if (!validId) return <>{children}</>;
  // A background identity refresh must continue to hide an authorized
  // protected report, but it must not unmount a report already established
  // as public. Unmounting every public report on the 15-second identity poll
  // collapsed long issue tables and reset the reader's scroll position.
  if (scan.isLoading || (protectedIdentity.isChecking && !isKnownPublicReport)) {
    return loading;
  }
  if (scan.error) {
    return (
      <Card className="p-4 text-sm text-sev-critical" role="alert">
        {scan.error instanceof Error
          ? scan.error.message
          : "This report could not be loaded. Go back to Reports and try again."}
      </Card>
    );
  }
  if (scan.data?.protection?.mode === "protected") {
    if (protectedIdentity.error || !protectedIdentity.isReady) {
      return (
        <Card className="p-4 text-sm text-sev-critical" role="alert">
          {protectedIdentity.error instanceof Error
            ? protectedIdentity.error.message
            : "Axcess could not confirm your access to sign-in scans. Try again, or ask your administrator."}
        </Card>
      );
    }
    return <Navigate to={`/scans/${id}/protected`} replace />;
  }
  if (!mayOpen) return loading;
  return <>{children}</>;
}
