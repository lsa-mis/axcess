import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useScanQueue } from "../hooks/useScanQueue";
import { FRAMED } from "../lib/framed";
import { Card, LinkButton, ScanStatusBadge, StatusMessage } from "./ui";

/**
 * On every page of a report whose scan still runs: a "Scanning" badge, that
 * the numbers will change, and a button to the scan's progress (the
 * developer's request, 2026-12-24).
 *
 * - Why: a report can be read while its scan runs, and nothing on its pages
 *   said so. Someone could take the numbers for the result, or export them
 *   (Nielsen Norman Group, "Visibility of System Status",
 *   https://www.nngroup.com/articles/visibility-system-status/). Rejected:
 *   closing the report until the scan ends. A scan can take hours, what it
 *   found is real, and a continued report had results before this run.
 * - In ReportHeader, so it is in one place on every report page (SC 3.2.3
 *   Consistent Navigation, Level AA): under the tabs, which stay right
 *   under the trail, and above the title and its numbers.
 * - It looks like the running scan's bar on Reports, with the badge the
 *   Reports table uses, and its button has that bar's words, "View
 *   progress", since it goes to the same place (SC 3.2.4 Consistent
 *   Identification, Level AA). The badge does not pulse here: the note stays
 *   beside text someone is reading (SC 2.2.2 Pause, Stop, Hide, Level A).
 *   The button is raised (`btn-raised`): grey on this tint looked switched off.
 * - The page's numbers do not move while it is read: a table that grows and
 *   reorders by itself loses the reader's place. When the scan ends, the
 *   page loads its final results once, and the note says so in a status
 *   message (SC 4.1.3 Status Messages, Level AA). If the button had focus,
 *   focus goes to that message, not to the top of the page (SC 2.4.3 Focus
 *   Order, Level A).
 * - The scan queue says which scan runs, not the report's own record: that
 *   record also holds the "Pages visited" count, and refreshing it alone
 *   would put new pages beside old issue counts.
 * - A panel of Compare reports has no button: it would open the progress
 *   inside the panel.
 */
export default function StillScanningNote({ scanId }: { scanId: number }) {
  const queryClient = useQueryClient();
  const queue = useScanQueue();
  const running = queue.data ? queue.data.running_scan_id === scanId : null;
  const [shown, setShown] = useState<{ scanId: number; as: "running" | "ended" } | null>(
    running ? { scanId, as: "running" } : null,
  );
  const note = useRef<HTMLDivElement>(null);
  const message = useRef<HTMLElement>(null);
  const as = shown?.scanId === scanId ? shown.as : null;

  useEffect(() => {
    if (running && as !== "running") setShown({ scanId, as: "running" });
    if (running === false && as === "running") {
      if (note.current?.contains(document.activeElement)) message.current?.focus();
      setShown({ scanId, as: "ended" });
      // Everything kept for this report: each key holds its number second.
      void queryClient.invalidateQueries({ predicate: ({ queryKey }) => queryKey[1] === scanId });
    }
  }, [running, as, scanId, queryClient]);

  if (as === null) return null;
  return (
    <Card className="mt-5 bg-umich-blue/10 p-4">
      <div ref={note} className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
        <div className="flex min-w-0 flex-1 basis-72 flex-wrap items-center gap-x-3 gap-y-2">
          {as === "running" && <ScanStatusBadge value="running" still />}
          <StatusMessage ref={message} tabIndex={-1} className="text-sm text-fg">
            {as === "running"
              ? "This scan is still running, so these numbers will change."
              : "The scan has ended. This page now shows its final numbers."}
          </StatusMessage>
        </div>
        {as === "running" && !FRAMED && (
          <LinkButton to={`/scans/${scanId}`} className="btn-raised shrink-0">
            View progress
          </LinkButton>
        )}
      </div>
    </Card>
  );
}
