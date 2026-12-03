import { Link, useLocation, useParams } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { ExternalLink } from "lucide-react";
import { api, blobUrl } from "../api/client";
import ConformanceBadge from "../components/ConformanceBadge";
import ReportHeader from "../components/ReportHeader";
import { Card, EmptyState, LinkButton, pageEvidencePath, StatusMessage } from "../components/ui";
import { issueInspectorPath } from "./IssuePages";
import { useScanQuery } from "../hooks/useScanQuery";
import { OPENS_NEW_WINDOW } from "../lib/terms";

/** The trail label for this view; ReportCrumb shows the same words. */
export const ISSUE_SCREENSHOTS_VIEW = "Issue screenshots";

/**
 * The screenshots of each occurrence of one issue type on one page
 * (``/scans/:id/issues/:key/pages/:pageId/screenshots``).
 *
 * The pages table links here from its screenshots column. This is a page
 * of its own in the current tab rather than a side panel: a panel needs
 * focus management and an escape route to be usable from the keyboard,
 * while a page is a plain navigation whose way back is the topbar trail,
 * which the link that opened it fed with ``?origin=&back=``.
 */
export default function IssuePageScreenshotsRoute() {
  const { scanId, issueKey, pageId } = useParams<{
    scanId: string;
    issueKey: string;
    pageId: string;
  }>();
  const id = Number(scanId);
  const key = decodeURIComponent(issueKey ?? "");
  const page = Number(pageId);
  const location = useLocation();

  const scanQuery = useScanQuery(id);
  const detailQuery = useQuery({
    queryKey: ["issue-detail", id, key, "occurrences_desc"],
    queryFn: () => api.getIssueDetail(id, key, "occurrences_desc"),
    enabled: Number.isFinite(id) && !!key,
  });

  if (scanQuery.error) {
    return (
      <Card className="p-4 text-sm text-sev-critical" role="alert">
        This report could not load. Nothing in the saved report has changed.
        Reload the page to try again.
      </Card>
    );
  }
  const pagesPath = `/scans/${id}/issues/${encodeURIComponent(key)}/pages`;
  const found = detailQuery.data?.pages.find((candidate) => candidate.page_id === page);
  if (detailQuery.error || (detailQuery.data && !found)) {
    return (
      <EmptyState
        title="Screenshots not found"
        message={
          "This page does not have this issue type in this report. It may have been fixed, " +
          "or the link may be out of date."
        }
        action={
          <LinkButton to={pagesPath} variant="primary">
            Back to pages with this issue type
          </LinkButton>
        }
      />
    );
  }
  if (!scanQuery.data || !detailQuery.data || !found) {
    return <StatusMessage className="text-sm text-fg-muted">Loading screenshots…</StatusMessage>;
  }

  const scan = scanQuery.data;
  const { row } = detailQuery.data;
  const isInformational = row.review_lane === "informational";
  const label = found.page_title?.trim() || found.page_url;
  const missing = Math.max(0, found.occurrence_count - found.screenshot_hashes.length);
  const here = `${location.pathname}${location.search}`;

  return (
    <>
      <ReportHeader
        scanId={scan.id}
        canCompare={scan.has_other_reports}
        title={
          <span className="flex flex-wrap items-center gap-2">
            {!isInformational && <ConformanceBadge level={row.conformance} />}
            <span>{row.title}</span>
          </span>
        }
        meta={
          <>
            <span className="font-semibold text-fg">{label}</span>
            {found.page_title?.trim() && (
              <>
                {" "}
                <span className="break-all">{found.page_url}</span>
              </>
            )}
            {" · "}
            {found.occurrence_count} occurrence{found.occurrence_count === 1 ? "" : "s"}
            {", "}
            {found.screenshot_hashes.length} with a screenshot
            {" · "}
            <a
              href={found.page_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 text-umich-blue underline underline-offset-2"
            >
              Open live page
              <ExternalLink className="h-3 w-3 shrink-0" aria-hidden />
              <span className="sr-only">, {OPENS_NEW_WINDOW}</span>
            </a>
            {" · "}
            <Link
              to={pageEvidencePath({
                scanId: scan.id,
                pageId: found.page_id,
                origin: ISSUE_SCREENSHOTS_VIEW,
                backTo: here,
              })}
              className="text-umich-blue underline underline-offset-2"
            >
              Page details
            </Link>
            {" · "}
            <Link
              to={issueInspectorPath({
                scanId: scan.id,
                pageId: found.page_id,
                issueKey: key,
                origin: ISSUE_SCREENSHOTS_VIEW,
                backTo: here,
              })}
              className="text-umich-blue underline underline-offset-2"
            >
              Inspect page
            </Link>
          </>
        }
      />

      <Card className="p-4">
        <h2 className="text-base font-semibold">Screenshots of each occurrence</h2>
        {found.screenshot_hashes.length === 0 ? (
          <p className="mt-2 text-sm text-fg-muted">
            Axcess could not find any of these occurrences on screen, so there are no screenshots.
          </p>
        ) : (
          <ul className="mt-3 grid list-none gap-3 p-0 md:grid-cols-2 xl:grid-cols-3">
            {found.screenshot_hashes.map((hash, index) => {
              const before = found.before_screenshot_hashes?.[index] ?? null;
              return (
                <li key={`${hash}-${index}`}>
                  {before ? (
                    // The form error check's occurrence: the form before and
                    // after its submit button was pressed, with nothing
                    // typed. The finding is a Not sure lead a person
                    // confirms, and what the press changed is the evidence:
                    // a field turned red with no words is the failure. One
                    // card, the two pictures stacked in reading order, each
                    // named in words above it, "Before" then "After", so the
                    // difference is not told by position or colour alone
                    // (SC 1.4.1 Use of Color, Level A; SC 1.3.3 Sensory
                    // Characteristics, Level A). Stacked rather than side by
                    // side, so each keeps the card's full width and a form
                    // stays readable (SC 1.4.10 Reflow, Level AA).
                    <figure className="rounded-xs border border-border bg-surface p-2">
                      <p className="text-xs font-semibold text-fg">Before</p>
                      <img
                        src={blobUrl(before)}
                        alt={`Occurrence ${index + 1} on ${label}: the form before its button was pressed. An outline marks the form.`}
                        className="mt-1 max-h-80 w-full rounded-xs object-contain"
                        loading="lazy"
                      />
                      <p className="mt-3 text-xs font-semibold text-fg">After</p>
                      <img
                        src={blobUrl(hash)}
                        alt={`Occurrence ${index + 1} on ${label}: the form after its button was pressed, with nothing typed. An outline marks the form.`}
                        className="mt-1 max-h-80 w-full rounded-xs object-contain"
                        loading="lazy"
                      />
                      <figcaption className="mt-2 text-xs text-fg-muted">
                        {/* Not "nothing sent": the guard blocks the form being
                            sent and the page being left, not every request
                            (docs/internal/form-error-check.md, safety review). */}
                        Occurrence {index + 1} of {found.occurrence_count}. Axcess pressed the form’s button once,
                        with nothing typed, and stopped the form from being sent. The outline marks the form.
                      </figcaption>
                    </figure>
                  ) : (
                    // A Focus Visible picture was taken with keyboard focus
                    // on the element: what a person decides is whether a
                    // focus indicator shows, and without saying so a picture
                    // with no ring reads as "focus not shown" when it may
                    // only mean "not focused". Said in the caption and the
                    // alt text, not by the wider outline alone (SC 1.1.1
                    // Non-text Content, Level A; repo plain-language rule 4:
                    // keep the fact that decides how evidence is read).
                    // Older reports' pictures were not focused and keep the
                    // plain words (`screenshots_focused` is false).
                    <figure className="rounded-xs border border-border bg-surface p-2">
                      <img
                        src={blobUrl(hash)}
                        alt={`Occurrence ${index + 1} on ${label}${found.screenshots_focused ? ", with keyboard focus on it" : ""}. An outline marks where it was found.`}
                        className="max-h-80 w-full rounded-xs object-contain"
                        loading="lazy"
                      />
                      <figcaption className="mt-2 text-xs text-fg-muted">
                        Occurrence {index + 1} of {found.occurrence_count}
                        {found.screenshots_focused ? ", with keyboard focus on it" : ""}. The outline marks where it
                        was found.
                      </figcaption>
                    </figure>
                  )}
                </li>
              );
            })}
          </ul>
        )}
        {missing > 0 && (
          <p className="mt-3 text-xs text-fg-muted">
            {missing} more occurrence{missing === 1 ? " has" : "s have"} no screenshot. Axcess could not find{" "}
            {missing === 1 ? "it" : "them"} on screen, or the page reached its safety limit for screenshots.
          </p>
        )}
      </Card>
    </>
  );
}
