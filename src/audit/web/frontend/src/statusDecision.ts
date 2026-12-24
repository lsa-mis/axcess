import type { QueryClient } from "@tanstack/react-query";
import type { FindingStatus } from "./api/types";
import { STATUS_LABEL } from "./lib/terms";

/**
 * What shows an occurrence's status, its answer in the page inspector, or a
 * count of either, by the first part of its query's key.
 */
const SHOWS_DECISIONS = [
  "a11y-by-rule",
  "a11y-drill",
  "a11y-rollup",
  "confirmed-problems", // what the page inspector offers for "a repeat of"
  "export-options", // how large each file is, which follows from the answers
  "finding",
  "findings",
  "grouped-findings",
  "issue-detail",
  "issues",
];

/**
 * After a person sets a status or an answer, load again whatever shows either.
 *
 * "Not a problem" is both (``src/audit/occurrence_reviews.py``), so a screen
 * left alone could show the old one for as long as its data counts as fresh
 * (main.tsx). What is on screen loads now, the rest when it is next opened.
 *
 * A page's evidence always waits until then: the inspector draws its
 * highlights again when that data changes, which would move the saved page
 * under the reader.
 */
export function decisionsChanged(queryClient: QueryClient): void {
  for (const name of SHOWS_DECISIONS) void queryClient.invalidateQueries({ queryKey: [name] });
  void queryClient.invalidateQueries({ queryKey: ["page-evidence"], refetchType: "none" });
}

export const RATIONALE_REQUIRED_STATUSES = new Set<FindingStatus>([
  "in_progress",
  "remediated",
  "accepted_risk",
  "false_positive",
]);

/**
 * Compatibility prompt for specialized evidence drill-downs.
 *
 * The expert-first Review queue uses a full inline rationale field. Older
 * drill-downs still need a bounded way to satisfy the same audit-history
 * contract without silently failing their existing status controls.
 */
export function requestStatusRationale(
  status: FindingStatus,
  subject: string,
): string | null {
  if (!RATIONALE_REQUIRED_STATUSES.has(status)) return "";
  const response = window.prompt(
    `Explain why ${subject} should be marked “${STATUS_LABEL[status]}”. ` +
      "Say what evidence you looked at and why you decided this.",
  );
  if (response === null) return null;
  const rationale = response.trim();
  if (!rationale) {
    window.alert("You need to give a reason. The status was not changed.");
    return null;
  }
  return rationale;
}
