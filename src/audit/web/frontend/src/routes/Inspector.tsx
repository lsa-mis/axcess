import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { serverDate } from "../lib/serverTime";
import { useNavigate, useParams, useSearchParams } from "react-router";
import { keepPreviousData, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  ClipboardCheck,
  ExternalLink,
  Info,
  Layers,
  Lightbulb,
  Loader2,
  ScanEye,
  Sparkles,
  type LucideIcon,
} from "lucide-react";
import DomSource from "../components/DomSource";
import FixSuggestion, { SuggestionsBlockedNote, useSavedSuggestion } from "../components/FixSuggestion";
import FlaggedStepper from "../components/FlaggedStepper";
import HighlightKey from "../components/HighlightKey";
import ElementReview, { type Draft, type DraftChange, type ShownProblem } from "../components/ElementReview";
import ElementInformation, { HIDDEN_NOTE_CLASS } from "../components/ElementInformation";
import { HIDDEN_CAUSE_TERMS } from "../../../../rules/hidden_at_load.js";
import { IssueGuidance } from "../components/IssueEvidence";
import { api } from "../api/client";
import type {
  ConfirmedProblems,
  PageEvidence,
  PageInspection,
  ReviewsSaved,
  SavedFrame,
  SavedStyles,
  SuggestionAvailability,
  SuggestionOccurrenceKind,
} from "../api/types";
import ReportHeader from "../components/ReportHeader";
import UnsavedReviewsGuard from "../components/UnsavedReviewsGuard";
import Tabs from "../components/Tabs";
import {
  Button,
  Card,
  EmptyState,
  HelpTip,
  LinkButton,
  pageEvidencePath,
  Select, StatusMessage } from "../components/ui";
import { issueDetailQuery } from "../hooks/issueDetailQuery";
import { useAiRemoved } from "../hooks/useAiSetup";
import { usePreferences } from "../hooks/usePreferences";
import { useScanQuery } from "../hooks/useScanQuery";
import { cn } from "../lib/cn";
import { suggestIssueNotes } from "../lib/suggestedNotes";
import {
  boxPlace,
  type BoxNote,
  buildHighlightedHtml,
  canFocusInCopy,
  countFound,
  describeElement,
  drawnOnCanvas,
  drawsNoBox,
  findTargetElement,
  focusInCopy,
  markCurrent,
  noteCurrent,
  normalizeWhitespace,
  scrollPanels,
  snippetCutFor,
  spotlight,
  type ElementDescription,
  type HighlightResult,
  type HighlightStep,
  type Target,
  type Unreachable,
} from "../lib/highlightTargets";
import { counted } from "../lib/counted";
import { flaggedIn, letPress, showLooks } from "../lib/markLayer";
import type { MarkLook } from "../lib/markLook";
import type { InspectorDrawer } from "../lib/preferences";
import {
  belongsTo,
  confirmedProblems,
  elementReview,
  includedAtOnce,
  occurrenceById,
  occurrenceKey,
  occurrencesOf,
  pageOccurrences,
  problemName,
  problemOf,
  type Elsewhere,
  type ReviewedOccurrence,
  type ReviewElement,
  type StoredReview,
} from "../lib/repeatGroups";
import { checkFingerprint, looksDifferent } from "../lib/styleFingerprint";
import { withSavedFrames } from "../lib/savedFrames";
import { INSPECTOR_DRAWER_LABEL, OPENS_NEW_WINDOW } from "../lib/terms";
import { decisionsChanged } from "../statusDecision";

type TabId = "page" | "dom";

/**
 * Page/DOM inspector for one recorded page.
 *
 * Landing here from any "pages with this issue/finding" table replaces the old
 * behavior of opening the live site in a new tab. When the scan stored the
 * rendered document (the default) it is served straight from the report
 * database; a scan run with "don't store rendered pages", a predating report,
 * or an over-bound page falls back to a one-page on-demand render in a
 * throwaway headless Chromium. The "Rendered page" tab loads that HTML into a
 * sandboxed iframe and highlights the flagged element(s) (a CSS outline baked
 * into the markup, computed off the main render path). When the scan saved
 * the copy's CSS, the frame uses that file from this app instead of the
 * site's stylesheets (see `prepareCapture`). The capture is also given the
 * page's own URL as `<base href>`, without which its relative fonts, images
 * and (for older reports) stylesheets would resolve against the review UI
 * (see `withBaseHref`); the "Loaded DOM" tab
 * shows the same markup as escaped source with the element's markup
 * highlighted. No screenshot is captured or stored. The page's address in
 * the header is a link to the live page.
 *
 * The rendered HTML is untrusted scanned content: it is sandboxed with scripts
 * disabled, and in the DOM tab it is rendered as escaped text, never executed.
 */
export default function InspectorRoute() {
  const { scanId, pageId } = useParams<{ scanId: string; pageId: string }>();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const scan = Number(scanId);
  const page = Number(pageId);
  const issueKey = params.get("issue");
  // A zoom and layout issue opens the saved page the way the check saw it:
  // its window size, or its text spacing. "Show at full width" compares.
  const checkLayout = useMemo(() => layoutForIssue(issueKey), [issueKey]);
  const [asChecked, setAsChecked] = useState(true);
  const layout = checkLayout && asChecked ? checkLayout : null;
  const directSelector = params.get("selector");
  const directSnippet = params.get("snippet");
  // The occurrence that such a link is for, or 0: its element can have others,
  // and other elements can have the same code. For an image, its place on this page
  // (``axcess issue show`` gives such links).
  const directOccurrence = Number(params.get("occurrence"));
  // Opened from a Documents row: mark the links on this page to that file
  // (the report's Documents tab), not an issue's occurrences.
  const fileParam = params.get("file");
  const fileId = fileParam && /^\d+$/.test(fileParam) ? Number(fileParam) : null;
  // One image to outline, by its content hash: the Images tab's links
  // (2026-11-16, the developer's request: opening an image's page from the
  // Images tab showed the page with nothing marked). Most of those images
  // have no issue type, so ``?issue=`` cannot name them.
  const imageHash = params.get("image");

  const { data: scanData } = useScanQuery(scan);

  // Fetch the page's full evidence so we can resolve the current issue's
  // finding(s) on this page, and only those, not every issue the page happens
  // to carry.
  const { data: pageEvidence, isError: evidenceError } = useQuery({
    queryKey: ["page-evidence", scan, page],
    queryFn: () => api.getPageEvidence(scan, page),
    enabled: Number.isFinite(scan) && Number.isFinite(page),
  });

  // Where the file is linked on this page: the elements of the saved copy
  // the scan counted for it, found by the server with the scan's own rules
  // (``linked_files_queries.document_on_page``). Each is outlined by its
  // place among elements of its tag, as an AI review finding is; the
  // highlighter checks the count first, so a different copy marks nothing
  // rather than the wrong link.
  const { data: documentOnPage, isError: documentError } = useQuery({
    queryKey: ["document-on-page", scan, fileId, page],
    queryFn: () => api.getDocumentOnPage(scan, fileId as number, page),
    enabled: fileId != null && Number.isFinite(scan) && Number.isFinite(page),
    retry: false,
  });
  // Which page states show the links to the document that the page hid when
  // it loaded, and where each such link is in that state's copy. The server
  // draws every saved copy with its own saved CSS and judges it by the one
  // rule for "hidden" (audit.linked_files.hidden_links.finish_states). See
  // ``offeredStates`` and ``documentStatesSentence`` for what it changes.
  const { data: linkStates } = useQuery({
    queryKey: ["document-link-states", scan, fileId, page],
    queryFn: () => api.getDocumentLinkStates(scan, fileId as number, page),
    enabled: fileId != null && Number.isFinite(scan) && Number.isFinite(page),
    retry: false,
    staleTime: Infinity,
  });
  const documentStates = linkStates?.checked ? linkStates : null;

  // The findings that belong to the issue being reviewed on this page. For the
  // ?issue= path this is every finding of the issue (an issue can have several
  // occurrences on one page); for a direct selector/snippet it is that one
  // finding, and those of its issue type with the same selector or code. Only
  // these are highlighted, not other issues on the page: when several rules failed
  // on the element, the one of the row that was opened, or the first where an older
  // link does not say which row. The review was for all of them and listed the
  // first one's problems, so a repeat of one was saved for the others too, of no
  // problem at all (2026-12-23).
  const currentFindings = useMemo(() => {
    if (!pageEvidence) return [];
    if (issueKey) {
      return pageEvidence.a11y_findings.filter(
        (f) => findingInIssue(f, issueKey) && (f.target_selector || f.html_snippet),
      );
    }
    const found = pageEvidence.a11y_findings.filter(
      (f) =>
        (directSelector && f.target_selector === directSelector) ||
        (directSnippet && f.html_snippet === directSnippet),
    );
    const meant = found.find(({ id }) => id === directOccurrence) ?? found[0];
    return found.filter((f) => f.issue_key === meant.issue_key);
  }, [pageEvidence, issueKey, directSelector, directSnippet, directOccurrence]);
  // The one that the link is for, by its name ("opens in the page inspector,
  // occurrence 1234"). The inspector opens on its page state and its element, and
  // Previous and Next go to the others. Until 2026-12-24 it opened on the first of
  // them: from the row of the third of three equal buttons, the answer was saved
  // for the first.
  const directFinding = currentFindings.find(({ id }) => id === directOccurrence);

  // The images to outline on this page, which carry no selector: an Images
  // with text issue's occurrences, or every place one image (``?image=``)
  // appears. One row per occurrence (the evidence lists an image once per
  // analysis of it).
  const currentImages = useMemo(() => {
    if (!pageEvidence) return [];
    const wanted = imageHash
      ? (image: { content_hash: string }) => image.content_hash === imageHash
      : issueKey?.startsWith("image:")
        ? (image: { issue_key: string | null }) => image.issue_key === issueKey
        : null;
    if (!wanted) return [];
    const seen = new Set<number>();
    return pageEvidence.image_occurrences.filter((image) => {
      if (!wanted(image) || seen.has(image.occurrence_id)) return false;
      seen.add(image.occurrence_id);
      return true;
    });
  }, [pageEvidence, issueKey, imageHash]);
  // Copies inside <noscript> or <template> (in practice the no-script fallback
  // of a lazy-loaded image, whose shown twin is outlined): not in the saved
  // copy on screen, so they are said, not counted as missing.
  const shownImages = useMemo(() => currentImages.filter((image) => !image.hidden_in_copy), [currentImages]);
  const hiddenImageCount = currentImages.length - shownImages.length;

  // The findings' locators, deduped (two rules can share one element, and
  // identical siblings are intentionally one location). This list drives both
  // the highlight pass and the auto-scroll, so it is computed once.
  const targets = useMemo<Target[]>(() => {
    const seen = new Map<string, Target>();
    const out: Target[] = [];
    for (const f of currentFindings) {
      const selector = f.target_selector || null;
      const snippet = f.html_snippet || null;
      if (!selector && !snippet) continue;
      // A duplicate only when the state, the locator and the markup all
      // agree. Keyed on the markup alone, two elements with identical markup
      // (a repeated link, each with its own selector) collapsed into one, so
      // the second was never outlined; and an occurrence in a clicked state
      // was dropped when the same markup was also flagged at page load.
      const key = [
        f.revealed_state_key ?? "",
        selector ?? "",
        snippet ? normalizeWhitespace(snippet) : "",
      ].join("\u0000");
      const same = seen.get(key);
      if (same) {
        // The same element again: one outline, but the review covers both.
        same.findingIds?.push(f.id);
        continue;
      }
      const target: Target = {
        selector,
        snippet,
        revealedBy: f.revealed_by || null,
        stateKey: f.revealed_state_key || null,
        place: f.element_place,
        cutAt: snippetCutFor(f.pipeline),
        findingIds: [f.id],
      };
      seen.set(key, target);
      out.push(target);
    }
    // Images were read at page load. Each occurrence is its own element.
    for (const image of shownImages) {
      out.push({
        selector: null,
        snippet: null,
        revealedBy: null,
        stateKey: null,
        image: { locator: image.locator, alt: image.alt_text },
        imageOccurrenceId: image.occurrence_id,
      });
    }
    // A document's links, at page load: a link that appeared only after a
    // click is not in this copy, and the server gives it no place.
    for (const place of documentOnPage?.places ?? []) {
      out.push({ selector: null, snippet: null, revealedBy: null, stateKey: null, place });
    }
    // And in each page state that shows links the page hid at load: only
    // those links, so "After clicking “Students”" marks the one link the
    // click shows, not the five it leaves as they were.
    for (const state of documentStates?.states ?? []) {
      for (const place of state.places) {
        out.push({ selector: null, snippet: null, revealedBy: null, stateKey: state.state_key, place });
      }
    }
    return out;
  }, [currentFindings, shownImages, documentOnPage, documentStates]);
  const hasTarget = targets.length > 0;

  // The controls that were operated before these findings were first flagged,
  // in the order the probe reached them. Empty when every target was already
  // flagged at page load.
  const revealingControls = useMemo(() => {
    const out: string[] = [];
    for (const target of targets) {
      if (target.revealedBy && !out.includes(target.revealedBy)) {
        out.push(target.revealedBy);
      }
    }
    return out;
  }, [targets]);
  const allTargetsRevealed =
    hasTarget && targets.every((target) => target.revealedBy !== null);

  // Toggle to show/hide the highlight, persisted so a reload keeps the view.
  const [showHighlights, setShowHighlights] = useState(() => readShowHighlights());
  const toggleHighlights = () => {
    setShowHighlights((was) => {
      const next = !was;
      try {
        localStorage.setItem("axcess.inspect.showHighlights", next ? "1" : "0");
      } catch {
        // storage unavailable, the toggle still works for the session
      }
      return next;
    });
  };

  // Don't fire the (expensive) live render until the issue key is resolved,
  // avoids a wasted capture-plus-refetch on every open. When the evidence
  // lookup fails, proceed without a marker rather than hanging.
  const inspectEnabled =
    Number.isFinite(scan) &&
    Number.isFinite(page) &&
    (!(issueKey || imageHash) || !!pageEvidence || evidenceError);

  // Which state is on screen. In the URL like the view above it, so a link to
  // "the dialog on page 12" survives being sent to someone.
  //
  // The default is where the issue can be seen, not the page as it loaded:
  // arriving here from a revealed finding and being shown a document that
  // cannot contain it is the whole complaint. See ``autoState`` below.
  const findingStateKeys = useMemo(() => {
    const keys = new Set<string>();
    for (const target of targets) if (target.stateKey) keys.add(target.stateKey);
    return keys;
  }, [targets]);
  const reviewing = Boolean(issueKey || directSelector || directSnippet);
  const evidenceReady = !!pageEvidence || evidenceError;
  /** Whether the page as it loaded holds any occurrence under review. */
  const issueAtLoad = targets.some((target) => target.stateKey === null);
  /** Every occurrence under review came after a click; page load holds none. */
  const issueOnlyAfterClicks = reviewing && !issueAtLoad && findingStateKeys.size > 0;

  /**
   * Which states' captures no longer hold their flagged elements.
   *
   * Every state holding an occurrence of the issue under review is checked,
   * not only the one on screen: the picker labels each of them, and the
   * inspector opens on one that can actually be highlighted. Each capture is
   * fetched (a stored document, never a live render) and run through the
   * same matcher the highlight uses, so a label, the opening choice, and the
   * highlight can never disagree. The queries share the on-screen query's
   * key, so switching to a checked state is served from cache.
   */
  const checkedStates = useMemo(
    () => (reviewing ? [...findingStateKeys] : []),
    [findingStateKeys, reviewing],
  );
  const stateCaptures = useQueries({
    queries: checkedStates.map((key) => ({
      queryKey: ["page-inspection", scan, page, key],
      queryFn: () => api.getPageInspection(scan, page, key),
      enabled: inspectEnabled,
      retry: false,
      // A saved page state never changes, so it is fetched once: stepping
      // back to it is then instant, and it is not checked again.
      staleTime: Infinity,
    })),
  });
  // A failed fetch counts as an answer too, or its page state would be
  // waited for forever.
  const captureVersions = stateCaptures
    .map((query) => `${query.dataUpdatedAt}:${query.errorUpdatedAt}`)
    .join(",");
  // Stamped with the capture versions it was computed from, so "every check
  // has finished" means for these captures, not for an earlier set.
  const [checked, setChecked] = useState<{
    versions: string;
    missing: ReadonlyMap<string, MissingCount>;
    /** Page states with the issue that have no copy to look in: the scan saved
     *  none, or it did not load. Nothing steps to what they hold. */
    uncounted: number;
  }>(() => ({ versions: "", missing: new Map(), uncounted: 0 }));
  const missingByState = checked.missing;
  // The flagged elements each page state's saved copy holds, by state key
  // ("" for page load): the stepper goes through all of them, and a person
  // reviews each. From the checks below for the page states not on screen,
  // and from the highlight for the one on screen. Kept with the page and
  // issue they are for (``openingScope``), and only added to, so a page state
  // once known stays.
  const [stepElements, setStepElements] = useState<{ scope: string; byState: ElementsByState }>(() => ({
    scope: "",
    byState: new Map(),
  }));
  const recordElements = useCallback((scope: string, entries: [string, ReviewElement[]][]) => {
    setStepElements((previous) => {
      const base: ElementsByState = previous.scope === scope ? previous.byState : new Map();
      if (previous.scope === scope && entries.every(([key, elements]) => sameElements(base.get(key), elements))) {
        return previous;
      }
      return { scope, byState: new Map([...base, ...entries]) };
    });
  }, []);
  // Where to open when the URL does not say. A link to one occurrence opens
  // where that one is. An issue present at page load opens there. One found
  // only after clicks opens on the first state (in the order the probe reached
  // them) whose capture actually holds its element, so the reviewer lands on
  // the defect highlighted rather than on a document that cannot contain it; if
  // none does, on the first state that holds the issue at all. Undefined while
  // that is still being worked out, and decided once per page and issue so the
  // view never jumps.
  const settled =
    stateCaptures.every((query) => query.isSuccess || query.isError) &&
    checked.versions === captureVersions;
  const autoState: string | null | undefined = !evidenceReady
    ? undefined
    : directFinding
      ? directFinding.revealed_state_key || null
      : !issueOnlyAfterClicks
        ? null
        : settled
          ? (checkedStates.find((key) => {
              const count = missingByState.get(key);
              return count != null && count.missing < count.total;
            }) ?? checkedStates[0])
          : undefined;
  const openingScope = [scan, page, issueKey, directSelector, directSnippet, directOccurrence, imageHash].join("\n");
  const [opening, setOpening] = useState<{ scope: string; state: string | null } | null>(null);
  useEffect(() => {
    if (autoState !== undefined && opening?.scope !== openingScope) {
      setOpening({ scope: openingScope, state: autoState });
    }
  }, [autoState, opening, openingScope]);
  const defaultStateKey = opening?.scope === openingScope ? opening.state : autoState;
  const requestedState = params.get("state");
  const stateKey = requestedState ?? defaultStateKey;

  const { data, isLoading, isPlaceholderData, error } = useQuery({
    // The state belongs in the key: without it every finding on the page
    // would share one cached document and the picker would appear to do
    // nothing. Page load is null whether the URL says nothing or "state=",
    // so the two share one copy with the check below.
    queryKey: ["page-inspection", scan, page, stateKey || null],
    queryFn: () => api.getPageInspection(scan, page, stateKey),
    enabled: inspectEnabled && stateKey !== undefined,
    retry: false,
    // A saved copy never changes, so it is not fetched again when the reader
    // comes back to it (the stepper goes back and forth between page states).
    // A page loaded from the live site is loaded again, as before.
    staleTime: (query) => (query.state.data?.render.source === "live" ? 5_000 : Infinity),
    // Hold the document already on screen while the next one is fetched.
    // Without it a state the cache has not seen makes `isLoading` true, the
    // route returns its spinner, and the picker the reviewer just operated is
    // unmounted mid-interaction: focus falls to <body> and the keyboard path
    // is lost. Keeping the previous data keeps the control mounted.
    placeholderData: keepPreviousData,
  });

  const activeStateKey = data?.render.state_key ?? null;
  const stateHref = (key: string | null) => {
    const next = new URLSearchParams(params);
    if (key) next.set("state", key);
    else next.set("state", "");
    const qs = next.toString();
    return `/scans/${scan}/pages/${page}/inspect${qs ? `?${qs}` : ""}`;
  };

  // The page as it loaded is checked too when the issue is there as well as
  // in a page state, so the stepper can count it while another page state is
  // on screen. Only a saved copy: without one, asking for it loads the live
  // site, which is done only when the reader asks to see it.
  const loadCheck = reviewing && issueAtLoad && findingStateKeys.size > 0 && data?.page.saved_copy === true;
  const loadCapture = useQuery({
    queryKey: ["page-inspection", scan, page, null],
    queryFn: () => api.getPageInspection(scan, page, null),
    enabled: inspectEnabled && loadCheck,
    retry: false,
    staleTime: Infinity,
  });
  const loadVersion = `${loadCapture.dataUpdatedAt}:${loadCapture.errorUpdatedAt}`;
  // Each copy is read once for one set of targets: the checks run again as
  // every other page state's copy arrives, and parsing a big page takes a
  // moment, so 35 page states would otherwise be read hundreds of times.
  const countedCopies = useRef(
    new Map<string, { inspection: PageInspection; targets: Target[]; result: ReturnType<typeof countFound> }>(),
  );
  useEffect(() => {
    let cancelled = false;
    const versions = captureVersions;
    const scope = openingScope;
    const captures: (readonly [string, PageInspection | undefined, boolean])[] = [
      ...checkedStates.map(
        (key, index) => [key, stateCaptures[index]?.data, stateCaptures[index]?.isError ?? false] as const,
      ),
      ...(loadCheck ? [["", loadCapture.data, loadCapture.isError] as const] : []),
    ];
    scheduleIdle(() => {
      if (cancelled) return;
      const next = new Map<string, MissingCount>();
      const elements: [string, ReviewElement[]][] = [];
      let uncounted = 0;
      for (const [key, inspection, failed] of captures) {
        const stateTargets = targets.filter((target) => (target.stateKey ?? "") === key);
        // A state that was never captured has its own message; there is no
        // document to be missing anything from, and nothing to step to.
        if (!inspection?.render.ok || !inspection.render.dom_html || !stateTargets.length) {
          if (inspection || failed) {
            elements.push([key, []]);
            uncounted += 1;
          }
          continue;
        }
        const known = countedCopies.current.get(key);
        const result =
          known?.inspection === inspection && known.targets === targets
            ? known.result
            : countFound(
                prepareCapture(
                  inspection.render.dom_html,
                  inspection.render.final_url || inspection.page.url || null,
                  savedStylesFor(inspection)?.url ?? null,
                  inspection.render.frames,
                ),
                stateTargets,
              );
        countedCopies.current.set(key, { inspection, targets, result });
        next.set(key, { missing: stateTargets.length - result.found, total: stateTargets.length });
        elements.push([key, result.steps.map((step) => reviewElement(step, stateTargets))]);
      }
      setChecked({ versions, missing: next, uncounted });
      recordElements(scope, elements);
    });
    return () => {
      cancelled = true;
    };
    // captureVersions and loadVersion stand in for the queries, new objects
    // every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [captureVersions, loadVersion, checkedStates, targets, loadCheck, openingScope, recordElements]);

  // Which rendering is on screen. In the URL rather than in state so the row
  // below can be links — and so "the Loaded DOM of page 12" is something you
  // can send someone. "page" is the default and stays out of the query string.
  const tab: TabId = params.get("view") === "dom" ? "dom" : "page";
  const viewHref = (view: TabId) => {
    const next = new URLSearchParams(params);
    if (view === "page") next.delete("view");
    else next.set("view", view);
    const qs = next.toString();
    return `/scans/${scan}/pages/${page}/inspect${qs ? `?${qs}` : ""}`;
  };

  /**
   * The findings that could be in the document on screen.
   *
   * One issue can span several states — the same rule failing in two different
   * dialogs — and a finding from another state is not *missing* from this one,
   * it was never going to be here. Counting it would report a miss the reviewer
   * cannot act on, and would keep the "not found" warning permanently lit no
   * matter which state they chose.
   *
   * Each finding belongs to exactly one state, the one it was first seen in.
   * A revealed state is the page plus whatever the click added, so load-state
   * markup is usually still in it, but listing it again there presented one
   * element once per state. It stays under "At page load" and the off-state
   * count points the reviewer to it.
   */
  /**
   * The occurrences that belong to the document on screen.
   *
   * An issue can span several states, and the evidence list was showing all of
   * them whichever state was selected: "At page load" listed markup that only
   * exists after a click, and a revealed state listed occurrences belonging to
   * a different control. Both are the same mistake this view exists to stop —
   * attaching evidence to a state that does not contain it.
   */
  const scopedFindings = useMemo(
    () => currentFindings.filter((f) => (f.revealed_state_key || null) === activeStateKey),
    [currentFindings, activeStateKey],
  );
  // Images were read at page load, so they belong to that state alone.
  const scopedImages = activeStateKey === null ? currentImages : [];
  const evidenceCount = scopedFindings.length + scopedImages.length;

  /**
   * The states worth offering for the issue being reviewed.
   *
   * A page keeps a capture for every state that revealed *any* new defect, so
   * an assignment dashboard has six. Opening one issue and being offered all
   * six says nothing about which of them holds it — five are about other
   * rules entirely. Only the states carrying an occurrence of this issue are
   * listed, with their counts, and "At page load" stays as the baseline the
   * others are read against.
   *
   * An issue found only at page load is offered no revealed states at all:
   * none of them holds an occurrence of it.
   *
   * Opened from a document (``?file=``), the same idea: only the states in
   * which a click shows a link to the document that the page hid when it
   * loaded. On the Ross IT home page, "Students", "Faculty" and "Staff" each
   * open the menu holding one "Building Maps" link; "Alumni", "Expand to
   * full screen" and "Start a new chat" leave all six links as they were,
   * so they would only repeat page load and are not offered at all (the
   * developer's decision, 2026-12-01). Until the server has answered, and
   * if it could not check page load, only "At page load" is offered and
   * then every state, as before (``documentStates`` is null).
   *
   * With nothing specific under review (no `?issue=` or `?selector=`), every
   * state is offered: then the picker is for exploring, not for locating.
   */
  const offeredStates = useMemo(() => {
    const all = data?.states ?? [];
    if (fileId != null) {
      if (documentStates) {
        const showing = new Set(documentStates.states.map((state) => state.state_key));
        return all.filter((state) => showing.has(state.state_key));
      }
      return linkStates ? all : [];
    }
    if (!reviewing) return all;
    return all.filter((state) => findingStateKeys.has(state.state_key));
  }, [data?.states, findingStateKeys, reviewing, fileId, documentStates, linkStates]);

  /** Occurrences of this issue that were already present at page load. */
  const loadStateCount = useMemo(
    () => currentFindings.filter((f) => !f.revealed_state_key).length + shownImages.length,
    [currentFindings, shownImages],
  );

  const occurrencesByState = useMemo(() => {
    const counts = new Map<string, number>();
    for (const finding of currentFindings) {
      const key = finding.revealed_state_key;
      if (key) counts.set(key, (counts.get(key) ?? 0) + 1);
    }
    return counts;
  }, [currentFindings]);

  /**
   * The page states other than the one on screen that hold occurrences, for
   * the line under the picker: page load first, then each state in the
   * picker's order. `key` is "" for page load, as in the picker.
   */
  const elsewhere = useMemo(() => {
    const active = data?.render.state_key ?? null;
    const out: { key: string; label: string; count: number }[] = [];
    if (active && loadStateCount > 0) out.push({ key: "", label: "At page load", count: loadStateCount });
    for (const state of offeredStates) {
      const count = occurrencesByState.get(state.state_key) ?? 0;
      if (count > 0 && state.state_key !== active) {
        out.push({ key: state.state_key, label: `After clicking ${clickChain(state)}`, count });
      }
    }
    return out;
  }, [data?.render.state_key, loadStateCount, offeredStates, occurrencesByState]);
  const scopedTargets = useMemo(
    () => targets.filter((target) => target.stateKey === activeStateKey),
    [targets, activeStateKey],
  );
  // What the status lines below are actually talking about.
  const hasScopedTarget = scopedTargets.length > 0;
  // The occurrence that the link is for, in its own page state.
  const directTarget = scopedTargets.find(({ findingIds, imageOccurrenceId }) =>
    [...(findingIds ?? []), imageOccurrenceId].includes(directOccurrence),
  );

  /**
   * Why a target is missing from this capture, or null when drift is still the
   * only explanation.
   *
   * Three cases, because two explanations are in play and the page must not
   * assert one when both are open:
   *
   * - every target interaction-revealed — the capture being the load state
   *   accounts for all of it, and nothing here is evidence the site changed.
   * - a mix — the load-state findings genuinely should have been matched, so
   *   drift stays on the table alongside interaction.
   * - none — unchanged.
   *
   * The wording stops at *flagged*. `revealed_by` records that a violation was
   * first reported after a control was operated; the probe never establishes
   * that the element itself was absent before, and saying so would trade one
   * overstatement for another.
   */
  const missingReason = useMemo(() => {
    // Viewing a captured state, the document on screen is the one the finding
    // was flagged in, so "it is not here because this is the load state" is no
    // longer the explanation for anything.
    if (activeStateKey) return null;
    if (revealingControls.length === 0) return null;
    if (!allTargetsRevealed) {
      return {
        whenNoneFound:
          "Some of these were first flagged after a click on a control. This copy " +
          "shows the page at page load, so they may not be in it. The others " +
          "may have changed since the scan.",
        whenSomeFound:
          "The others were first flagged after a click on a control, or the page " +
          "may have changed since the scan.",
        certain: false,
      };
    }
    const quoted = revealingControls.map((name) => `“${name}”`);
    const list =
      quoted.length === 1
        ? quoted[0]
        : `${quoted.slice(0, -1).join(", ")} and ${quoted[quoted.length - 1]}`;
    const one = revealingControls.length === 1 && targets.length === 1;
    return {
      whenNoneFound:
        `${one ? "This element was" : "These elements were"} first flagged after ` +
        `clicking ${list}. This copy shows the page at page load, so ` +
        `${one ? "it may not appear" : "they may not appear"} here.`,
      whenSomeFound: `The others were first flagged after clicking ${list}, so they may not be in this copy.`,
      certain: true,
    };
  }, [allTargetsRevealed, revealingControls, targets.length, activeStateKey]);

  const frameRef = useRef<HTMLIFrameElement | null>(null);
  // Whether keyboard focus entering the saved copy can land on the flagged
  // element the reader is on (``canFocusInCopy``): set at every step, and
  // said in the frame's name.
  const [landsOnElement, setLandsOnElement] = useState(false);
  // Where Escape in the saved copy goes back to: the last control outside
  // the copy that had focus, or, failing that, the toolbar above the copy.
  const beforeCopyRef = useRef<HTMLElement | null>(null);
  const toolbarRef = useRef<HTMLDivElement | null>(null);
  // Empty until the answers in Manual review need it to stay in place.
  const roomAboveRef = useRef<HTMLDivElement | null>(null);
  // Whether focus is in the saved copy, or was when the browser window
  // lost focus: only focus coming in from the app moves to the flagged
  // element, not focus coming back to the copy after switching apps.
  const inCopyRef = useRef(false);
  useEffect(() => {
    const remember = (event: FocusEvent) => {
      const el = event.target;
      if (el instanceof HTMLElement && el.tagName !== "IFRAME") {
        beforeCopyRef.current = el;
        inCopyRef.current = false;
      }
    };
    document.addEventListener("focusin", remember);
    return () => document.removeEventListener("focusin", remember);
  }, []);
  // Until when a press on an outline does nothing (``pressOutline``).
  const quietUntil = useRef(0);
  useEffect(() => {
    const pressed = () => {
      quietUntil.current = Date.now() + DOUBLE_PRESS_MS;
    };
    document.addEventListener("pointerdown", pressed, true);
    return () => document.removeEventListener("pointerdown", pressed, true);
  }, []);

  // The captured markup is shown via `srcDoc`, which gives the frame no
  // document URL of its own, so every relative stylesheet/font/image in the
  // capture would resolve against the review UI's origin and 404 (the page
  // rendered unstyled). Injecting the page's own URL as <base> makes those
  // subresources resolve against the site they came from, and a copy whose
  // CSS the scan saved uses that instead of the site's stylesheets (see
  // `prepareCapture`). The DOM tab keeps the untouched capture.
  const savedStyles = data ? savedStylesFor(data) : null;
  const savedStylesUrl = savedStyles?.url ?? null;
  const documentHtml = useMemo(
    () =>
      prepareCapture(
        data?.render.dom_html ?? null,
        data?.render.final_url || data?.page.url || null,
        savedStylesUrl,
        data?.render.frames,
      ),
    [data?.render.dom_html, data?.render.final_url, data?.page.url, savedStylesUrl, data?.render.frames],
  );

  // Bake the highlight into the srcdoc rather than reaching into the frame's
  // contentDocument: the sandbox can make that document opaque, which is exactly
  // why the outline never showed. The captured HTML can be several megabytes,
  // though, so parsing + locating + re-serializing it must not stall the page:
  // the outlined version is computed when the browser is idle. The frame
  // waits for it (``highlightPending``) and loads once, already outlined.
  // Until 2026-12-03 the frame showed the raw capture first and then loaded
  // the outlined one in its place, so the saved copy loaded twice, its
  // images and fonts from the live site each time, and "Where the highlight
  // is" waited for the second load (the developer's request to load it once).
  // If outlining fails, ``buildHighlightedHtml`` returns the raw capture, so
  // the frame never waits forever.
  const [highlight, setHighlight] = useState<HighlightResult | null>(null);
  const highlightRequest = useRef(0);
  // Which elements have an answer, for the outlines the copy opens with. Read
  // when the copy is made: answers given later change its look, not the copy.
  const answeredRef = useRef<(element: ReviewElement) => boolean>(() => false);

  useEffect(() => {
    highlightRequest.current += 1;
    const request = highlightRequest.current;
    const html = documentHtml;
    // Located even with highlights hidden: whether the flagged element is in
    // this capture at all is labelled at the state picker either way.
    if (!html || scopedTargets.length === 0) {
      setHighlight(null);
      return;
    }
    setHighlight(null); // the frame waits while the outline is baked
    const key = activeStateKey ?? "";
    const scope = openingScope;
    scheduleIdle(() => {
      if (request !== highlightRequest.current) return; // superseded
      const result = buildHighlightedHtml(html, scopedTargets, (step) =>
        answeredRef.current(reviewElement(step, scopedTargets)),
      );
      setHighlight(result);
      // The page state on screen has what its highlight found.
      recordElements(scope, [[key, result.steps.map((step) => reviewElement(step, scopedTargets))]]);
    });
    // The page state and scope change with the document and its targets.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [documentHtml, scopedTargets]);

  const pageDoc = showHighlights && highlight ? highlight.srcDoc : (documentHtml ?? "");
  const srcDoc = layout?.css
    ? withStyle(pageDoc, layout.css)
    : layout
      ? pageDoc
      : withStyle(pageDoc, COPY_SCROLLBAR_CSS, "data-axcess-scrollbar");
  const highlightedCount = showHighlights && highlight ? highlight.found : 0;
  const unreachableCount = highlight ? highlight.unreachable.shadow + highlight.unreachable.frame : 0;
  // Only what this view can hold: a view whose targets are all in other
  // states has nothing to highlight, and must not wait for it forever.
  const highlightPending = showHighlights && scopedTargets.length > 0 && highlight === null;

  /** Missing elements for one picker option; the state on screen uses its highlight. */
  const missingFor = (key: string): MissingCount | undefined => {
    if (key === (activeStateKey ?? "")) {
      return highlight && !isPlaceholderData
        ? {
            // One no saved copy can hold is not missing from this one.
            missing: highlight.total - highlight.located - unreachableCount,
            total: highlight.total,
          }
        : undefined;
    }
    return missingByState.get(key);
  };

  // Where the stepper is going when Previous or Next leaves the page state
  // on screen: which page state ("" for page load), and which of its
  // flagged elements, from 0. ``done`` once the copy has opened on it (or
  // there was nothing to open on). Kept after that, so HTML view starts on
  // the same element. Cleared by a choice in the Page state list.
  const [arrival, setArrival] = useState<{ key: string; index: number; done: boolean } | null>(null);
  useEffect(() => setArrival(null), [openingScope]);
  // The same, for the frame's load handlers, which outlive a render.
  const arrivalRef = useRef(arrival);
  arrivalRef.current = arrival;
  const activeKeyRef = useRef(activeStateKey);
  activeKeyRef.current = activeStateKey;
  // The page state whose copy the frame has opened on a flagged element.
  const landedRef = useRef<string | null>(null);
  // How each flagged element in the copy looks, and what a press on its
  // outline does, for the same reason.
  const looksRef = useRef<MarkLook[]>([]);
  const pressRef = useRef<((index: number) => void) | null>(null);
  // Where this page state's elements start among the page's, and how many
  // the page has: the box's number ("4 of 15") is the stepper's.
  const numberingRef = useRef({ before: 0, total: 0 });
  // The flagged element the reader is on (``pageMark``).
  const pageMarkRef = useRef(0);

  // Best-effort: if the sandbox permits contentDocument access, bring the
  // highlighted element into view. Never required, the outline is baked in.
  const scrollToElement = useCallback(() => {
    if (scopedTargets.length === 0) return;
    let attempt = 0;
    const tryScroll = () => {
      try {
        const doc = frameRef.current?.contentDocument;
        if (doc) {
          // The outlined element the stepper is on, so the view and
          // "Flagged element 1 of N" agree; the targets themselves when the
          // highlights are hidden. A page state the stepper came to opens on
          // the element it was going to: its last one after Previous.
          const landing = arrivalRef.current;
          const going = landing && !landing.done && landing.key === (activeKeyRef.current ?? "");
          const marks = flaggedIn(doc).length;
          const index = going ? Math.max(0, Math.min(landing.index, marks - 1)) : 0;
          // The copy can be read and stepped through while its pictures still
          // load, and this runs after them. A reader who has gone on stays
          // where they are. Until 2026-12-24 the box went back to the first
          // element, while the count and Manual review stayed on the other:
          // an answer was then saved for an element that was not shown.
          if (showMark(doc, going ? index : pageMarkRef.current)) {
            landedRef.current = activeKeyRef.current ?? "";
            if (going) {
              setPageMark(index);
              setArrival((was) => (was && !was.done ? { ...was, done: true } : was));
            }
            return;
          }
          let el: Element | null = null;
          for (const t of directTarget ? [directTarget, ...scopedTargets] : scopedTargets) {
            if (el) break;
            el = findTargetElement(doc, t);
          }
          const target = el as HTMLElement | null;
          if (!target?.scrollIntoView) return;
          keepCentered(target);
          return;
        }
      } catch {
        // Opaque document, the highlight is baked in, only the auto-scroll is lost.
      }
      attempt += 1;
      if (attempt < 10) window.setTimeout(tryScroll, 60);
    };
    tryScroll();
  }, [scopedTargets, directTarget]);

  // Whether the saved copy is a page drawn on a drawing area (canvas), which
  // it cannot keep: said under the frame, highlights or not, since no
  // outline can point at anything the page drew. Checked when it loads, and
  // kept with the document it was checked in: a srcDoc frame can load before
  // an effect keyed on it would run.
  const [canvasCheck, setCanvasCheck] = useState<{ doc: string; drawn: boolean } | null>(null);
  const canvasPage = canvasCheck?.doc === srcDoc && canvasCheck.drawn;
  // Whether the saved copy, with its saved styles, still looks like the page
  // the scan checked (see ``lib/styleFingerprint``). Measured once its fonts
  // have settled, and kept with the document it was measured in, as above.
  const [styleCheck, setStyleCheck] = useState<{ doc: string; differs: boolean } | null>(null);
  const stylesDiffer = styleCheck?.doc === srcDoc && styleCheck.differs;
  const fingerprint = savedStyles?.fingerprint ?? null;
  const onFrameLoad = useCallback(() => {
    scrollToElement();
    try {
      const frame = frameRef.current;
      const doc = frame?.contentDocument;
      // Show the app's focus ring while focus is inside the saved copy. A
      // focused iframe matches none of :focus, :focus-within or
      // :focus-visible in the app's page, so CSS alone never drew a ring
      // and keyboard users could not see that focus had moved into the copy
      // (SC 2.4.7 Focus Visible, Level AA; October 2026 AAA audit). The copy
      // is same-origin, so its window's own focus and blur mark the frame,
      // and styles.css draws the ring on iframe[data-focused]. A new load
      // brings a new window, so the listeners never pile up.
      const view = frame?.contentWindow;
      if (frame && view) {
        delete frame.dataset.focused;
        view.addEventListener("focus", () => {
          frame.dataset.focused = "true";
        });
        view.addEventListener("blur", () => {
          delete frame.dataset.focused;
        });
      }
      // Escape inside the saved copy goes back to where the reader was
      // before it: the control that last had focus outside the copy (the
      // stepper, the review), or the toolbar's first button if that one is
      // gone or disabled. Said in the frame's name, which a screen reader
      // reads on the way in. The copy runs no scripts of its own, so no key
      // of the page's is taken. A shortcut, not the only way out: Tab
      // through the page also leaves the copy (SC 2.1.2 No Keyboard Trap,
      // Level A).
      doc?.addEventListener("keydown", (event) => {
        if (event.key !== "Escape") return;
        const back = beforeCopyRef.current;
        const target =
          back?.isConnected && !back.matches(":disabled")
            ? back
            : (toolbarRef.current?.querySelector<HTMLElement>("[data-view-controls] button:not(:disabled)") ??
              // The views, the first control in the bar.
              toolbarRef.current?.querySelector<HTMLElement>("nav a[href]"));
        if (!target) return;
        event.preventDefault();
        target.focus();
      });
      // Keyboard focus coming into the saved copy from the app (Tab or
      // Shift+Tab) goes straight on to the flagged element the reader is
      // on, where a screen reader reads it in its place on the page with
      // its "Flagged element 2 of 5" description (the developer's decision,
      // 2026-11-14; FlaggedStepper says what was weighed). Then it is
      // brought into view below the app's sticky top bar: the copy can
      // start below the screen on a short window (SC 2.4.11 Focus Not
      // Obscured (Minimum), Level AA).
      // - Not for a click or tap: a pointer press in the copy marks the
      //   focus that follows as the reader's own, and it stays where it
      //   landed. mousedown as well as pointerdown, because on a touch
      //   screen focus follows the mousedown the browser sends after the
      //   tap, not the pointerdown.
      // - Not for focus coming back after switching apps (inCopyRef).
      // - Done on the first focusin, in the same moment the browser puts
      //   focus on the page's first stop, so focus does not rest there
      //   first. Not yet checked with a screen reader: whether one still
      //   says that first stop before the element.
      // - Nothing happens when the element cannot take focus (hidden, or
      //   the whole page); the frame's name then does not promise it.
      // - The page's own tab order is not changed: the element gets
      //   tabindex="-1" only if it needs one to take focus (focusInCopy).
      if (doc) letPress(doc, pressRef);
      inCopyRef.current = false;
      let pointer = false;
      const pressed = () => {
        pointer = true;
        window.setTimeout(() => {
          pointer = false;
        }, 0);
      };
      doc?.addEventListener("pointerdown", pressed, true);
      doc?.addEventListener("mousedown", pressed, true);
      // The window's focus comes first, before the browser puts focus on
      // the copy's first stop, so a move made then is undone. It only
      // notes that focus came in; the move is made on the focusin that
      // follows, or, in a copy with nothing to focus, after the browser
      // is done.
      let entering = false;
      const moveToElement = () => {
        entering = false;
        if (!doc || !frameRef.current) return;
        const target = doc.querySelector<HTMLElement>("[data-axcess-current]");
        if (!target || doc.activeElement === target || !focusInCopy(target)) return;
        keepCentered(target);
        revealInPage(frameRef.current, target);
      };
      view?.addEventListener("focus", () => {
        const fromApp = !inCopyRef.current;
        inCopyRef.current = true;
        if (!fromApp || pointer) return;
        entering = true;
        window.setTimeout(() => {
          if (entering) moveToElement();
        }, 0);
      });
      doc?.addEventListener("focusin", () => {
        if (entering) moveToElement();
      });
      if (frame && doc) {
        setCanvasCheck({ doc: frame.srcdoc, drawn: drawnOnCanvas(doc) });
        if (fingerprint?.samples?.length) {
          const measured = frame.srcdoc;
          // `load` already waited for the stylesheets; fonts can still be
          // arriving, and one more settle tick lets late layout finish.
          void (doc.fonts?.ready ?? Promise.resolve())
            .then(() => new Promise((resolve) => window.setTimeout(resolve, 300)))
            .then(() => {
              if (frameRef.current?.srcdoc !== measured) return;
              setStyleCheck({ doc: measured, differs: looksDifferent(checkFingerprint(doc, fingerprint)) });
            })
            .catch(() => undefined);
        }
      }
    } catch {
      // Opaque document: nothing to measure.
    }
  }, [scrollToElement, fingerprint]);

  // What the element the reader is on is, for the line under the toolbar,
  // and the locator the occurrence was recorded with.
  const [currentElement, setCurrentElement] = useState<ElementDescription | null>(null);
  useEffect(() => setCurrentElement(null), [srcDoc]);

  // Which drawer of the Analysis bar is open, "" when none (see the bar's
  // comment). Here, not in each drawer, so a drawer that briefly has
  // nothing to show while the reader steps comes back as they left it.
  // Kept in this browser (as Hide highlights is), so the drawer the reader
  // left open is open again on the next page they inspect: a reviewer
  // working through 30 pages in Manual review opens it once (the
  // developer's request, 2026-12-15; it said screen reader users gain most,
  // since every extra press costs them more). The first time, all are
  // closed, as the developer chose on 2026-11-27, so the page copy starts
  // near the top. Settings can name one that is open on every page instead
  // (2026-12-23, lib/settingsCatalog.ts); another one the reader opens then
  // stays open until they inspect another page.
  // From 2026-12-01 to 2026-12-03 Element information opened by itself when
  // the page hid the element, because the reason sat only in that closed
  // section and under the copy. Since the "Where the highlight is" note
  // moved right under the View bar's controls, the reason is in view without it, and
  // opening the section showed the same words twice (the developer's call,
  // 2026-12-03; W3C COGA, "Making Content Usable",
  // https://www.w3.org/TR/coga-usable/, paraphrased: avoid repeating content
  // the reader has to read again).
  const elementHidden = currentElement ? hiddenOnPage(currentElement) : false;
  const boxNote = currentElement ? boxNoteText(currentElement) : null;
  // The note is orange when the element is not highlighted at all, as well
  // as when the page hid it (the developer's request, 2026-12-03; see the
  // note's comment in the View bar).
  const noteStandsOut = elementHidden || drawsNoBox(currentElement?.where ?? null);
  const { inspectorDrawer } = usePreferences();
  const [openDrawer, setOpenDrawer] = useState(() => drawerOpenFirst(inspectorDrawer));
  // This component stays when the address changes to another page, and Search
  // can change the setting from here.
  useEffect(() => setOpenDrawer(drawerOpenFirst(inspectorDrawer)), [page, inspectorDrawer]);
  const chooseDrawer = (key: string) => {
    setOpenDrawer(key);
    try {
      localStorage.setItem(OPEN_DRAWER_KEY, key);
    } catch {
      // storage unavailable, the drawer still opens for this page
    }
  };

  /**
   * Make outlined element ``index`` the current one: solid outline, the
   * numbered box over it, scrolled to the centre, and described. False when
   * the document has no outlined elements (highlights off, or none found).
   */
  function showMark(doc: Document, index: number, centre = true): boolean {
    const marks = flaggedIn(doc);
    if (marks.length === 0) {
      spotlight(null, "", doc);
      noteCurrent(doc, null, "");
      setLandsOnElement(false);
      return false;
    }
    marks.forEach((mark, i) => markCurrent(mark, i === index));
    showLooks(doc, looksRef.current);
    const target = marks[index] ?? null;
    // Numbered as the stepper numbers it: across the page's page states, so
    // the box and the stepper never give one element two numbers.
    const { before, total } = numberingRef.current;
    const all = Math.max(total, before + marks.length);
    const place = before + index + 1;
    spotlight(target, all > 1 ? `${place} of ${all}` : "Flagged element", doc, (el) =>
      setCurrentElement(describeElement(el)),
    );
    noteCurrent(doc, target, all > 1 ? `Flagged element ${place} of ${all}` : "Flagged element");
    setLandsOnElement(canFocusInCopy(target));
    if (target && centre) keepCentered(target);
    return true;
  }

  // Which outlined element the reader is on, for Previous / Next in the
  // saved copy, as HTML view has.
  const [pageMark, setPageMark] = useState(0);
  pageMarkRef.current = pageMark;

  // One stepper for the whole page: Previous and Next go on into the next
  // page state that holds the issue, in the Page state list's order, and
  // the list then shows that page state (FlaggedStepper says why).
  const activeKey = activeStateKey ?? "";
  const arriving = arrival !== null && !arrival.done;
  const elementsByState = stepElements.scope === openingScope ? stepElements.byState : NO_ELEMENTS;
  const stateElements = elementsByState.get(activeKey) ?? [];
  // Where this page state opens: on the occurrence that the link is for, else on
  // the first. Back to it whenever the frame's document changes, and before that
  // is painted: a press on Next could come first otherwise, and be undone.
  const directAt = stateElements.findIndex(({ a11yIds, imageIds }) =>
    [...a11yIds, ...imageIds].includes(directOccurrence),
  );
  const opensAt = Math.max(0, directAt);
  useLayoutEffect(() => setPageMark(opensAt), [srcDoc, opensAt]);
  const walkKeys = useMemo(
    () =>
      reviewing
        ? [
            ...(issueAtLoad ? [""] : []),
            ...offeredStates.filter((state) => findingStateKeys.has(state.state_key)).map((state) => state.state_key),
          ]
        : [],
    [reviewing, issueAtLoad, offeredStates, findingStateKeys],
  );
  // Page load without a saved copy is counted only once the reader has seen
  // it: counting it would load the live site (``loadCheck``). Until then it is one
  // of the page states that are not counted. Manual review said "All 2 checked"
  // though nobody had looked at page load (2026-12-24).
  const countable = (key: string) => key !== "" || key === activeKey || loadCheck;
  const notRead = walkKeys.filter((key) => !elementsByState.has(key));
  const counting = notRead.some(countable);
  const uncounted = checked.uncounted + notRead.filter((key) => !countable(key)).length;
  const groups = (walkKeys.length > 0 ? walkKeys : [activeKey])
    .map((key) => ({ key, count: elementsByState.get(key)?.length ?? 0 }))
    .filter((group) => group.count > 0 || group.key === activeKey);
  const startOf = (key: string) => {
    let start = 0;
    for (const group of groups) {
      if (group.key === key) return start;
      start += group.count;
    }
    return start;
  };
  const pageTotal = groups.reduce((total, group) => total + group.count, 0);
  const activeBefore = startOf(activeKey);
  const activeCount = stateElements.length;
  numberingRef.current = { before: activeBefore, total: pageTotal };
  const stepIndex = arrival && !arrival.done ? startOf(arrival.key) + arrival.index : activeBefore + pageMark;
  const acrossStates = walkKeys.length > 1;

  // A person's review of the element the reader is on: every occurrence of
  // the issue outlined there, in this page state, gets the same review.
  const queryClient = useQueryClient();
  // Issue notes as typed, by element, and titles, by the confirmed problem they
  // name, until they are stored. They save by themselves a moment later
  // (ElementReview), also after Previous or Next.
  const [notesDrafts, setNotesDrafts] = useState<Record<string, Draft>>({});
  const [titleDrafts, setTitleDrafts] = useState<Record<number, Draft>>({});
  // Reviews saved while this page is open, by occurrence, over the ones it
  // opened with. Kept here rather than written into the page evidence:
  // changing that data re-runs the highlighting, which rebuilds this panel
  // (losing the "Saved." message) and moves the saved copy under the reader.
  const [savedReviews, setSavedReviews] = useState<Record<string, StoredReview>>({});
  const openedReviews = useMemo(
    () =>
      Object.fromEntries<StoredReview | null>([
        ...(pageEvidence?.a11y_findings ?? []).map((f) => [occurrenceKey("a11y", f.id), f.review] as const),
        ...(pageEvidence?.image_occurrences ?? []).map(
          (image) => [occurrenceKey("image", image.occurrence_id), image.review] as const,
        ),
      ]),
    [pageEvidence],
  );
  // What the stepper goes through, in all page states. On its way to another
  // one, it is already on that one's element.
  const pageElements = groups.flatMap((group) => elementsByState.get(group.key) ?? []);
  const reviewOf = (key: string): StoredReview | null => savedReviews[key] ?? openedReviews[key] ?? null;
  const reviewedOccurrences = (element: ReviewElement): ReviewedOccurrence[] =>
    occurrencesOf(element).map((occurrence) => ({ occurrence, review: reviewOf(occurrence.key) }));
  const storedReview = (element: ReviewElement) => elementReview(reviewedOccurrences(element));
  const answered = (element: ReviewElement) => Boolean(storedReview(element)?.decision);
  const currentReviewElement = pageElements[stepIndex];
  const canBeReviewed = (element: ReviewElement | undefined) =>
    reviewing && element !== undefined && element.a11yIds.length + element.imageIds.length > 0;
  const canReview = canBeReviewed(currentReviewElement);
  // The issue's plain-language title, for the suggested notes. The same
  // query, and so the same cache, as the issue page the reader came from.
  const { data: issueDetail } = useQuery({
    ...issueDetailQuery(scan, issueKey ?? ""),
    // Not only while reviewing: the header's "Issue type:" line and the
    // Issue guidance caret use it too.
    enabled: Boolean(issueKey),
    staleTime: 60_000,
  });
  // The confirmed problems of the issue type, which others can be repeats of.
  // Opened for one element (``?selector=``), the issue type is that element's.
  // An older link can name it in short ("alfa:sia-r111"), so its occurrences
  // say what it is. They are asked for on their own, and again each time the list
  // of them opens, since another window can have changed them. The issue type's
  // details do not have them: those take up to 3 seconds on a large report, and a
  // late answer would move the list under a press. When they cannot be loaded
  // again, the list says so itself, beside the ones it had. So they are not among
  // the queries that one notice speaks for (hooks/reportRefresh.ts).
  const reviewedType = currentFindings[0]?.issue_key ?? issueKey ?? null;
  const confirmedKey = ["confirmed-problems", scan, reviewedType];
  const confirmed = useQuery({
    // By page: a very long list starts with what this one repeats. Until it is here,
    // the list is the one that another page has loaded. That also stays when this one
    // cannot be loaded. As ``placeholderData`` it would go, and what a repeat is of.
    queryKey: [...confirmedKey, page],
    queryFn: () => api.getConfirmedProblems(scan, reviewedType ?? "", page),
    initialData: () => queryClient.getQueriesData<ConfirmedProblems>({ queryKey: confirmedKey }).at(-1)?.[1],
    initialDataUpdatedAt: 0,
    enabled: reviewing && reviewedType !== null,
    select: confirmedIn,
  });
  const otherPages: Elsewhere =
    // First whether the last try failed: the list from before it is still here.
    confirmed.isError
      ? confirmed.isFetching
        ? "loading"
        : "failed"
      : (confirmed.data?.which ?? (reviewedType === null ? "all" : "loading"));
  const facts = useMemo(() => pageOccurrences(pageEvidence), [pageEvidence]);
  /** The kinds of all the results on an element. It can have several: two pieces
   *  of text in one paragraph, or the files of one image. */
  const kindsOn = (element: ReviewElement) =>
    [...new Set(occurrencesOf(element).map(({ key }) => facts.get(key)?.kind ?? key))].sort().join();
  // What the scan recorded about the element the reader is on: its first result.
  const currentFacts = currentReviewElement && facts.get(occurrencesOf(currentReviewElement)[0]?.key);
  // Those of the same kind as this element first: it most likely repeats one.
  const problems = confirmedProblems({
    pageId: page,
    occurrences: [...facts.values()].filter((one) => one.issue_key === reviewedType),
    reviewOf,
    elements: pageElements,
    reported: confirmed.data?.problems ?? [],
    elsewhere: otherPages,
    seedUrl: scanData?.seed_url ?? "",
    drafts: titleDrafts,
  }).sort((a, b) => Number(b.kind === currentFacts?.kind) - Number(a.kind === currentFacts?.kind));
  // The other elements of its kind with no answer yet, which a "yes" can
  // include (ElementReview). Only in its own page state: the saved copy
  // outlines them, so the reader sees what a "yes" would do. Only with the same
  // kinds of results, no more and no fewer: one that this element lacks is no
  // repeat of anything here, and needs a look of its own. Going by the first
  // result alone hid the others from the report (2026-12-24). Nor one with an
  // answer to a part of it, which a list can give: the rest was made a repeat
  // beside a "no" (2026-12-24). Ticked or not is as they left it, for checks that
  // failed apart from those that could not tell.
  const [includes, setIncludes] = useState({ failed: true, cantTell: false });
  const ofOutcome = currentFacts?.cant_tell ? "cantTell" : "failed";
  const including = includes[ofOutcome];
  // The confirmed problem whose elements are ringed, when it is not the one of
  // the answer: pointed at in the list, or having its title changed.
  const [shownProblem, setShownProblem] = useState<ShownProblem | null>(null);
  // How many times the reader went to an element by pressing its outline.
  const [came, setCame] = useState(0);
  const kinds = currentReviewElement ? kindsOn(currentReviewElement) : "";
  const like =
    canReview && !answered(currentReviewElement)
      ? includedAtOnce(
          ((arriving ? elementsByState.get(arrival.key) : stateElements) ?? []).filter(
            (one) =>
              one.key !== currentReviewElement.key &&
              reviewedOccurrences(one).every(({ review }) => !review?.decision) &&
              kindsOn(one) === kinds,
          ),
        )
      : [];
  // How each flagged element in the copy looks (lib/markLook.ts). A ring shows
  // what goes with the element the reader is on: the problem of its answer with
  // all its repeats, or what a "yes" will include. While they point at a
  // problem in the list it is that one, with what would join it, and while they
  // change a title only the ones it is the title of. Only while Manual review is
  // open, which is where all of that is said and chosen.
  const ringed =
    problems.find(({ ids }) => ids.includes(shownProblem?.id ?? -1)) ??
    (currentReviewElement ? problemOf(storedReview(currentReviewElement), problems) : null);
  const joining = new Set(including && shownProblem?.joining !== false ? like.map(({ key }) => key) : []);
  const looks = stateElements.map((element): MarkLook => {
    const on = reviewedOccurrences(element);
    return {
      checked: Boolean(elementReview(on)?.decision),
      grouped:
        openDrawer === "review" && (joining.has(element.key) || (ringed !== null && belongsTo(ringed, on))),
    };
  });
  looksRef.current = looks;
  answeredRef.current = answered;
  const looksSaid = looks.map(({ checked: done, grouped }) => `${done}${grouped}`).join();
  useEffect(() => {
    try {
      const doc = frameRef.current?.contentDocument;
      // Before the copy has loaded, it does this itself (``showMark``).
      if (doc && flaggedIn(doc).length === looksRef.current.length) showLooks(doc, looksRef.current);
    } catch {
      // Opaque document: the outlines stay as they were when it opened.
    }
  }, [looksSaid]);
  // Issue notes suggested from the scan: page state, element, problem.
  const activeState = data?.states.find((state) => state.state_key === activeStateKey) ?? null;
  const suggestedNotes =
    canReview && !arriving && currentElement && issueDetail
      ? suggestIssueNotes({
          clickChain: activeState ? clickChain(activeState) : null,
          kind: currentElement.kind,
          text: currentElement.text,
          title: issueDetail.row.title,
          details: currentFindings
            .filter((f) => currentReviewElement.a11yIds.includes(f.id))
            .map((f) => f.failure_summary ?? ""),
        })
      : "";
  const setNotesDraft = (key: string, change: DraftChange) =>
    setNotesDrafts((drafts) => withDraft(drafts, key, change));
  const setTitleDraft = (problem: number, change: DraftChange) =>
    setTitleDrafts((drafts) => withDraft(drafts, problem, change));
  const reviewsRead = useRef(0);
  /** Show what a save or an undo did at once, all of it that is on this page. */
  const reviewSaved = ({ changed, kept, named = [] }: ReviewsSaved, titled: boolean) => {
    // A read that is still under way can be older than this.
    reviewsRead.current += 1;
    setSavedReviews((reviews) => {
      const next = { ...reviews };
      for (const change of changed) {
        const { key } = occurrenceById(change);
        // Another page reads its own when it opens.
        if (!(key in openedReviews)) continue;
        const was = next[key] ?? openedReviews[key] ?? NO_REVIEW;
        next[key] = { ...was, ...change.after, notes: change.after.notes ?? was.notes, id: change.review_id };
      }
      for (const review of [...named, ...kept]) {
        const { key } = occurrenceById(review);
        if (key in openedReviews) next[key] = review;
      }
      return next;
    });
    // Notes and titles save as they are typed, and change no count and no
    // status. What they show in is marked out of date without loading it now,
    // so the next visit reads them.
    void queryClient.invalidateQueries({ queryKey: ["page-evidence", scan], refetchType: "none" });
    if (!titled) return;
    // A title of a problem on another page is not among this page's reviews.
    const titles = new Map(named.map(({ id, title }) => [id, title]));
    queryClient.setQueriesData<ConfirmedProblems>({ queryKey: confirmedKey }, (was) =>
      was && {
        ...was,
        confirmed: was.confirmed.map((one) => ({ ...one, title: titles.get(one.review_id) ?? one.title })),
      },
    );
    // A list that is still on its way can be from before this title, and put the old one
    // back on screen (2026-12-24). So it is asked for again.
    void queryClient.invalidateQueries({ queryKey: confirmedKey, fetchStatus: "fetching" });
  };
  /** Show what another window has answered on this page since it was opened.
   *  When that cannot be read, the screen stays as it is until the next time. */
  const readReviews = async () => {
    reviewsRead.current += 1;
    const read = reviewsRead.current;
    const now = await api.getPageReviews(scan, page).catch(() => null);
    if (now && read === reviewsRead.current) reviewSaved({ changed: [], kept: now.reviews }, false);
  };
  // The elements, by their number, whose issue notes are not stored yet, for
  // the question before the page is left (UnsavedReviewsGuard). A box a
  // person emptied keeps an empty draft, which is stored: compared here.
  const unsavedNotes = pageElements.flatMap((element, place) => {
    const draft = notesDrafts[element.key];
    return draft && draft.text.trim() !== (storedReview(element)?.notes ?? "") ? [place + 1] : [];
  });
  // The same for titles, by what they say. Only a confirmed problem has one, so
  // when it is not one any more its draft is not waiting to be saved. It stays
  // for "Undo answer".
  const unsavedTitles = problems.filter(({ typed, title, words }) => {
    const text = typed?.trim();
    return text !== undefined && text !== title && text !== (title || words);
  });
  const saveFailed =
    Object.values(notesDrafts).some(({ failure }) => failure) || problems.some(({ id }) => titleDrafts[id]?.failure);

  // The counts beside the question: every element of the page, as the stepper
  // counts them.
  const reviewCounts = {
    checked: pageElements.filter((element) => storedReview(element)?.decision).length,
    total: pageElements.length,
  };

  // The occurrence an AI suggestion is asked for: the first one on the
  // element the reader is on. Occurrences sharing an element are of the same
  // issue on the same markup, so one suggestion fixes them all.
  const currentOccurrence = useMemo((): { kind: SuggestionOccurrenceKind; id: number } | null => {
    // Only an occurrence the server says can get a fix suggestion: one of
    // an issue marked "for information" would be refused (can_suggest).
    const imageOk = new Set(
      (pageEvidence?.image_occurrences ?? []).filter((i) => i.can_suggest).map((i) => i.occurrence_id),
    );
    const findingOk = new Set(
      (pageEvidence?.a11y_findings ?? []).filter((f) => f.can_suggest).map((f) => f.id),
    );
    for (const index of highlight?.steps[pageMark]?.targets ?? []) {
      const target = scopedTargets[index];
      if (target?.imageOccurrenceId !== undefined) {
        return imageOk.has(target.imageOccurrenceId)
          ? { kind: "image", id: target.imageOccurrenceId }
          : null;
      }
      const findingId = target?.findingIds?.find((id) => findingOk.has(id));
      if (findingId !== undefined) return { kind: "a11y", id: findingId };
    }
    return null;
  }, [highlight, pageMark, scopedTargets, pageEvidence]);
  // Same gating as the page details screen (PageEvidence): only an
  // unprotected report, and only when an administrator turned the feature on.
  const { data: suggestionStatus } = useQuery({
    queryKey: ["suggestion-status"],
    queryFn: api.getSuggestionStatus,
    retry: false,
    staleTime: 30_000,
  });
  const suggestionsApply =
    !!scanData && !scanData.protection && suggestionStatus !== undefined;
  const suggestions: SuggestionAvailability | null =
    // Keep saved answers visible when AI is off; request controls are hidden
    // inside FixSuggestion. W3C COGA (paraphrased: preserve context),
    // https://www.w3.org/TR/coga-usable/.
    suggestionsApply ? suggestionStatus : null;
  // AI turned off is not "blocked": nothing is said (SuggestionsBlockedNote).
  const suggestionsBlocked =
    suggestionsApply && !suggestionStatus.enabled && suggestionStatus.reason !== "turned_off"
      ? suggestionStatus
      : null;
  // With AI off, the panel shows only for a saved answer: an empty panel
  // would be a box with nothing in it. Same cache entry FixSuggestion reads.
  const saved = useSavedSuggestion(
    scan,
    currentOccurrence?.kind ?? "a11y",
    currentOccurrence?.id ?? 0,
    Boolean(suggestions && !suggestions.enabled && currentOccurrence),
  );
  // With AI features removed (Settings, "Remove AI features"), not only turned
  // off, the panel goes for a saved answer too (the developer's request,
  // 2026-12-08): someone who removed AI does not want its name on every
  // element. Turned off keeps the answer readable, as before (W3C COGA,
  // paraphrased: preserve context). The answer is not deleted, so it is back
  // when AI features are set up again. Page details still shows it, on purpose:
  // hiding it there too, so both screens match, was offered and the developer
  // said no (2026-12-08).
  const aiRemoved = useAiRemoved();
  const hasSaved = Boolean(!aiRemoved && saved.data && saved.data.status !== "cancelled");
  // Which of the two panels under the toolbar show (see the comment on that
  // row for the layout).
  const showSuggestion = Boolean(
    showHighlights &&
      highlightedCount > 0 &&
      currentOccurrence &&
      (suggestions?.enabled || suggestionsBlocked || hasSaved),
  );
  // The review stays while the stepper is on its way to another page state, so
  // focus stays on the answer that was pressed (ElementReview, ``waiting``).
  const showReview =
    showHighlights && canReview && (arriving || (highlightedCount > 0 && currentElement !== null));
  const goToPageMark = (index: number, hold = false) => {
    const bounded = Math.max(0, Math.min(highlightedCount - 1, index));
    setPageMark(bounded);
    try {
      const doc = frameRef.current?.contentDocument;
      if (!doc) return;
      const held = hold && allInView(flaggedIn(doc)[bounded]);
      if (held) stopCentering();
      showMark(doc, bounded, !held);
    } catch {
      // Opaque document: the outlines are baked in, only the stepping is lost.
    }
  };

  // The Loaded DOM tab locates the flagged elements in its own inert parse of
  // the capture and reports how many it found; the count feeds the header line
  // beside the source. Stable across renders so the source is not re-walked
  // on every state change.
  const [domMarkCount, setDomMarkCount] = useState(0);
  // Where HTML view draws its Previous / Next and Copy page code: a place in
  // the View bar, where Page view's stepper is (see the View bar's comment).
  const [domControls, setDomControls] = useState<HTMLElement | null>(null);
  const locateFlagged = useCallback(
    (doc: Document) =>
      scopedTargets
        .map((target) => findTargetElement(doc, target))
        .filter((element): element is Element => element !== null),
    [scopedTargets],
  );

  /** Go to element ``index`` of the page, counted across its page states.
   *  ``hold``: leave the copy where it is when all of the element shows. */
  const goToElement = (index: number, hold = false) => {
    let rest = index;
    for (const group of groups) {
      if (rest < group.count) {
        const going = arrival && !arrival.done ? arrival : null;
        if (group.key === (going?.key ?? activeKey)) {
          // Pressed again before the copy opened: it opens there instead.
          if (going) {
            if (tab === "page") setArrival({ ...going, index: rest });
          } else goToPageMark(rest, hold);
        } else if (!(going && tab === "dom")) {
          setArrival({ key: group.key, index: rest, done: false });
          navigate(stateHref(group.key || null), { replace: true });
        }
        return;
      }
      rest -= group.count;
    }
  };
  /**
   * The reader pressed the outline of flagged element ``index`` in the copy (or
   * Enter on it): go to it, open Manual review, and put focus on its question
   * (ElementReview, ``came``). The developer asked for it (2026-12-23), so that
   * a reviewer who sees a problem on the page can go straight to it.
   *
   * Previous and Next go to flagged elements too, which "One control, one job"
   * (AGENTS.md) warns about. The developer was told and chose to keep both: an
   * outline goes straight to the element a person sees; the stepper goes through
   * all of them in order, into the other page states too, and reaches one that is
   * too small to press, or hidden. Rejected: a small button beside each outline,
   * which would cover the page that is being judged.
   *
   * The copy stays where it is, so what was pressed stays under the pointer,
   * and the next one is where the reader saw it. It is centred, as after Next,
   * only when part of it is out of view, as when Manual review opened above the
   * copy and pushed it down (the effect after this).
   *
   * A press right after another one is left out. The first can move the copy, and
   * the list in Manual review can lie over it, so the second press of a double
   * press would land on an outline that nobody aimed at.
   */
  const pressOutline = (index: number) => {
    if (Date.now() < quietUntil.current) return;
    quietUntil.current = Date.now() + DOUBLE_PRESS_MS;
    goToElement(activeBefore + index, true);
    if (!canBeReviewed(stateElements[index])) return;
    chooseDrawer("review");
    setCame((times) => times + 1);
  };
  // Manual review opens above the copy and pushes it down, so the element it
  // asks about could end up below the screen, whichever way it was opened: with
  // its button, or by a press on the outline. The copy then scrolls to it, as
  // after Next, and the page itself does not move (keepCentered says why).
  useEffect(() => {
    if (openDrawer === "review") goToPageMark(pageMark, true);
    // Only as it opens: the reader may then scroll the copy away from it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openDrawer]);
  // With one link to a document, there is nowhere to go.
  pressRef.current = reviewing || highlightedCount > 1 ? pressOutline : null;
  // Arrived, but nothing to open on (highlights hidden, or none found in
  // this copy): the stepper stops waiting. In HTML view too the copy opens
  // on the element (``scrollToElement``), since it stays laid out there
  // (``domShared``), so HTML view waits for it as Page view does.
  useEffect(() => {
    if (!arrival || arrival.done || arrival.key !== activeKey || isPlaceholderData) return;
    if (
      !data?.render.ok ||
      !data.render.dom_html ||
      !showHighlights ||
      (!highlightPending && highlightedCount === 0)
    ) {
      setArrival({ ...arrival, done: true });
    }
  }, [arrival, activeKey, isPlaceholderData, data, showHighlights, highlightPending, highlightedCount]);
  // The other page states counted after the copy opened: number its box
  // again, without moving it ("1 of 4" becomes "1 of 15").
  useEffect(() => {
    if (arriving || landedRef.current !== activeKey) return;
    try {
      const doc = frameRef.current?.contentDocument;
      if (doc) showMark(doc, pageMark, false);
    } catch {
      // Opaque document: nothing to number.
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeBefore, pageTotal]);
  // Whether the toolbar steps through outlined elements (FlaggedStepper).
  // It stays while the stepper is on its way to another page state, so
  // focus stays on the button that was pressed.
  const stepping =
    showHighlights && ((!highlightPending && highlightedCount > 0) || (arriving && tab === "page"));
  // One element the reader is on, in both views (the developer's request,
  // 2026-12-18). HTML view's Previous / Next move Page view's copy too
  // (``goToPageMark``), so the drawers about the element follow the code;
  // and HTML view opens on the element Page view is on. Until then each
  // view had its own: Page view said "26 of 26" while HTML view said "24 of
  // 26", and a review could have been saved for the element Page view was
  // on while the code showed another. The copy stays laid out, though out
  // of sight, while HTML view shows, so what Element information measures
  // (size, whether the page hides it) is still right. Only while both
  // views found the same elements: each finds them in its own copy of the
  // page code, in document order, so the same count means the same
  // elements in the same order. Otherwise HTML view steps on its own and
  // leaves out the drawers about the element.
  const domShared = stepping && !arriving && domMarkCount === highlightedCount;
  // Where HTML view starts: where the stepper is going in a page state it
  // came to, else the element Page view is on.
  const domStart =
    arrival && !arrival.done && arrival.key === activeKey
      ? arrival.index
      : domShared
        ? pageMark
        : arrival?.key === activeKey
          ? arrival.index
          : opensAt;

  // The Page state list's words for each page state: the last click, "After
  // “Expand to full screen”", so the box stays short (the developer's choice,
  // 2026-12-17). Every click, and the count, are in the open list. Two page
  // states that end with the same click say
  // every click, so no two choices read the same (SC 2.4.6 Headings and
  // Labels, Level AA).
  const stateNames = useMemo(() => {
    const names = new Map<string, { label: string; steps: string[] }>();
    for (const state of offeredStates) {
      const path = state.path_labels.length > 0 ? state.path_labels : [state.revealed_by];
      const last = path[path.length - 1] ?? "";
      names.set(state.state_key, {
        label: `After “${shortName(last, BOX_NAME_LETTERS)}”`,
        steps: path.map((name) => shortName(name)),
      });
    }
    const uses = new Map<string, number>();
    for (const name of names.values()) uses.set(name.label, (uses.get(name.label) ?? 0) + 1);
    for (const state of offeredStates) {
      const name = names.get(state.state_key);
      if (name && (uses.get(name.label) ?? 0) > 1) name.label = `After ${clickChain(state)}`;
    }
    return names;
  }, [offeredStates]);

  // The sentence under the Page state list: where else the occurrences are,
  // or, opened from a document, which states show its hidden links. Only the
  // occurrences the stepper cannot reach: Next goes to the others, and its
  // count says how many there are.
  const walking = tab === "dom" ? domMarkCount > 0 : stepping;
  const reached = (key: string) =>
    walking &&
    walkKeys.includes(key) &&
    (elementsByState.get(key)?.length ?? (countable(key) ? 1 : 0)) > 0;
  const unreached = elsewhere.filter((state) => !reached(state.key));
  const elsewhereCount = unreached.reduce((total, state) => total + state.count, 0);
  const elsewhereText =
    unreached.length > 0
      ? elsewhereSentence(elsewhereCount, unreached.length, Boolean(activeStateKey))
      : documentStates && !activeStateKey
        ? documentStatesSentence(
            documentStates.states.map((state) => {
              const saved = data?.states.find((s) => s.state_key === state.state_key);
              return { chain: saved ? clickChain(saved) : "a control", count: state.places.length };
            }),
            documentStates.never_shown,
            documentStates.unchecked_states,
          )
        : null;

  if (error) {
    return (
      <EmptyState
        title="This page cannot be shown"
        message={
          error instanceof Error
            ? error.message
            : "Axcess could not show this page. The scan may still be running, the page may be from a sign-in scan, or the page may be outside the scan's scope."
        }
        action={
          <LinkButton
            to={pageEvidencePath({
              scanId: scan,
              pageId: page,
              origin: params.get("origin") ?? undefined,
              backTo: params.get("back") ?? undefined,
            })}
            variant="primary"
          >
            Back to page evidence
          </LinkButton>
        }
      />
    );
  }
  if (stateKey === undefined) {
    return (
      <StatusMessage as="div" className="py-8 text-sm text-fg-muted" innerClassName="flex items-center gap-2">
        <Loader2 className="h-4 w-4 animate-spin" aria-hidden />
        Finding the page state where these occurrences appear…
      </StatusMessage>
    );
  }
  if (isLoading || !data) {
    return (
      <StatusMessage as="div" className="py-8 text-sm text-fg-muted" innerClassName="flex items-center gap-2">
        <Loader2 className="h-4 w-4 animate-spin" aria-hidden />
        Getting the page ready…
      </StatusMessage>
    );
  }

  const { page: pageInfo, render } = data;
  const displayTitle = pageInfo.title || pageInfo.url;
  const liveUrl = pageInfo.url;
  const status = render.status_code != null && render.status_code !== 200 ? ` (server code ${render.status_code})` : "";
  // The line under the page address, only when the page on screen is not
  // what a reader assumes: a saved copy the server answered normally. A page
  // state is a saved copy too, so it says nothing more unless the server's
  // answer was not the usual one ("Saved copy (server code 404)"). Until
  // 2026-11-27 a page state always said "Saved page state" here; the
  // developer removed it, since the Page state list above the page already
  // says which state is shown.
  //
  // No line for a page state with no saved copy: nothing tried to load the
  // live page, so "Could not load the live page" was untrue there (report
  // 96, 2026-11-30), and the message over the page says what is missing.
  const renderNote = !render.ok
    ? render.source === "state"
      ? null
      : "Could not load the live page"
    : render.source === "stored" || render.source === "state"
      ? status
        ? `Saved copy${status}`
        : null
      : `Live page${status}`;
  // What the first tab holds: a copy the scan saved, or the live page
  // loaded just now because no copy was saved.
  const copyName =
    render.source === "stored" || render.source === "state" ? "Saved copy" : "Live page";
  // Opened from the Documents tab, the marks are the links to one file, so
  // every line about them says that and names the file, rather than
  // "flagged element" or "This issue type has no element to mark", which
  // were wrong here: a link to a document flags nothing, and there is no
  // issue type. Rejected: reusing the issue wording, which told the reader
  // something untrue (AGENTS.md, Interface language rule 5: keep text
  // accurate to the code). Why nothing is marked is said in words, never
  // left as a copy with no box (SC 1.3.3 Sensory Characteristics, Level A).
  const documentQuote = documentOnPage ? `“${documentOnPage.name}”` : "this document";
  const revealedBy = [
    ...new Set(
      (documentOnPage?.refs ?? [])
        .filter((ref) => ref.how === "revealed_link")
        .map((ref) => `“${ref.revealed_by ?? "a control"}”`),
    ),
  ];
  const revealedList =
    revealedBy.length <= 1 ? (revealedBy[0] ?? "") : `${revealedBy.slice(0, -1).join(", ")} or ${revealedBy[revealedBy.length - 1]}`;
  const documentNote: string | null =
    fileId == null
      ? null
      : documentError
        ? "Axcess could not look up the links to this document. Reload the page to try again."
        : !documentOnPage
          ? null
          : !documentOnPage.saved_copy
            ? `The scan did not save a copy of this page, so Axcess cannot mark the link to ${documentQuote}.`
            : documentOnPage.places.length === 0 && revealedBy.length > 0
              ? `The link to ${documentQuote} appears only after pressing ${revealedList}. This copy shows the page at page load, so the link is not in it.`
              : documentOnPage.places.length === 0
                ? `Axcess could not find the link to ${documentQuote} in this copy. The page may have changed since the scan.`
                : revealedBy.length > 0
                  ? `Another link to ${documentQuote} appears only after pressing ${revealedList}, so it is not in this copy.`
                  : null;
  const stepperNoun =
    fileId != null
      ? { one: "Link to this document", many: "Links to this document", count: "link to this document" }
      : undefined;

  // The Analysis bar's drawers, in order, each only when it has something to
  // show (the bar's comment, where it is drawn, says why).
  // The drawers about the element the reader is on (the AI suggestion, the
  // review, Element information) show in HTML view only while it is on the
  // same element as Page view (``domShared``); the others are about the
  // issue type or the page state, and show in both.
  const elementDrawers = tab === "page" || domShared;
  const drawers: Array<{
    key: keyof typeof INSPECTOR_DRAWER_LABEL;
    id: string;
    name: string;
    label: ReactNode;
    icon: LucideIcon;
    content: ReactNode;
  }> = [];
  if (issueDetail) {
    drawers.push({
      key: "guidance",
      id: "inspect-guidance",
      name: INSPECTOR_DRAWER_LABEL.guidance,
      icon: Lightbulb,
      label: INSPECTOR_DRAWER_LABEL.guidance,
      content: <IssueGuidance detail={issueDetail} />,
    });
  }
  if (evidenceCount > 0) {
    drawers.push({
      key: "evidence",
      id: "inspect-evidence",
      name: INSPECTOR_DRAWER_LABEL.evidence,
      icon: ScanEye,
      // The count is part of the button's name ("Scan evidence 9
      // occurrences"), right after the words it counts.
      label: (
        <>
          {INSPECTOR_DRAWER_LABEL.evidence}{" "}
          <span className="font-normal">{`${evidenceCount} occurrence${evidenceCount === 1 ? "" : "s"}`}</span>
        </>
      ),
      content: (
        // Keyed on the page state: another state's list starts short again.
        <ScanEvidence
          key={activeStateKey ?? ""}
          findings={scopedFindings}
          images={scopedImages}
          issueTitle={issueDetail?.row.title ?? null}
        />
      ),
    });
  }
  // The suggestion needs only the occurrence, so it must not wait for, or
  // vanish with, the saved copy; keyed on the occurrence so stepping never
  // shows the last element's suggestion.
  if (elementDrawers && showSuggestion && currentOccurrence) {
    drawers.push({
      key: "ai",
      id: "inspect-ai",
      name: INSPECTOR_DRAWER_LABEL.ai,
      icon: Sparkles,
      label: INSPECTOR_DRAWER_LABEL.ai,
      content: (
        <>
          {suggestions && (
            <FixSuggestion
              key={`${currentOccurrence.kind}-${currentOccurrence.id}`}
              scanId={scan}
              kind={currentOccurrence.kind}
              occurrenceId={currentOccurrence.id}
              availability={suggestions}
              headingLevel={3}
              standalone
            />
          )}
          {suggestionsBlocked && (
            <SuggestionsBlockedNote status={suggestionsBlocked} className={suggestions ? "mt-3" : ""} />
          )}
        </>
      ),
    });
  }
  // The review needs the element described, so it waits for the copy, except
  // on the way from one page state to another (``showReview``).
  if ((elementDrawers || arriving) && showReview) {
    drawers.push({
      key: "review",
      id: "inspect-review",
      name: INSPECTOR_DRAWER_LABEL.review,
      icon: ClipboardCheck,
      label: (
        <>
          {INSPECTOR_DRAWER_LABEL.review}
          {saveFailed && (
            <>
              <span className="sr-only">, </span>
              <span className="rounded-2xs border border-current px-1.5 text-2xs font-semibold">Not saved yet</span>
            </>
          )}
        </>
      ),
      content: (
        <div role="group" aria-label="The flagged element you are on">
          <ElementReview
            key={`${scan}:${page}`}
            scanId={scan}
            pageId={page}
            elements={pageElements}
            index={stepIndex}
            onGo={goToElement}
            waiting={arriving}
            counting={counting}
            uncounted={uncounted}
            suggestedNotes={suggestedNotes}
            counts={reviewCounts}
            saved={storedReview(currentReviewElement)}
            occurrences={reviewedOccurrences(currentReviewElement)}
            answered={answered}
            facts={currentFacts}
            problems={problems}
            elsewhere={otherPages}
            onListOpen={() => {
              void readReviews();
              void confirmed.refetch();
            }}
            like={like}
            inPageState={acrossStates}
            including={including}
            onIncludingChange={(on) => setIncludes((was) => ({ ...was, [ofOutcome]: on }))}
            draft={notesDrafts[currentReviewElement.key]}
            onDraftChange={setNotesDraft}
            titleDrafts={titleDrafts}
            onTitleDraftChange={setTitleDraft}
            onSaved={reviewSaved}
            onAnswered={() => {
              void readReviews();
              decisionsChanged(queryClient);
            }}
            onShowProblem={setShownProblem}
            came={came}
            roomAbove={roomAboveRef}
          />
        </div>
      ),
    });
  }
  if (elementDrawers && showHighlights && highlightedCount > 0 && currentElement) {
    drawers.push({
      key: "element",
      id: "inspect-element",
      name: INSPECTOR_DRAWER_LABEL.element,
      icon: Info,
      label: INSPECTOR_DRAWER_LABEL.element,
      content: (
        <ElementInformation
          element={currentElement}
          target={scopedTargets[highlight?.steps[pageMark]?.targets[0] ?? -1]}
          sharedCount={highlight?.steps[pageMark]?.targets.length ?? 0}
          boxNote={boxNote}
          boxNoteHidden={noteStandsOut}
        />
      ),
    });
  }

  /*
   * The Analysis bar: what is known about the issue type and the
   * flagged element the reader is on, as a row of buttons, each
   * opening its drawer under the row, one at a time (the
   * developer's layout, 2026-12-15). In order, left to right:
   * Issue guidance, Scan evidence, AI analysis assistant, Manual
   * review, Element information. A drawer's button shows only
   * when it has something to show.
   *
   * Why a row. The developer chose a stack of closed sections
   * (carets) on 2026-11-27, and asked on 2026-12-15 for this row
   * instead, unless it was less accessible for blind users. It is
   * not: each button is a disclosure button (Tabs, mode
   * "drawer"; WAI-ARIA APG Disclosure pattern,
   * https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/), so a
   * screen reader hears its name and whether it is open, and each
   * open drawer starts with a heading of its own, so moving by
   * heading still finds it (SC 1.3.1 Info and Relationships,
   * Level A). Two costs, both told to the developer: the open
   * drawer comes after the whole row, so a keyboard reader passes
   * the buttons after the one they pressed to reach it; and only
   * one drawer is open at a time, so reading the guidance while
   * writing a review is a back-and-forth (the reason the stack
   * was chosen). The row keeps the copy higher on the screen
   * than a stack of open sections did, and the open drawer is
   * remembered (see ``openDrawer``).
   *
   * Closing a drawer hides it, it never removes it: each drawer
   * stays in the page (hidden), so what was typed in Manual review
   * is still there after a look at Scan evidence. Reviews save by
   * themselves (ElementReview). While issue notes on this page could
   * not be saved, the Manual review button says "Not saved yet" on a
   * tag, and the words are in its name, so a screen reader hears
   * "Manual review, Not saved yet". Only then, not in the moment
   * before every save, which would make the row of buttons jump as
   * a person types. Words, not a dot alone, so it is not shown by
   * colour or shape only (SC 1.4.1 Use of Color, Level A).
   *
   * Above the copy, under the View bar, so all of it is about
   * the element the stepper is on and follows Previous / Next
   * (W3C COGA, "Making Content Usable", paraphrased: keep related
   * content together). In both views, at the top of the view's card
   * (the developer's request, 2026-12-18): it is about the issue and the
   * element, not about Page view, so it stays in one place whichever view
   * is open (SC 3.2.3 Consistent Navigation, Level AA). Written once, here,
   * and drawn only in the view that shows, so no id is in the page twice.
   * Until 2026-12-18 it was in Page view only. In HTML view the drawers
   * about the element show only while the two views are on the same
   * element (``domShared``). The drawers' headings are level 2: they
   * sit straight under the page's h1. On screen the pressed
   * button names the open drawer, so its heading is for screen
   * readers only (sr-only).
   *
   * The drawer names are the developer's (2026-11-27), in
   * docs/plain-language.md. "Scan evidence" was "Evidence from
   * the scan", and its count ("9 occurrences") is part of its
   * button's name. Issue guidance is the same guidance as the
   * issue type page's dialog, here in the page, not a dialog.
   * The AI suggestion and the review shared one row (suggestion
   * two thirds, review one third) from 2026-11-11 to 2026-11-27.
   * Element information is the facts table removed on 2026-11-10
   * and asked back on 2026-11-27 (see
   * components/ElementInformation.tsx).
   */
  const analysisBar =
    drawers.length > 0 ? (
      <div className="border-b border-border">
        <Tabs
          mode="drawer"
          label="Issue and element details"
          value={openDrawer}
          onChange={chooseDrawer}
          items={drawers.map((drawer) => ({
            key: drawer.key,
            label: drawer.label,
            icon: <drawer.icon className="h-4 w-4 shrink-0" aria-hidden />,
            controls: `${drawer.id}-panel`,
          }))}
          className="m-2 w-fit max-w-full"
        />
        {drawers.map((drawer) => (
          <section
            key={drawer.key}
            id={`${drawer.id}-panel`}
            aria-labelledby={`${drawer.id}-heading`}
            hidden={openDrawer !== drawer.key}
            className="border-t border-border p-4"
          >
            <h2 id={`${drawer.id}-heading`} className="sr-only">
              {drawer.name}
            </h2>
            {drawer.content}
          </section>
        ))}
      </div>
    ) : null;

  return (
    <>
      {/* Over everything else, so that it looks like scrolling and leaves no
          gap in the page (useHeldInPlace). A new page starts without it. */}
      <div key={`${scan}:${page}`} ref={roomAboveRef} />
      <UnsavedReviewsGuard elements={unsavedNotes} titles={unsavedTitles.map(problemName)} failed={saveFailed} />
      <ReportHeader
        scanId={scan}
        canCompare={scanData?.has_other_reports ?? false}
        // Three labelled lines, in this order: the page's title, its
        // address, and the issue type the page is opened for (the
        // developer's order, 2026-12-15; until then the issue type came
        // first, above a large bold title). Each value says what it is in
        // words before it ("Page title:", "Page URL:", "Issue type:"),
        // because the three are all plain text of similar length and a
        // reader could not tell the page's title from the issue type's name
        // (SC 1.3.1 Info and Relationships, Level A; SC 2.4.6 Headings and
        // Labels, Level AA). Label in bold, value plain; the title a step
        // larger than the other two (``factTitle``; ReportHeader says why,
        // and why the title stays the h1). The page comes first because it is what this screen
        // shows; the issue type says why it was opened. The issue type line
        // shows only when the page is opened for one.
        factTitle
        title={
          <>
            <span className="font-semibold text-fg">Page title: </span>
            {displayTitle}
          </>
        }
        below={
          issueDetail ? (
            <p className="text-sm leading-6 text-fg-muted">
              <span className="font-semibold text-fg">Issue type:</span> {issueDetail.row.title}
            </p>
          ) : undefined
        }
        meta={
          // The address is the way to the live page: a link, not an "Open
          // live page" button at the far right of the header, which the
          // developer removed (2026-11-27) because buttons at the far right
          // get lost (NN/g, "F-Shaped Pattern of Reading on the Web",
          // https://www.nngroup.com/articles/f-shaped-pattern-reading-web-content/,
          // paraphrased: readers look least at the right). The link's words
          // are the address, then "opens in a new tab" (or "opens in your
          // web browser" in the desktop app) as screen-reader text, with a
          // visible arrow-out icon, so the change of window is known before
          // the link is pressed (SC 3.2.5 Change on Request, Level AAA;
          // technique G201; NN/g, "Opening Links in New Browser Windows and
          // Tabs", https://www.nngroup.com/articles/new-browser-windows-and-tabs/,
          // paraphrased: warn people before a link opens a new window).
          // The developer asked for an "aria-action" to announce that the
          // page opened elsewhere and focus moved; no such attribute
          // exists, and a page cannot tell a screen reader what happened in
          // another window. The browser itself says a new tab opened, and
          // the words in the link say so beforehand.
          //
          // The render is only mentioned when it is not the stored evidence
          // at its usual 200, which is what a reader assumes they are
          // looking at.
          <>
            <span className="font-semibold text-fg">Page URL: </span>
            <a
              href={liveUrl}
              target="_blank"
              rel="noopener noreferrer"
              title={pageInfo.captured_at ? `Saved ${serverDate(pageInfo.captured_at).toLocaleString()}` : undefined}
              // A 44 px tall target, as every control here (SC 2.5.5 Target
              // Size (Enhanced), Level AAA); a negative margin keeps the
              // line's own height. The address wraps anywhere inside it.
              className="-my-[calc((var(--target,44px)_-_1.5rem)/2)] inline-flex min-h-target max-w-full items-center gap-1 text-umich-blue underline underline-offset-2"
            >
              <span className="min-w-0 [overflow-wrap:anywhere]">{pageInfo.url}</span>
              <ExternalLink className="h-3.5 w-3.5 shrink-0" aria-hidden />
              <span className="sr-only"> ({OPENS_NEW_WINDOW})</span>
            </a>
            {renderNote && <span className="block font-semibold text-fg">{renderNote}</span>}
          </>
        }
      />

      {!render.ok && (
        <Card className="mb-4 bg-sev-major-bg p-4" role="alert">
          {render.source === "state" ? (
            <>
              {/* A missing state is not a failed render, and must not offer
                  the live page as a substitute: loading the site now shows it
                  at page load, which is the one state the reviewer has just
                  said they do not want. */}
              <p className="text-sm font-semibold text-fg">
                The scan did not save this page state
              </p>
              <p className="mt-1 text-sm text-fg">{render.error}</p>
              <p className="mt-2 text-2xs text-fg-muted">
                To see it yourself, open the live page and click the controls
                named in the Page state list below, in order. Or choose{" "}
                <span className="font-semibold">At page load</span> to see the
                page code this report saved.
              </p>
            </>
          ) : (
            <>
              <p className="text-sm font-semibold text-fg">This page could not be shown again</p>
              <p className="mt-1 text-sm text-fg">{render.error}</p>
              <p className="mt-2 text-2xs text-fg-muted">
                The evidence the scan saved for this page is still available. To
                see the page yourself, open the link after{" "}
                <span className="font-semibold">Page URL</span> at the top. Or go back
                to the page evidence.
              </p>
            </>
          )}
        </Card>
      )}

      {/* The View bar: how to view the page, which page state, and, in Page
          view, the tools for finding the flagged element, all in one row
          from the left (the developer's layout, 2026-11-27; the Page state
          list joined the row on 2026-12-17). Under the row, in the same box,
          the notes on what the view shows (since 2026-12-15; see the notes'
          own comment below).

          Order, left to right and in keyboard order (SC 2.4.3 Focus Order,
          Level A): the two views and their "?"; the Page state list; the
          stepper (count, Previous element, Next element; FlaggedStepper),
          the reader's main task; Hide highlights and its "?"; Show at full
          width. Until
          2026-11-27 the tabs were a row of their own and Hide highlights
          and Show at full width sat at the far right of a toolbar under
          them. The developer moved everything left because buttons at the
          far right get lost: readers of a left-to-right page look least at
          its right side (NN/g, "F-Shaped Pattern of Reading on the Web",
          https://www.nngroup.com/articles/f-shaped-pattern-reading-web-content/,
          paraphrased), and a control is found beside what it works with
          (NN/g, "Proximity Principle in Visual Design",
          https://www.nngroup.com/articles/gestalt-proximity/, paraphrased).
          The row wraps, so nothing scrolls sideways at 320 px (SC 1.4.10
          Reflow, Level AA).

          Each view puts its own tools in the same place, after the Page
          state list. Page view: its stepper, Hide highlights and their "?".
          HTML view: its stepper, which moves through the code and, while the
          two views agree (``domShared``), Page view's copy with it, so both
          are on one element; and Copy page code. HTML view's were in a row above the code, at its right
          edge, until 2026-12-18; the developer had them moved into the bar,
          as its notes were on 2026-12-15, so Previous element and Next
          element are in one place whichever view is open (SC 3.2.3
          Consistent Navigation, Level AA; COGA, "Making Content Usable",
          https://www.w3.org/TR/coga-usable/, paraphrased: the same thing in
          the same place). DomSource still owns them and draws them here
          through a portal (``domControls``); they come before the code, so
          Tab goes from Copy page code into the code, as it did. The line
          count ("902 lines") stays above the code: it describes the code,
          and is not a tool. The views stay first, in the same place in both
          views, so the way back to Page view never moves (SC 3.2.3).

          The tabs are named "Page view" and "HTML view" (the developer's
          names, 2026-11-27, replacing "Saved copy" and "Page code (DOM)").
          "HTML" is not spelled out, at the developer's choice after being
          told the tradeoff: SC 3.1.4 Abbreviations (Level AAA) and the
          repo's rule 3 (plain phrase first, technical term in brackets)
          ask for its meaning to be given; "HTML view" stands without it.
          "Page view" does not say the page is a saved copy; the "?" beside
          the views does, and says how it can look different. Until
          2026-12-17 a line under the row said it too, "A copy the scan
          saved. It can look different from the live page." The developer had
          it removed, after being told the tradeoff: the limitation is now
          behind a button, which Interface language rule 4 and NN/g
          ("Tooltip Guidelines",
          https://www.nngroup.com/articles/tooltip-guidelines/: "Important
          information should always be on the page") advise against. Tried the
          same day and put back, at the developer's request: "Saved copy"
          beside the views, and the Page state list on the views' own row in
          a white card. A page loaded from the live site just now keeps its
          line: it may not be what the scan checked.

          No "Go to element" button and no line explaining it: keyboard focus
          entering the copy goes to the flagged element (``onFrameLoad``),
          and the frame's name says so and says that Escape leaves it (the
          developer's decision, 2026-11-14; see FlaggedStepper). Escape
          returns to the stepper ([data-view-controls]), not to the views. */}
      <div
        ref={toolbarRef}
        className="mb-4 flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xs border border-edge bg-surface-subtle px-3 py-2"
      >
        <span className="flex items-center gap-0.5">
          <Tabs
            mode="nav"
            label="How to view this page"
            replace
            value={tab}
            items={[
              { key: "page", label: "Page view", to: viewHref("page") },
              { key: "dom", label: "HTML view", to: viewHref("dom") },
            ]}
          />
          {render.ok && render.dom_html && (
            <HelpTip question="What do Page view and HTML view show">
              <p>Both views show a copy of this page, not the live site.</p>
              <p className="mt-2">
                {savedStyles
                  ? "Its styles are the ones the scan saved. Its fonts and images load from the live site now, so they can look different from how they looked during the scan."
                  : "Its styles, fonts, and images load from the live site now, so the page can look different from how it looked during the scan."}
              </p>
              <p className="mt-2">
                The page&rsquo;s own scripts never run here. So if the site would only show{" "}
                {fileId != null ? "a link" : "a flagged element"} with JavaScript, Axcess makes it visible to
                highlight it.
              </p>
            </HelpTip>
          )}
        </span>
        {/* The Page state list: which page state the copy shows. On the
            views' row since 2026-12-17, after them, and short: the closed box
            names only the last click ("After “Expand to full screen”"), and
            the open list adds a second line to each choice with its count
            and every click ("1 occurrence. Click “Open Maizey Chat”, then
            “Expand to full screen”."). The developer chose this from six
            drawn options (artifacts/page-inspector-options, kept out of git):
            the list on a row of its own with every click and the count in
            the box made the bar two rows tall and the box as wide as the
            longest path. In the reports on the developer's computer the
            last click alone told the choices of a list apart in 95 to 99 of
            every 100 lists, and was about 20 letters long, not about 40.
            - Rejected: one tab per page state, scrolling sideways. Tabs
              suit 1 or 2 words, and a row that overflows hides its last
              choices (NN/g, "Tabs, Used Right",
              https://www.nngroup.com/articles/tabs-used-right/,
              paraphrased), and lists of 5 to 35 page states are common.
            - After the views, not before them: the views stay first and
              never move (SC 3.2.3 Consistent Navigation, Level AA), and the
              list sits beside the stepper, which changes it too
              (FlaggedStepper). It was first in the bar, on a row of its
              own, from 2026-12-15 to 2026-12-17.
            - The box is as wide as its longest choice, so the stepper beside
              it does not move when Next changes the page state under the
              reader's pointer. Its label goes above it when the row is too
              narrow for both (``stacked="when-narrow"``), so its list opens
              at the bar's left edge on a phone (SC 1.4.10 Reflow, Level AA).
            - No line under the row repeats the chosen page state's clicks
              (the developer's decision, 2026-12-18). From 2026-12-17 to
              2026-12-18 a line said "To get here, click “Open Maizey
              Chat”, then “Expand to full screen”." when a page state took
              more than one click or its name was cut short, and it was the
              list's description. The developer was told what goes with it
              and removed it: with the list closed, only the last click
              shows, and a screen reader on the closed box hears only that
              name. Every click is still in the open list, under each
              choice, and in each choice's accessible name, so it is one
              step away, not gone (SC 2.4.6 Headings and Labels, Level AA,
              is met by the name, which tells the choices apart).
            A select, not a segmented row: a busy page can reach dozens of
            states. Still its own control: which page state and which view
            are two choices. */}
        {offeredStates.length > 0 && (
          <Select
            id="inspect-state"
            label="Page state"
            stacked="when-narrow"
            aria-describedby={elsewhereText ? ELSEWHERE_ID : undefined}
            value={stateKey ?? ""}
            onChange={(next) => {
              setArrival(null);
              navigate(stateHref(next || null), { replace: true });
            }}
            options={[
              {
                value: "",
                label: "At page load",
                detail: stateDetail(loadStateCount, "Before any click."),
                badge: issueOnlyAfterClicks ? <IssueNotHereChip /> : <MissingChip count={missingFor("")} />,
              },
              ...offeredStates.map((state) => {
                const name = stateNames.get(state.state_key);
                // The count says where this issue actually is, so the
                // reviewer picks a state instead of trying them.
                return {
                  value: state.state_key,
                  label: name?.label ?? `After ${clickChain(state)}`,
                  detail: stateDetail(
                    occurrencesByState.get(state.state_key) ?? 0,
                    `Click ${clickSteps(name?.steps ?? [state.revealed_by])}.`,
                  ),
                  badge: <MissingChip count={missingFor(state.state_key)} />,
                };
              }),
            ]}
          />
        )}
        {tab === "page" && render.ok && render.dom_html && (
          <span data-view-controls className="flex flex-wrap items-center gap-2">
            {stepping ? (
              <FlaggedStepper
                noun={stepperNoun}
                count={pageTotal}
                index={stepIndex}
                onGo={goToElement}
                busy={arriving || counting}
                more={counting}
                detail={
                  currentElement
                    ? `${currentElement.kind}${currentElement.text ? `, “${currentElement.text}”` : ""}${
                        // Which page state it is in, when Next can change it.
                        acrossStates
                          ? `. Page state: ${activeStateKey ? (stateNames.get(activeStateKey)?.label ?? "") : "At page load"}`
                          : ""
                      }`
                    : undefined
                }
              />
            ) : (
              <span className="text-xs font-semibold text-fg-subtle">
                {highlightPending ? "Highlighting…" : copyName}
              </span>
            )}
            {hasTarget && (
              <span className="flex items-center gap-0.5">
                <Button variant="secondary" size="sm" type="button" onClick={toggleHighlights} className="min-h-target">
                  {showHighlights ? "Hide highlights" : "Show highlights"}
                </Button>
                {/* The key to the marks, in a "?" beside the button that
                    turns them on and off (the developer's request,
                    2026-11-27). It was a line under the copy. It explains
                    the outlines, which also show themselves; why a box is
                    missing or elsewhere stays in view, under the copy
                    (SC 1.3.3 Sensory Characteristics, Level A). */}
                {stepping && (
                  <HelpTip question="What do the highlights mean">
                    <HighlightKey
                      what={
                        fileId != null
                          ? { one: `link to ${documentQuote}`, many: `links to ${documentQuote}` }
                          : { one: "flagged element", many: "flagged elements" }
                      }
                      count={highlightedCount}
                      where={acrossStates ? "in this page state" : "on this page"}
                      drawn={!drawsNoBox(currentElement?.where ?? null)}
                      checked={looks[pageMark]?.checked ?? false}
                      reviewable={canReview}
                    />
                  </HelpTip>
                )}
              </span>
            )}
            {checkLayout && (
              <Button
                variant="secondary"
                size="sm"
                type="button"
                aria-pressed={!asChecked}
                onClick={() => setAsChecked((value) => !value)}
                // On, it is filled and has a tick, as the presets in Settings
                // are: it looked the same on and off, so only a screen reader
                // was told (aria-pressed). SC 1.4.1 Use of Color, Level A.
                className={cn(
                  "min-h-target",
                  !asChecked && "border-umich-blue bg-umich-blue text-fg-inverse hover:bg-umich-blue-600",
                )}
              >
                {!asChecked && <Check className="h-3.5 w-3.5" aria-hidden />}
                Show at full width
              </Button>
            )}
          </span>
        )}
        {/* HTML view's tools: DomSource draws its Previous / Next and Copy
            page code here (``domControls``; the bar's comment says why). */}
        {tab === "dom" && render.ok && render.dom_html && (
          <span ref={setDomControls} className="flex flex-wrap items-center gap-2" />
        )}
        {/* The previous document stays on screen while the next one loads,
            so say which is which rather than letting the reviewer read the
            old state under the new label. Once loaded, nothing is said:
            "The scan saved this page state after clicking the control."
            only repeated the chosen option. A line of its own under the row
            since 2026-12-17: beside the list it pushed the stepper along
            under the reader's pointer. Only while the previous copy is
            really on screen (isPlaceholderData): a copy already fetched
            shows at once. */}
        {isPlaceholderData && offeredStates.length > 0 && (
          <StatusMessage
            as="div"
            className="w-full text-xs text-fg-muted"
            innerClassName="inline-flex items-center gap-1.5"
          >
            <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
            Loading this page state. The previous one stays on screen until it loads.
          </StatusMessage>
        )}
        {/* Where else the occurrences under review are, in one sentence, not
            a second control.

            The picker shows one page state at a time, so occurrences in the
            others were out of sight: nothing said a click had revealed more
            (eb39b33). That was first fixed with a box of pill links, one per
            page state holding occurrences. But while reviewing an issue type the
            picker lists exactly those page states, with the same counts, so
            the pills were a second control for the same choice. Two ways to
            do one thing make a reader work out whether they differ (W3C COGA,
            "Making Content Usable", https://www.w3.org/TR/coga-usable/:
            keep the interface simple and consistent), and a pill per click
            path wraps into a large block on a busy page, where the select
            scales to dozens of states. So the select is the one control, and
            this sentence says what it holds. It is the select's description
            (aria-describedby), so a screen reader hears it on the control
            too. The term stays "page state": docs/plain-language.md lists
            "interaction state" as a word not to use.
            Since 2026-12-17 Next goes into the other page states, and its
            count says how many there are in all, so the sentence names only
            what the stepper cannot reach: occurrences in a page state whose
            copy no longer holds them, everything while the highlights are
            hidden, and everything from a page state with none. */}
        {elsewhereText && (
          <p id={ELSEWHERE_ID} className="flex w-full items-start gap-2 text-sm text-fg">
            <Layers className="mt-0.5 h-4 w-4 shrink-0 text-umich-blue" aria-hidden />
            <span>{elsewhereText}</span>
          </p>
        )}
        {/* The View bar's notes: what Page view shows and how to read it,
            in the bar's box, under its controls: where the
            highlight is, why a highlight is missing, a copy that may look
            different, and the window the zoom and layout check used. The
            developer asked (2026-12-15) for everything about the view to be
            in the View bar. Until then these sat inside the Page view panel
            as bands of their own, and the last two between the Analysis bar
            and the copy, apart from the controls they explain (Page view and
            its "?", Hide highlights, Show at full width). Now each note is
            beside its control (NN/g, "Proximity Principle in Visual Design",
            https://www.nngroup.com/articles/gestalt-proximity/, paraphrased:
            people read things that are close together as related), and the
            Analysis bar and the copy follow the bar directly.
            Under the controls in reading and keyboard order (SC 1.3.2
            Meaningful Sequence, Level A), one line each at the bar's full
            width, wrapping, so nothing scrolls sideways at 320 px (SC 1.4.10
            Reflow, Level AA). Only for Page view; HTML view's notes follow
            in the same place. Kept in the page while HTML view shows
            (hidden), because two of the notes are live regions, which must
            be in the page before their message arrives (SC 4.1.3 Status
            Messages, Level AA). */}
        {render.ok && render.dom_html && (
          <div
            hidden={tab !== "page"}
            // With nothing to say it takes no line of the bar, whose gap would
            // leave 8px more under the controls than over them. It stays in
            // the page, because of its live regions.
            className="w-full space-y-1 text-xs text-fg-muted [&:not(:has(p,span))]:sr-only"
          >
            {/* Only for a page loaded just now, not saved by the scan (see
                the View bar's comment). */}
            {copyName !== "Saved copy" && (
              <p>
                A copy Axcess loaded from the live site just now. It can look different from how it looked during the
                scan.
              </p>
            )}
            {/* Where the highlight is, in words, whenever it is not simply
                around the element: one that is not drawn ("Not highlighted.
                It is off the screen in this saved copy."), or one drawn on a
                list box or around what an element holds. The highlight's
                place alone cannot say why (SC 1.3.3 Sensory
                Characteristics, Level A).
                Right under the bar's controls, not under the
                copy, at the developer's request (2026-12-03): under a frame
                three quarters of the screen tall, a reader who saw no
                highlight had to scroll past the whole page to learn why,
                and a screen reader reached it only after the page. The same
                reason moved the band below up earlier (SC 1.3.2 Meaningful
                Sequence, Level A; W3C COGA, "Making Content Usable",
                https://www.w3.org/TR/coga-usable/, paraphrased: put what
                people need where they look for it).
                The label was "Where the box is" and a missing box "No box"
                until 2026-12-03. The developer asked for "highlighted"
                wording, which matches "Show highlights"; "Where the
                highlight is" rather than "Where the highlighted element is",
                since the notes say where the highlight sits ("On its list
                box"), not the element.
                The words are orange (HIDDEN_NOTE_CLASS) whenever nothing is
                highlighted or the page hid the element, the developer's
                request, so the reason stands out (see ``noteStandsOut``).
                The words still carry the meaning, so colour is not the only
                cue (SC 1.4.1 Use of Color, Level A).
                The key to the marks is in the "?" beside Hide highlights
                since 2026-11-27. Always in the page, empty (and taking no
                room) when there is nothing to say, so tests and a reader
                find it in one place. */}
            <div id="inspect-box-note" className="empty:hidden">
              {!highlightPending && showHighlights && highlightedCount > 0 && boxNote && (
                <p className="max-w-measure">
                  Where the highlight is:{" "}
                  <span className={cn(noteStandsOut && HIDDEN_NOTE_CLASS)}>{boxNote}</span>
                </p>
              )}
            </div>
            {/* Why a highlight is missing or partial ("Axcess could not find
                the flagged element in this copy", "found 3 of 5"), and
                other limits of what the copy shows, in the View bar under
                its controls, before the Analysis bar and the copy.
                It sat under the copy, below a frame three quarters of the
                screen tall, so a reader who saw no box had to scroll past
                the whole page to learn why, and a screen reader reached it
                only after the page. Here it is read first, as the saved
                styles note above the copy is (SC 1.3.2 Meaningful
                Sequence, Level A; W3C COGA, "Making Content Usable",
                https://www.w3.org/TR/coga-usable/: put what people need
                where they look for it). The key to the marks ("Dashed red
                outlines mark…") is not here: on top it pushed the copy down
                until stepping put the box below the screen. It was under the
                copy until 2026-11-27 and is now in the "?" beside Hide
                highlights. Still a
                polite live region, always in the page and empty until there
                is something to say (empty:sr-only). Each message stops at a
                readable width (max-w-measure, SC 1.4.8 Visual Presentation,
                Level AAA). */}
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 empty:sr-only [&>span]:max-w-measure" aria-live="polite">
              {highlightPending && (
                <span>{fileId != null ? "Marking the links to this document…" : "Highlighting the flagged element…"}</span>
              )}
              {documentNote && !highlightPending && <span>{documentNote}</span>}
              {highlightedCount > 0 && directTarget && directAt < 0 && (
                // The reader opened one occurrence, and the stepper is on
                // another like it, which an answer would be for. So this is
                // said first, and the reason after it. Rejected: marking the
                // likeliest one, which is a guess, and marking none, since
                // the others can be reviewed too. In the live region, so it
                // is heard as well (SC 4.1.3 Status Messages, Level AA).
                <span className="text-sev-major">The occurrence you opened is not outlined. Others like it are.</span>
              )}
              {!highlightPending &&
                showHighlights &&
                highlight !== null &&
                highlightedCount > 0 &&
                highlight.located + highlight.ambiguous + unreachableCount < highlight.total && (
                  <span className="text-sev-major">
                    {fileId != null
                      ? `Axcess found ${highlight.located} of ${highlight.total} links to ${documentQuote}. The others may have changed since the scan.`
                      : <>
                          Axcess found {highlight.located} of {highlight.total} flagged
                          occurrences.{" "}
                          {missingReason?.whenSomeFound ??
                            "The others may have changed since the scan."}
                        </>}
                  </span>
                )}
              {!highlightPending && showHighlights && highlight !== null && highlight.ambiguous > 0 && (
                // Never a guess: the same markup in several places, with no
                // locator to tell them apart, is said, not outlined.
                <span className="text-sev-major">
                  {highlight.ambiguous === 1
                    ? "1 occurrence is not outlined: its markup appears in more than one place in this saved copy, and Axcess does not guess which."
                    : `${highlight.ambiguous} occurrences are not outlined: their markup appears in more than one place in this saved copy, and Axcess does not guess which.`}
                </span>
              )}
              {!highlightPending && showHighlights && highlight !== null && unreachableCount > 0 && (
                // Never a guess: an element inside shadow DOM or a frame is
                // in no saved copy, and one that looks the same elsewhere is
                // not it (see ``unreachableLocator``). Said, with the reason.
                <span className="text-sev-major">
                  {unreachableSentence(highlight.unreachable.shadow, "shadow")}
                  {highlight.unreachable.shadow > 0 && highlight.unreachable.frame > 0 && " "}
                  {unreachableSentence(highlight.unreachable.frame, "frame")}
                </span>
              )}
              {!highlightPending &&
                showHighlights &&
                hasScopedTarget &&
                highlightedCount === 0 &&
                unreachableCount < (highlight?.total ?? 0) && (
                // Only drops the error styling when interaction accounts for
                // every miss. Then "not found" is the expected result and
                // flagging it warns about a fact of how the scan works; with a
                // mix, something genuinely should have been matched.
                <span className={missingReason?.certain ? undefined : "text-sev-major"}>
                  {fileId != null
                    ? `Axcess could not find the link to ${documentQuote} in this copy. The page may have changed since the scan.`
                    : (missingReason?.whenNoneFound ??
                      "Axcess could not find the flagged element in this copy. The page may have changed since the scan.")}
                </span>
              )}
              {canvasPage && (
                <span>
                  This page draws on a drawing area (canvas). The saved copy runs no scripts, so it does not show the
                  drawing, only any backup content the page gave. Nothing drawn on it can be outlined.
                </span>
              )}
              {activeStateKey === null && hiddenImageCount > 0 && (
                <span>
                  {hiddenImageCount === 1
                    ? "1 more occurrence is in page code that browsers do not show when scripts run (a <noscript> or <template> element), usually a backup copy of an image. It is not outlined."
                    : `${hiddenImageCount} more occurrences are in page code that browsers do not show when scripts run (a <noscript> or <template> element), usually backup copies of images. They are not outlined.`}
                </span>
              )}
              {/* No line here for occurrences in other page states: the
                  sentence under the Page state list says it (ELSEWHERE_ID),
                  and is that list's description. This line said the same
                  thing a second time on one screen until 2026-11-02, when
                  the developer removed it, keeping the one beside the
                  control it points to (W3C COGA, "Making Content Usable":
                  say a thing once, where it is used; paraphrased). */}
              {!showHighlights && hasScopedTarget && (
                <span>Highlights are hidden for this page.</span>
              )}
              {!hasTarget && fileId == null && (
                <span>
                  {render.source === "stored"
                    ? "This is the copy the scan saved. This issue type has no element to mark."
                    : "Axcess loaded this page just now. This issue type has no element to mark."}
                </span>
              )}
              {!data.store_rendered_html && (
                <span>
                  This scan did not save copies of pages, so Axcess loads the
                  live page each time you open it.
                </span>
              )}
            </div>
            {/* Says when the saved copy may not look like the page Axcess
                checked: the scan could not save all of the page's styles, or
                its rendering here fails the style check (fewer than 70% of
                the sampled elements match the fonts and colours recorded
                during the scan, see ``lib/styleFingerprint``). Without it a
                copy that lost its styles looks like evidence of a broken
                page. It names the way to check, the Page URL link.
                Before the frame, so it is read before the page, and in words,
                not a colour or icon alone (SC 1.4.1 Use of Color, Level A).
                The check finishes after the frame loads, so the note is a
                polite live region that is always in the page and empty until
                there is something to say, as the stepper's status is (SC
                4.1.3 Status Messages, Level AA). An incomplete save is said
                whatever the check finds: it is a limitation of the evidence,
                and the plain-language rules say never to drop one. Rejected:
                a dismissible banner, which would hide that limitation. */}
            <StatusMessage as="div" className="has-[>:empty]:sr-only">
              {savedStyles && (!savedStyles.complete || stylesDiffer) && (
                <p className="rounded-2xs border border-edge bg-sev-major-bg px-2 py-1 text-sm text-fg">
                  This saved copy may look different from the page Axcess checked.{" "}
                  {savedStyles.complete
                    ? "Some of its styles may not have loaded."
                    : "Axcess could not save all of this page's styles."}{" "}
                  Open the link after <span className="font-semibold">Page URL</span> at the top to compare.
                </p>
              )}
            </StatusMessage>
            {layout && (
              <p className="text-fg">
                <span className="font-semibold">As the zoom and layout check saw it: </span>
                {layout.label}
              </p>
            )}
          </div>
        )}
        {/* HTML view's notes, in the same place as Page view's, and only
            when something is wrong: no flagged element found in this code,
            or the code cut short. They were a header inside HTML view's
            panel until 2026-12-15; the developer chose to move them into the
            bar too, so the notes about a view are in one place in both views
            (SC 3.2.3 Consistent Navigation, Level AA; NN/g, "Proximity
            Principle in Visual Design",
            https://www.nngroup.com/articles/gestalt-proximity/, paraphrased).
            Two lines the developer removed (2026-12-18): "Page code (DOM),
            as the browser built it", and "2 flagged elements are marked in
            the code below." The count is in the stepper beside them
            ("Flagged element 1 of 2"), and the code's own name for screen
            readers is still "Page code (DOM)". Lost with the first line: that
            this is the code as the browser built it, not the file the site
            sent. Only while HTML view shows: whether any was found comes
            from its code, which is drawn only then. */}
        {tab === "dom" && render.ok && render.dom_html && ((hasScopedTarget && domMarkCount === 0) || render.dom_truncated) && (
          <div className="w-full space-y-1 text-xs text-fg-muted">
            {hasScopedTarget && domMarkCount === 0 && (
              <p>
                {fileId != null
                  ? `Axcess could not find the link to ${documentQuote} in this page code.`
                  : (missingReason?.whenNoneFound ?? "Axcess could not find the flagged element in this page code.")}
              </p>
            )}
            {render.dom_truncated && (
              <p className="text-sev-major">Cut short: only the first 2,000,000 characters are shown.</p>
            )}
          </div>
        )}
      </div>

      {/* The two views' panels, in one box, so Page view's can sit behind
          HTML view's at the same width. */}
      <div className="relative">
      {/* Page view's panel stays laid out while HTML view shows, out of
          sight (invisible, no height, behind) and out of reach (inert, so no
          focus and nothing for a screen reader), not `hidden`: HTML view
          moves its copy to the element the code is on (``domShared``), and a
          hidden frame has no layout, so Element information would measure
          the element as having no size. The same width as HTML view's
          panel, so the copy lays out as it shows. */}
      <div
        id="inspect-panel-page"
        role="region"
        aria-label={render.ok ? "Page view" : "Page"}
        className={cn(
          "ax-panel",
          tab !== "page" && "pointer-events-none invisible absolute inset-x-0 top-0 -z-10 h-0 overflow-hidden",
        )}
        inert={tab !== "page"}
      >
        {render.ok && render.dom_html ? (
          <div>
            {tab === "page" && analysisBar}
            {/* Sandboxed with scripts disabled: the page's own JS never runs,
                but `allow-same-origin` lets us reach in to outline the flagged
                element. This is the "point at the issue" affordance, no
                screenshot is captured or stored. `onLoad` is a document-load
                lifecycle signal, not an interaction, so the a11y rule below is
                a false positive for an iframe. */}
            {/* The check's window, centred on a grey stage, so its width is
                the page's width, as it was when the issue was found. */}
            <div className={cn(layout?.width && "flex justify-center overflow-auto bg-surface-muted p-4")}>
              {/* The frame's name says how to move in and out of it by
                  keyboard: Tab into it goes to the flagged element (only
                  when it can take focus, ``canFocusInCopy``), and Escape
                  goes back. A
                  screen reader reads the name as focus enters the copy,
                  where the help is needed. It replaced a visible line under
                  the toolbar ("Go to element moves keyboard focus to it.
                  Press Escape to come back."), removed with that button
                  (the developer's decision, 2026-11-14). A sighted keyboard
                  user sees where focus landed: the focus ring is on the
                  element inside the numbered box. */}
              {/* While the outline is being added (``highlightPending``), an
                  empty area the frame's size stands in for it, so the copy
                  loads once, already outlined, and nothing below moves when
                  it arrives (see the comment on ``highlight``). The View
                  bar says "Highlighting the flagged element…" meanwhile,
                  in a polite live region (SC 4.1.3 Status Messages, Level
                  AA), so the empty area needs no words of its own.
                  Rejected: the raw copy first, as before 2026-12-03, which
                  loaded the page twice. */}
              {highlightPending ? (
                <div
                  className={cn(
                    "bg-white",
                    layout?.width ? "shrink-0 shadow-card ring-1 ring-border" : "h-[75vh] w-full",
                  )}
                  style={layout?.width ? { width: layout.width, height: layout.height ?? undefined } : undefined}
                />
              ) : (
                // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions
                <iframe
                  ref={frameRef}
                  srcDoc={srcDoc}
                  onLoad={onFrameLoad}
                  title={`${copyName}: ${displayTitle}. ${
                    landsOnElement
                      ? `Tab into it goes to the flagged element. ${canReview ? "Press Enter there to review it. " : ""}`
                      : ""
                  }Press Escape to go back to where you were.`}
                  sandbox="allow-same-origin"
                  referrerPolicy="no-referrer"
                  className={cn(
                    "border-0 bg-white",
                    layout?.width ? "shrink-0 shadow-card ring-1 ring-border" : "h-[75vh] w-full",
                  )}
                  style={layout?.width ? { width: layout.width, height: layout.height ?? undefined } : undefined}
                />
              )}
            </div>
          </div>
        ) : (
          <div className="p-6 text-sm text-fg-muted">
            {/* A missing page state is explained in full over the page;
                here it is named once, not repeated word for word. */}
            {render.source === "state"
              ? "This page state has no saved copy to show."
              : render.error || "This page could not be shown."}
          </div>
        )}
      </div>

      <div
        id="inspect-panel-dom"
        role="region"
        aria-label="HTML view"
        className="ax-panel"
        hidden={tab !== "dom"}
      >
        {render.ok && render.dom_html ? (
          <div>
            {tab === "dom" && analysisBar}
          <div className="p-3">
            {/* What this view shows, and how many elements it marks, is said
                in the View bar (its notes' comment says why), and its
                Previous / Next and Copy page code are there too. */}
            {/* Scanned page markup is untrusted and rendered as text, never
                executed: DomSource re-walks DOMParser's inert document and
                prints one node per line, with each flagged element marked
                as a block, matching the page view. */}
            {tab === "dom" && (
              <DomSource
                html={render.dom_html}
                locate={locateFlagged}
                onMarked={setDomMarkCount}
                controlsIn={domControls}
                start={domStart}
                onMove={domShared ? goToPageMark : undefined}
                across={
                  acrossStates
                    ? {
                        state: activeKey,
                        before: activeBefore,
                        after: pageTotal - activeBefore - activeCount,
                        onLeave: goToElement,
                        busy: arriving || counting,
                        more: counting,
                      }
                    : undefined
                }
              />
            )}
          </div>
          </div>
        ) : (
          <div className="p-6 text-sm text-fg-muted">
            {render.dom_html
              ? "No page code was saved."
              : render.source === "state"
                ? "This page state has no saved copy to show."
                : render.error || "This page could not be shown."}
          </div>
        )}
      </div>
      </div>
    </>
  );
}

/**
 * The saved CSS for the document an inspection returned, or null.
 *
 * Only for a saved copy: the page as it loaded uses the page's own saved CSS,
 * a page state uses that state's. A live render is the site now, so its CSS
 * is the site's own. Older servers send no field at all, which reads as null.
 */
function savedStylesFor(inspection: PageInspection): SavedStyles | null {
  const { render } = inspection;
  if (!render.ok) return null;
  if (render.source === "stored") return inspection.saved_styles ?? null;
  if (render.source === "state") {
    return inspection.states.find((state) => state.state_key === render.state_key)?.saved_styles ?? null;
  }
  return null;
}

/**
 * Make a stored capture renderable in the inspector's frame.
 *
 * A capture is correct markup that renders wrongly the moment it leaves the
 * site it came from. What this does depends on whether the scan saved the
 * copy's CSS (`savedStylesUrl`).
 *
 * With saved CSS (new reports):
 *
 * 1. The copy's own `<link rel="stylesheet">` and `<style>` elements are
 *    removed and one `<link>` to the saved CSS goes at the end of `<head>`.
 *    The saved file holds all of their rules, in the same order, including
 *    rules the page's scripts added, which the markup never had. It comes
 *    from this app's own origin, so none of the problems below can stop it:
 *    the site's policy (`'self'` here is this app), `crossorigin`,
 *    `integrity`, CSS behind a sign-in, or CSS the site has since deleted.
 *    The link is absolute, because the `<base>` below points at the site.
 *    Rejected: keeping the site's stylesheets as well, which would load the
 *    site's current CSS over the saved one.
 *
 * Without saved CSS (reports made before it, or a copy whose CSS the scan
 * could not save), the copy loads the site's stylesheets live, and two edits
 * keep that working:
 *
 * 2. `crossorigin` on a stylesheet link was free on the site, where the sheet
 *    was same-origin. Here the frame's origin is the review UI, so the same
 *    attribute puts the request in CORS mode and the server -- serving what it
 *    believes is a same-origin asset -- sends no `Access-Control-Allow-Origin`.
 *    The stylesheet is refused and a fully styled application renders as
 *    unstyled serif text. Dropping the attribute makes it an ordinary no-CORS
 *    stylesheet load, which is what it effectively was. `integrity` goes with
 *    it: the browser can only check subresource integrity on a CORS request,
 *    so a link that keeps `integrity` without `crossorigin` is refused
 *    outright (CDN Font Awesome and Bootstrap links carry both).
 *
 * On both paths:
 *
 * 3. Relative subresources resolve against the review UI, so `<base href>` is
 *    injected (see `withBaseHref`). Fonts and images still come from the
 *    live site, with saved CSS too: its `url()` values were made absolute.
 * 4. A `<meta http-equiv="Content-Security-Policy">` was written for the
 *    site's own address. In this frame `'self'` means the review UI, so a
 *    policy such as `style-src 'self' https://cdn...` refuses the site's own
 *    stylesheets, and with saved CSS it would refuse the site's fonts and
 *    images. The frame's real limits are its `sandbox` (no scripts) and the
 *    app's own policy, which a `srcdoc` document inherits; the site's policy
 *    adds nothing but the refusal.
 * 5. `<noscript>` content becomes visible because the frame runs with scripts
 *    disabled, so a single-page app announces "You need to enable JavaScript
 *    to run this app" over markup that was captured with JavaScript running.
 *    It is the alternative to a state this document is not in.
 * 6. Each `<iframe>` gets the document the scan saved for it, readied by the
 *    same steps, or a note saying the saved copy does not include it (see
 *    `withSavedFrames`). This happens first, on the markup as saved, because
 *    a frame's place is counted in it.
 *
 * The DOM-source view deliberately does not go through this: that tab shows
 * the evidence as stored, and these edits exist only to render it.
 */
function prepareCapture(
  html: string | null,
  url: string | null,
  savedStylesUrl: string | null = null,
  frames?: SavedFrame[],
): string | null {
  if (!html) return html;
  // Frames first, while the markup is as saved: their places are counted in
  // it. Each frame's document is readied like a page without saved CSS.
  return prepareDocument(
    withSavedFrames(html, frames, url, (doc, frameUrl) => prepareDocument(doc, frameUrl) ?? doc),
    url,
    savedStylesUrl,
  );
}

/** Steps 1 to 5 above, for the page or for one of its frames. */
function prepareDocument(html: string | null, url: string | null, savedStylesUrl: string | null = null): string | null {
  if (!html) return html;
  let rendered = html
    .replace(/<meta\b[^>]*http-equiv\s*=\s*["']?content-security-policy[^>]*>/gi, "")
    .replace(/<noscript\b[^>]*>[\s\S]*?<\/noscript>/gi, "");
  if (savedStylesUrl) {
    rendered = withSavedStyles(
      rendered
        .replace(/<link\b[^>]*>/gi, (tag) => (isStylesheetLink(tag) ? "" : tag))
        .replace(/<style\b[^>]*>[\s\S]*?<\/style>/gi, ""),
      api.savedStylesUrl(savedStylesUrl),
    );
  } else {
    rendered = rendered.replace(/<link\b[^>]*>/gi, (tag) =>
      tag.replace(/\s+(crossorigin|integrity)(=("[^"]*"|'[^']*'|[^\s>]*))?/gi, ""),
    );
  }
  return withBaseHref(rendered, url);
}

/** Whether a `<link>` tag loads a stylesheet (`rel` lists `stylesheet`). */
function isStylesheetLink(tag: string): boolean {
  const rel = /\brel\s*=\s*("([^"]*)"|'([^']*)'|([^\s>]+))/i.exec(tag);
  const value = rel ? (rel[2] ?? rel[3] ?? rel[4] ?? "") : "";
  return value.toLowerCase().split(/\s+/).includes("stylesheet");
}

/** Put a link to the saved CSS last in `<head>`, where the page's own CSS ended. */
function withSavedStyles(html: string, href: string): string {
  const tag = `<link rel="stylesheet" href="${escapeAttribute(href)}" data-axcess-saved-styles>`;
  const close = html.search(/<\/head>/i);
  if (close !== -1) return html.slice(0, close) + tag + html.slice(close);
  const body = html.search(/<body\b/i);
  if (body !== -1) return html.slice(0, body) + tag + html.slice(body);
  return tag + html;
}

/**
 * Give the captured markup the page's own URL as its base.
 *
 * A `srcDoc` frame has no document URL, so a capture's relative and
 * root-relative subresources (`href="/site.css"`, `src="logo.png"`) would be
 * requested from the review UI's origin and 404 — the page renders with no CSS
 * at all. A `<base href>` restores the original resolution, so the frame loads
 * the site's real stylesheets, fonts and images.
 *
 * When the capture has its own `<base href>`, that one decides how the page's
 * relative URLs resolve, exactly as on the site, so it is resolved against the
 * page's address and the absolute result goes first (the first `<base>` in a
 * document wins). Left as it was, a relative one such as Angular's
 * `<base href="/">` would resolve against the frame's `about:srcdoc` and load
 * nothing. Left untouched when the URL is not an http(s) address we should
 * point a browser at.
 */
function withBaseHref(html: string | null, url: string | null): string | null {
  if (!html || !url) return html;
  const own = /<base\b[^>]*\bhref\s*=\s*["']?([^"'\s>]+)/i.exec(html)?.[1]?.replace(/&amp;/g, "&");
  let href: string;
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return html;
    href = new URL(own ?? url, parsed).href;
  } catch {
    return html;
  }
  const tag = `<base href="${escapeAttribute(href)}">`;
  const head = /<head\b[^>]*>/i.exec(html);
  if (head) {
    const at = head.index + head[0].length;
    return html.slice(0, at) + tag + html.slice(at);
  }
  // No <head> in the capture (rare, but a malformed document can serialize
  // without one): put it ahead of everything so it still applies.
  const htmlTag = /<html\b[^>]*>/i.exec(html);
  if (htmlTag) {
    const at = htmlTag.index + htmlTag[0].length;
    return html.slice(0, at) + `<head>${tag}</head>` + html.slice(at);
  }
  return tag + html;
}

function escapeAttribute(value: string): string {
  return value.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
}

/**
 * Scroll the inspector page so ``target``, inside the saved copy's frame, is
 * in view below the sticky top bar, after keyboard focus entering the copy
 * moved onto it (``onFrameLoad``). Focus moves without scrolling
 * (``focusInCopy``) and ``keepCentered`` scrolls only the frame, which is
 * right while stepping, where the page must not jump. But the copy can
 * start below the screen on a short window, or with the element under the
 * sticky bar, so a keyboard user could not see where focus went (SC 2.4.11
 * Focus Not Obscured (Minimum), Level AA; found by review of the "Go to
 * element" button this replaced). The page moves
 * only when the element is not fully shown already, and then centres it in
 * the room under the bar (the page's scroll-padding-top, styles.css).
 */
function revealInPage(frame: HTMLIFrameElement, target: HTMLElement): void {
  const outer = frame.getBoundingClientRect();
  const inner = boxPlace(target).rect;
  // The part of the element the frame shows, in the page's view.
  const top = outer.top + frame.clientTop + Math.max(0, inner.top);
  const bottom = outer.top + frame.clientTop + Math.min(frame.clientHeight, Math.max(inner.bottom, inner.top + 1));
  const reserved = parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) || 0;
  if (top >= reserved && bottom <= window.innerHeight) return;
  const middle = (top + bottom) / 2;
  window.scrollBy({ top: middle - (reserved + (window.innerHeight - reserved) / 2), behavior: "instant" });
}

/**
 * Center ``target`` in its frame and hold it there while the layout settles.
 *
 * A single `scrollIntoView` is not enough: the capture's fonts and images (and,
 * for a copy without saved styles, stylesheets) are fetched from the live site
 * and can arrive *after* the frame fires `load`, and every one of them reflows
 * the document, so an element centered at load time
 * drifts far off-screen a moment later. This re-centers until the element's
 * position in the document stops moving (two consecutive quiet checks), with a
 * hard ceiling so a page that never stops animating cannot spin forever.
 * An element taller or wider than the view is scrolled to its start instead
 * (see ``toCentre``).
 */
function keepCentered(target: HTMLElement): void {
  stopCentering();
  const turn = centering;
  let previous: number | null = null;
  let quiet = 0;
  let ticks = 0;
  const step = () => {
    try {
      const win = target.ownerDocument?.defaultView;
      if (turn !== centering || !target.isConnected || !win) return;
      // Position in the *document*, not the viewport: the viewport-relative
      // top barely moves once we have centered it, so it cannot tell us
      // whether the page beneath is still reflowing.
      // Where the box goes: an element with no box of its own (an option,
      // an image map area) is centred by what stands for it.
      const placed = boxPlace(target);
      // The whole page is everywhere, and an element that is not displayed or
      // is off the screen is nowhere to scroll to: moving the view would only
      // lose the reader's place, so it stays where it is.
      if (
        placed.note === "whole-page" ||
        placed.note === "hidden" ||
        placed.note === "off-screen" ||
        placed.note === "focus-unread"
      )
        return;
      const top = placed.rect.top + win.scrollY;
      quiet = previous !== null && Math.abs(top - previous) < 2 ? quiet + 1 : 0;
      previous = top;
      // Scroll the *frame* only. `scrollIntoView` also scrolls every ancestor
      // scroll container, including the page that holds the iframe, so each
      // re-centre yanked the reader down the inspector page; where the page
      // itself starts is the app shell's decision (the top), not the frame's.
      // An app-style page scrolls a panel of its own (a sidebar) rather than
      // the window, so each panel around the element, innermost first, is
      // centred on it before the frame is.
      for (const panel of scrollPanels(placed.on)) {
        const outer = panel.getBoundingClientRect();
        const inner = boxPlace(target).rect;
        const fromTop = inner.top - outer.top - panel.clientTop;
        const fromLeft = inner.left - outer.left - panel.clientLeft;
        panel.scrollTo({
          top: panel.scrollTop + toCentre(fromTop, inner.height, panel.clientHeight, "top"),
          left: panel.scrollLeft + toCentre(fromLeft, inner.width, panel.clientWidth, "left"),
          behavior: "instant",
        });
      }
      const rect = boxPlace(target).rect;
      const band = shownBand(win, rect.height);
      win.scrollTo({
        top: win.scrollY + toCentre(rect.top - band.start, rect.height, band.size, "top"),
        left: win.scrollX + toCentre(rect.left, rect.width, win.innerWidth, "left"),
        behavior: "instant",
      });
      ticks += 1;
      if (quiet < 2 && ticks < 20) window.setTimeout(step, 300);
    } catch {
      // The frame navigated or unmounted mid-settle; nothing left to center.
    }
  };
  step();
}

/** Room for the numbered label over the current element (``spotlight``), in pixels. */
const LABEL_ROOM = 48;

/** Which element is held in the centre: the last one asked for, never two. */
let centering = 0;
function stopCentering(): void {
  centering += 1;
}

/** Whether the reader sees all of ``target``, with the numbered label over it. */
function allInView(target: HTMLElement | undefined): boolean {
  const win = target?.ownerDocument.defaultView;
  if (!target || !win) return false;
  const { rect } = boxPlace(target);
  const { start, size } = shownBand(win, rect.height);
  return (
    rect.top - LABEL_ROOM >= start && rect.bottom <= start + size && rect.left >= 0 && rect.right <= win.innerWidth
  );
}

/**
 * The part of the saved copy's view that is on the reader's screen, top to
 * bottom, in the copy's own pixels: below the sticky top bar (the page's
 * scroll-padding-top) and above the bottom of the window.
 *
 * Stepping centred the element in the frame, and the frame is tall (three
 * quarters of the window) and starts under the toolbar, the status messages
 * and the facts table. On a window of ordinary height its middle was below
 * the screen, so after "Next element" the box was out of sight and the
 * reader had to scroll the page to find it. Centring in the part of the
 * frame that shows puts the box where the reader is already looking, and
 * the page still does not move while stepping (keepCentered says why).
 * Found by the stepping test once the content above the copy grew. The
 * nearest criterion is SC 2.4.11 Focus Not Obscured (Minimum), Level AA
 * (paraphrased: what the reader is on is not hidden from them).
 *
 * The whole frame is used only when too little of it shows for the numbered
 * label and the start of an element this tall (``height``). Until 2026-12-23
 * that was any part under 160 pixels. With Manual review open, 141 show in a
 * window 900 high: room for a link and its label, but the link was left below
 * the screen. Found by the test that presses an outline.
 */
function shownBand(win: Window, height: number): { start: number; size: number } {
  const whole = { start: 0, size: win.innerHeight };
  try {
    const frame = win.frameElement as HTMLElement | null;
    const outer = frame?.ownerDocument?.defaultView;
    if (!frame || !outer) return whole;
    const r = frame.getBoundingClientRect();
    const reserved = parseFloat(outer.getComputedStyle(outer.document.documentElement).scrollPaddingTop) || 0;
    const top = Math.max(0, reserved - r.top - frame.clientTop);
    const bottom = Math.min(win.innerHeight, outer.innerHeight - r.top - frame.clientTop);
    const needed = Math.min(win.innerHeight, LABEL_ROOM + Math.min(height, LABEL_ROOM));
    return bottom - top < needed ? whole : { start: top, size: bottom - top };
  } catch {
    return whole;
  }
}

/**
 * How far to scroll a view so an element starting ``start`` pixels into it,
 * ``size`` pixels long, is centred; or, when it is longer than the view,
 * so it starts a little way in. In a view with little room to spare, the
 * label above the box gets its room first, so the element is a little lower.
 *
 * Centring a flagged ``<main>`` or long form that is taller than the view put
 * its middle on screen and scrolled away its top, where it starts, and the
 * box's numbered label above it: the reader saw an unmarked stretch of page.
 * Rejected: centring on the element's top, which would waste half the view
 * above it. The margin leaves room for the label above the box (the label is
 * about 30 pixels tall, see ``spotlight``); sideways, only for the box's
 * ring. No WCAG criterion covers where a tool scrolls; the nearest is SC
 * 2.4.11 Focus Not Obscured (Minimum), Level AA, which asks (paraphrased)
 * that the item a reader is on is not hidden from them.
 */
function toCentre(start: number, size: number, view: number, axis: "top" | "left"): number {
  const margin = axis === "top" ? LABEL_ROOM : 16;
  if (size > view) return start - margin;
  const spare = view - size;
  return start - (axis === "top" ? Math.max(spare / 2, Math.min(margin, spare)) : spare / 2);
}

/** A state's flagged elements that its capture does not hold, of how many. */
type MissingCount = { missing: number; total: number };

/**
 * The picker's red "No longer here" chip, for a state whose capture does not
 * hold the element it was flagged on. Plain words, since the chip is read as
 * part of the option's name.
 *
 * The chip style is uppercase, and Chromium carries CSS text-transform into
 * the accessibility tree, where some screen readers spell short capitalized
 * words letter by letter. So the visible text is hidden from them and they
 * get the same words in sentence case, with a comma so it does not run into
 * the state's name.
 */
function MissingChip({ count }: { count: MissingCount | undefined }) {
  if (!count || count.missing <= 0) return null;
  const text =
    count.missing === count.total
      ? "No longer here"
      : `${count.missing} of ${count.total} no longer here`;
  return (
    <span className="sev-chip sev-chip--critical shrink-0">
      <span aria-hidden>{text}</span>
      <span className="sr-only">{text}, </span>
    </span>
  );
}

/**
 * The picker's neutral "Issue not here" chip, for the page as it loaded when
 * every occurrence under review came after a click. The option stays, as
 * the baseline the other states are read against, but none of those
 * occurrences is in it. The chip has said "Issue not here" since before
 * the 2026-10-26 rename, and still does: it means the issue type under
 * review is not in this page state, not one place. "Occurrence not here"
 * would name one place when it means all of them; "Issue type not here"
 * is the exact term but is longer for a chip, and was left for the
 * developer to decide when "occurrence" came back on 2026-10-28
 * (docs/plain-language.md, "Why "occurrence" and "issue type"").
 *
 * Literal words, not "For reference": that says the option is secondary but
 * not why, and plain-language guidance asks for the fact itself. Neutral,
 * not red, so it does not read as the "No longer here" problem: nothing is
 * wrong with this capture. Screen readers get sentence case, as with
 * ``MissingChip``.
 */
/** The sentence under the Page state picker, and the picker's description. */
const ELSEWHERE_ID = "inspect-state-elsewhere";
/** Letters of the last click the closed Page state box shows. */
const BOX_NAME_LETTERS = 32;
const NO_REVIEW: StoredReview = { decision: null, notes: "", title: "", repeat_of: null };
const confirmedIn = ({ confirmed: problems, total_confirmed }: ConfirmedProblems) => ({
  problems,
  which: total_confirmed > problems.length ? ("some" as const) : ("all" as const),
});
/** How soon after a press another one is the second of a double press. */
const DOUBLE_PRESS_MS = 500;
/** The drafts with one of them changed or, when it is done with, left out. */
function withDraft<Key extends string | number>(drafts: Record<Key, Draft>, key: Key, change: DraftChange) {
  const { [key]: was, ...rest } = drafts;
  const next = typeof change === "function" ? change(was) : change;
  return (next ? { ...rest, [key]: next } : rest) as Record<Key, Draft>;
}
/** Flagged elements by the page state they are in ("" for page load). */
type ElementsByState = ReadonlyMap<string, ReviewElement[]>;
const NO_ELEMENTS: ElementsByState = new Map();

/** "“Menu”, then “Help”": every click to a page state, in order. */
function clickSteps(steps: string[]): string {
  return steps.map((name) => `“${name}”`).join(", then ");
}

/** The Page state list's second line: "2 occurrences. Click “Menu”." */
function stateDetail(count: number, rest: string): string {
  return count > 0 ? `${counted(count, "occurrence")}. ${rest}` : rest;
}

/**
 * "3 more occurrences are in 2 other page states. Choose one in the Page
 * state list." From page load, the others all come after a click, so it
 * says so. Counts and states are both given: a state can hold several.
 */
function elsewhereSentence(occurrences: number, states: number, inClickedState: boolean): string {
  const many = occurrences === 1 ? "1 more occurrence" : `${occurrences.toLocaleString()} more occurrences`;
  const where = states === 1 ? "1 page state" : `${states} page states`;
  const choose = states === 1 ? "Choose it in the Page state list." : "Choose one in the Page state list.";
  if (inClickedState) {
    const others = states === 1 ? "another page state" : `${states} other page states`;
    return `${many} ${occurrences === 1 ? "is" : "are"} in ${others}. ${choose}`;
  }
  return `${many} ${occurrences === 1 ? "appears" : "appear"} only after clicking a control, in ${where}. ${choose}`;
}

/**
 * Opened from a document, at page load: which page states show the links
 * the page hid when it loaded, and how many no saved state shows.
 * "1 link to this document shows after clicking “Students”, 1 after
 * “Faculty”, 1 after “Staff”. Choose one in the Page state list. 3 links do
 * not show in any saved page state." In the place, and the manner, the
 * issue view says where its other occurrences are (``elsewhereSentence``):
 * one sentence for the one control, read with it by screen readers
 * (aria-describedby). The developer's wording, 2026-12-01. The last
 * sentence is a limit of the evidence, never dropped (plain-language rule
 * 12): the scan's clicks did not reach those links, so the saved states
 * cannot show how to reach them. "Axcess could check" is added when some
 * state could not be checked, so the claim stays true.
 */
function documentStatesSentence(
  states: { chain: string; count: number }[],
  neverShown: number,
  unchecked: number,
): string | null {
  const parts: string[] = [];
  if (states.length > 0) {
    const [first, ...rest] = states;
    const lead = `${counted(first.count, "link")} to this document ${first.count === 1 ? "shows" : "show"} after clicking ${first.chain}`;
    const more = rest.map((state) => `${state.count.toLocaleString()} after ${state.chain}`);
    const choose = states.length === 1 ? "Choose it in the Page state list." : "Choose one in the Page state list.";
    parts.push(`${[lead, ...more].join(", ")}. ${choose}`);
  }
  if (neverShown > 0) {
    const where = unchecked > 0 ? "any saved page state Axcess could check" : "any saved page state";
    parts.push(`${counted(neverShown, "link")} ${neverShown === 1 ? "does" : "do"} not show in ${where}.`);
  }
  return parts.length > 0 ? parts.join(" ") : null;
}

function IssueNotHereChip() {
  return (
    <span className="sev-chip shrink-0 bg-surface-muted text-fg-muted">
      <span aria-hidden>Issue not here</span>
      <span className="sr-only">Issue not here, </span>
    </span>
  );
}

/**
 * Where the numbered box is, in words, when it is not simply around the
 * flagged element (see ``boxPlace``). A row of its own in the table, after
 * Size, and only when it applies, so every other element's table keeps the
 * same labels in the same places. Said in words because the box's position
 * alone cannot tell the reader that an option was marked on its list box:
 * WCAG 2.2 SC 1.3.3 Sensory Characteristics (Level A). The technical name is
 * in parentheses for developers (docs/plain-language.md, rule 6).
 */
const BOX_NOTES: Record<BoxNote, string> = {
  contents: "Around what it holds. It has no box of its own (display: contents).",
  "list-box": "On its list box. An option has no box of its own.",
  "image-map": "On the part of its image it covers. An area of an image map (<area>) has no box of its own.",
  "whole-page": "Not highlighted, because it is the whole page. Nothing is dimmed.",
  "focus-only": "It shows only when it has keyboard focus. The box is where it shows then.",
  "off-screen": "Not highlighted. It is off the screen in this saved copy.",
  "focus-unread":
    "Not highlighted. It is off the screen in this saved copy. Pages often place a link there and show it only when it has keyboard focus.",
  "part-clipped": "Around the part that shows. The part of the page around it hides the rest (overflow: hidden).",
  clipped: "Not highlighted. The part of the page around it hides it (overflow: hidden).",
  opened: "Around it. Axcess opened the closed section it is in (<details>) in this saved copy.",
  hidden: "Not highlighted. It was hidden in this saved copy (display: none).",
  canvas:
    "Around a drawing area (canvas). The saved copy runs no scripts, so it shows the area's backup content, not the drawing.",
};

/**
 * Box notes whose own words already say why the element does not show as
 * it is (a skip link that shows with keyboard focus, a section Axcess
 * opened), or that are about something other than hiding (a list box's
 * option, an image map's area, an element with no box of its own, the whole
 * page, a drawing area). The rule's verdict does not replace them: for the
 * first three, only the screen reader sentence is added.
 */
const KEEPS_ITS_NOTE: ReadonlySet<BoxNote> = new Set(["focus-only", "focus-unread", "opened"]);
const NOT_ABOUT_HIDING: ReadonlySet<BoxNote> = new Set([
  "contents",
  "list-box",
  "image-map",
  "whole-page",
  "canvas",
]);

/**
 * Whether the page hid the element when it loaded, by the one rule for
 * "hidden" the Documents tab uses too (``hiddenWhenLoaded``,
 * ``audit/rules/hidden_at_load.js``), so the inspector and the table
 * always agree (the developer's decision, 2026-12-01).
 */
function hiddenOnPage(element: ElementDescription): boolean {
  return element.atLoad.hidden && !(element.where && NOT_ABOUT_HIDING.has(element.where));
}

/**
 * "Where the highlight is", in words: the rule's verdict when the page hid the
 * element as it loaded, else the box note as before.
 *
 * Until 2026-12-01 the inspector judged "hidden" by its own narrower rule
 * (no box and ``display: none``), after showing the element whatever the
 * page's styles said. A link in a closed mega menu (``visibility: hidden``
 * inside a menu 1 pixel tall) was then described only as cut off by
 * ``overflow: hidden``, which did not say the page hid it, and the Documents
 * tab, judging by the same narrow rule, did not count it. Now:
 * - no box: "Not highlighted. The page hides it when it loads (visibility: hidden,
 *   overflow: hidden). Screen readers skip it too."
 * - a box, because Axcess shows it in the saved copy: "Around it. The page
 *   hides it when it loads (...), and Axcess shows it in this saved copy."
 * The technical causes stay in brackets for developers
 * (docs/plain-language.md, rule 6). The screen reader sentence says what a
 * hidden element means for screen reader users, which the box cannot show:
 * ``display: none``, ``visibility: hidden`` and a closed section hide it
 * from them too; clipping, an off-screen place, ``opacity: 0`` or a tiny
 * size do not (SC 1.3.3 Sensory Characteristics, Level A, for saying it in
 * words).
 */
function boxNoteText(element: ElementDescription): string | null {
  const { where, atLoad } = element;
  if (!hiddenOnPage(element)) return where ? BOX_NOTES[where] : null;
  const reader = atLoad.screenReader ? "Screen readers can still read it." : "Screen readers skip it too.";
  if (where && KEEPS_ITS_NOTE.has(where)) return `${BOX_NOTES[where]} ${reader}`;
  const terms = atLoad.causes.map((cause) => HIDDEN_CAUSE_TERMS[cause]).join(", ");
  return drawsNoBox(where)
    ? `Not highlighted. The page hides it when it loads (${terms}). ${reader}`
    : `Around it. The page hides it when it loads (${terms}), and Axcess shows it in this saved copy. ${reader}`;
}

/**
 * Why some occurrences are not outlined: where they are, and that the saved
 * copy does not keep that part. Empty for none.
 */
function unreachableSentence(count: number, where: Unreachable): string {
  if (count === 0) return "";
  const lead =
    count === 1 ? "1 occurrence is not outlined: it is" : `${count} occurrences are not outlined: they are`;
  return where === "shadow"
    ? `${lead} inside a part of the page that keeps its own page code (shadow DOM). The saved copy does not keep that code.`
    : `${lead} inside another page shown within this one (an iframe). The saved copy does not keep that page.`;
}

/**
 * The controls clicked to reach a page state, in order: "“Menu” → “Help”".
 * The whole chain, not just the last control, since reaching a nested state
 * by hand means repeating every step. A control's name is its text, which
 * for a card can run on ("Fellowships · FundedTeach For Nepal…"), so each
 * name is cut at a word near 40 characters.
 */
/** An outlined element as the occurrences it stands for: the unit a review is saved for. */
function reviewElement(step: HighlightStep, targets: Target[]): ReviewElement {
  const onIt = step.targets.map((index) => targets[index]);
  const a11yIds = [...new Set(onIt.flatMap((target) => target.findingIds ?? []))];
  const imageIds = [...new Set(onIt.flatMap(({ imageOccurrenceId: id }) => (id === undefined ? [] : [id])))];
  return { key: `${a11yIds.join(",")}|${imageIds.join(",")}`, a11yIds, imageIds };
}

function sameElements(was: ReviewElement[] | undefined, now: ReviewElement[]): boolean {
  return was?.length === now.length && was.every(({ key }, index) => key === now[index].key);
}

function clickChain(state: { path_labels: string[]; revealed_by: string }): string {
  const names = state.path_labels.length > 0 ? state.path_labels : [state.revealed_by];
  return names.map((name) => `“${shortName(name)}”`).join(" → ");
}

function shortName(name: string, max = 40): string {
  const text = name.replace(/\s+/g, " ").trim();
  if (text.length <= max) return text;
  const cut = text.slice(0, max);
  const space = cut.lastIndexOf(" ");
  return `${(space > max / 2 ? cut.slice(0, space) : cut).replace(/[\s·,.;:–-]+$/, "")}…`;
}

/**
 * How the zoom and layout check saw the page when it found an issue, from
 * the issue's rule, so the inspector can show it the same way. The window
 * sizes and the spacing stylesheet mirror audit/analyzer/responsive/probe.py
 * (``_REFLOW_VIEWPORT``, ``_ZOOM_VIEWPORT``, ``_TEXT_SPACING_CSS``).
 */
type CheckLayout = { width: number | null; height: number | null; css: string | null; label: string };

const TEXT_SPACING_CSS = `
* {
  line-height: 1.5 !important;
  letter-spacing: 0.12em !important;
  word-spacing: 0.16em !important;
}
p {
  margin-bottom: 2em !important;
}
`;

/** At most this many occurrences are listed in the Scan evidence drawer
 *  until the reader asks for all of them. */
const MAX_EVIDENCE = 3;

/**
 * The Scan evidence drawer: the issue's occurrences in the page state on
 * screen, as the scan recorded them.
 *
 * One heading for the issue type, then a numbered list of its occurrences,
 * "Occurrence 1 of 4", "Occurrence 2 of 4", each with its code (the
 * developer's request, 2026-12-15). Until then every occurrence repeated
 * the issue type's full name above its code, so a screen reader heard the
 * same sentence once per occurrence. Said once, the name is read once
 * (W3C COGA, "Making Content Usable", https://www.w3.org/TR/coga-usable/,
 * paraphrased: avoid repeating what the reader has already read). A real
 * list (<ol>), so a screen reader says how many items it holds before the
 * first one (SC 1.3.1 Info and Relationships, Level A; technique H48). The
 * list has no drawn numbers: "Occurrence 1 of 4" says the number and the
 * total in words, and a marker would say the number twice. In the desktop
 * app (Chromium) a list without markers is still a list to a screen reader.
 * A page opened for no issue type can hold occurrences of several checks,
 * so each check gets its own heading and list.
 *
 * The heading is the issue type's own name, the words the Issues table and
 * the header use, not the check's message (``help``), which named the same
 * problem in other words ("All page content should be contained by
 * landmarks" under "Some content sits outside any page region"; the
 * developer's report, 2026-11-27). One thing, one name (W3C COGA; SC 3.2.4
 * Consistent Identification, Level AA). The check's message is the
 * fallback when the page is not opened for an issue type, and the rule's ID
 * stays in brackets for developers. The code is shown without the locator
 * above it: why, ElementCode in components/ui.tsx.
 *
 * At first at most ``MAX_EVIDENCE`` are listed, so a long list does not
 * push the page copy far down. Under them, "Show all 9 occurrences" lists
 * the rest (the developer's choice, 2026-12-15). Until then a line said
 * "+ 6 more occurrences in this page state." and led nowhere: the only way
 * to read the rest was the stepper, one element at a time. NN/g advises
 * saying how many items there are and offering a way to see them all
 * (paraphrased; "Item List Display: Pagination, View All, or Load More",
 * https://www.nngroup.com/articles/item-list-view-all/); "Occurrence 1 of
 * 9" says the total, and the button shows the rest. Rejected: showing
 * every occurrence at once, which on a page with dozens buries the copy
 * under the drawer.
 *
 * The button says what it does and how many (repo rule 8; SC 2.4.4 Link
 * Purpose and SC 2.4.6 Headings and Labels, Level AA, apply in spirit to
 * buttons). Once pressed it is gone, as there is nothing more to show, so
 * focus moves to the first occurrence it revealed, which can take focus
 * only from a script (tabIndex -1). Focus is never left on a removed
 * button, where the reader would be lost (SC 2.4.3 Focus Order, Level A).
 * Rejected: a "Show fewer" toggle, which keeps a control for a job the
 * drawer's own button already does by closing.
 */
function ScanEvidence({
  findings,
  images,
  issueTitle,
}: {
  findings: PageEvidence["a11y_findings"];
  images: PageEvidence["image_occurrences"];
  issueTitle: string | null;
}) {
  const [showAll, setShowAll] = useState(false);
  const firstRevealed = useRef<HTMLLIElement>(null);
  useEffect(() => {
    if (showAll) firstRevealed.current?.focus();
  }, [showAll]);
  const items = [
    ...findings.map((f) => ({
      key: `finding-${f.id}`,
      title: issueTitle ?? f.help,
      ruleId: f.rule_id as string | null,
      note: null as string | null,
      body: f.html_snippet ? (
        <pre className="mt-1 max-h-24 overflow-auto whitespace-pre-wrap break-all rounded-2xs border border-border bg-surface px-2 py-1 text-2xs leading-relaxed text-fg-muted">
          {f.html_snippet}
        </pre>
      ) : null,
    })),
    ...images.map((image) => ({
      key: `image-${image.occurrence_id}`,
      title: issueTitle ?? "Image with text",
      ruleId: null as string | null,
      note: image.hidden_in_copy ? "a backup copy not shown here" : null,
      body: (
        <>
          <p className="mt-0.5 text-fg-muted">{altTextLine(image.alt_text)}</p>
          {image.ocr_text && (
            <p className="mt-0.5 text-fg-muted">
              Text in the image: “{shorten(normalizeWhitespace(image.ocr_text), 160)}”
            </p>
          )}
          {image.locator?.kind !== "svg" && image.src_url_canonical && !image.src_url_canonical.startsWith("inline-svg:") && (
            <code className="mt-0.5 block overflow-x-auto whitespace-nowrap rounded-2xs border border-border bg-surface px-2 py-1 text-2xs text-fg">
              {image.locator?.candidate ?? image.src_url_canonical}
            </code>
          )}
        </>
      ),
    })),
  ];
  // Each occurrence's number within its check, and each check's total.
  const totals = new Map<string, number>();
  const numbered = items.map((item) => {
    const group = `${item.title}\n${item.ruleId ?? ""}`;
    const index = (totals.get(group) ?? 0) + 1;
    totals.set(group, index);
    return { ...item, group, index };
  });
  const groups: Array<{ key: string; title: string; ruleId: string | null; items: typeof numbered }> = [];
  for (const item of showAll ? numbered : numbered.slice(0, MAX_EVIDENCE)) {
    let group = groups.find((existing) => existing.key === item.group);
    if (!group) {
      group = { key: item.group, title: item.title, ruleId: item.ruleId, items: [] };
      groups.push(group);
    }
    group.items.push(item);
  }
  const hidden = showAll ? 0 : Math.max(0, items.length - MAX_EVIDENCE);
  const firstRevealedKey = numbered[MAX_EVIDENCE]?.key;
  return (
    <div className="space-y-3 text-xs">
      {groups.map((group) => (
        <div key={group.key}>
          <h3 className="font-semibold text-fg">
            {group.title}
            {group.ruleId && <span className="ml-1 font-normal text-fg-muted">({group.ruleId})</span>}
          </h3>
          <ol className="mt-1 space-y-2">
            {group.items.map((item) => (
              <li
                key={item.key}
                ref={item.key === firstRevealedKey ? firstRevealed : undefined}
                tabIndex={item.key === firstRevealedKey ? -1 : undefined}
                className="rounded-2xs focus:outline-none focus-visible:shadow-focus"
              >
                <p className="font-semibold text-fg-muted">
                  Occurrence {item.index} of {totals.get(group.key)}
                  {item.note && <span className="font-normal"> ({item.note})</span>}
                </p>
                {item.body}
              </li>
            ))}
          </ol>
        </div>
      ))}
      {hidden > 0 && (
        <Button type="button" variant="secondary" size="sm" onClick={() => setShowAll(true)}>
          Show all {items.length} occurrences
        </Button>
      )}
    </div>
  );
}

/** What an image's alt text is, in words: whether it is missing, empty, or says something. */
function altTextLine(alt: string | null): string {
  if (alt === null) return "No alt text (the text a screen reader reads for an image): the image has no alt attribute.";
  if (!alt.trim()) return "Empty alt text: the image is marked as decorative, so screen readers skip it.";
  return `Alt text (what a screen reader reads): “${shorten(normalizeWhitespace(alt), 160)}”`;
}

function shorten(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1).trimEnd()}…` : text;
}

/**
 * Whether a finding is an occurrence of the issue ``key`` names, reading the
 * keys the Issues page builds: ``axe:rule`` and ``keyboard:rule`` (and the
 * other browser checks), ``semantic:2.4.6`` for AI review (whose findings
 * keep the whole key as their rule), and ``alfa:rule:failed`` or
 * ``alfa:rule:cant_tell``, one issue for each Alfa outcome. An axe rule has
 * the same split: ``axe:rule`` is its failures and ``axe:rule:cant_tell``
 * what axe could not decide ("needs review").
 */
function findingInIssue(finding: PageEvidence["a11y_findings"][number], key: string): boolean {
  const [pipeline, rule, outcome] = key.split(":");
  if (!pipeline || !rule || finding.pipeline !== pipeline) return false;
  if (pipeline === "semantic") return finding.rule_id === key || finding.rule_id === rule;
  if (finding.rule_id !== rule) return false;
  if (pipeline === "alfa" || pipeline === "axe")
    return (finding.engine_outcome || "failed") === (outcome || "failed");
  return true;
}

function layoutForIssue(issueKey: string | null): CheckLayout | null {
  const [pipeline, rule] = (issueKey ?? "").split(":");
  if (pipeline !== "responsive") return null;
  switch (rule) {
    case "responsive-reflow-overflow":
      return {
        width: 320,
        height: 900,
        css: null,
        label: "320 pixels wide, where content must fit without scrolling sideways (WCAG 1.4.10).",
      };
    case "responsive-text-clipped":
      return {
        width: 640,
        height: 450,
        css: null,
        label: "640 by 450 pixels, which is how the page lays out at 200% zoom on a 1280-pixel screen (WCAG 1.4.4).",
      };
    case "responsive-text-spacing-clipped":
      return {
        width: null,
        height: null,
        css: TEXT_SPACING_CSS,
        label:
          "with WCAG's text spacing: line height 1.5, letter spacing 0.12 em, word spacing 0.16 em, and 2 em after each paragraph (WCAG 1.4.12).",
      };
    default:
      return null;
  }
}

/** ``html`` with a stylesheet added at the end of its head, so it wins the cascade. */
/**
 * A scrollbar that is always there and easy to see, for the page copy's own
 * window. The copy is a page inside a page, 75% of the screen tall, and
 * nothing said it scrolls: macOS and many sites hide the scrollbar until
 * the page moves, so a reviewer could take the first screen for the whole
 * page (the developer's report, 2026-11-27). NN/g, "Scrolling and
 * Scrollbars" (https://www.nngroup.com/articles/scrolling-and-scrollbars/):
 * "Offer a scrollbar if an area has scrolling content", and, paraphrased,
 * scrollbars that do not look like scrollbars go unnoticed.
 *
 * 16px wide, always shown (``overflow-y: scroll``), a dark grey thumb on a
 * light grey track: #4b5563 on #e5e7eb is about 6.2:1, over the 3:1 of SC
 * 1.4.11 Non-text Contrast (Level AA). Fixed colours, like the frame notes
 * (lib/savedFrames.ts), because it is drawn in the site's page. Last in the
 * copy's head and ``!important``, so a site that hides its scrollbar does
 * not hide this one. In Chromium and Safari it is drawn with
 * ``::-webkit-scrollbar``, which also turns off macOS's hide-until-scrolled
 * scrollbars; Chromium ignores those rules when ``scrollbar-color`` or
 * ``scrollbar-width`` is set, so both are reset to ``auto`` there. Firefox,
 * which has no ``::-webkit-scrollbar``, gets ``scrollbar-color``.
 *
 * It changes only the copy's scrollbar, which is not evidence. It is left
 * out when the copy is shown the way a zoom and layout check saw it
 * (``layout``), where a 16px scrollbar would change the width being judged.
 */
const COPY_SCROLLBAR_CSS = `
html { overflow-y: scroll !important; scrollbar-color: auto !important; scrollbar-width: auto !important; }
::-webkit-scrollbar { display: block !important; width: 16px !important; height: 16px !important; }
::-webkit-scrollbar-track { background: #e5e7eb !important; }
::-webkit-scrollbar-thumb { background: #4b5563 !important; border: 3px solid #e5e7eb !important; border-radius: 8px !important; min-height: 48px; }
::-webkit-scrollbar-thumb:hover { background: #1f2937 !important; }
@supports not selector(::-webkit-scrollbar) {
  html { scrollbar-color: #4b5563 #e5e7eb !important; }
}`;

function withStyle(html: string, css: string, marker = "data-axcess-check-layout"): string {
  const style = `<style ${marker}>${css}</style>`;
  const head = html.search(/<\/head>/i);
  return head === -1 ? style + html : html.slice(0, head) + style + html.slice(head);
}

const OPEN_DRAWER_KEY = "axcess.inspect.drawer";

/** What a page opens with: what Settings names, or the last one used ("" for none). */
function drawerOpenFirst(choice: InspectorDrawer): string {
  if (choice !== "last") return choice;
  try {
    return localStorage.getItem(OPEN_DRAWER_KEY) ?? "";
  } catch {
    return "";
  }
}

function readShowHighlights(): boolean {
  try {
    return localStorage.getItem("axcess.inspect.showHighlights") !== "0";
  } catch {
    return true;
  }
}

/**
 * Run ``task`` when the browser is idle, with a bounded timeout so a busy
 * main thread can never defer the highlight indefinitely.
 */
function scheduleIdle(task: () => void): void {
  const win = window as Window & {
    requestIdleCallback?: (cb: () => void, opts?: { timeout?: number }) => number;
  };
  if (typeof win.requestIdleCallback === "function") {
    win.requestIdleCallback(task, { timeout: 400 });
  } else {
    window.setTimeout(task, 0);
  }
}
