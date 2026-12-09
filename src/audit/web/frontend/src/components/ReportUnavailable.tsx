import { useEffect } from "react";
import { ApiError } from "../api/client";
import { useBriefMessage } from "../hooks/useBriefMessage";
import { EmptyState, LinkButton, StatusMessage } from "./ui";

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
 * It is also said when it appears, because it arrives after "Loading
 * report…", when focus is already elsewhere (SC 4.1.3 Status Messages, Level
 * AA): the title and the sentence, once, from a message of its own. Rejected:
 * the whole card as an alert, as it was for a day. An alert is for a short
 * message, not for a page with a heading and a button: Orca read all of it
 * again each time the reader moved into the card, and "read everything"
 * stopped in front of it (heard 2026-12-08).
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
  return <PageUnavailable title={title} message={message} to="/scans" goTo="Go to Reports" />;
}

/**
 * The same card for one page of a report that is there: an issue type or a
 * page's screenshots that are not part of it. Until 2026-12-08 those cards
 * said nothing when they appeared, and their heading was an h2 with no h1
 * above it.
 */
export function PageUnavailable({ title, message, to, goTo }: {
  title: string;
  message: string;
  to: string;
  /** The button's words: the place it goes. */
  goTo: string;
}) {
  const [said, say] = useBriefMessage();
  useEffect(() => say(`${title}. ${message}`), [title, message, say]);
  return (
    <>
      <EmptyState
        level={1}
        title={title}
        message={message}
        action={
          <LinkButton to={to} variant="primary">
            {goTo}
          </LinkButton>
        }
      />
      {/* After the card, so the page still starts with its heading. */}
      <StatusMessage className="sr-only">{said}</StatusMessage>
    </>
  );
}

/**
 * An issue type's details that did not load. "Not found" only when the server
 * said so: until 2026-12-08 any failure said the issue type "may have been
 * fixed", which nobody knew.
 */
export function IssueTypeUnavailable({ error, scanId }: { error: unknown; scanId: number }) {
  if (!(error instanceof ApiError && error.status === 404)) return <ReportUnavailable error={error} />;
  return (
    <PageUnavailable
      title="Issue type not found"
      message={
        "This issue type is not part of this report. It may have been fixed, " +
        "or the link may be out of date. Go back to the Issues table to find it."
      }
      to={`/scans/${scanId}/issues`}
      goTo="Back to the Issues table"
    />
  );
}
