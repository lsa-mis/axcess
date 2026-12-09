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

/**
 * One item of a report that cannot be shown: an image or a document of its
 * tab. "Image not found" or "This image could not load", with the reason and
 * a way back to its tab. The two pages had one copy each: a card that was
 * never said for "not found", and one red sentence with no heading for any
 * other failure, with focus on nothing (heard 2026-12-09). Round 1's answer
 * 3: a heading, the reason and a next step. SC 2.4.6 Headings and Labels and
 * SC 4.1.3 Status Messages (both Level AA).
 */
export function ItemUnavailable({ error, thing, to, goTo }: {
  error: unknown;
  /** "image" or "document": the word in the title and the message. */
  thing: string;
  to: string;
  goTo: string;
}) {
  const missing = error instanceof ApiError && error.status === 404;
  const details = error instanceof Error ? ` Details: ${error.message}` : "";
  return (
    <PageUnavailable
      title={missing ? `${thing[0].toUpperCase()}${thing.slice(1)} not found` : `This ${thing} could not load`}
      message={
        missing
          ? `This ${thing} is not part of this report. The link may be out of date.`
          : `Nothing in the saved report has changed. Reload the page to try again.${details}`
      }
      to={to}
      goTo={goTo}
    />
  );
}

/**
 * A sign-in scan address whose number is not a report number, such as
 * /scans/0/protected. The three sign-in pages each said this as one red
 * sentence with no heading and nothing to press, and the sign-in scan page put
 * it under its own heading (round 4, 2026-12-09). The same screen as a report
 * that is not there, with the same words they had. SC 2.4.6 Headings and
 * Labels and SC 3.2.4 Consistent Identification (both Level AA).
 */
export function BadSignInScanNumber() {
  return (
    <PageUnavailable
      title="Report not found"
      message="This sign-in scan number is not valid. Check the address, or open the report from Reports."
      to="/scans"
      goTo="Go to Reports"
    />
  );
}
