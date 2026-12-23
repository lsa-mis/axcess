import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type RefObject,
} from "react";
import { ApiError, api } from "../api/client";
import type { OccurrenceReview, OccurrenceReviewRequest, ReviewDecision } from "../api/types";
import { useHeldInPlace } from "../hooks/useHeldInPlace";
import { MAX_NOTES } from "../lib/suggestedNotes";
import { REVIEW_ANSWER_HELP, REVIEW_ANSWER_LABEL, REVIEW_SAVED_AS, reviewCountText } from "../lib/terms";
import { cn } from "../lib/cn";
import { Check, Flag, FlagOff, Repeat2, type LucideIcon } from "lucide-react";
import { Button, StatusMessage } from "./ui";

/** A flagged element, as the occurrences that a review of it is saved for. */
export type ReviewElement = { key: string; a11yIds: number[]; imageIds: number[] };

/** Issue notes as typed, until they are stored. ``failure``: why the last try did not store them. */
export type NotesDraft = { text: string; failure?: string };

/** What a person said about an occurrence, as stored. */
export type StoredReview = Pick<OccurrenceReview, "decision" | "notes">;

/** One occurrence on an element, and its own review. */
export type ReviewedOccurrence = { occurrence: ReviewElement; review: StoredReview | null };

/** What one press changed, so that it can be put back exactly. */
type Undo = {
  element: ReviewElement;
  before: ReviewedOccurrence[];
  /** Put the notes back too: the press changed them, and the reader did not. */
  notes: boolean;
  /** The reader had emptied the notes, so no suggestion fills them again. */
  emptied: boolean;
};

/** What the last press did, said while the reader is on the element ``at``. */
type Outcome = {
  at: string;
  text: string;
  error?: boolean;
  /** It changed an answer, so the counts are said too. */
  counted?: boolean;
  undo?: Undo;
};

const ANSWERS: ReviewDecision[] = ["report", "repeat", "not_a_problem"];
/** Each answer's icon until it is pressed. The repeat's is two arrows, not two
 *  squares, which is Copy on the same page. */
const ANSWER_ICON: Record<ReviewDecision, LucideIcon> = {
  report: Flag,
  repeat: Repeat2,
  not_a_problem: FlagOff,
};
const NO_ELEMENT: ReviewElement = { key: "|", a11yIds: [], imageIds: [] };
/** How long the pressed answer shows filled in before the next element opens. */
const ANSWER_SHOWS_MS = 600;
/** How soon after that a press is still ignored: the end of a double press. */
const DOUBLE_PRESS_MS = 250;
/** A save, and the next element, take a moment. A slower one says that it is running. */
const SLOW_MS = 600;
/** How long after the last key what was typed in the notes is saved. */
const TYPING_PAUSE_MS = 1000;

/**
 * A person's review of the element the page inspector has circled: one
 * question, "Is this a real problem?", three answers, and the issue notes that
 * go in the Excel files. It fills the inspector's "Manual review" drawer, in
 * Page view and in HTML view.
 *
 * Why it looks like this. The developer asked for it to be simple (2026-12-23):
 * the version before was "chaotic" and "not clear for any user". It opened
 * with a status instead of a question, had five hints on screen at once, and
 * its text box cut off its own text. So now there is one question, its answers
 * in the words of an answer, and one line of help on each side; everything
 * else shows when it is needed. The rule behind it is W3C COGA's, "Making
 * Content Usable" (https://www.w3.org/TR/coga-usable/), paraphrased: make it
 * clear what to do, and leave out what does not help do it. Before that each
 * element took a choice, "Save review" and Next: first in a dialog, and from
 * 2026-12-15 in this drawer. Two places for the form were rejected because
 * they pushed the saved page away: one made it 22rem narrower, the other moved
 * it off a laptop's screen. The drawer is over the saved page, so it keeps its
 * height from one element to the next, and the page stays where it is.
 *
 * "No, not a problem" does the job of a status a person can set from the
 * lists of results, "Not a problem" (routes/A11y.tsx, A11yByRule.tsx,
 * GroupedFindings.tsx, FindingDetail.tsx): two controls for one fact, which
 * AGENTS.md says to avoid ("One control, one job"). The developer was told so
 * (2026-12-23), and their rule is that nothing marked "not a problem" goes in
 * a report. So the fact is one, with two places to say it, and the two cannot
 * disagree: this answer sets that status, and that status sets this answer
 * (``src/audit/occurrence_reviews.py``). It is asked here because here is
 * where a person looks at the element; the lists are for many at once.
 * Rejected: an answer that leaves the status alone, which would keep a false
 * alarm out of the Excel files and an open problem everywhere else.
 *
 * One press answers, saves, and opens the next element (the developer's
 * choice, 2026-12-23, over choosing and then saving). It has to be safe:
 * - A line above the answers says that a press moves on, before anyone presses
 *   one, and it stays there (the developer's request, 2026-12-23, so that it
 *   is obvious). It was under the answers in grey, where it was missed, and
 *   what the last press did took its place. SC 3.2.2 On Input (Level A) and
 *   its technique G13 ask the same of a form control, paraphrased: say what
 *   will change before the person uses it. Rejected: on the question's own
 *   line, which kept the answers level with the notes box but read as part of
 *   the question; and in each answer's name, the same words three times.
 * - The pressed answer fills in with a check mark and stays so for a moment
 *   before the next element opens, so the reader sees that it took (the
 *   developer's request). A shape as well as a colour, so it is never colour
 *   alone (SC 1.4.1 Use of Color, Level A). It is how the answer looks when
 *   they come back, too.
 * - "Undo answer" goes back and puts back the answer before it (SC 3.3.4 Error
 *   Prevention (Legal, Financial, Data), Level AA, paraphrased: a change to a
 *   person's stored data can be reversed, checked or confirmed). It takes back
 *   the notes Axcess suggested too, but nothing the reader wrote. It is there
 *   until the next press or step. After that, an answer can be changed by
 *   pressing another one, or taken away with "Clear answer". Only one of the
 *   two shows for one element.
 * - A second press in the moment before the next element opens does nothing,
 *   and neither does Enter held down: nobody has seen the next element yet.
 *
 * "The next element" is the one Next goes to: after the last one in a page
 * state, the first in the next page state (``waiting`` while its copy opens).
 * One way to go through a page, not two that end in different places (SC 3.2.4
 * Consistent Identification, Level AA).
 *
 * It has to be easy to repeat. Focus stays on the answer, so a keyboard user
 * reviews a page with Enter (SC 2.4.3 Focus Order, Level A), and the answers
 * stay under the pointer, though some elements have more above them than
 * others (``useHeldInPlace``).
 *
 * How many are checked and how many are left stand beside the question, for
 * the whole page, as Next counts it: "3 checked, 16 to check" (the developer's
 * request, 2026-12-22). They show people where they are in a task, which W3C
 * COGA asks for (paraphrased). Not on the drawer's button, where they would be
 * in view while it is closed: the five buttons just fit on one line in a
 * 1366px window (Tabs), and counts on one would send the last to a second
 * line.
 *
 * They are bold words with nothing around them, so that nobody takes them for
 * something to press (the developer's request, 2026-12-23). COGA's pattern
 * 4.2.5, "Clearly Identify Controls and Their Use", asks for this: "Ensuring
 * items that are not clickable do not look like links or controls". In this
 * app an outline or a fill says field or button (VARIANT_CLASSES, ui.tsx), and
 * the count just above, "Flagged element 3 of 19", is plain words too
 * (FlaggedStepper). Until then they were two pills: "3 checked" on a blue
 * tint, and "16 to check" in a dashed line with an empty circle. Those had the
 * outline, the ink and the leading icon of the answers right under them, so
 * they looked like two filters, and the circle like a radio button. The
 * developer had chosen the pills because a grey chip was easy to miss, so the
 * words are bold and in the question's own ink (17.7:1 in the light theme,
 * 13.9:1 in the dark), not the stepper's grey. Rejected: the tint without the
 * outline (NN/g, "Beyond Blue Links: Making Clickable Elements Recognizable",
 * https://www.nngroup.com/articles/clickable-elements/, paraphrased: a
 * background colour is enough to make a heading look like a button), and blue
 * words, which are links here. Once every element is checked, a check mark
 * comes before "All 19 checked", so a finished page shows by shape as well as
 * by words, as in the list of pages (CheckedChip).
 *
 * The chosen answer is ``aria-current``, not a changed name: a screen reader
 * reads a focused button's new name out, which would talk over the status
 * message ("Saved element 3 as a repeat. 3 checked, 8 to check."; SC 4.1.3
 * Status Messages, Level AA). The counts in it are for a screen reader only: a
 * sighted reader sees them change beside the question. Not yet checked with a
 * screen reader. What each answer means for the Excel files is its hint
 * (``title``), which follows the app's Hints setting.
 *
 * Issue notes are a plain text box with a label, as tall as its text, so
 * nothing in it is cut off (SC 1.4.12 and SC 1.4.10 at any text size). The
 * label says "for the report", the developer's words (2026-12-23), where it
 * said "for the Excel file": the notes still go in both Excel files. They
 * save by themselves: a moment after the last key, and when the reader leaves
 * the box. That never touches the answer, and what is typed while a save is on
 * its way is the newer text, so it stays and is saved next. The developer
 * asked for no "Save notes" and "Close without saving" buttons (2026-12-23),
 * and in their own reports 29 of 30 confirmed problems kept the suggested
 * notes as they were, so buttons served few. Only when a save fails does a
 * button show, "Save notes again", beside the reason: a person cannot be left
 * to guess how to keep what they wrote (SC 3.3.3 Error Suggestion, Level AA).
 * Leaving the page then asks first (UnsavedReviewsGuard). A suggestion is not
 * stored until its problem is confirmed: for the other two answers, Axcess's
 * words would pass for a person's. What the box has to say about private
 * details is said when it happens ("an email address … was taken out"), and
 * how much room is left when there is little, instead of both all the time.
 *
 * "Mark all N left as repeats" gives every element with no answer yet, in the
 * page state on screen, "Yes, but a repeat" in one press, as the developer
 * chose. Once the first element is confirmed, the rest are often the same
 * shared header, menu or footer. On a page with several page states it says
 * "in this page state", since the counts beside the question are the page's.
 * It shows only once an element of this issue has been confirmed, anywhere in
 * the report: a repeat is a repeat of one already confirmed, and marking
 * everything first would leave the issue out of the Excel files. It is a
 * different job from the "repeat" answer, which is about one element, and it
 * hides when that one is the only one left. Until 2026-12-23 a line said how to
 * get it before it was there, because the developer had not found it
 * (2026-11-30); it now appears right under the answers, where they are looking,
 * and the line was one hint too many. Only the last thing done can be undone,
 * so an undo never takes back an answer given after it.
 */
export default function ElementReview({
  scanId,
  pageId,
  elements,
  index,
  onGo,
  waiting,
  more,
  suggestedNotes,
  counts,
  bulk,
  saved,
  occurrences,
  draft,
  onDraftChange,
  onSaved,
  roomAbove,
}: {
  scanId: number;
  pageId: number;
  /** The elements that Previous and Next step through, in all the page's page
   *  states, in order. */
  elements: ReviewElement[];
  /** Which one the reader is on, from 0. */
  index: number;
  /** Show another element, as the toolbar's buttons do. */
  onGo: (index: number) => void;
  /** The element is in a page state whose copy is still opening. */
  waiting: boolean;
  /** Other page states may hold elements not counted yet. */
  more: boolean;
  /** Issue notes built from the scan (``suggestIssueNotes``); "" when none. */
  suggestedNotes: string;
  /** How many of ``elements`` have an answer, and how many there are. */
  counts: { checked: number; total: number };
  /**
   * "Mark all … as repeats" for the page state on screen, run by the
   * inspector, which knows every element in it. ``markCount`` is how many
   * have no answer yet (0 hides it, as does no element of the issue being
   * confirmed yet); ``undoCount`` how many the last press changed;
   * ``oneOfSeveral`` whether other page states hold elements too.
   */
  bulk?: {
    oneOfSeveral: boolean;
    markCount: number;
    undoCount: number;
    busy: boolean;
    message: { text: string; error?: boolean } | null;
    onMark: () => Promise<void>;
    onUndo: () => Promise<void>;
  };
  /** The review as stored, or null when no one has saved one. */
  saved: StoredReview | null;
  /** The same, for each occurrence on the element. They can differ: a list can
   *  set the status of one of them. */
  occurrences: ReviewedOccurrence[];
  /** This element's notes as typed, until they are stored, kept by the
   *  inspector while the page is open. */
  draft: NotesDraft | undefined;
  onDraftChange: (
    key: string,
    draft: NotesDraft | undefined | ((was: NotesDraft | undefined) => NotesDraft | undefined),
  ) => void;
  /** What was stored for the element: an answer, notes, or both. */
  onSaved: (element: ReviewElement, stored: Partial<StoredReview>) => void;
  /** An empty element at the top of the page (``useHeldInPlace``). */
  roomAbove: RefObject<HTMLElement | null>;
}) {
  const idBase = useId();
  const questionId = `${idBase}-question`;
  const howId = `${idBase}-how`;
  const notesId = `${idBase}-notes`;
  const notesHintId = `${idBase}-notes-hint`;
  const bulkHintId = `${idBase}-bulk-hint`;
  const root = useRef<HTMLDivElement>(null);
  const firstAnswer = useRef<HTMLButtonElement>(null);

  const element = elements[index] ?? NO_ELEMENT;
  const decision = saved?.decision ?? null;
  const storedNotes = saved?.notes ?? "";
  // A person who confirmed a problem with an empty box meant it to be empty,
  // so no suggestion fills it again.
  const suggestion = !storedNotes && decision !== "report" ? suggestedNotes : "";
  const suggesting = draft === undefined && suggestion !== "";
  const notes = draft?.text ?? (storedNotes || suggestion);
  // The answer just pressed, filled in at once; ``saved`` follows in a moment.
  const [pressed, setPressed] = useState<ReviewDecision | null>(null);
  const answer = pressed ?? decision;

  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [notesSaved, setNotesSaved] = useState<{ at: string; text: string } | null>(null);
  const onScreen = useRef(element.key);
  useEffect(() => {
    onScreen.current = element.key;
    // What was said goes when the reader steps away from where it was said.
    setOutcome((last) => (last && last.at !== element.key ? null : last));
    setNotesSaved(null);
  }, [element.key]);

  // One answer at a time, and none right after another (see the comment above).
  const saving = useRef(false);
  const quietUntil = useRef(0);
  const ready = () => !saving.current && !waiting && !bulk?.busy && Date.now() >= quietUntil.current;
  const settle = () => {
    quietUntil.current = Date.now() + DOUBLE_PRESS_MS;
  };
  // The next page state takes a moment to open. The answers wait for it, and
  // the line above them says so when that is long.
  const waited = useRef(waiting);
  const [opening, setOpening] = useState(false);
  useEffect(() => {
    if (waited.current && !waiting) settle();
    waited.current = waiting;
    if (!waiting) return;
    const timer = window.setTimeout(() => setOpening(true), SLOW_MS);
    return () => {
      window.clearTimeout(timer);
      setOpening(false);
    };
  }, [waiting]);

  // The pressed answer stays where it was on screen (see above).
  const holdInPlace = useHeldInPlace(roomAbove, waiting);

  // Saves go one after another, so older notes never land on newer ones.
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  // How many are on their way: what is stored is about to change.
  const pending = useRef(0);
  const put = async (target: ReviewElement, change: Pick<OccurrenceReviewRequest, "decision" | "notes">) => {
    const sent = queue.current.then(() =>
      api.saveOccurrenceReview(scanId, pageId, {
        a11y_finding_ids: target.a11yIds,
        page_image_ids: target.imageIds,
        ...change,
      }),
    );
    queue.current = sent.catch(() => undefined);
    pending.current += 1;
    try {
      const review = await sent;
      onSaved(target, {
        ...(change.decision !== undefined && { decision: review.decision }),
        ...(change.notes !== null && { notes: review.notes }),
      });
      return review;
    } finally {
      pending.current -= 1;
    }
  };

  /** Run one press: say when its save is slow, and why when it fails. */
  async function run(failed: string, work: (save: typeof put) => Promise<void>) {
    if (!ready()) return;
    saving.current = true;
    const save: typeof put = async (...review) => {
      const slow = window.setTimeout(
        () => setOutcome((last) => ({ at: onScreen.current, text: "Saving…", undo: last?.undo })),
        SLOW_MS,
      );
      try {
        return await put(...review);
      } finally {
        window.clearTimeout(slow);
      }
    };
    try {
      await work(save);
      settle();
    } catch (error) {
      // What the last press can still take back is kept.
      setOutcome((last) => ({
        at: onScreen.current,
        text: `${failed} ${failureMessage(error)} Try again.`,
        error: true,
        undo: last?.undo,
      }));
    } finally {
      saving.current = false;
    }
  }

  // What the last render had, for a save or a timer that ends after it.
  const latest = useRef({ elements, onGo, element, draft, storedNotes });
  useLayoutEffect(() => {
    latest.current = { elements, onGo, element, draft, storedNotes };
  });
  const placeOf = (one: ReviewElement) => latest.current.elements.findIndex(({ key }) => key === one.key);
  const go = (one: ReviewElement) => {
    const place = placeOf(one);
    if (place >= 0) latest.current.onGo(place);
  };

  const many = elements.length > 1;

  const decide = (value: ReviewDecision, button: HTMLElement) =>
    run("Axcess could not save your answer.", async (save) => {
      const text = value !== "report" && suggesting ? null : notes;
      const typedBefore = typed.current;
      const since = Date.now();
      // From the press on: the counts can take a second line.
      holdInPlace(button);
      setPressed(value);
      try {
        const review = await save(element, { decision: value, notes: text });
        // Not what the reader typed meanwhile, which is still to be saved.
        onDraftChange(element.key, (was) => (was?.text === draft?.text ? undefined : was));
        setOutcome({
          at: element.key,
          text: `Saved ${many ? `element ${index + 1} ` : ""}as ${REVIEW_SAVED_AS[value]}.${takenOut(text, review)}`,
          counted: true,
          undo: {
            element,
            before: occurrences,
            notes: draft === undefined && text !== null && typed.current === typedBefore,
            emptied: draft?.text.trim() === "",
          },
        });
        const following = latest.current.elements[placeOf(element) + 1];
        if (!following) return;
        await new Promise((done) => window.setTimeout(done, ANSWER_SHOWS_MS - (Date.now() - since)));
        // Not when the reader stepped somewhere else, or wrote more, in the meantime.
        if (onScreen.current !== element.key || latest.current.draft) return;
        holdInPlace(button);
        setOutcome((last) => last && { ...last, at: following.key });
        go(following);
      } finally {
        setPressed(null);
      }
    });

  const undoAnswer = () => {
    const undo = outcome?.undo;
    if (!undo) return;
    return run("Axcess could not undo your answer.", async (save) => {
      for (const { occurrence, review } of undo.before) {
        await save(occurrence, {
          decision: review?.decision ?? null,
          notes: undo.notes ? (review?.notes ?? "") : null,
        });
      }
      if (undo.emptied) onDraftChange(undo.element.key, (was) => was ?? { text: "" });
      setOutcome({ at: undo.element.key, text: "Answer undone.", counted: true });
      go(undo.element);
      firstAnswer.current?.focus();
    });
  };

  const clearAnswer = () =>
    run("Axcess could not clear your answer.", async (save) => {
      const undo: Undo = { element, before: occurrences, notes: false, emptied: false };
      await save(element, { decision: null, notes: null });
      setOutcome({ at: element.key, text: "Answer cleared.", counted: true, undo });
      firstAnswer.current?.focus();
    });

  // Notes save by themselves (see the comment above): what is typed waits
  // here for a pause, or for the reader to leave its element.
  const typing = useRef<{ timer: number; save: (leaving: boolean) => void }>(undefined);
  useEffect(() => () => typing.current?.save(true), [element.key]);
  // Counts the changes, so an answer on its way can tell that there was one.
  const typed = useRef(0);
  const saveNotes = async (one: ReviewElement, text: string, leaving: boolean) => {
    window.clearTimeout(typing.current?.timer);
    typing.current = undefined;
    const { key } = one;
    // Once the reader has left, the box shows what is stored. One they emptied
    // stays empty.
    const finish = () =>
      onDraftChange(key, (was) => {
        if (was?.text !== text) return was; // They typed on.
        if (!leaving) return { text };
        return text.trim() ? undefined : { text: "" };
      });
    const now = latest.current;
    if (now.element.key === key && text.trim() === now.storedNotes && !pending.current) return finish();
    try {
      const review = await put(one, { notes: text });
      // An answer pressed right after says it for both.
      if (!saving.current) setNotesSaved({ at: key, text: `Saved.${leaving ? takenOut(text, review) : ""}` });
      finish();
    } catch (error) {
      onDraftChange(key, (was) => was && { ...was, failure: failureMessage(error) });
    }
  };
  const leaveNotes = () => {
    if (draft) void saveNotes(element, draft.text, true);
  };
  const type = (text: string) => {
    // Back to what was there is not a change, unless that is about to change.
    const changed = text !== (storedNotes || suggestion) || pending.current > 0;
    onDraftChange(element.key, changed ? { text } : undefined);
    setNotesSaved(null);
    // These words are the reader's, so an undo leaves them.
    typed.current += 1;
    setOutcome((last) =>
      last?.undo?.element.key === element.key ? { ...last, undo: { ...last.undo, notes: false } } : last,
    );
    window.clearTimeout(typing.current?.timer);
    typing.current = changed
      ? {
          timer: window.setTimeout(() => typing.current?.save(false), TYPING_PAUSE_MS),
          save: (leaving) => void saveNotes(element, text, leaving),
        }
      : undefined;
  };

  // The bulk action goes when nothing is left for it, so focus moves to its undo.
  const undoButton = useRef<HTMLButtonElement>(null);
  const markButton = useRef<HTMLButtonElement>(null);
  const [focusAfterBulk, setFocusAfterBulk] = useState<"mark" | "undo" | null>(null);
  useEffect(() => {
    if (!focusAfterBulk || bulk?.busy) return;
    const target = focusAfterBulk === "undo" ? undoButton.current : markButton.current;
    if (target) target.focus();
    else if (!root.current?.contains(document.activeElement)) firstAnswer.current?.focus();
    setFocusAfterBulk(null);
  }, [focusAfterBulk, bulk?.busy, bulk?.undoCount, bulk?.markCount]);
  const runBulk = async (action: () => Promise<void>, then: "mark" | "undo") => {
    if (!ready()) return;
    setOutcome(null);
    await queue.current;
    await action();
    settle();
    setFocusAfterBulk(then);
  };

  const status: { text: string; error?: boolean; counted?: boolean } = outcome ??
    (bulk?.message ? { ...bulk.message, counted: true } : { text: "" });
  const countsText = reviewCountText(counts.checked, counts.total);
  const how = opening
    ? "Opening the next element…"
    : elements[index + 1]
      ? "Choose an answer to save it and move to the next element."
      : many && !more
        ? "Choose an answer to save it. This is the last element."
        : "Choose an answer to save it.";
  // With only the element on screen left, "Yes, but a repeat" is the same thing.
  const canMarkRest = bulk && bulk.undoCount === 0 && bulk.markCount > (decision === null ? 1 : 0);
  const left = MAX_NOTES - notes.length;
  const notesFailed = draft?.failure && `Axcess could not save your notes. ${draft.failure}`;
  const notesSaid = notesSaved?.at === element.key ? notesSaved.text : null;

  return (
    <div ref={root} className="min-w-0 text-sm text-fg [container-type:inline-size]">
      {/* The question, then the notes: side by side where there is room for
          both (the section's own width, not the window's, which does not say
          how much of it the sidebar takes), so the saved page stays high on
          the screen. */}
      <div className="grid gap-x-8 gap-y-5 [@container(min-width:52rem)]:grid-cols-[auto_minmax(0,1fr)]">
        <div className="min-w-0">
          <div role="group" aria-labelledby={questionId} aria-describedby={howId}>
            <div className="flex flex-wrap items-center justify-between gap-x-4">
              <p id={questionId} className={HEADING}>
                Is this a real problem?
              </p>
              {/* Not a control, and it must not look like one (see above). */}
              <span className="inline-flex items-center gap-1.5 font-semibold">
                {counts.checked === counts.total && (
                  <Check className="h-4 w-4 shrink-0" strokeWidth={2.5} aria-hidden />
                )}
                {countsText}
              </span>
            </div>
            <p id={howId}>{how}</p>
            <div className="mt-2 flex flex-wrap gap-2">
              {ANSWERS.map((value) => {
                const chosen = answer === value;
                const Icon = chosen ? Check : ANSWER_ICON[value];
                return (
                  <Button
                    key={value}
                    {...ONE_PRESS}
                    ref={value === "report" ? firstAnswer : undefined}
                    variant={chosen ? "primary" : "secondary"}
                    aria-current={chosen ? "true" : undefined}
                    // aria-disabled, not disabled: a disabled button drops focus.
                    aria-disabled={opening || undefined}
                    title={REVIEW_ANSWER_HELP[value]}
                    // No fade: the label changes colour at once, so while the
                    // fill faded in under it nobody could read it.
                    className={cn("transition-none", !chosen && "border-fg-subtle")}
                    onClick={(event) => void decide(value, event.currentTarget)}
                  >
                    <Icon className="h-4 w-4 shrink-0" aria-hidden />
                    {REVIEW_ANSWER_LABEL[value]}
                  </Button>
                );
              })}
            </div>
          </div>
          {/* One line: what the last press did, with its undo. It keeps its
              height when empty, so nothing below it moves. The negative
              margins let each 44px target (SC 2.5.5 Target Size (Enhanced),
              Level AAA) use the space around the line, and the gap between
              lines keeps two of them apart when they wrap. As wide as the
              answers and no wider (no width of its own), so a long line does
              not push the notes beside it. */}
          <div className="mt-2 flex min-h-[1.75rem] w-0 min-w-full flex-wrap items-center gap-x-[9px] gap-y-4">
            <StatusMessage
              className={cn("has-[>:empty]:sr-only", status.error ? "font-semibold text-sev-critical" : "text-fg")}
            >
              {status.text}
              {status.counted && !status.error && countsText && (
                <span className="sr-only"> {countsText}.</span>
              )}
            </StatusMessage>
            {outcome?.undo ? (
              <Button {...ONE_PRESS} variant="ghost" className={TEXT_BUTTON} onClick={() => void undoAnswer()}>
                Undo answer
              </Button>
            ) : bulk && bulk.undoCount > 0 ? (
              <Button
                {...ONE_PRESS}
                ref={undoButton}
                variant="ghost"
                className={TEXT_BUTTON}
                aria-disabled={bulk.busy || undefined}
                onClick={() => void runBulk(bulk.onUndo, "mark")}
              >
                Undo {bulk.undoCount} {bulk.undoCount === 1 ? "repeat" : "repeats"}
              </Button>
            ) : (
              decision && (
                <Button
                  {...ONE_PRESS}
                  variant="ghost"
                  className={TEXT_BUTTON}
                  onClick={() => void clearAnswer()}
                >
                  Clear answer
                </Button>
              )
            )}
            {bulk && canMarkRest && (
              <Button
                {...ONE_PRESS}
                ref={markButton}
                variant="ghost"
                className={TEXT_BUTTON}
                aria-describedby={bulkHintId}
                aria-disabled={bulk.busy || undefined}
                onClick={() => void runBulk(bulk.onMark, "undo")}
              >
                {bulk.markCount === 1 ? "Mark the last one left" : `Mark all ${bulk.markCount} left`}
                {bulk.oneOfSeveral && " in this page state"}
                {bulk.markCount === 1 ? " as a repeat" : " as repeats"}
              </Button>
            )}
            <span id={bulkHintId} hidden>
              Every flagged element in this page state with no answer yet becomes a repeat. Elements
              already answered are not changed.
            </span>
          </div>
        </div>

        <div className="min-w-0 border-border [@container(min-width:52rem)]:border-l [@container(min-width:52rem)]:pl-8">
          <label htmlFor={notesId} className={HEADING}>
            Issue notes for the report
          </label>
          {/* As tall as its text (``field-sizing``), with room for five lines,
              the usual length, so the section keeps its height. A browser
              that cannot do that shows five lines, and the reader can drag
              the box taller. */}
          <textarea
            id={notesId}
            value={notes}
            maxLength={MAX_NOTES}
            rows={5}
            readOnly={waiting}
            aria-describedby={notesHintId}
            onChange={(event) => type(event.target.value)}
            onBlur={leaveNotes}
            className="field mt-2 block min-h-[7.6875rem] max-w-[36rem] resize-y border-fg-subtle [field-sizing:content] supports-[field-sizing:content]:resize-none"
          />
          {/* Each hint fits on one line in the narrowest column beside the
              question, so the section keeps its height and the saved page
              below stays where it is. A longer first one ("Change it if you
              need to. It saves by itself.") took two lines at 1280px, and the
              page jumped with every answer. That it saves by itself is said
              once a person types, when there is something to save. */}
          <p id={notesHintId} className={cn("mt-1.5", notesFailed ? "font-semibold text-sev-critical" : "text-fg-muted")}>
            {notesFailed ||
              notesSaid ||
              (suggesting ? "Axcess wrote this. You can change it." : "You can change this. It saves by itself.")}
            {left <= 200 && ` ${left.toLocaleString()} characters left.`}
          </p>
          {notesFailed && (
            <Button type="button" className="mt-2" onClick={leaveNotes}>
              Save notes again
            </Button>
          )}
          {/* Said once, when the reader leaves the box, not at every pause. */}
          <StatusMessage className="sr-only">
            {notesFailed || (notesSaid && draft === undefined ? `Notes: ${notesSaid}` : "")}
          </StatusMessage>
        </div>
      </div>
    </div>
  );
}

/** The two headings share one line, though one has a button beside it. */
const HEADING = "flex min-h-[1.75rem] items-center text-base font-semibold";

/** Text that is a button: 44px tall, but it takes only its line's height, and
 *  its words start where the line starts, also when it goes to a new line, or
 *  takes two in a narrow window. */
const TEXT_BUTTON = "-my-2 -ml-[5px] px-1 text-left text-umich-blue underline underline-offset-2";

/** Every button here: holding Enter presses a button again and again, and one
 *  hold is one press. */
const ONE_PRESS = {
  type: "button",
  onKeyDown: (event: KeyboardEvent<HTMLButtonElement>) => {
    if (event.key === "Enter" && event.repeat) event.preventDefault();
  },
} as const;

function failureMessage(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : "The Axcess server did not respond. Check that it is still running.";
}

/** Said when the server took something out of the notes it was sent. */
function takenOut(sent: string | null, review: OccurrenceReview): string {
  return sent !== null && review.notes !== sent.trim()
    ? " An email address, phone number or sign-in token was taken out."
    : "";
}
