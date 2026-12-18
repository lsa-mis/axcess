import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useParams, useSearchParams } from "react-router";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "../api/client";
import {
  AltCheckOff,
  CurrentAlt,
  IMAGE_PAGES_COLUMN,
  IMAGES_VIEW,
  ImageThumb,
  SuggestionBox,
  VerdictSummary,
  imageName,
  imagePath,
} from "../components/ImageParts";
import FileDownload from "../components/FileDownload";
import ReportHeader from "../components/ReportHeader";
import { SummaryStat } from "../components/ReportSummary";
import SuggestAllAltText, {
  RUN_FAILED_NOTE,
  altCheckAllKey,
  useAltCheckAll,
} from "../components/SuggestAllAltText";
import Tabs from "../components/Tabs";
import { PagedTable } from "../components/TablePagination";
import {
  Cell,
  ColumnHeader,
  Row,
  RowHeader,
  Table,
  TableBar,
  TableEmpty,
  TableHead,
  TableRegion,
  TableSearch,
  TableStatus,
} from "../components/table/Table";
import { ActiveFilters, FilterMenu, activeFilterItems, type FilterGroup } from "../components/table/FilterMenu";
import { Button, Card, ChangeMessage, HelpTip, withReturnTrail, StatusMessage } from "../components/ui";
import ReportUnavailable, { PageUnavailable } from "../components/ReportUnavailable";
import { usePreferences } from "../hooks/usePreferences";
import { useScanQuery } from "../hooks/useScanQuery";
import { ALT_VERDICT_COUNT_LABEL, ALT_VERDICT_LABEL, IMAGE_GROUP_LABEL } from "../lib/terms";
import type { AltVerdict, ImageGroup, ImageGroupCounts, ReportImage, ReportImagesFilter } from "../api/types";

/**
 * The report's Images tab: every image the scan saw, grouped by what to
 * check, with a verdict on its alt text and, on request, alt text the
 * local AI model suggests.
 *
 * Why a tab of its own, and not more Issues rows. The Issues table counts
 * image *issue types* and only images the scan read text in. This tab
 * answers "which images need alt text work?" for every image, including
 * those with no text, which have no issue. It is a view of the same report,
 * so it sits in the report's tab row (REPORT_VIEWS) beside Issues and
 * Compare reports, in that order: Issues stays the landing view.
 *
 * The three groups are questions asked of the list, so an image can be in
 * two ("Images with text" and one of the other two); the "?" after the
 * heading says so. They are the shared `Tabs` in filter mode
 * (aria-pressed toggle buttons over one table), not three tables and not
 * links: the choice narrows this table in place. The Claude Design draft
 * (2026-11-13) drew them as large cards with the verdict split in each;
 * the shared chips were kept instead, one control for one kind of choice
 * across the app (SC 3.2.4 Consistent Identification, Level AA; W3C COGA
 * "Making Content Usable", https://www.w3.org/TR/coga-usable/), and the
 * split moved to the counts on the verdict filter's choices (2026-11-16;
 * before that, a line under the row).
 *
 * Verdicts come from the most direct evidence (src/audit/web/image_inventory.py):
 * the page code, then the text match, then the local model when a person
 * asked. Each verdict cell names its source in words, so a model's view is
 * never shown as if it were a measured fact, and colour is never the only
 * signal (SC 1.4.1 Use of Color, Level A): every chip carries its words.
 *
 * The model runs only when a person presses a button, never on load: a
 * row's button for one image, or the "Suggested alt text" card's button for
 * every image in the report that has none yet (SuggestAllAltText.tsx, the
 * developer's request, 2026-12-08; until then, only a row's button). It
 * sends the image to the model the administrator set up, takes up to a
 * minute or more for each image, and its answer is a lead, not a result.
 * Pressing a row's button announces progress in a polite live region (SC
 * 4.1.3 Status Messages, Level AA) and, when the answer comes, moves focus
 * to it, so focus is not lost when the button is replaced (SC 2.4.3 Focus
 * Order, Level A). A failure is visible text in the row and is also
 * announced.
 *
 * While the card's run works, the table fills in by itself: each time the
 * run has finished another image, the list is fetched again and the row
 * shows its answer. The developer chose this (2026-12-08) over the table
 * staying still until a person presses "Show the new suggestions", which
 * was offered as the steadier choice for people who use a screen magnifier
 * or a screen reader: rows grow as answers arrive, and a row whose verdict
 * the model changes moves to its new place in the order, as it does after a
 * row's own check. What keeps that safe:
 *
 * - Focus is never moved by a refresh, and never lost to one (SC 2.4.3
 *   Focus Order, Level A). If the control that had focus is gone afterwards,
 *   focus goes back to it where its row now is; to the answer, when it was
 *   the "Suggest alt text" button the answer replaced; or to the table, when
 *   its row left this page of the list (the order changed, or the row no
 *   longer matches the filter). That last move is one the person did not
 *   make and cannot see the reason for by sound, so the live region says
 *   what happened and where they are now (SC 4.1.3 Status Messages, Level
 *   AA). Rejected: leaving focus on the page's start, which loses their
 *   place in the table, and following the row to its new page, which would
 *   change the page of the list without the person asking (SC 3.2.5 Change
 *   on Request, Level AAA, paraphrased: a change of context happens only
 *   when the person asks for it).
 * - A refresh of the list already on screen does not mark the table busy or
 *   lock the pager, so neither flickers every few seconds; both still lock
 *   while a different list loads (another page, group, filter or search).
 * - Nothing is announced for each image: the card says the start, each
 *   quarter and the end in the one live region (SC 4.1.3).
 * - The row the run is on shows its button's own "Checking…", and that
 *   button does nothing until the run has moved on, so one image is not
 *   asked about twice. Every other row's button keeps working; the server
 *   lets it go before the run's next image.
 * - A row the run could not answer says so under its button.
 */

const PAGE_SIZE = 25;
const PAGER_ID = "pager-report-images";
// Said when a refresh during a run takes the row that had focus off this
// page of the list, and focus goes to the table (see the route comment).
const ROW_LEFT_PAGE =
  "The row you were on is no longer on this page of the table. The table changes as suggestions arrive. You are now at the start of the table.";
const GROUPS: ImageGroup[] = ["with_text", "missing_alt", "with_alt"];
const VERDICTS: AltVerdict[] = ["needs_alt", "needs_better", "not_checked", "good"];

function isGroup(value: string | null): value is ImageGroup {
  return GROUPS.includes(value as ImageGroup);
}

function isVerdict(value: string | null): value is AltVerdict {
  return VERDICTS.includes(value as AltVerdict);
}

function plural(n: number, one: string, many: string): string {
  return `${n.toLocaleString()} ${n === 1 ? one : many}`;
}

export default function ImagesRoute() {
  const { scanId } = useParams<{ scanId: string }>();
  const id = Number(scanId);
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const { aiOffNotice } = usePreferences();
  const tableCard = useRef<HTMLDivElement>(null);
  // This list as it stands, for the image page's way back.
  const here = `${location.pathname}${location.search}`;
  const scanQuery = useScanQuery(id);
  const queryClient = useQueryClient();

  const groupParam = params.get("group");
  const verdictParam = params.get("verdict");
  const group: ImageGroup = isGroup(groupParam) ? groupParam : "with_text";
  const verdict: AltVerdict | "" = isVerdict(verdictParam) ? verdictParam : "";
  const q = params.get("q") ?? "";
  const page = Math.max(1, Number(params.get("page") ?? 1) || 1);
  const filter: ReportImagesFilter = {
    group,
    verdict,
    q,
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
  };

  const imagesQuery = useQuery({
    queryKey: ["report-images", id, filter],
    queryFn: () => api.listReportImages(id, filter),
    enabled: Number.isSafeInteger(id) && id > 0,
    placeholderData: keepPreviousData,
  });
  const data = imagesQuery.data;

  // Which image the model is checking, the words the live region says, and
  // per-image errors. One check at a time: the local model takes one image
  // at a time anyway (Ollama's concurrency is 1 by default).
  const [announcement, setAnnouncement] = useState("");
  const [errors, setErrors] = useState<Record<number, string>>({});
  const [focusId, setFocusId] = useState<number | null>(null);
  const check = useMutation({
    mutationFn: (image: ReportImage) => api.checkImageAlt(id, image.image_id),
    onMutate: (image) => {
      setErrors((current) => {
        const next = { ...current };
        delete next[image.image_id];
        return next;
      });
      setAnnouncement(`Asking the local AI model about ${imageName(image)}. This can take a minute.`);
    },
    onSuccess: (row, image) => {
      setAnnouncement(
        `Done: ${imageName(image)}. ${ALT_VERDICT_LABEL[row.verdict]}. Suggested alt text: ${row.suggestion ?? "none"}.`,
      );
      setFocusId(image.image_id);
      void queryClient.invalidateQueries({ queryKey: ["report-images", id] });
      // The card above says how many images have no suggestion yet, in its
      // sentence and on its button: one fewer now.
      void queryClient.invalidateQueries({ queryKey: altCheckAllKey(id) });
    },
    onError: (error, image) => {
      const message =
        error instanceof ApiError || error instanceof Error
          ? error.message
          : "The check did not finish. Try again later.";
      setErrors((current) => ({ ...current, [image.image_id]: message }));
      setAnnouncement(`The check of ${imageName(image)} did not finish. ${message}`);
    },
  });

  // "Suggest alt text for all images": the card's record, which this table
  // follows. Asked for only once the list says the check is on and the
  // report has images; without both there is no card.
  const imageTotal = data ? data.counts.missing_alt.total + data.counts.with_alt.total : 0;
  const allCheck = useAltCheckAll(
    id,
    Number.isSafeInteger(id) && id > 0 && Boolean(data?.check_available) && imageTotal > 0,
  );
  const run = allCheck.data;
  const runImageId = run?.current_image_id ?? null;
  const runFailedIds = run?.failed_image_ids;
  const runFailed = useMemo(() => new Set(runFailedIds ?? []), [runFailedIds]);

  // Fetch the list again when the run has finished another image, keeping
  // hold of what has focus in the table: the fetch can replace or move it
  // (see the route comment). Read before the fetch, because afterwards a
  // control that is gone and focus that was never here look the same.
  const refocus = useRef<HTMLElement | null>(null);
  const runCount = run ? run.written + run.failed : null;
  const lastRunCount = useRef<number | null>(null);
  useEffect(() => {
    if (runCount == null) return;
    const changed = lastRunCount.current != null && lastRunCount.current !== runCount;
    lastRunCount.current = runCount;
    if (!changed) return;
    const active = document.activeElement;
    refocus.current =
      active instanceof HTMLElement && tableCard.current?.contains(active) ? active : null;
    void queryClient.invalidateQueries({ queryKey: ["report-images", id] });
  }, [runCount, id, queryClient]);
  const rows = data?.rows;
  useEffect(() => {
    const was = refocus.current;
    if (!was) return;
    refocus.current = null;
    const active = document.activeElement;
    // Focus is on something real: the person moved on, or nothing changed.
    if (active && active !== document.body) return;
    if (was.isConnected) {
      was.focus();
      return;
    }
    const imageId = Number(was.dataset.altCheck);
    if (rows?.some((row) => row.image_id === imageId && row.suggestion)) {
      setFocusId(imageId);
      return;
    }
    // Its row is not on this page of the list any more. The person did not
    // move, so the live region says where they are now.
    tableCard.current?.focus();
    setAnnouncement(ROW_LEFT_PAGE);
    // After each fetch of the list, changed or not.
  }, [imagesQuery.dataUpdatedAt, rows]);

  // Busy, and the pager locked, only while a list other than the one on
  // screen is loading. A refresh of the same list changes rows in place.
  const loadingOther = imagesQuery.isFetching && (imagesQuery.isPlaceholderData || !data);

  const update = (changes: Record<string, string>, resetPage = true) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    if (resetPage) next.delete("page");
    setParams(next, { replace: true });
  };

  const filters: FilterGroup[] = [
    {
      key: "verdict",
      label: "Alt text verdict",
      value: verdict,
      options: [
        { value: "", label: "All", count: data?.counts[group].total ?? 0 },
        ...VERDICTS.map((value) => ({ value, label: ALT_VERDICT_LABEL[value], count: data?.counts[group][value] ?? 0 })),
      ],
    },
  ];
  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;
  const scan = scanQuery.data;
  // Every image is in exactly one of these two groups, so their counts add
  // up to the whole report.
  const totals: ImageGroupCounts | null = data
    ? {
        total: data.counts.missing_alt.total + data.counts.with_alt.total,
        needs_alt: data.counts.missing_alt.needs_alt + data.counts.with_alt.needs_alt,
        needs_better: data.counts.missing_alt.needs_better + data.counts.with_alt.needs_better,
        not_checked: data.counts.missing_alt.not_checked + data.counts.with_alt.not_checked,
        good: data.counts.missing_alt.good + data.counts.with_alt.good,
      }
    : null;

  // The line under the bar ("14 images. The ones that need alt text come
  // first.") is said when a group, a filter or a search changes it, and not
  // when the list first arrives: it was "Loading images…" until then, so the
  // change was said as the page opened, before anyone had done anything
  // (heard 2026-12-09, as F26 on other tables). The message starts once a
  // list has been shown, and keeps the last line while the next one loads.
  // SC 4.1.3 Status Messages (Level AA) is about changes.
  const countLine = data
    ? pages > 1
      ? "The ones that need alt text come first."
      : `${plural(data.total, "image", "images")}. The ones that need alt text come first.`
    : null;
  const lastCountLine = useRef<string | null>(null);
  if (countLine) lastCountLine.current = countLine;

  // A list that cannot load: the card every report screen uses (round 1's
  // answer 3). It was a red box over a table that said "Loading images…"
  // for ever, and neither was said (heard 2026-12-09; F27 on other lists).
  // SC 4.1.3 Status Messages (Level AA); SC 2.4.6 Headings and Labels
  // (Level AA).
  if (imagesQuery.error && !data) {
    return imagesQuery.error instanceof ApiError && imagesQuery.error.status === 404 ? (
      <ReportUnavailable error={imagesQuery.error} />
    ) : (
      <PageUnavailable
        title="The images could not load"
        message={`Nothing in the saved report has changed. Reload the page to try again.${imagesQuery.error instanceof Error ? ` Details: ${imagesQuery.error.message}` : ""}`}
        to="/scans"
        goTo="Go to Reports"
      />
    );
  }

  return (
    <>
      <ReportHeader
        tabs
        scanId={id}
        canCompare={scan?.has_other_reports ?? false}
        title="Images"
        // The ZIP: the pictures in folders by group, then by verdict, and a
        // sheet listing them all (src/audit/exports/images_zip.py). In the
        // header's action slot, top right, where Issues keeps Export report,
        // so a report's downloads are in one place (SC 3.2.3 Consistent
        // Navigation, Level AA). The shared FileDownload button, which
        // fetches and saves the file and says what happened.
        // Only a completed report offers it; the server refuses the rest.
        actions={
          scan?.status === "completed" ? (
            <FileDownload
              label="Download images and sheet (ZIP)"
              busyLabel="Preparing images and sheet (ZIP)…"
              preparing="Preparing the ZIP. A large report takes a few seconds."
              failure="The ZIP could not be downloaded."
              download={() => api.downloadImagesZip(id)}
            />
          ) : undefined
        }
        // What the tab shows, behind the "?" after the heading (the
        // developer's request, 2026-11-16). These two paragraphs were on
        // screen under the heading until then. Lines kept to the shared
        // measure inside the panel (SC 1.4.8 Visual Presentation, Level AAA).
        //
        // The tradeoff, told to the developer before building it, who chose
        // to move all of it: "No verdict proves that the site meets
        // accessibility standards" is no longer on screen until someone
        // opens the "?", although AGENTS.md keeps that caveat in view
        // (Interface language rule 4). Each verdict cell still names its
        // source in words (page code, text match, local AI model), so a
        // model's view is never shown as a measured fact.
        help={
          <HelpTip
            question="What does the Images tab show"
            // The icon at the start of its 44px target, not its middle, so it
            // sits about 8px after the heading rather than 15px (the
            // developer's request, 2026-11-16). The target keeps its full
            // size (SC 2.5.5 Target Size (Enhanced), Level AAA) and reaches
            // right, into empty space.
            className="justify-start pl-1"
          >
            <div className="max-w-measure space-y-2">
              <p>
                Every image this scan found, grouped by what to check. Alt text is the text a
                screen reader reads for an image. One image can be in two groups: &ldquo;Images
                with text&rdquo; and one of the other two.
              </p>
              <p>
                Each verdict is a lead for a person to confirm. No verdict proves that the site
                meets accessibility standards.
              </p>
            </div>
          </HelpTip>
        }
      />

      {/* The report's numbers for its images, in the Issues tab's style
          (SummaryStat; the developer's request, 2026-11-16), replacing the
          "1,076 images" meta line under the heading: all the images, then
          one number per verdict, worst first, in the order the verdict
          filter and the line under the groups use (SC 3.2.4 Consistent
          Identification, Level AA).

          "Need a person to check" is shown too, though the request listed only
          found, need alt text, need better alt text and good: without it the
          verdicts add up to far fewer than the images found, and the rest
          read as fine (AGENTS.md, Interface language rule 4: never drop a
          limitation). It is left out only at zero, like every verdict.

          Whole-report counts: every image is in exactly one of "without alt
          text" and "with alt text", so the two groups' counts add up to the
          report without counting an image twice. They do not change with the
          group, filter or search, like the group buttons' numbers.

          The grid is the Issues strip's spacing: two across below 640px so
          nothing is squeezed at 320px (SC 1.4.10 Reflow, Level AA), then as
          many as there are numbers. */}
      {totals && (
        <dl className="mt-10 mb-8 grid grid-cols-2 gap-x-8 gap-y-8 sm:grid-cols-[repeat(auto-fit,minmax(9rem,1fr))] lg:gap-x-12">
          <SummaryStat label={totals.total === 1 ? "Image found" : "Images found"} value={totals.total} />
          {VERDICTS.filter((key) => totals[key] > 0).map((key) => (
            <SummaryStat
              key={key}
              label={totals[key] === 1 ? ALT_VERDICT_LABEL[key] : ALT_VERDICT_COUNT_LABEL[key]}
              value={totals[key]}
            />
          ))}
        </dl>
      )}

      {/* Between the report's numbers and the group buttons: it acts on the
          whole report, as the numbers describe it; the group buttons and the
          table under them show one group (SuggestAllAltText.tsx says why it
          is a card, and why here). Not drawn until its record has loaded,
          and not at all for a report with no images. */}
      {run && imageTotal > 0 && (
        <SuggestAllAltText scanId={id} status={run} announce={setAnnouncement} />
      )}

      <Tabs
        mode="filter"
        className="mb-4"
        label="Image groups"
        controls="report-images-table"
        value={group}
        onChange={(key) => update({ group: key, verdict: "" })}
        items={GROUPS.map((key) => ({
          key,
          label: (
            <>
              {IMAGE_GROUP_LABEL[key]}
              <span className="ml-1.5 tabular-nums">
                {data ? data.counts[key].total.toLocaleString() : ""}
              </span>
            </>
          ),
        }))}
      />

      {/* The line that split the chosen group by verdict ("Images with text:
          41 need alt text, …") was removed (the developer's request,
          2026-11-16): the numbers above say it for the whole report, and the
          split for the chosen group is on the verdict filter's choices, as
          counts, the way the Issues Filter menu counts its choices. */}

      {/* A list that was shown and then could not load again (a new group,
          filter or search) keeps the last list, with this line over it. */}
      {imagesQuery.error && (
        <Card className="mb-4 bg-sev-critical-bg p-4 text-sm text-sev-critical" role="alert">
          The images could not be loaded. {imagesQuery.error instanceof Error ? imagesQuery.error.message : ""}
        </Card>
      )}

      {/* One polite live region for the model's progress and answers, kept
          mounted so its first message is read out (a region added with its
          words already in it is not). */}
      <StatusMessage id="report-images-announcer" aria-live="polite" className="sr-only">
        {announcement}
      </StatusMessage>

      {/* Focusable from script only (tabIndex -1), for "Don't show again":
          the button goes, and focus lands on the table it was above. */}
      <Card id="report-images-table" ref={tableCard} tabIndex={-1} className="focus:outline-none">
        {/* PagedTable draws the pager over the table and again under its last
            row, as on every paged table (components/TablePagination.tsx). The
            search and filter bar is drawn whether or not there is a pager, so
            a filter that emptied the table stays there to undo. */}
        <PagedTable
          pagination={
            data && {
              label: IMAGE_GROUP_LABEL[group],
              noun: "images",
              page,
              pages,
              total: data.total,
              pageSize: PAGE_SIZE,
              pagerId: PAGER_ID,
              disabled: loadingOther,
              setPage: (next: number) => update({ page: String(next) }, false),
            }
          }
          top={(pager) => (
            <TableBar
              pager={pager}
              footer={<ActiveFilters items={activeFilterItems(filters)} onClear={() => update({ verdict: "" })} />}
            >
              <TableSearch
                label="Search images"
                placeholder="Alt text, text in the image, or page address"
                value={q}
                onChange={(value) => update({ q: value })}
              />
              <FilterMenu
                label="Filter images"
                groups={filters}
                onChange={(key, value) => update({ [key]: value })}
                onReset={() => update({ verdict: "" })}
              />
            </TableBar>
          )}
        >
        {/* The order, and the count only when no pager shows it. The pager's
            "Showing 1–25 of 98 images" says the count, so repeating it here
            was one fact twice (the developer's catch, 2026-11-16). But the
            pager is drawn only when there is more than one page, so with 25
            or fewer images (a search, a small report) this line is the only
            place that says, and announces, how many match (SC 4.1.3 Status
            Messages, Level AA). The line itself is not a live region: it
            said "14 images. The ones that need alt text come first." every
            time the page opened (heard 2026-12-09). A `ChangeMessage` says it
            when it changes, from the first answer on. */}
        <TableStatus announce={false}>{countLine ?? "Loading images…"}</TableStatus>
        {lastCountLine.current !== null && <ChangeMessage text={countLine ?? lastCountLine.current} />}
        {data && !data.check_available && aiOffNotice === "on" && (
          // The line under the note spans the table; only the text is held to
          // a reading width (SC 1.4.8 Visual Presentation, Level AAA), so the
          // line is not cut short where the text ends. Hidden by "Don't show
          // again", the line goes; each row still says the check is off.
          <div className="border-b border-border px-4 py-2">
            <AltCheckOff
              onHidden={() => {
                tableCard.current?.focus();
                // What the press did. The note went, focus moved to the
                // table, and Orca said only "clickable" (heard 2026-12-09).
                // Said after the focus move, which cuts off what is being
                // said (AppShell). SC 4.1.3 Status Messages (Level AA).
                window.setTimeout(
                  () => setAnnouncement("The message is hidden. Each row still says that the local AI check is off."),
                  250,
                );
              }}
            />
          </div>
        )}
        {data && data.rows.length === 0 ? (
          <TableEmpty>No images match. Clear the filter or shorten your search.</TableEmpty>
        ) : (
          <TableRegion label={IMAGE_GROUP_LABEL[group]} busy={loadingOther}>
            {/* "Text in the image" and "Current alt text" are the widest
                columns, 19% of the table each, and "Suggested alt
                text" a narrow one. The text was made the widest on
                2026-12-08 (the developer's request): at 1280px it had 106px,
                one or two words to a line, beside a 279px suggestion. The
                alt text then had no width of its own and got what the other
                columns left: 104px at 1280px and 157px on the developer's
                wider window, a word to a line, beside 391px of text (the
                developer's request, 2026-12-18: "the width of some column is
                weird"). The two are what the verdict compares, so they sit
                side by side at the same width, both easy to read (SC 1.4.8
                Visual Presentation, Level AAA, paraphrased: lines of a
                comfortable length). A share of the table, not a fixed
                width, so they grow on a wide screen. 19%, not more: at
                1280px, where the table is at its 60rem minimum, a quarter
                each left the verdict's tag on three lines and "Suggest alt
                text" on two, and a fifth still pushed "Suggest alt text"
                onto two; 19% takes what the two had together before (365px
                against 363px), so the other columns keep their widths. Rejected: a wider table, which would
                scroll sideways further. The suggestion's 13rem still holds
                its buttons on one line. */}
            <Table caption={`${IMAGE_GROUP_LABEL[group]}, with a verdict on each image's alt text`} className="min-w-[60rem]">
              <TableHead>
                <tr>
                  <ColumnHeader className="w-44">Image</ColumnHeader>
                  <ColumnHeader className="w-[19%]">Text in the image</ColumnHeader>
                  <ColumnHeader className="w-[19%]">Current alt text</ColumnHeader>
                  <ColumnHeader className="w-52">Alt text verdict</ColumnHeader>
                  <ColumnHeader className="w-52">Suggested alt text</ColumnHeader>
                  <ColumnHeader numeric className="w-28">
                    {IMAGE_PAGES_COLUMN}
                  </ColumnHeader>
                </tr>
              </TableHead>
              <tbody>
                {(data?.rows ?? []).map((image, index) => (
                  <ImageRow
                    key={image.image_id}
                    index={index}
                    scanId={id}
                    image={image}
                    checkAvailable={Boolean(data?.check_available)}
                    pending={
                      (check.isPending && check.variables?.image_id === image.image_id) ||
                      runImageId === image.image_id
                    }
                    busy={check.isPending || runImageId === image.image_id}
                    error={
                      errors[image.image_id] ??
                      (runFailed.has(image.image_id) && !check.isPending ? RUN_FAILED_NOTE : undefined)
                    }
                    focus={focusId === image.image_id}
                    onFocused={() => setFocusId(null)}
                    onCheck={() => check.mutate(image)}
                    backTo={here}
                  />
                ))}
              </tbody>
            </Table>
          </TableRegion>
        )}
        </PagedTable>
      </Card>
    </>
  );
}

function ImageRow({
  index,
  scanId,
  image,
  checkAvailable,
  pending,
  busy,
  error,
  focus,
  onFocused,
  onCheck,
  backTo,
}: {
  index: number;
  scanId: number;
  image: ReportImage;
  checkAvailable: boolean;
  pending: boolean;
  busy: boolean;
  error?: string;
  focus: boolean;
  onFocused: () => void;
  onCheck: () => void;
  /** This list, with its group, filter, search and page, for the image page's way back. */
  backTo: string;
}) {
  const name = imageName(image);
  const answerRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (focus && image.suggestion && answerRef.current) {
      answerRef.current.focus();
      onFocused();
    }
  }, [focus, image.suggestion, onFocused]);

  // "Check" when there is alt text the text match could not judge; else
  // "Suggest". Both send the image to the model and get a suggestion back.
  const action =
    image.verdict === "not_checked" && image.alt_text ? "Check alt text" : "Suggest alt text";

  return (
    <Row index={index} className="align-top">
      <RowHeader className="align-top">
        {/* The thumbnail and the name are one link to the image's own page
            (the developer's request, 2026-11-16, following the Documents
            tab, where a file's name opens its page): one link per image,
            not two that go to the same place (W3C COGA, "Making Content
            Usable": one way to do one thing). The picture is decorative
            (alt=""), so the link's name is the file name, with "full
            details" for a screen reader (WCAG technique C7; SC 2.4.9 Link
            Purpose (Link Only), Level AAA), as the Documents tab says it.
            It opened the image viewer until then; the viewer is on the
            image's page now. At least 44px tall (SC 2.5.5). */}
        {/* The name wraps as the Documents tab's file names do
            (overflow-wrap: anywhere): after a hyphen where it can, and
            inside a word only where a part is longer than the column, so
            "university-of-michigan-alumni" breaks after "michigan-", not in
            the middle of it, as `break-all` did (SC 3.2.4 Consistent
            Identification, Level AA: the same thing shown the same way). */}
        <Link
          to={withReturnTrail(imagePath(scanId, image.image_id), IMAGES_VIEW, backTo)}
          className="group flex min-h-target flex-col items-start gap-1 rounded-xs text-umich-blue focus-visible:outline-none focus-visible:shadow-focus"
        >
          <ImageThumb image={image} />
          <span className="text-xs font-semibold underline underline-offset-2 [overflow-wrap:anywhere] group-hover:text-umich-blue-600">
            {name}
          </span>
          <span className="sr-only">, full details</span>
        </Link>
      </RowHeader>
      <Cell className="align-top text-sm">
        {image.image_text ? (
          <span className="block break-words">{image.image_text}</span>
        ) : (
          <span className="text-fg-subtle">None found</span>
        )}
      </Cell>
      <Cell className="align-top">
        <CurrentAlt image={image} />
      </Cell>
      <Cell className="align-top">
        <VerdictSummary image={image} />
      </Cell>
      <Cell className="align-top">
        {image.suggestion ? (
          // Focus lands here when the model answers (see the route comment).
          <div ref={answerRef} tabIndex={-1} className="rounded-xs focus:outline-none focus-visible:shadow-focus">
            <SuggestionBox text={image.suggestion} name={name} />
          </div>
        ) : !checkAvailable ? (
          <span className="text-xs text-fg-subtle">Local AI check is off</span>
        ) : !image.can_check ? (
          <span className="text-xs text-fg-subtle">
            Check by hand: the model cannot look at an image drawn in the page code (SVG).
          </span>
        ) : (
          <>
            {/* aria-disabled, not disabled, while a check runs: a disabled
                button drops keyboard focus to the page, and the person who
                pressed it would lose their place (SC 2.4.3).
                data-alt-check names the image, so the route can tell which
                answer replaced a button that had focus. */}
            <Button
              size="md"
              data-alt-check={image.image_id}
              onClick={() => {
                if (!busy) onCheck();
              }}
              aria-disabled={busy || undefined}
              aria-describedby={error ? `alt-check-error-${image.image_id}` : undefined}>
              {pending ? "Checking…" : action}
              <span className="sr-only"> for {name}</span>
            </Button>
            {error && (
              <p id={`alt-check-error-${image.image_id}`} className="mt-2 text-xs text-sev-critical">
                {error}
              </p>
            )}
          </>
        )}
      </Cell>
      {/* How many pages, as a plain number: the pages are listed on the
          image's page. It was "Where it appears", the first page as a link
          and "and on 5 other pages" as text, which named one page and hid
          the rest (the developer's report, 2026-11-16). The Documents tab's
          "Pages it appears on" is the same number in the same words, and
          Issues' "Affected pages" is too (SC 3.2.4 Consistent
          Identification, Level AA). The last column, as on the Documents
          tab (the developer's request, 2026-11-16). */}
      <Cell numeric className="align-top">
        {image.page_count.toLocaleString()}
      </Cell>
    </Row>
  );
}
