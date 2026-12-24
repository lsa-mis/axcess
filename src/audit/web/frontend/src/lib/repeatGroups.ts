/**
 * Repeats in the page inspector's Manual review: the confirmed problems that a
 * person can choose from, what belongs to each one, which elements a "yes" can
 * include, and the saves that take an answer back.
 *
 * Pure functions, so they can be read and tested without a screen. What counts
 * as the same kind, and what an element is called before a person gives it a
 * title, is worked out by the server (``src/audit/repeat_groups.py``) and only
 * compared and shown here, so the inspector and the LSA audit report agree.
 *
 * This page's problems come from this page's own reviews, which are up to date
 * the moment a save ends. Those on other pages come with the issue type, which
 * loads again a moment later.
 */

import type {
  ConfirmedProblem,
  MeasuredColors,
  OccurrenceFacts,
  OccurrenceId,
  OccurrenceReviewRequest,
  PageEvidence,
  ReviewChange,
  ReviewState,
} from "../api/types";
import { pagePath } from "./pagePath";

/** A flagged element, as the occurrences that a review of it is saved for. */
export type ReviewElement = { key: string; a11yIds: number[]; imageIds: number[] };

/** What a person said about an occurrence, as stored. The ID comes with an
 *  answer: notes alone do not need one. */
export type StoredReview = ReviewState & { id?: number; notes: string };

/** One occurrence on an element, and its own review. */
export type ReviewedOccurrence = { occurrence: ReviewElement; review: StoredReview | null };

/** An occurrence on this page, and what the scan recorded about it. */
export type PageOccurrence = OccurrenceFacts & {
  occurrence: ReviewElement;
  /** The same for two occurrences on one element. */
  same: string;
};

/** A confirmed problem: what others can be a repeat of. */
export type Problem = {
  /** What a repeat of it names: the first review on its element. */
  id: number;
  /** Every review on its element. */
  ids: number[];
  pageId: number;
  a11yIds: number[];
  imageIds: number[];
  /** What a person called it, as stored; "" when nobody has. */
  title: string;
  /** The title as it is being typed, until it is stored. */
  typed?: string;
  /** The element's own words, which stand in for a missing title. */
  words: string;
  kind: string;
  colors: MeasuredColors | null;
  /** How many occurrences in the report repeat it, as the LSA audit report counts them. */
  repeats: number;
  /** Its number among this page's flagged elements, from 1, when it is one of them. */
  place: number | null;
  /** The page it is on, when that is another page (``pagePath``). */
  page: string | null;
};

/** Which problems on other pages are here to choose from: all of them, all but
 *  the oldest of very many (``IssueDetail.confirmed``), or none, as they are
 *  still loading or could not be loaded. */
export type Elsewhere = "all" | "some" | "loading" | "failed";

/** The longest title (``MAX_TITLE_LENGTH`` in ``src/audit/element_words.py``). */
export const MAX_TITLE = 60;
/** The most occurrences one review names, and the most it includes as repeats
 *  (``src/audit/occurrence_reviews.py``). */
const NAMED_AT_ONCE = 50;
const INCLUDED_AT_ONCE = 500;

export function occurrenceKey(kind: "a11y" | "image", id: number): string {
  return `${kind}-${id}`;
}

/** Each occurrence on an element, as an element of its own: what one review is about. */
export function occurrencesOf({ a11yIds, imageIds }: Pick<ReviewElement, "a11yIds" | "imageIds">): ReviewElement[] {
  return [
    ...a11yIds.map((id) => ({ key: occurrenceKey("a11y", id), a11yIds: [id], imageIds: [] })),
    ...imageIds.map((id) => ({ key: occurrenceKey("image", id), a11yIds: [], imageIds: [id] })),
  ];
}

/** The occurrence that a saved review, or a change to one, is about. */
export function occurrenceById({ a11y_finding_id, page_image_id }: OccurrenceId): ReviewElement {
  return occurrencesOf({
    a11yIds: a11y_finding_id === null ? [] : [a11y_finding_id],
    imageIds: page_image_id === null ? [] : [page_image_id],
  })[0];
}

/** Every occurrence on the page. The evidence lists an image once for each
 *  time it was analyzed; here it is one. */
export function pageOccurrences(evidence: PageEvidence | undefined): Map<string, PageOccurrence> {
  const found = new Map<string, PageOccurrence>();
  const add = (one: OccurrenceFacts, a11yIds: number[], imageIds: number[], same?: string) => {
    const [occurrence] = occurrencesOf({ a11yIds, imageIds });
    const { issue_key, kind, colors, words } = one;
    found.set(occurrence.key, { occurrence, issue_key, kind, colors, words, same: same ?? occurrence.key });
  };
  for (const finding of evidence?.a11y_findings ?? []) {
    const code = (finding.html_snippet ?? "").split(/\s+/).filter(Boolean).join(" ");
    const where = [finding.revealed_state_key, finding.target_selector, code];
    add(finding, [finding.id], [], where.map((part) => part ?? "").join("\n"));
  }
  for (const image of evidence?.image_occurrences ?? []) add(image, [], [image.occurrence_id]);
  return found;
}

/**
 * One review for an element. It has an answer once every occurrence on it has:
 * a list can set the status of one, and leave the other to check.
 */
export function elementReview(occurrences: ReviewedOccurrence[]): StoredReview | null {
  const reviews = occurrences.flatMap(({ review }) => review ?? []);
  if (reviews.length === 0) return null;
  const answered = reviews.filter((review) => review.decision).length === occurrences.length;
  return {
    ...reviews[0],
    decision: answered ? reviews[0].decision : null,
    // One of another issue type on the same element repeats nothing.
    repeat_of: reviews.find((review) => review.repeat_of !== null)?.repeat_of ?? null,
    notes: reviews.find((review) => review.notes)?.notes ?? "",
  };
}

/**
 * The confirmed problems of one issue type, oldest first: this page's, then
 * those on other pages.
 */
export function confirmedProblems({
  pageId,
  occurrences,
  reviewOf,
  elements,
  reported,
  seedUrl,
  drafts,
}: {
  pageId: number;
  /** This page's occurrences of the issue type. */
  occurrences: PageOccurrence[];
  reviewOf: (key: string) => StoredReview | null;
  /** What Previous and Next go through, in order. */
  elements: ReviewElement[];
  /** The issue type's confirmed problems, as the server gave them. */
  reported: ConfirmedProblem[];
  /** Where the report's scan started: the site is left out of the addresses. */
  seedUrl: string;
  /** Titles being typed, by the ID of their problem. */
  drafts: Record<number, { text: string } | undefined>;
}): Problem[] {
  const places = new Map<string, number>();
  elements.forEach((element, index) => {
    for (const { key } of occurrencesOf(element)) places.set(key, index + 1);
  });
  const repeatsHere = new Map<number, number>();
  const onElement = new Map<string, { place: number | null; on: [PageOccurrence, StoredReview, number][] }>();
  for (const one of occurrences) {
    const review = reviewOf(one.occurrence.key);
    if (review?.decision === "repeat" && review.repeat_of !== null) {
      repeatsHere.set(review.repeat_of, (repeatsHere.get(review.repeat_of) ?? 0) + 1);
    }
    if (review?.decision !== "report" || review.id === undefined) continue;
    const place = places.get(one.occurrence.key) ?? null;
    const element = place === null ? one.same : `element ${place}`;
    const same = onElement.get(element) ?? { place, on: [] };
    same.on.push([one, review, review.id]);
    onElement.set(element, same);
  }
  const elsewhere = new Map(reported.flatMap((one) => one.review_ids.map((id) => [id, one] as const)));
  const repeatsOf = (ids: number[]) => {
    const pages = Object.entries(elsewhere.get(ids[0])?.repeats ?? {});
    return (
      ids.reduce((total, id) => total + (repeatsHere.get(id) ?? 0), 0) +
      pages.reduce((total, [page, count]) => total + (Number(page) === pageId ? 0 : count), 0)
    );
  };
  const here = [...onElement.values()].map(({ place, on }): Problem => {
    const ids = on.map(([, , id]) => id).sort((a, b) => a - b);
    const [facts] = on[0];
    return {
      id: ids[0],
      ids,
      pageId,
      a11yIds: on.flatMap(([one]) => one.occurrence.a11yIds),
      imageIds: on.flatMap(([one]) => one.occurrence.imageIds),
      title: on.find(([, review]) => review.title)?.[1].title ?? "",
      typed: drafts[ids[0]]?.text,
      words: facts.words,
      kind: facts.kind,
      colors: facts.colors,
      repeats: repeatsOf(ids),
      place,
      page: null,
    };
  });
  const others = reported
    .filter((one) => one.page_id !== pageId)
    .map((one): Problem => ({
      id: one.review_id,
      ids: one.review_ids,
      pageId: one.page_id,
      a11yIds: one.a11y_finding_ids,
      imageIds: one.page_image_ids,
      title: one.title,
      typed: drafts[one.review_id]?.text,
      words: one.words,
      kind: one.kind,
      colors: one.colors,
      repeats: repeatsOf(one.review_ids),
      place: null,
      page: pagePath(one.page_url, seedUrl),
    }));
  return [...here.sort((a, b) => a.id - b.id), ...others];
}

/** The problem that a review confirms, or says it repeats. */
export function problemOf(review: StoredReview | null, problems: Problem[]): Problem | null {
  const id = review?.decision === "report" ? review.id : review?.decision === "repeat" ? review.repeat_of : null;
  return problems.find((problem) => problem.ids.includes(id ?? -1)) ?? null;
}

/** Whether an element is the problem itself or one of its repeats. */
export function belongsTo(problem: Problem, occurrences: ReviewedOccurrence[]): boolean {
  return occurrences.some(({ review }) => problemOf(review, [problem]) !== null);
}

/** What a problem is called, in quotation marks: its title, or its own words. */
export function problemName(problem: Pick<Problem, "title" | "typed" | "words">): string {
  return `“${(problem.typed ?? problem.title).trim() || problem.words}”`;
}

/**
 * What to call each problem of an issue type, by ID. Two with the same name get
 * something to tell them apart by: their number on this page, or, on another
 * page, which of them it is (SC 2.4.6 Headings and Labels, Level AA).
 */
export function problemNames(problems: Problem[]): Map<number, string> {
  const alike = new Map<string, Problem[]>();
  for (const problem of problems) {
    const called = `${problem.page ?? ""}\n${problemName(problem)}`;
    alike.set(called, [...(alike.get(called) ?? []), problem]);
  }
  return new Map(
    [...alike.values()].flatMap((same) =>
      same.map((problem, index) => {
        const which = problem.place === null ? `${index + 1} of ${same.length}` : `element ${problem.place}`;
        return [problem.id, problemName(problem) + (same.length > 1 ? `, ${which}` : "")] as const;
      }),
    ),
  );
}

/** What the elements that a "yes" can include have in common, to say so. */
export function likeness(facts: OccurrenceFacts | undefined, isImage: boolean): string {
  if (facts?.colors) return "with the same colors";
  return isImage ? "with the same image" : "like this one";
}

/** As many of these elements as one save can include, in order. */
export function includedAtOnce(elements: ReviewElement[]): ReviewElement[] {
  let left = INCLUDED_AT_ONCE;
  return elements.filter(({ a11yIds, imageIds }) => {
    left -= a11yIds.length + imageIds.length;
    return left >= 0;
  });
}

/**
 * What became of the repeats of a problem that is not one any more: how many
 * they are, and the ID of the problem they repeat now (null: back to check).
 * The server decides it (``_move_repeats_on`` in
 * ``src/audit/occurrence_reviews.py``); this only reads what it did.
 */
export function repeatsMoved(changed: ReviewChange[], was: number[]): { count: number; to: number | null } | null {
  const moved = changed.filter(({ before }) => before.repeat_of !== null && was.includes(before.repeat_of));
  return moved.length > 0 ? { count: moved.length, to: moved[0].after.repeat_of } : null;
}

/** One save, and the page its occurrences are on. */
export type ReviewSave = { pageId: number; review: OccurrenceReviewRequest };

/**
 * The saves that put back what one save changed, each of them an ordinary one.
 *
 * In this order, because a repeat can only be of a confirmed problem, and the
 * repeats of a problem that stops being one move on by themselves:
 * 1. what was confirmed before;
 * 2. every other occurrence the save changed, on this page or another;
 * 3. the element itself, when it was not confirmed before.
 *
 * So running them all again after one of them failed is safe, and ends the same.
 */
export function savesToUndo({
  pageId,
  before,
  changed,
  notes,
}: {
  pageId: number;
  /** The element's own occurrences, as they were. */
  before: ReviewedOccurrence[];
  changed: ReviewChange[];
  /** Put the element's notes back too. */
  notes: boolean;
}): ReviewSave[] {
  const own = new Set(before.map(({ occurrence }) => occurrence.key));
  const itself = before.map(({ occurrence, review }): ReviewSave => ({
    pageId,
    review: {
      ...saveOf([occurrence], review ?? { decision: null, repeat_of: null }),
      notes: notes ? (review?.notes ?? "") : null,
    },
  }));
  const groups = new Map<string, ReviewChange[]>();
  for (const change of changed) {
    if (own.has(occurrenceById(change).key)) continue;
    const group = [change.page_id, change.before.decision, change.before.repeat_of].join();
    groups.set(group, [...(groups.get(group) ?? []), change]);
  }
  const others = [...groups.values()].flatMap((group) =>
    Array.from({ length: Math.ceil(group.length / NAMED_AT_ONCE) }, (_, turn): ReviewSave => {
      const some = group.slice(turn * NAMED_AT_ONCE, (turn + 1) * NAMED_AT_ONCE);
      return { pageId: some[0].page_id, review: saveOf(some.map(occurrenceById), some[0].before) };
    }),
  );
  const confirmed = ({ review }: ReviewSave) => review.decision === "report";
  return [
    ...[...itself, ...others].filter(confirmed),
    ...others.filter((save) => !confirmed(save)),
    ...itself.filter((save) => !confirmed(save)),
  ];
}

function saveOf(occurrences: ReviewElement[], was: Pick<ReviewState, "decision" | "repeat_of">): OccurrenceReviewRequest {
  return {
    ...occurrenceIds(occurrences),
    decision: was.decision,
    repeat_of: was.decision === "repeat" ? was.repeat_of : null,
  };
}

/** The occurrences on these elements, as a save names them. */
export function occurrenceIds(
  elements: Pick<ReviewElement, "a11yIds" | "imageIds">[],
): Pick<OccurrenceReviewRequest, "a11y_finding_ids" | "page_image_ids"> {
  return {
    a11y_finding_ids: elements.flatMap(({ a11yIds }) => a11yIds),
    page_image_ids: elements.flatMap(({ imageIds }) => imageIds),
  };
}
