import { ApiError } from "../api/client";
import { EmptyState, LinkButton } from "./ui";

/**
 * The whole page when a report cannot be shown: what happened as the page's
 * heading, what to do, and one way on.
 *
 * The report gate and the scan page showed one red sentence in a card, "Scan
 * not found", with no heading and nothing to press, while Pages visited and
 * Documents had this screen, each with its own copy. A screen reader user who
 * moves by heading found nothing on those pages (heard with Orca,
 * 2026-12-08). One screen for all of them, at the developer's request
 * (2026-12-08). SC 2.4.6 Headings and Labels and SC 3.2.4 Consistent
 * Identification (both Level AA).
 *
 * An alert, as the red sentence was: the page arrives after "Loading
 * report…", and focus is already elsewhere (SC 4.1.3 Status Messages, Level
 * AA).
 */
export default function ReportUnavailable({ error, access = false }: {
  error: unknown;
  /** The report is there; whether this person may open it is not known. */
  access?: boolean;
}) {
  const details = error instanceof Error ? error.message : null;
  const [title, message] = access
    ? [
        "Axcess could not confirm your access",
        details ??
          "Axcess could not confirm your access to sign-in scans. Try again, or ask your administrator.",
      ]
    : error instanceof ApiError && error.status === 404
      ? [
          "Report not found",
          "This report is not in Axcess. It may have been deleted, or the link may be out of date.",
        ]
      : [
          "This report could not load",
          `Nothing in the saved report has changed. Reload the page to try again.${details ? ` Details: ${details}` : ""}`,
        ];
  return (
    <div role="alert">
      <EmptyState
        level={1}
        title={title}
        message={message}
        action={
          <LinkButton to="/scans" variant="primary">
            Go to Reports
          </LinkButton>
        }
      />
    </div>
  );
}
