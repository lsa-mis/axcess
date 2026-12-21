import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
} from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertCircle, Check, ChevronDown, Download, Loader2 } from "lucide-react";
import { ApiError, api, exportUrl } from "../api/client";
import type { ExportFormat, ReviewCounts } from "../api/types";
import { cn } from "../lib/cn";
import {
  EXPORT_FORMAT_HINT,
  EXPORT_FORMAT_LABEL,
  EXPORT_SCOPE_NOTE,
  REDACTION_LIMITS,
  exportReviewText,
} from "../lib/terms";
import { Button, Checkbox, StatusMessage } from "./ui";

/**
 * The report's downloads, behind one control.
 *
 * The header used to carry two side-by-side download buttons ("Download
 * workbook", "Download report") competing with the page's own actions. They
 * are the same job, take this report elsewhere, so they share one button.
 *
 * **Two files, both with only what a person checked** (the developer's
 * decision, 2026-12-21). The LSA audit report and the ITS technical review
 * list only the occurrences a person marked "Checked: a problem to report"
 * in the page inspector. Until then the panel also offered the written report
 * and the fix brief (Markdown, with a "Copy fix brief" button), the
 * occurrence list (CSV) and all report data (JSON). Those hold results nobody
 * has checked, so they left the panel at the developer's request. The server
 * still serves them to scripts, the command line and the skill that reads
 * the fix brief. It also leaves one way to hand a report to an AI agent, the
 * LSA report's agent sheet, where there were two (AGENTS.md, "One control,
 * one job").
 *
 * This is the APG *disclosure* pattern, deliberately not the menu pattern:
 * the contents are ordinary links, so Tab, Enter, and a screen reader's link
 * list all behave the way users already expect. A `role="menu"` here would
 * take the links out of the tab order and buy nothing. The arrow keys, Home
 * and End also move between the links, because the panel looks like the
 * app's dropdowns and people will reach for them.
 *
 * The panel says what it is about to hand over before anyone chooses: which
 * report, how many occurrences the files list and how many they leave out,
 * how large each file is, and whether they will be marked DRAFT. Each
 * download then says what happened. A plain `<a download>` could not:
 * a refused or failed export saved the error as the file, or nothing, with
 * no word on the page. The link's `href` stays the real export URL, so a
 * modified click (a new tab, copying the link) still does what it asks.
 *
 * **How many occurrences the files list** comes first, under the report's
 * name, because it decides whether a download is worth making yet.
 * - The numbers come with the Issues table, so they are there when the panel
 *   opens. Rejected: asking for them with the file sizes, which would push
 *   the links down, under the pointer, when the answer came.
 * - With nothing to report, both files are forms with no issues. The panel
 *   says so, with an icon and in words (SC 1.4.1 Use of Color, Level A), and
 *   says how to check an occurrence (W3C COGA, "Making Content Usable",
 *   paraphrased: make it clear what to do next,
 *   https://www.w3.org/TR/coga-usable/). Each link is described by the same
 *   sentence then, so a screen reader user who goes straight to a link hears
 *   it before choosing (SC 1.3.1 Info and Relationships, Level A).
 * - The links stay even then. Rejected: turning them off, because a tester
 *   can want the empty form, and a control that does nothing does not say
 *   why.
 * - Rejected: a box to add occurrences nobody has checked. The developer
 *   asked for reviewed ones only, and it would bring back what was removed.
 *
 * The footer's facts (the scope, and what automated results cannot prove) are
 * short paragraphs, one idea each, rather than one block (same COGA
 * document, paraphrased: use short blocks of text, one topic each).
 *
 * **The LSA audit report** (format key `xlsx`) replaced the "Issue types
 * with fixes" workbook on 2026-12-21, at the developer's request: it is the
 * College of LSA's own audit report form, filled in, with a cover sheet, a
 * summary, a sheet for a tester, a sheet for an AI agent, and a sheet of
 * places for each issue type with more places than its row shows. It keeps
 * the old file's row and place, so the panel's order does not change. Its
 * hint ends with the privacy step for that agent sheet: the file follows the
 * Remove private details box, and an AI agent sends what it reads to the
 * service that runs it (AGENTS.md, Interface language rule 4).
 *
 * The ITS technical review is its own file in the list, not a setting on
 * the LSA audit report. It is a different document: the University of
 * Michigan ITS Accessibility Team's own template, one row for each element
 * to report. A setting would add a second step to one of the two files and
 * hide the other behind it; a row keeps one choice per file. Both rows carry
 * the same XLSX badge because the badge names the file type (W3C COGA
 * "Making Content Usable", paraphrased: use the same sign for the same
 * thing; SC 3.2.4 Consistent Identification, Level AA). The hints spell out
 * "LSA" and "ITS" (SC 3.1.4 Abbreviations, Level AAA), and each says that
 * its file holds only what a person checked, since a reader expecting every
 * issue would otherwise take a short or empty form for a broken export (repo
 * rule: never drop a limitation to make text shorter).
 *
 * Each row is top-aligned: the badge, the name and the size start on the
 * first line, whatever the height of the hint under the name. Centred, a
 * row whose hint wraps to several lines floated its badge beside the middle
 * of the hint, away from the name it labels, and the badges no longer lined
 * up from row to row (W3C COGA "Making Content Usable", paraphrased: keep
 * related things together, and a consistent layout,
 * https://www.w3.org/TR/coga-usable/).
 *
 * **Remove private details (redact).** A report of a site behind a sign-in
 * can hold a person's own data (a filled-in field, an email address in a
 * greeting). One checkbox, above the files, asks for redacted copies:
 * the server replaces likely private details with "[redacted]" in the file
 * and names it `_REDACTED`. It changes the downloads only; the report in
 * Axcess keeps everything, as decided for this feature (export only).
 * - A checkbox, the native `<input type="checkbox">` in the shared
 *   `Checkbox`, because this is an on/off setting for the files below it
 *   (W3C "Using ARIA" rule 1, https://www.w3.org/TR/using-aria/#rule1).
 *   Rejected: a second "redacted" link for each file, two ways to do one
 *   thing (W3C COGA "Making Content Usable",
 *   https://www.w3.org/TR/coga-usable/, paraphrased: keep one way to do a
 *   task).
 * - Above the files, not below: the choice comes before the action, in
 *   reading and focus order (SC 2.4.3 Focus Order, Level A). It is also the
 *   first stop for the arrow keys, so opening the panel with Down arrow
 *   lands on it rather than skipping past it to the first file.
 * - Off by default. Turning it on by default would change what every
 *   existing download contains (AGENTS.md, Implementation rule 5), and the
 *   reviewer's own copy should keep the full evidence. The label says what
 *   it does in plain words first, with "redact" in parentheses for people
 *   who know the term (docs/plain-language.md).
 * - Its limits are never shortened away: when it is on, the footer says it
 *   is best effort, what it can miss, and to check the file before sharing
 *   (AGENTS.md, Interface language rule 4). Each file carries the same
 *   notice inside it. One limit is a choice, not a miss: the files keep
 *   element locators (CSS selectors) whole, because a changed locator no
 *   longer finds its element, so a locator that quotes a value from the
 *   page still shows it. The footer says that too (PR #58 review).
 */
const FORMATS = (["xlsx", "its"] as const satisfies readonly ExportFormat[]).map((format) => ({
  format,
  // Names and hints live in lib/terms.ts, so every surface that names an
  // export uses the same words (AGENTS.md, Interface language rule 2).
  label: EXPORT_FORMAT_LABEL[format],
  hint: EXPORT_FORMAT_HINT[format],
}));

type DownloadState =
  | { kind: "preparing" }
  | { kind: "done"; filename: string }
  | { kind: "failed"; message: string };

/** Decimal units, as the Finder reports a file's size. */
function formatFileSize(bytes: number): string {
  if (bytes < 1000) return `${bytes} B`;
  if (bytes < 999_500) return `${Math.round(bytes / 1000)} KB`;
  const megabytes = bytes / 1_000_000;
  return `${megabytes < 99.95 ? megabytes.toFixed(1) : Math.round(megabytes)} MB`;
}

const plural = (count: number, one: string, many: string) =>
  `${count.toLocaleString()} ${count === 1 ? one : many}`;

export default function ExportMenu({
  scanId,
  site,
  pageCount,
  issueGroups,
  review,
}: {
  scanId: number;
  /** The report's site, pages and issue types, under the panel's heading,
   *  so the reader can see which report they are taking away. */
  site?: string;
  pageCount?: number;
  issueGroups?: number;
  /** What a person has checked so far, over the whole report: the files list
   *  only the ones to report. */
  review?: ReviewCounts;
}) {
  const [open, setOpen] = useState(false);
  const [downloads, setDownloads] = useState<Partial<Record<ExportFormat, DownloadState>>>({});
  const [announcement, setAnnouncement] = useState("");
  const [redact, setRedact] = useState(false);
  const idBase = useId();
  const panelId = `${idBase}-panel`;
  const reviewId = `${idBase}-review`;
  const headingId = `${idBase}-heading`;
  const containerRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const focusFirstOnOpen = useRef(false);
  // Which edge of the button the panel hangs from. It hangs from the right
  // edge, as the header's last action; but when the header wraps, the button
  // starts a line of its own at the left, and a right-hung panel reached
  // back under the sidebar, where half of it could not be seen or clicked.
  const [hangLeft, setHangLeft] = useState(false);

  // Rendering every format to measure it takes a second or two on a large
  // scan, so it waits until someone opens the panel. The downloads never
  // wait for it: a link works before, and without, its size.
  const options = useQuery({
    queryKey: ["export-options", scanId, redact],
    queryFn: () => api.getExportOptions(scanId, redact),
    enabled: open,
    staleTime: 60_000,
    // One retry, not the default three: a server that lacks the endpoint
    // (one started before it existed) answers 404 every time, and three
    // backed-off retries kept a loading bar up for seconds before the size
    // column went quietly blank.
    retry: 1,
  });
  const optionFor = (format: ExportFormat) =>
    options.data?.formats.find((option) => option.format === format);

  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const button = buttonRef.current?.getBoundingClientRect();
      const panelWidth = panelRef.current?.offsetWidth ?? 0;
      const leftBound = containerRef.current?.closest("main")?.getBoundingClientRect().left ?? 0;
      if (button) setHangLeft(button.right - panelWidth < leftBound);
    };
    place();
    window.addEventListener("resize", place);
    return () => window.removeEventListener("resize", place);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    if (focusFirstOnOpen.current) {
      focusFirstOnOpen.current = false;
      panelStops()[0]?.focus();
    }
    const closeOnOutsidePointer = (event: MouseEvent) => {
      if (!containerRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const closeOnOutsideFocus = (event: FocusEvent) => {
      // Re-entering the window refocuses <body> without the user having moved
      // anywhere; treating that as "focus left the menu" would snap the panel
      // shut whenever they alt-tabbed back to it.
      if (event.target === document.body) return;
      if (!containerRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      // Escape returns focus to the trigger; closing a disclosure must never
      // drop the user at the top of the document.
      setOpen(false);
      buttonRef.current?.focus();
    };
    document.addEventListener("mousedown", closeOnOutsidePointer);
    // `focusin` is the keyboard half of the same rule: tabbing past the last
    // link dismisses the panel, so focus never lands behind something that is
    // still covering the page.
    document.addEventListener("focusin", closeOnOutsideFocus);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", closeOnOutsidePointer);
      document.removeEventListener("focusin", closeOnOutsideFocus);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  /** The panel's arrow-key stops, in order: the redaction choice, then the
   *  downloads. */
  function panelStops(): HTMLElement[] {
    return Array.from(
      panelRef.current?.querySelectorAll<HTMLElement>("input, a") ?? [],
    );
  }

  function onTriggerKeyDown(event: ReactKeyboardEvent<HTMLButtonElement>) {
    if (event.key !== "ArrowDown") return;
    event.preventDefault();
    if (open) {
      panelStops()[0]?.focus();
    } else {
      focusFirstOnOpen.current = true;
      setOpen(true);
    }
  }

  function onStopKeyDown(event: ReactKeyboardEvent<HTMLElement>) {
    const links = panelStops();
    const current = links.indexOf(event.target as HTMLElement);
    const target =
      event.key === "ArrowDown"
        ? Math.min(current + 1, links.length - 1)
        : event.key === "ArrowUp"
          ? Math.max(current - 1, 0)
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? links.length - 1
              : null;
    if (target === null || current === -1) return;
    event.preventDefault();
    links[target]?.focus();
  }

  async function download(entry: (typeof FORMATS)[number]) {
    setDownloads((previous) => ({ ...previous, [entry.format]: { kind: "preparing" } }));
    setAnnouncement(`Preparing “${entry.label}”…`);
    try {
      const result = await api.downloadExport(scanId, entry.format, redact);
      setDownloads((previous) => ({
        ...previous,
        [entry.format]: { kind: "done", filename: result.filename },
      }));
      setAnnouncement(
        `Downloading ${result.filename}${result.redacted ? ", a redacted copy" : ""}, ` +
          `${formatFileSize(result.sizeBytes)}.`,
      );
    } catch (error) {
      const message =
        error instanceof ApiError
          ? error.message
          : "The Axcess server did not respond. Check that it is still running.";
      setDownloads((previous) => ({ ...previous, [entry.format]: { kind: "failed", message } }));
      setAnnouncement(`Axcess could not download “${entry.label}”. ${message}`);
    }
  }

  function onChoose(event: ReactMouseEvent<HTMLAnchorElement>, entry: (typeof FORMATS)[number]) {
    // A modified click asks the browser for something else (a new tab, a
    // saved link); the href is the real export URL, so let it do that.
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
      return;
    }
    event.preventDefault();
    if (downloads[entry.format]?.kind === "preparing") return;
    void download(entry);
  }

  const preparing = Object.values(downloads).some((state) => state?.kind === "preparing");
  const facts = [
    site,
    pageCount === undefined ? "" : plural(pageCount, "page", "pages"),
    issueGroups === undefined ? "" : plural(issueGroups, "issue type", "issue types"),
  ]
    .filter(Boolean)
    .join(" · ");
  const nothingToReport = review?.to_report === 0;

  return (
    <div ref={containerRef} className="relative">
      <Button
        ref={buttonRef}
        type="button"
        variant="secondary"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((wasOpen) => !wasOpen)}
        onKeyDown={onTriggerKeyDown}
      >
        {preparing ? (
          <Loader2 className="h-4 w-4 motion-safe:animate-spin" aria-hidden />
        ) : (
          <Download className="h-4 w-4" aria-hidden />
        )}
        Export report
        <ChevronDown
          className={cn("h-3.5 w-3.5 motion-safe:transition-transform", open && "rotate-180")}
          aria-hidden
        />
      </Button>

      {/* Outside the panel, so a download that finishes after the panel is
          closed is still announced; a live region inside a hidden element
          says nothing. */}
      <StatusMessage className="sr-only">
        {announcement}
      </StatusMessage>

      <div
        ref={panelRef}
        id={panelId}
        role="group"
        aria-labelledby={headingId}
        hidden={!open}
        className={cn(
          "absolute z-30 mt-1.5 w-[23rem] max-w-[calc(100vw-2rem)] overflow-hidden rounded-xs border border-border bg-surface-raised shadow-raised",
          hangLeft ? "left-0" : "right-0",
        )}
      >
        <div className="border-b border-border px-4 pb-3 pt-3.5">
          <h2 id={headingId} className="text-base font-semibold leading-6 text-fg">
            Export Report #{scanId}
          </h2>
          {facts && (
            <p className="mt-0.5 text-xs text-fg-muted [overflow-wrap:anywhere]">{facts}</p>
          )}
          <p
            id={reviewId}
            className={cn(
              "mt-2 flex items-start gap-1 text-xs text-fg",
              nothingToReport && "font-semibold",
            )}
          >
            {nothingToReport && (
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
            )}
            <span>{exportReviewText(review)}</span>
          </p>
        </div>

        {/* The wrapper takes the arrow keys for the checkbox inside it; the
            shared Checkbox has no key handler of its own to pass one to. */}
        {/* eslint-disable-next-line jsx-a11y/no-static-element-interactions -- Keep: forwards the panel's arrow keys from the native checkbox inside; it is not itself a control. */}
        <div className="border-b border-border px-2 py-1.5" onKeyDown={onStopKeyDown}>
          <Checkbox
            checked={redact}
            onChange={setRedact}
            label="Remove private details (redact)"
            hint="Replaces form field values, email addresses, phone numbers, card and ID numbers, and secret codes with [redacted] in the files. The report in Axcess keeps everything."
          />
        </div>

        <ul className="p-1.5">
          {FORMATS.map((entry) => {
            const option = optionFor(entry.format);
            const state = downloads[entry.format];
            const ids = {
              label: `${idBase}-${entry.format}-label`,
              hint: `${idBase}-${entry.format}-hint`,
              size: `${idBase}-${entry.format}-size`,
              state: `${idBase}-${entry.format}-state`,
            };
            const describedBy = [
              ids.hint,
              nothingToReport && reviewId,
              option && ids.size,
              state && ids.state,
            ]
              .filter(Boolean)
              .join(" ");
            return (
              <li key={entry.format}>
                {/* A plain <a>, not a Router <Link>: the SPA is mounted under
                    basename="/app" and a Link would rewrite the /api path.
                    `draft=acknowledged` keeps an incomplete report
                    downloadable as a visibly labeled draft, which is the
                    server's contract; the footer says when that applies. */}
                <a
                  href={exportUrl(scanId, entry.format, true, redact)}
                  download={option?.filename ?? ""}
                  aria-labelledby={ids.label}
                  aria-describedby={describedBy}
                  aria-disabled={state?.kind === "preparing" || undefined}
                  onClick={(event) => onChoose(event, entry)}
                  onKeyDown={onStopKeyDown}
                  // Drawn as a row, not a run of text: the global link hover
                  // underline (and the "always underline links" setting)
                  // would otherwise strike through every line inside it.
                  data-button
                  className={cn(
                    "flex min-h-target items-start gap-3 rounded-2xs px-2.5 py-2 no-underline hover:bg-surface-muted hover:no-underline",
                    state?.kind === "preparing" && "cursor-progress",
                  )}
                >
                  <span
                    aria-hidden
                    className="grid h-9 w-11 shrink-0 place-items-center rounded-2xs bg-umich-blue/10 font-mono text-2xs font-bold tracking-wide text-umich-blue"
                  >
                    XLSX
                  </span>
                  <span className="min-w-0 flex-1">
                    <span id={ids.label} className="block text-sm font-semibold text-fg">
                      {entry.label}
                    </span>
                    <span id={ids.hint} className="block text-xs text-fg-muted">
                      {entry.hint}
                    </span>
                    {state && <DownloadLine id={ids.state} state={state} />}
                  </span>
                  <span className="shrink-0 self-start whitespace-nowrap pt-0.5 text-xs tabular-nums text-fg-muted">
                    {option ? (
                      <span id={ids.size}>
                        <span aria-hidden>≈ </span>
                        <span className="sr-only">about </span>
                        {formatFileSize(option.size_bytes)}
                      </span>
                    ) : options.isFetching ? (
                      <span
                        aria-hidden
                        className="inline-block h-3 w-12 rounded-2xs bg-surface-muted motion-safe:animate-pulse"
                      />
                    ) : null}
                  </span>
                </a>
              </li>
            );
          })}
        </ul>

        <div className="space-y-1.5 border-t border-border bg-surface-subtle px-4 py-3 text-xs text-fg-muted">
          {/* An empty size column said nothing about why; this says what is
              missing and that nothing else is. */}
          {options.isError && (
            <p className="flex items-start gap-1 text-fg">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
              <span>
                Axcess could not check the file sizes, or whether the files are drafts. The
                downloads still work.
              </span>
            </p>
          )}
          {redact && <p className="font-semibold text-fg">{REDACTION_LIMITS}</p>}
          {options.data?.draft && (
            <p className="font-semibold text-fg">
              An expert has not finished reviewing this report, so each file is marked DRAFT.
            </p>
          )}
          <p>{EXPORT_SCOPE_NOTE}</p>
          <p>
            Automated results are for an expert to review. They never prove that a site meets
            accessibility rules.
          </p>
        </div>
      </div>
    </div>
  );
}

/** One download's progress, in words and an icon: never color alone. */
function DownloadLine({ id, state }: { id: string; state: DownloadState }) {
  if (state.kind === "preparing") {
    return (
      <span id={id} className="mt-0.5 flex items-center gap-1 text-xs text-fg-muted">
        <Loader2 className="h-3.5 w-3.5 shrink-0 motion-safe:animate-spin" aria-hidden />
        Preparing…
      </span>
    );
  }
  if (state.kind === "done") {
    return (
      <span id={id} className="mt-0.5 flex items-start gap-1 text-xs text-fg-muted">
        <Check className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
        <span className="[overflow-wrap:anywhere]">Downloaded {state.filename}</span>
      </span>
    );
  }
  return (
    <span id={id} className="mt-0.5 flex items-start gap-1 text-xs text-sev-critical">
      <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
      <span>
        Axcess could not download this file. {state.message} To try again, choose the file again.
      </span>
    </span>
  );
}
