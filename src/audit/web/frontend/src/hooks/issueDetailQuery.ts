import { api } from "../api/client";

/**
 * One issue type's details, asked for the same way everywhere.
 *
 * The breadcrumb, the page heading and the list of pages all need them on one
 * screen. React Query makes one request of them only while the key is the
 * same, and two of the six places had lost its last part, so those screens
 * asked twice. For ``useQuery`` and ``useQueries``: spread it, and add
 * ``enabled``.
 */
export function issueDetailQuery(scanId: number, issueKey: string) {
  return {
    queryKey: ["issue-detail", scanId, issueKey, "occurrences_desc"],
    queryFn: () => api.getIssueDetail(scanId, issueKey, "occurrences_desc"),
  };
}
