import { useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { Crosshair, ExternalLink, ImageOff, ScanEye } from "lucide-react";
import { useLocation, useParams } from "react-router";
import { api, blobUrl } from "../api/client";
import AlfaEvidenceNote from "../components/AlfaEvidenceNote";
import FixSuggestion, { SuggestionsBlockedNote } from "../components/FixSuggestion";
import ReportHeader, { ReportMeta } from "../components/ReportHeader";
import { ItemUnavailable } from "../components/ReportUnavailable";
import { Card, ElementCode, StatusChip } from "../components/ui";
import { httpStatusLabel, notCheckedSentence, renderModeLabel } from "../lib/pageLabels";
import { exactTime } from "../lib/serverTime";
import { findingLocation } from "../lib/findingLocation";
import type { DetectionPipeline, PageEvidence, SuggestionAvailability } from "../api/types";
import { OPENS_NEW_WINDOW, CHECK_LABEL, REVIEW_TYPE_LABEL } from "../lib/terms";
import { useScanQuery } from "../hooks/useScanQuery";

/** One row of a page's accessibility evidence. */
type PageEvidenceFinding = PageEvidence["a11y_findings"][number];

/**
 * Everything one scanned page produced.
 *
 * The page used to open with three facts about the fetch, load result, render
 * mode, timestamp, and only then reach "Observed accessibility findings".
 * That is backwards: how the page was retrieved is provenance, and provenance
 * is what you check *after* you know what was found. So the answer comes
 * first, in counts and then in cards, and the fetch details sit at the bottom
 * where a reader goes to audit the audit.
 */
export default function PageEvidenceRoute() {
  const { scanId, pageId } = useParams<{ scanId: string; pageId: string }>();
  const { hash } = useLocation();
  const scan = Number(scanId);
  const page = Number(pageId);
  const { data: scanData } = useScanQuery(scan);
  const { data, error } = useQuery({
    queryKey: ["page-evidence", scan, page],
    queryFn: () => api.getPageEvidence(scan, page),
    enabled: Number.isFinite(scan) && Number.isFinite(page),
  });
  // AI fix suggestions are off unless an administrator turns them on. When
  // the status cannot load, the feature stays hidden and the rest of the
  // page works as before.
  const { data: suggestionStatus } = useQuery({
    queryKey: ["suggestion-status"],
    queryFn: api.getSuggestionStatus,
    retry: false,
    staleTime: 30_000,
  });

  useEffect(() => {
    if (!data || !scanData || !/^#finding-\d+$/.test(hash)) return;
    const frame = window.requestAnimationFrame(() => {
      const finding = document.getElementById(hash.slice(1));
      finding?.scrollIntoView({ block: "center" });
      finding?.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [hash, data, scanData]);

  // 404 is the only failure that means "not part of this report". Everything
  // else (a database behind on migrations is the one that bites in practice)
  // is the server failing, and saying "not part of this report" sends the
  // reader hunting for a link they did not break.
  //
  // The same screen as a missing image or document (ItemUnavailable): a
  // heading, the reason and a way back. It was one red sentence in an alert
  // card, with no heading, which Orca read as "invalid, grayed, This
  // page's details could not load…" (heard 2026-12-09). "Scanned page", not
  // "page", so the words cannot be taken for this page of Axcess. SC 2.4.6
  // Headings and Labels and SC 4.1.3 Status Messages (both Level AA).
  if (error)
    return (
      <ItemUnavailable
        error={error}
        thing="scanned page"
        to={`/scans/${scan}/pages`}
        goTo="Go to Pages visited"
      />
    );
  if (!scanData || !data) return <div className="text-fg-muted">Loading page details…</div>;

  const findings = data.a11y_findings;
  const needsDecision = findings.filter((f) => f.engine_outcome === "cant_tell").length;
  const failed = findings.length - needsDecision;
  const withoutAlt = data.image_occurrences.filter((i) => i.alt_text === null).length;
  // A page that did not load was never checked, so it is said first, where
  // the counts are, and not "No accessibility problems found" (see
  // notCheckedSentence). Only with no occurrences, which is always so for
  // such a page; occurrences, if any ever came, would still be shown.
  const notChecked = findings.length === 0 ? notCheckedSentence(data.page.status_code) : null;

  // Only group when a click actually revealed something: on a page where
  // nothing was, a lone "At page load" heading would divide nothing.
  const groups = findings.some((f) => f.revealed_by) ? groupByRevealingControl(findings) : null;

  // Suggestions need an unprotected report: a protected report's evidence is
  // encrypted and must not reach a model. The server refuses it too; hiding
  // the button here means nobody is offered something that will be refused.
  // How the scan ended does not matter: a stopped scan's evidence is evidence.
  // Saved answers remain readable with AI off. FixSuggestion hides only
  // new-request controls, not the saved answer (COGA: avoid loss of context,
  // https://www.w3.org/TR/coga-usable/, paraphrased).
  const suggestionsApply =
    !scanData.protection && suggestionStatus !== undefined;
  const suggestions: SuggestionAvailability | null =
    suggestionsApply ? suggestionStatus : null;
  // AI turned off is not "blocked": nothing is said (SuggestionsBlockedNote).
  const suggestionsBlocked =
    suggestionsApply && !suggestionStatus.enabled && suggestionStatus.reason !== "turned_off"
      ? suggestionStatus
      : null;

  return (
    <>
      <ReportHeader
        scanId={scan}
        canCompare={scanData.has_other_reports}
        title={data.page.title || "Page details"}
        meta={
          <ReportMeta
            counts={
              notChecked ??
              (findings.length === 0
                ? "No accessibility problems found on this page"
                : `${findings.length} occurrence${findings.length === 1 ? "" : "s"}` +
                  ` · ${data.image_occurrences.length} image${data.image_occurrences.length === 1 ? "" : "s"} checked`)
            }
            note={data.page.url_normalized}
          />
        }
      />

      {findings.length > 0 && (
        <Card className="mb-5 p-4">
          <h2 className="text-sm font-semibold text-fg">What Axcess found on this page</h2>
          <ul className="mt-2 flex flex-wrap gap-x-6 gap-y-1.5 text-sm text-fg-muted">
            {failed > 0 && (
              <li>
                <strong className="font-semibold tabular-nums text-fg">{failed}</strong> occurrence
                {failed === 1 ? "" : "s"} failed a check
              </li>
            )}
            {needsDecision > 0 && (
              <li>
                <strong className="font-semibold tabular-nums text-fg">{needsDecision}</strong>{" "}
                {needsDecision === 1 ? "needs" : "need"} review: the rule check could not decide, so a
                person must judge {needsDecision === 1 ? "it" : "them"}
              </li>
            )}
            {withoutAlt > 0 && (
              <li>
                <strong className="font-semibold tabular-nums text-fg">{withoutAlt}</strong> image
                {withoutAlt === 1 ? "" : "s"} with no alt text
              </li>
            )}
          </ul>
        </Card>
      )}

      {suggestionsBlocked && <SuggestionsBlockedNote status={suggestionsBlocked} />}

      <section className="mb-6">
        <h2 className="mb-2.5 text-base font-semibold text-fg">
          {findings.length === 0 ? "Accessibility checks" : "Issue occurrences"}
        </h2>
        {notChecked ? (
          <Card className="p-4 text-sm text-fg-muted">
            No check ran on this page, because it did not load. The load result is under
            &ldquo;How Axcess loaded this page&rdquo;, below.
          </Card>
        ) : findings.length === 0 ? (
          <Card className="p-4 text-sm text-fg-muted">
            No check found a problem on this page. That does not mean the page passes,
            because some checks may not have run. See what was checked, above the
            report&rsquo;s Issues table.
          </Card>
        ) : groups === null ? (
          <div className="space-y-3">
            {findings.map((finding) => (
              <FindingCard
                key={finding.id}
                finding={finding}
                pageUrl={data.page.url_normalized}
                scanId={scan}
                suggestions={suggestions}
              />
            ))}
          </div>
        ) : (
          <div className="space-y-6">
            {groups.map((group) => (
              <section key={group.key}>
                <h3 className="mb-2 text-sm font-semibold text-fg">
                  {group.label}{" "}
                  <span className="font-normal text-fg-muted">
                    ({group.findings.length} {group.findings.length === 1 ? "occurrence" : "occurrences"})
                  </span>
                </h3>
                <div className="space-y-3">
                  {group.findings.map((finding) => (
                    <FindingCard
                      key={finding.id}
                      finding={finding}
                      pageUrl={data.page.url_normalized}
                      scanId={scan}
                      suggestions={suggestions}
                    />
                  ))}
                </div>
              </section>
            ))}
          </div>
        )}
      </section>

      {data.image_occurrences.length > 0 && (
        <section className="mb-6">
          <h2 className="mb-2.5 text-base font-semibold text-fg">Images on this page</h2>
          <p className="mb-2.5 text-sm text-fg-muted">
            Alt text is the text a screen reader reads for an image.
          </p>
          <div className="grid gap-3 lg:grid-cols-2">
            {data.image_occurrences.map((image, imageIndex) => (
              <Card key={image.occurrence_id} className="p-4">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <a
                    href={image.src_url_canonical}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex min-h-target items-center gap-1.5 text-sm font-semibold text-umich-blue underline underline-offset-2"
                  >
                    Open the image
                    <ExternalLink className="h-3.5 w-3.5" aria-hidden />
                    {/* Which image, in screen-reader-only text: the visible
                        words are the same on every card, so a link list read
                        out of context gave several "Open the image" with no
                        way to tell them apart (SC 2.4.9 Link Purpose (Link
                        Only), Level AAA; WCAG technique C7). Its place in
                        the list and its file name, not the alt text, which
                        can be missing or repeated. The place is what makes
                        it unique: two images in different folders can share
                        a file name (found by review). */}
                    <span className="sr-only">
                      , image {imageIndex + 1} of {data.image_occurrences.length},{" "}
                      {imageFileName(image.src_url_canonical)}, {OPENS_NEW_WINDOW}
                    </span>
                  </a>
                  <AltChip alt={image.alt_text} />
                </div>
                {image.alt_text ? (
                  <p className="mt-2 max-w-measure text-sm text-fg">
                    <span className="font-semibold">Alt text:</span> “{image.alt_text}”
                  </p>
                ) : (
                  <p className="mt-2 text-sm text-fg-muted">
                    {image.alt_text === null
                      ? "This image has no alt text (alt attribute), so a screen reader has nothing to read for it."
                      : "Marked as decorative (empty alt text), so screen readers skip it."}
                  </p>
                )}
                {image.ocr_text && (
                  <p className="mt-2 text-sm text-fg-muted">
                    <span className="font-semibold text-fg">Text read from the image:</span>{" "}
                    {image.ocr_text}
                  </p>
                )}
                {image.vlm_rationale && (
                  <p className="mt-2 text-sm text-fg-muted">
                    <span className="font-semibold text-fg">What the local AI model saw:</span>{" "}
                    {image.vlm_rationale}
                  </p>
                )}
                {/* Only an image with something to fix: the scan flagged it
                    and its issue is not "for information" (an alt text that
                    already matches). The server decides (can_suggest), by the
                    rule the suggestion service applies, so the button is never
                    one that can only be refused. */}
                {suggestions && image.can_suggest && (
                  <FixSuggestion
                    scanId={scan}
                    kind="image"
                    occurrenceId={image.occurrence_id}
                    availability={suggestions}
                  />
                )}
              </Card>
            ))}
          </div>
        </section>
      )}

      {/* Provenance, not findings. It answers "can I trust the above" and
          belongs after it, this was the first thing on the page before. */}
      <details className="rounded-xs border border-border bg-surface p-4 shadow-card">
        <summary className="min-h-target cursor-pointer content-center text-sm font-semibold text-fg">
          How Axcess loaded this page
        </summary>
        <dl className="mt-2 grid gap-3 border-t border-border pt-3 text-sm sm:grid-cols-3">
          <div>
            <dt className="font-semibold text-fg-muted">Page load result</dt>
            <dd className="text-fg">{httpStatusLabel(data.page.status_code)}</dd>
          </div>
          <div>
            <dt className="font-semibold text-fg-muted">How it was loaded</dt>
            <dd className="text-fg">{renderModeLabel(data.page.render_mode)}</dd>
          </div>
          <div>
            <dt className="font-semibold text-fg-muted">Loaded at</dt>
            {/* The reader's own date form, as every other exact time in
                Axcess (exactTime). The server's form, "2026-12-08T16:42:43",
                was shown and read aloud digit by digit (round 3 of the screen
                reader pass; the developer's answer of 2026-12-09). Plain
                language rules, docs/plain-language.md. */}
            <dd className="text-fg">{exactTime(data.page.fetched_at) ?? "Not recorded"}</dd>
          </div>
        </dl>
      </details>
    </>
  );
}

function FindingCard({
  finding,
  pageUrl,
  scanId,
  suggestions,
}: {
  finding: PageEvidenceFinding;
  pageUrl: string;
  scanId: number;
  /** Null when AI fix suggestions are off or cannot be used for this report. */
  suggestions: SuggestionAvailability | null;
}) {
  const location = findingLocation(pageUrl, finding.target_selector);
  const cantTell = finding.engine_outcome === "cant_tell";

  return (
    <Card
      id={`finding-${finding.id}`}
      tabIndex={-1}
      className="p-4"
      aria-label={`Occurrence ${finding.id}: ${finding.help}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold leading-snug text-fg">{finding.help}</h3>
          <p className="mt-1 text-xs text-fg-muted">
            {finding.wcag_sc ? `WCAG ${finding.wcag_sc}` : "Best practice"} ·{" "}
            {sourceLabel(finding.pipeline)}
            {/* "Could not decide" for either rule check: axe's "needs
                review" is stored as the same cant_tell outcome as Alfa's. */}
            {cantTell
              ? ` · ${REVIEW_TYPE_LABEL.expert_review}: the rule check could not decide`
              : finding.pipeline === "alfa" && " · failed a standard test rule (ACT rule)"}
          </p>
        </div>
        <StatusChip value={finding.status} />
      </div>

      {finding.failure_summary && (
        <p className="mt-2.5 max-w-measure text-sm leading-relaxed text-fg">{finding.failure_summary}</p>
      )}
      <AlfaEvidenceNote evidence={finding} />

      {/* The element's code where its locator was: why, ElementCode in
          components/ui.tsx. A rule check (Alfa) result about a piece of
          text, which has no element code, quotes the text instead. */}
      <p className="mt-3 text-2xs font-semibold text-fg-subtle">
        {location.text && !finding.html_snippet ? "Text on the page" : "Element code (HTML)"}
      </p>
      {location.text && !finding.html_snippet ? (
        <p className="mt-1 break-words text-sm text-fg">“{location.text}”</p>
      ) : (
        <ElementCode snippet={finding.html_snippet} className="mt-1" />
      )}

      {/* A text fragment scrolls the live page to this exact wording and
          highlights it, the only "show me" available for findings that
          have no screenshot, which is every Alfa result. */}
      {location.deepLink && (
        <p className="mt-2">
          <a
            href={location.deepLink}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 text-sm font-semibold text-umich-blue underline underline-offset-2"
          >
            <Crosshair className="h-4 w-4" aria-hidden />
            Show me on the live page
            <span className="sr-only">, {OPENS_NEW_WINDOW} and scrolls to this text</span>
          </a>
        </p>
      )}

      {finding.screenshot_hash ? (
        // A Focus Visible picture says it was taken with keyboard focus on
        // the element, as on the issue's screenshots page
        // (IssuePageScreenshots.tsx gives the reason).
        <figure className="mt-3">
          <img
            className="max-h-72 rounded-xs border border-border"
            src={blobUrl(finding.screenshot_hash)}
            alt={`Screenshot of the occurrence${finding.screenshot_focused ? " with keyboard focus on it" : ""}. An outline marks where it was found.`}
            loading="lazy"
          />
          <figcaption className="mt-1 flex items-center gap-1.5 text-xs text-fg-muted">
            <ScanEye className="h-3.5 w-3.5" aria-hidden />
            Taken during the scan{finding.screenshot_focused ? ", with keyboard focus on it" : ""}. The outline marks
            where it was found.
          </figcaption>
        </figure>
      ) : (
        // Saying why there is no picture is the difference between "the tool
        // is broken" and "this check cannot produce one". Since 2026-11-23
        // Alfa checks the crawler's own tab and its occurrences get
        // screenshots like axe's, so a missing one now has the same causes;
        // the second sentence keeps the older reports' reason, when Alfa ran
        // in a separate browser (repo plain-language rule 4: never drop a
        // limitation to make text shorter).
        <p className="mt-3 flex items-center gap-1.5 text-xs text-fg-subtle">
          <ImageOff className="h-3.5 w-3.5 shrink-0" aria-hidden />
          {finding.pipeline === "alfa"
            ? "Axcess did not take a screenshot of this occurrence. Older reports have none for the rule check (Alfa), which then ran in a separate browser."
            : "Axcess did not take a screenshot of this occurrence."}
        </p>
      )}

      {/* Last in the card: the suggestion is built from the evidence above,
          so it reads after it (SC 1.3.2 Meaningful Sequence, Level A). */}
      {suggestions && finding.can_suggest && (
        <FixSuggestion
          scanId={scanId}
          kind="a11y"
          occurrenceId={finding.id}
          availability={suggestions}
        />
      )}
    </Card>
  );
}

function AltChip({ alt }: { alt: string | null }) {
  const [label, tone] =
    alt === null
      ? ["No alt text", "bg-sev-major-bg text-sev-major"]
      : alt === ""
        ? ["Decorative", "border border-border bg-surface-muted text-fg-muted"]
        : ["Has alt text", "border border-border bg-surface-muted text-fg-muted"];
  return (
    <span className={`inline-flex shrink-0 items-center rounded-2xs px-2 py-0.5 text-2xs font-semibold ${tone}`}>
      {label}
    </span>
  );
}

function sourceLabel(pipeline: string): string {
  return CHECK_LABEL[pipeline as DetectionPipeline] ?? pipeline;
}

/** Findings split by the control that revealed them.
 *
 *  A finding that only exists after a click cannot be told apart from one
 *  present at load when both sit in a flat list, an auditor reading this
 *  page was being sent to look for a dialog that is not there until
 *  something is operated. Load-state findings come first, then each control
 *  in the order the probe reached it, which is also the order an auditor
 *  reproduces them in.
 */
function groupByRevealingControl(findings: PageEvidenceFinding[]) {
  const atLoad = findings.filter((f) => !f.revealed_by);
  const order: string[] = [];
  const byControl = new Map<string, PageEvidenceFinding[]>();
  for (const finding of findings) {
    const control = finding.revealed_by;
    if (!control) continue;
    if (!byControl.has(control)) {
      byControl.set(control, []);
      order.push(control);
    }
    byControl.get(control)!.push(finding);
  }
  const groups: { key: string; label: string; findings: PageEvidenceFinding[] }[] = [];
  if (atLoad.length > 0) groups.push({ key: "__load__", label: "At page load", findings: atLoad });
  for (const control of order) {
    groups.push({
      key: control,
      label: `After clicking “${control}”`,
      findings: byControl.get(control)!,
    });
  }
  return groups;
}

/** The last part of an image's address, decoded and kept short, to name it. */
function imageFileName(src: string): string {
  let name = src;
  try {
    name = decodeURIComponent(new URL(src).pathname.split("/").filter(Boolean).pop() ?? src);
  } catch {
    // Not a full address: use it as it is.
  }
  return name.length > 60 ? `${name.slice(0, 57)}…` : name;
}
