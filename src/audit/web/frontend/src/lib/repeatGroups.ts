/**
 * Repeats in the page inspector's Manual review: the confirmed problems that a
 * person can choose from, what belongs to each one, which elements a "yes" can
 * include, and what a save did to others.
 *
 * Pure functions, so they can be read and tested without a screen. What counts
 * as the same kind, and what an element is called before a person gives it a
 * title, is worked out by the server (``src/audit/repeat_groups.py``) and only
 * compared and shown here, so the inspector and the LSA audit report agree.
 *
 * This page's problems come from this page's own reviews, which are up to date
 * the moment a save ends. Those on other pages are a request of their own. Both
 * are read again after an answer and each time the list opens, for what another
 * window has answered.
 */

import type {
  ConfirmedProblem,
  ElementToInclude,
  MeasuredColors,
  OccurrenceFacts,
  OccurrenceId,
  PageEvidence,
  ReviewChange,
  ReviewState,
} from "../api/types";
import { pagePath } from "./pagePath";

/** A flagged element, as the occurrences that a review of it is saved for. */
export type ReviewElement = { key: string; a11yIds: number[]; imageIds: number[] };

/** What a person said about an occurrence, as stored. The ID comes with an
 *  answer: notes alone do not need one. */
export type StoredReview = ReviewState & { id?: number };

/** One occurrence on an element, and its own review. */
export type ReviewedOccurrence = { occurrence: ReviewElement; review: StoredReview | null };

/** An occurrence on this page, and what the scan recorded about it. */
export type PageOccurrence = OccurrenceFacts & {
  occurrence: ReviewElement;
  /** The same for two results on one element: those with the same page state,
   *  locator and code, as ``_element`` in ``src/audit/repeat_groups.py`` has it.
   *  Each form and each image file is on its own. */
  same: string;
};

/** A confirmed problem: what others can be a repeat of. */
export type Problem = {
  /** The first review on its element, which stands for it here. */
  id: number;
  /** Every review on its element: what a repeat of it names. The server gives
   *  grey words to the grey one of two, and yellow words to the yellow one. */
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
  /** How many elements in the report repeat it, as the LSA audit report counts them.
   *  Null while that is not known, because the server's list does not have it. */
  repeats: number | null;
  /** Its number among this page's flagged elements, from 1, when it is one of them. */
  place: number | null;
  /** The page it is on, when that is another page (``pagePath``). */
  page: string | null;
};

/** Which problems on other pages are here to choose from: all of them, the
 *  likeliest of very many (``ConfirmedProblems``), or none, as they are
 *  still loading or could not be loaded. */
export type Elsewhere = "all" | "some" | "loading" | "failed";

/** The longest title (``MAX_TITLE_LENGTH`` in ``src/audit/element_words.py``). */
export const MAX_TITLE = 60;
/** The most that one "yes" can include (``src/audit/occurrence_reviews.py``). */
const INCLUDED_AT_ONCE = 500;
/** The most problems that the list to choose from shows, as in one answer of the server
 *  (``MAX_CONFIRMED_PROBLEMS`` in ``src/audit/repeat_groups.py``). */
const LISTED_AT_ONCE = 500;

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
    const { issue_key, kind, colors, words, cant_tell } = one;
    found.set(occurrence.key, { occurrence, issue_key, kind, colors, words, cant_tell, same: same ?? occurrence.key });
  };
  for (const finding of evidence?.a11y_findings ?? []) {
    const code = (finding.html_snippet ?? "").split(/\s+/).filter(Boolean).join(" ");
    const where = [finding.revealed_state_key, finding.target_selector, code].map((part) => part ?? "").join("\n");
    add(finding, [finding.id], [], finding.pipeline === "forms" ? undefined : where);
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
    // They can differ: the ``axcess`` command can answer one of them alone.
    repeat_of: reviews.find((review) => review.repeat_of !== null)?.repeat_of ?? null,
    notes: reviews.find((review) => review.notes)?.notes ?? "",
  };
}

const oldestFirst = (a: Problem, b: Problem) => a.id - b.id;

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
  elsewhere,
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
  /** Which of those on other pages are among them. */
  elsewhere: Elsewhere;
  /** Where the report's scan started: the site is left out of the addresses. */
  seedUrl: string;
  /** Titles being typed, by the ID of their problem. */
  drafts: Record<number, { text: string } | undefined>;
}): Problem[] {
  const places = new Map<string, number>();
  elements.forEach((element, index) => {
    for (const { key } of occurrencesOf(element)) places.set(key, index + 1);
  });
  // An element once, whatever results it has, as the server counts them.
  const repeatsHere = new Map<number, Set<string>>();
  const onElement = new Map<string, { place: number | null; on: [PageOccurrence, StoredReview, number][] }>();
  for (const one of occurrences) {
    const review = reviewOf(one.occurrence.key);
    if (review?.decision === "repeat" && review.repeat_of !== null) {
      repeatsHere.set(review.repeat_of, (repeatsHere.get(review.repeat_of) ?? new Set<string>()).add(one.same));
    }
    if (review?.decision !== "report" || review.id === undefined) continue;
    const place = places.get(one.occurrence.key) ?? null;
    const element = place === null ? one.same : `element ${place}`;
    const same = onElement.get(element) ?? { place, on: [] };
    same.on.push([one, review, review.id]);
    onElement.set(element, same);
  }
  const listed = new Map(reported.flatMap((one) => one.review_ids.map((id) => [id, one] as const)));
  const repeatsOf = (ids: number[]) => {
    // It can have repeats on other pages. "Its only repeat" was said of one of many
    // (2026-12-24). In a full list, one that is missing was confirmed here just now.
    if (elsewhere !== "all" && !ids.every((id) => listed.has(id))) return null;
    const here = new Set(ids.flatMap((id) => [...(repeatsHere.get(id) ?? [])]));
    const stored = new Set(ids.flatMap((id) => listed.get(id) ?? []));
    const pages = [...stored].flatMap(({ repeats }) => Object.entries(repeats));
    return pages.reduce((total, [page, count]) => total + (Number(page) === pageId ? 0 : count), here.size);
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
  return [...here.sort(oldestFirst), ...others.sort(oldestFirst)];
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
 * page, which of them it is, oldest first, whatever the order here (SC 2.4.6
 * Headings and Labels, Level AA).
 */
export function problemNames(problems: Problem[]): Map<number, string> {
  const alike = new Map<string, Problem[]>();
  for (const problem of [...problems].sort(oldestFirst)) {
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

/** As many of these problems as the list shows, in the same order: the latest, and the one chosen. */
export function listedAtOnce(problems: Problem[], chosen: Problem | null): Problem[] {
  const latest = new Set([...problems].sort((a, b) => b.id - a.id).slice(0, LISTED_AT_ONCE));
  return problems.filter((problem) => latest.has(problem) || problem.id === chosen?.id);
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

/** Whether a save changed the answer, and not only the notes with it. */
export function answerChanged({ before, after }: ReviewChange): boolean {
  return before.decision !== after.decision || before.repeat_of !== after.repeat_of;
}

/** The occurrences on an element, as a save names them. */
export function occurrenceIds({
  a11yIds,
  imageIds,
}: Pick<ReviewElement, "a11yIds" | "imageIds">): ElementToInclude {
  return { a11y_finding_ids: a11yIds, page_image_ids: imageIds };
}
