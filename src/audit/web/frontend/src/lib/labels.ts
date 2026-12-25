/**
 * User-facing names for features and issue categories, in one place.
 *
 * The API, the stored data and the code keep their stable internal keys
 * (`likely_barrier`, `click_through`, `dom_state_count`, …). What a reader
 * sees is looked up here, so the table, its filters, its help text and every
 * other screen use one word for one thing. The words follow the terms table
 * in docs/plain-language.md; the issue types come from `terms.ts`, which is
 * the one source for them. The server mirrors these in `src/audit/labels.py`
 * for the exports and the method ledger; keep the two in step.
 *
 * "Click-Through" is the one name for the feature that operates a page's
 * controls (menus, tabs, dialogs, disclosures) and re-checks what they
 * reveal. What it reaches is a "page state opened by clicking": the plain
 * term for how a page looked at one moment ("page state"), and the same
 * "clicking" the page-state picker uses ("After clicking “Menu”"). Earlier
 * copy said "DOM states", "interaction states", "Click-Through states" and
 * "views opened by clicking"; those should not reach a reader.
 */
import type {
  FindingType,
  ProtectedLeftOut,
  ProtectedPageLeftOutReason,
  ReviewLane,
  UnvisitedCounts,
  WcagRef,
} from "../api/types";
import { AI_OFF_REASON, CHECK_LABEL, PAGE_LEFT_OUT_REASON, REVIEW_TYPE_LABEL } from "./terms";

export const CLICK_THROUGH = "Click-Through";
/** Page states reached by operating a control. Lower case, for use
 *  mid-sentence; headings and table columns use the `_LABEL` form. */
export const CLICK_THROUGH_STATES = "page states opened by clicking";
/** The heading or column form, as the Reports table names the count. */
export const CLICK_THROUGH_STATES_LABEL = "Page states opened by clicking";

export function clickThroughStates(count: number): string {
  return `${count.toLocaleString()} ${count === 1 ? CLICK_THROUGH_STATE : CLICK_THROUGH_STATES}`;
}

/** "1 page", "1,024 pages". */
export const pages = (n: number) => `${n.toLocaleString()} ${n === 1 ? "page" : "pages"}`;

/**
 * Pages a scan found but did not visit, by reason, as the value of the
 * "Found but not visited" row in "How this scan ran" (ReportSummary,
 * ReportScanNote). Only the reasons that apply are named, in the order a
 * reader can act on them: raise the page limit, raise the link depth, then
 * the pages kept out on purpose, then the pages a stopped scan never
 * reached. "Page limit" and "link depth" are the in-sentence names
 * docs/plain-language.md gives the New scan form's "Maximum pages" and
 * "Maximum link depth", which the same list shows a line above, so the
 * reader can find the setting to change (SC 3.2.4 Consistent
 * Identification, Level AA). Blocked pages name both causes, because a
 * reader who sees only "blocked" may think the site refused the scan.
 *
 * The coverage ticket put this as a line under "Pages visited". Main then
 * moved the facts under the numbers to one short line (ScanFacts) and gave
 * the details to "How this scan ran", so the breakdown is a row there, and
 * "7 of 60 found" beside "Pages visited" already shows the gap (merged
 * 2026-11-30). Rejected: also adding it to ScanFacts, which would say the
 * same thing twice on one screen (COGA, one way to one thing).
 *
 * Returns null when every page the scan found was visited: the row would
 * tell the reader nothing (the developer's rule on the coverage ticket).
 * A report from before these pages were counted says "Not recorded", the
 * word the same list uses for a missing pages-found count, because a
 * missing count is a limitation, never zero (AGENTS.md, Interface language
 * rule 4).
 */
export function unvisitedPagesText(counts: UnvisitedCounts | null): string | null {
  if (counts === null) return "Not recorded";
  const total = counts.page_limit + counts.depth_limit + counts.blocked + counts.stopped;
  if (total === 0) return null;
  const n = (count: number) => count.toLocaleString();
  const reasons = [
    counts.page_limit > 0 ? `${n(counts.page_limit)} over the page limit` : null,
    counts.depth_limit > 0 ? `${n(counts.depth_limit)} beyond the link depth` : null,
    counts.blocked > 0
      ? `${n(counts.blocked)} blocked by robots.txt or by links a scan never follows, such as Sign out`
      : null,
    counts.stopped > 0 ? `${n(counts.stopped)} not reached before the scan ended` : null,
  ].filter((reason): reason is string => reason !== null);
  // One reason already carries the total; "18 pages: 18 over the page
  // limit" said the number twice.
  if (reasons.length === 1) return reasons[0];
  return `${pages(total)}: ${reasons.join(", ")}`;
}

/**
 * What a hosted sign-in scan could not check, in a sentence for each thing,
 * for the list on the report's page (routes/ProtectedCompanion.tsx). Empty
 * when there is nothing to say.
 *
 * Every sentence has its own count and reason, so that it makes sense alone:
 * the list is in a live region while the scan runs, and a screen reader then
 * reads out only the sentence that changed (SC 4.1.3 Status Messages, Level
 * AA). Rejected: a term and its value, as "How this scan ran" has for the
 * pages a public scan did not visit, because the value would be read out
 * without its term.
 *
 * Alfa and the AI help are counted in pages too, not said to be "off": after
 * a second sign-in they can have worked for some pages and not for others.
 * An AI service that is there can still give no usable answer about an image,
 * and answer about the next one: hence "for some images", in a sentence of
 * its own.
 * Never "skipped", which sounds like a choice (docs/plain-language.md).
 *
 * Links that the scan leaves out on purpose are here too: they are gaps like
 * the others, and a report that says nothing about its PDFs reads as if they
 * were checked (AGENTS.md, Interface language rule 4). "A link that a scan
 * never follows, such as Sign out" is what a public report says too
 * (`unvisitedPagesText`). Documents have a sentence of their own, because a
 * document is not a page: a public report lists them on its Documents tab.
 * Rejected: a fixed sentence without a count, which would say the same for a
 * site with no documents and for one with hundreds.
 *
 * Mirrored by `left_out_lines` in src/audit/labels.py, for the download and
 * for the helper app's last message.
 */
export function leftOutLines(leftOut: ProtectedLeftOut): string[] {
  const lines: string[] = [];
  const named = (Object.keys(PAGE_LEFT_OUT_REASON) as ProtectedPageLeftOutReason[])
    .map((reason) => ({ count: leftOut.pages[reason], words: PAGE_LEFT_OUT_REASON[reason] }))
    .filter(({ count }) => count > 0);
  if (named.length > 0) {
    const total = named.reduce((sum, { count }) => sum + count, 0);
    // One reason already carries the total.
    const reasons = named.map(({ count, words }) =>
      named.length === 1 ? words : `${count.toLocaleString()} ${words}`,
    );
    lines.push(`${pages(total)} could not be checked: ${reasons.join(", ")}.`);
  }
  if (leftOut.documents > 0) {
    const documents = leftOut.documents === 1 ? "document" : "documents";
    lines.push(
      `${leftOut.documents.toLocaleString()} ${documents} could not be checked: this scan checks web pages, not files such as PDF or Word.`,
    );
  }
  if (leftOut.pages_without_alfa > 0) {
    lines.push(`${CHECK_LABEL.alfa} could not run on ${pages(leftOut.pages_without_alfa)}.`);
  }
  if (leftOut.pages_without_ai > 0 && leftOut.ai_off_reason) {
    lines.push(
      `${CHECK_LABEL.protected_image} had no AI help on ${pages(leftOut.pages_without_ai)}: ${AI_OFF_REASON[leftOut.ai_off_reason]}.`,
    );
  }
  if (leftOut.pages_ai_unanswered > 0) {
    lines.push(
      `${CHECK_LABEL.protected_image} had no AI help for some images on ${pages(leftOut.pages_ai_unanswered)}: the helper app got no usable answer from its AI service.`,
    );
  }
  return lines;
}

/** Which family of checks produced an issue type's evidence. Table order. */
export const FINDING_TYPES = ["wcag", "click_through", "alt_text"] as const satisfies readonly FindingType[];

/**
 * Where an issue type shows up, as the Issues table's "Where it shows" column
 * names it: "At page load", "After clicking", "In an image". The header is a
 * plain question every value answers, like "How sure" beside it. Rejected
 * headers: "Found" (a lone verb, read as "found: yes or no" or a count),
 * "Where found" and "When found" (a time and a place do not both fit).
 *
 * Rejected: "WCAG", "Click-Through" and "Alt Text" under "Found by". WCAG
 * finds nothing, so "Found by WCAG" was wrong; "WCAG" is an abbreviation and
 * also the name of the next column (one word, two meanings); "Click-Through"
 * and "Alt Text" are feature and technical names. Also rejected as too
 * long: "When the page loads", "After opening something". "At page load"
 * and "After clicking" are the words page states already use ("At page
 * load", "After clicking Menu"), so one thing keeps one name. The
 * Click-Through feature keeps its name elsewhere; only this badge changed.
 * SC 3.1.4 Abbreviations and SC 3.1.5 Reading Level (both Level AAA); W3C
 * COGA "Making Content Usable", https://www.w3.org/TR/coga-usable/ (the
 * same word for the same thing); docs/plain-language.md.
 */
export const FINDING_TYPE_LABELS: Record<FindingType, string> = {
  wcag: "At page load",
  click_through: "After clicking",
  alt_text: "In an image",
};

export const FINDING_TYPE_HELP: Record<FindingType, string> = {
  wcag:
    "Found when the page first loads. It can come from a rule check, a browser check (such as the keyboard check), or the AI review.",
  click_through:
    "Found only after Axcess clicked something that opens more of the page, such as a menu, a tab, or a pop-up window (dialog). To see the problem yourself, click the same thing. Axcess never clicks links.",
  alt_text:
    "Found by the image text check. It looks at words inside an image and compares them to the image's text description (alt text), which a screen reader reads aloud.",
};

export const isFindingType = (value: string): value is FindingType =>
  (FINDING_TYPES as readonly string[]).includes(value);

/** How much confidence an issue type's evidence carries. Table order. */
export const REVIEW_LANES = ["likely_barrier", "measured", "expert_review", "informational"] as const satisfies readonly ReviewLane[];

/**
 * The "How sure" values the Issues table shows when it opens: all four, since
 * 2026-11-13 (the developer's request). Mirrors `DEFAULT_REVIEW_LANES` in
 * `src/audit/labels.py`, which the server counts by (`default_view_counts`),
 * so the numbers above the table are the rows under them.
 */
export const DEFAULT_REVIEW_LANES = [
  "likely_barrier",
  "measured",
  "expert_review",
  "informational",
] as const satisfies readonly ReviewLane[];

/** The "How sure" values' names: `REVIEW_TYPE_LABEL` from terms.ts, under the name this module used. */
export const REVIEW_LANE_LABELS: Record<ReviewLane, string> = REVIEW_TYPE_LABEL;

export const REVIEW_LANE_HELP: Record<ReviewLane, string> = {
  likely_barrier:
    "A rule check (axe or Alfa) failed. These checks follow fixed rules, so they give the same result every time. Look at each occurrence on the page, fix it, test the fix, then scan again to see if it is still found.",
  measured:
    "The browser measured this on the page. No AI was used. A measurement can still miss how a person uses the page, so check each occurrence before you report it.",
  expert_review:
    "Axcess found a possible problem, but it cannot be certain. This happens with checks such as the AI review, the image text check, or a rule check that cannot decide. A person must decide whether it is a real problem before you report it.",
  informational:
    "Recorded for context. This is not a problem to fix. For example, an image whose text description (alt text) already matches the words in the image.",
};

/**
 * Hover hints for the Issues table's column headers. On each header's sort
 * button, not the cells: the button takes focus, so a keyboard user reaches
 * the hint too (in the "Always" hints setting) and a screen reader reads it
 * as the button's description.
 *
 * Keyed by the header's visible text (``columnHint`` in routes/Issues.tsx
 * looks hints up by it). The count column is "Issue occurrences": it read
 * "Issues" from 2026-10-26 to 2026-10-28, "Occurrences" after user testing
 * with Siteimprove users, and "Issue occurrences" from 2026-10-30
 * (docs/plain-language.md, "Why "occurrence" and "issue type""). Its hint
 * says what an occurrence is,
 * because the column is where a reader first meets the word, and
 * "occurrence" is an advanced word (SC 3.1.3 Unusual Words, Level AAA).
 */
export const ISSUE_COLUMN_HELP = {
  "How sure": "How sure Axcess is that this issue type is a real problem: Mostly sure, Measured, Not sure, or For information.",
  "Where it shows": "Where this issue type shows up: at page load, after clicking, or in an image.",
  Priority:
    "High, Medium, or Low, from the impact rating of this issue type. More pages and more occurrences raise it. Not sure lowers it, because a person must confirm it first. Issue types from the rule check (Alfa) have no rating, so they start at the lowest. Issue types marked For information show Does not apply.",
  "Affected pages":
    "Pages with at least one occurrence of this issue type. An element repeated on many pages, such as a shared menu, counts only on the first page it was found on. An image counts on every page it appears on.",
  "Issue occurrences":
    "How many occurrences of this issue type were found. An occurrence is one place a problem appears: one element on one page, or in one page state. An element repeated on many pages, such as a shared menu, counts once. An image counts every time it appears.",
  Check:
    "Which check found this issue type. Rule check (axe) uses axe-core, made by Deque. Rule check (Alfa) uses Alfa, made by Siteimprove.",
} as const;

/**
 * What the Reports list's "Rule check" column holds. It names who makes each
 * tool, because testers who use Siteimprove asked whether a report came from
 * axe or from Siteimprove (user testing, 2026-10-28), and "Alfa" alone did
 * not tell them.
 */
export const RULE_CHECK_HELP =
  "Which rule checks tested pages in this scan: axe (axe-core, made by Deque), Alfa (made by Siteimprove), or both.";

/**
 * What each priority band means. Priority starts from the impact rating
 * (critical 6, serious 4, moderate 2.5, minor 1; none, as for Rule check
 * (Alfa), counts as minor), adds ln(pages) up to 3 (pages where a shared
 * element repeats included) and 0.25 x ln(occurrences) up to 1, then scales
 * by how sure Axcess is (Mostly sure x1, Not sure x0.55, For information
 * x0.25). High is 6 or more and Medium 3 or more (``_priority`` in
 * src/audit/web/issues.py). So a critical problem is High on 1 page, a
 * serious one is High from 8 pages, and Not sure is never High.
 *
 * Until 2026-11-06 the score was the weight times ln(1 + pages): a critical
 * problem on 1 page was Low while a Not sure zoom lead on 10 pages was High,
 * so Priority contradicted the Impact column and the "How sure" value.
 * Rejected: keeping spread first and warning in the Low hint ("Low can still
 * be serious"). A label that needs a warning to be read correctly is the
 * wrong label (W3C COGA "Making Content Usable",
 * https://www.w3.org/TR/coga-usable/, paraphrased: make content clear and
 * do not make people work out what it means).
 *
 * The table's recommended order groups by "How sure" first, so a band ranks
 * the kinds of issue in one "How sure" group. The examples are exact for the
 * formula; keep them in step with ``test_priority_bands``.
 */
export const PRIORITY_HELP = {
  High: "Look at these first among issue types with the same How sure value. For example: a critical problem, even on 1 page, or a serious one on 8 or more pages. Not sure issue types are never High, because a person must confirm them first.",
  Medium:
    "Look at these after the High ones with the same How sure value. For example: a serious problem on 1 page, or a moderate one on 2 or more pages. More pages and more occurrences raise the priority, and pages a shared element repeats on count too.",
  Low: "Look at these last among issue types with the same How sure value. For example: a minor problem, or a moderate one on 1 page. Low can still matter, so open it before you skip it.",
} as const;

/**
 * "1 at page load, 7 after clicking": where an issue type's occurrences were
 * found, for the issue page's Issue occurrences tile. Empty when none needed
 * a click, since then every one was there at page load and the Where it
 * shows tag already says so.
 *
 * The developer chose this (2026-11-10) over a count inside the Issues
 * table's "At page load" and "After clicking" tags: the table keeps its
 * narrow stacked tags (see FindingTypeCell in routes/Issues.tsx), and the
 * split is on the page a reader opens to compare Axcess with a tool such as
 * WAVE, which checks the page with its menus closed and so finds fewer. The
 * words are the tags' own, lower-cased, so one thing keeps one name (W3C
 * COGA "Making Content Usable", https://www.w3.org/TR/coga-usable/; WCAG 2.2
 * SC 3.2.4 Consistent Identification, Level AA).
 */
export function whereFoundText(occurrences: number, afterClicking: number): string {
  if (afterClicking <= 0) return "";
  const atLoad = Math.max(0, occurrences - afterClicking);
  return `${atLoad.toLocaleString()} ${FINDING_TYPE_LABELS.wcag.toLowerCase()}, ${afterClicking.toLocaleString()} ${FINDING_TYPE_LABELS.click_through.toLowerCase()}`;
}

/**
 * The other criteria an issue type maps to, as "also 4.1.2 Name, Role,
 * Value": one axe rule can fail more than one criterion (link-name fails
 * 2.4.4 and 4.1.2), and naming only the first under-reports what a fix must
 * meet. The first criterion keeps its place and its level badge, so sorting
 * and the badge mean what they did; "also" says the rest are extra, not a
 * replacement. Rejected: one badge per criterion (a row of badges reads as a
 * list of separate issue types) and a joined "2.4.4, 4.1.2" (it hides which
 * one the level badge belongs to). Names show when Axcess knows them.
 */
export function alsoWcagText(refs: readonly WcagRef[], withNames: boolean): string {
  if (refs.length === 0) return "";
  const parts = refs.map((ref) => (withNames && ref.name ? `${ref.sc} ${ref.name}` : ref.sc));
  return `also ${parts.join(", ")}`;
}

export const isReviewLane = (value: string): value is ReviewLane =>
  (REVIEW_LANES as readonly string[]).includes(value);

// ---------------------------------------------------------------------------
// Click-Through, additional forms. Mirrors `CLICK_THROUGH_STATE` in
// `src/audit/labels.py`.
// ---------------------------------------------------------------------------

/** One page state reached by operating a control (singular). */
export const CLICK_THROUGH_STATE = "page state opened by clicking";

/**
 * What the report's two counts mean: the glossary under the Issues table
 * ("What the labels mean") and the "?" beside each big number over it say
 * the same words (W3C COGA, "Making Content Usable": the same words for the
 * same thing).
 */
export const OCCURRENCE_HELP =
  'One place a problem appears: one element on one page, or in one page state. "Issue occurrences" counts them all.';
export const ISSUE_TYPE_HELP =
  "All the occurrences one check found for the same reason. Each is one row in the Issues table.";

/**
 * The question each explained Issues column answers, in the glossary's
 * headings and in the column's "?" (Issues.tsx, ColumnHelp).
 */
export const COLUMN_QUESTION = {
  "How sure": "how sure Axcess is that an issue type is a real problem",
  "Where it shows": "where the problem shows up",
  Priority: "which issue types to look at first",
} as const;
