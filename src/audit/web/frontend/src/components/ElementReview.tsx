import { useEffect, useId, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { ApiError, api } from "../api/client";
import type {
  MovedRepeats,
  OccurrenceFacts,
  OccurrenceReviewRequest,
  ReviewChange,
  ReviewDecision,
  ReviewsSaved,
} from "../api/types";
import { useHeldInPlace } from "../hooks/useHeldInPlace";
import { counted } from "../lib/counted";
import { elementsNumbered, listed } from "../lib/listed";
import { ONE_PRESS } from "../lib/onePress";
import {
  answerChanged,
  likeness,
  occurrenceById,
  occurrenceIds,
  occurrencesOf,
  problemName,
  problemNames,
  problemOf,
  type Elsewhere,
  type Problem,
  type ReviewedOccurrence,
  type ReviewElement,
  type StoredReview,
} from "../lib/repeatGroups";
import { MAX_NOTES } from "../lib/suggestedNotes";
import { REVIEW_ANSWER_HELP, REVIEW_ANSWER_LABEL, REVIEW_SAVED_AS, reviewCountText } from "../lib/terms";
import { cn } from "../lib/cn";
import { Check, Flag, FlagOff } from "lucide-react";
import ProblemMenu from "./ProblemMenu";
import ProblemTitle from "./ProblemTitle";
import { Button, Checkbox, StatusMessage } from "./ui";

/** Issue notes or a title as typed, until stored. ``failure``: why the last try did not store them. */
export type Draft = { text: string; failure?: string };
export type DraftChange = Draft | undefined | ((was: Draft | undefined) => Draft | undefined);

/** A confirmed problem to show on the page. ``joining``: with what an answer
 *  would add to it. */
export type ShownProblem = { id: number; joining: boolean };

/** What one press changed, so that it can be put back. */
type Undo = {
  element: ReviewElement;
  /** Everything it changed, here and on other pages. */
  changed: ReviewChange[];
  /** Put the notes back too: the press changed them, and the reader did not. */
  notes: boolean;
  /** The reader had emptied the notes, so no suggestion fills them again. */
  emptied: boolean;
};

/** What a problem is called now, by the ID of one of its reviews. ``other``:
 *  when it is not known. ``itself``: for the element it is, which needs no
 *  number to tell it from another problem of that name. */
type Named = (id: number, other: string, itself?: boolean) => string;

/** What the last press did, said while the reader is on the element ``at``. */
type Outcome = {
  at: string;
  /** Made again for every showing, so that a new title shows in it at once. */
  text: (named: Named) => string;
  error?: boolean;
  /** It changed an answer, so the counts are said too. */
  counted?: boolean;
  /** The problem it was about: "Change title" beside it is for that one. */
  about?: number | null;
  undo?: Undo;
};

/** The others that a "yes" can include, and which ones they are. */
type Offer = { text: string; which: string };

/** The answer just given, while it shows filled in. */
type Pressed = {
  at: string;
  answer: ReviewDecision;
  /** For a repeat, of what. */
  of: Problem | null;
  offer: Offer | null;
};

/** The two answers that need nothing more. A repeat also says of what (ProblemMenu). */
const ANSWERS = [
  ["report", Flag],
  ["not_a_problem", FlagOff],
] as const;
const NO_ELEMENT: ReviewElement = { key: "|", a11yIds: [], imageIds: [] };
/** How long the pressed answer shows filled in before the next element opens. */
const ANSWER_SHOWS_MS = 600;
/** How soon after that a press is still ignored: the end of a double press. */
const DOUBLE_PRESS_MS = 250;
/** A save, and the next element, take a moment. A slower one says that it is running. */
const SLOW_MS = 600;
/** How long after the last key what was typed is saved. */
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
 * One press answers, saves, and opens the next element to check (the
 * developer's choice, 2026-12-23, over choosing and then saving). It has to be
 * safe:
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
 *   everything the press changed: the elements it included, the repeats that
 *   moved, also on other pages, and the notes Axcess suggested, but nothing
 *   the reader wrote, and no answer or status given since in another window.
 *   The server does it in one step (``undo_save`` in
 *   ``src/audit/occurrence_reviews.py``), so it sees those. It is there until
 *   the next press or step. After that, an answer can be changed by pressing
 *   another one, or taken away with "Clear answer". Only one of the two shows
 *   for one element.
 * - A second answer in the moment before the next element opens does nothing,
 *   and neither does Enter held down: nobody has seen the next element yet.
 *   "Undo answer", "Clear answer" and "Change title" are about the answer just
 *   given, so they work in that moment too, and then the reader stays. They
 *   were on screen and did nothing (2026-12-23).
 *
 * "The next element to check" is the next one with no answer, in the order
 * that Next goes: after the last one in a page state, the first in the next
 * page state (``waiting`` while its copy opens), and from the end back to one
 * that was passed over. Next goes to the very next element, checked or not.
 * Until 2026-12-23 an answer did too, but one answer can now settle a whole
 * group, and each of those would have been one more press to get past. The
 * line above the answers says which one it is, and when only a "no" would move
 * on, because a "yes" takes the rest. When none is left, the reader stays, and
 * the count beside the question says so. While other page states are still being
 * read (``counting``), one of them can have more, so an answer waits for them,
 * and the count does not say "All". Until 2026-12-23 it stayed there for good.
 * Nor does it say "All" when Axcess has no copy of a page state to show
 * (``uncounted``): Next passes over it, so a line above the answers says that its
 * elements are not counted (2026-12-24).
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
 * message ("Saved element 3 as not a problem. 3 checked, 8 to check."; SC 4.1.3
 * Status Messages, Level AA). Only the repeat's name says more, because of what
 * is part of the answer, and only once that message is gone: until then the
 * message says it. The counts in the message are for a screen reader only: a
 * sighted reader sees them change beside the question.
 * Not yet checked with a screen reader. What each answer means for the Excel
 * files is its hint (``title``), which follows the app's Hints setting.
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
 * A repeat says which confirmed problem it is the same as (the developer's
 * question, 2026-12-23): one issue type can hold several different problems,
 * and the LSA audit report counts the repeats of each. "Yes, but a repeat
 * of…" lists them (ProblemMenu has its reasons). It has a line of its own,
 * under the two answers that need nothing more, because its words grow with
 * the title of the problem, and in one line that would move the other two.
 *
 * "If yes, include 3 more with the same colors" is for what the first "yes"
 * often settles: the rest of the same menu, header or list. It is a tick box,
 * so one press still answers.
 * - It took the place of "Mark all N left as repeats", which gave every
 *   element with no answer the same answer, whatever it looked like, and so
 *   could not say of which problem. This names only elements of the same kind
 *   (``src/audit/repeat_groups.py``), in the page state on screen, and the
 *   saved page outlines them in yellow before anything is pressed. A person
 *   decides, on what they see.
 * - The line under it has their numbers, "Elements 4 to 9 and 12", the ones
 *   that Previous and Next count with: for a person who cannot see the
 *   outlines, and in HTML view, which has none. It leaves none out: in 9 of 10
 *   of 19,000 groups in real reports that takes at most 11 letters.
 * - Ticked to begin with, and then as the reader leaves it, because most of
 *   the time the rest is the same. It is said before it is done (above the
 *   answers, and to a screen reader with each new element), and "Undo answer"
 *   takes all of it back.
 * - Not ticked to begin with where a check could not tell. Text over a picture
 *   has no measured colors, so what makes two of those alike says little about
 *   whether both are a problem: a person looks at each, or ticks the box.
 * - Never for "No": that one is fine says nothing about the others. The words
 *   say "If yes".
 * - It shows only for an element with no answer yet, and when there is
 *   something to include. It keeps its room while it does not, so the answers
 *   stay where they are.
 *
 * "Change title" names a confirmed problem, right where the answer was said
 * (the developer's request, 2026-12-23). Until then the element's own words
 * stand in, so no title has to be written, and most need none. A new title
 * shows everywhere at once, also in the list and in what was said about it
 * (``Named``). ProblemTitle has the rest.
 *
 * The saved page's own outlines can be pressed too, and then this opens on
 * that element with focus on the question (``came``), so a screen reader and
 * a keyboard go on from there. routes/Inspector.tsx says why (``pressOutline``).
 *
 * The question and the answers have a column of one width, the notes the
 * rest: a column as wide as its words moved the notes with every title.
 */
export default function ElementReview({
  scanId,
  pageId,
  elements,
  index,
  onGo,
  waiting,
  counting,
  uncounted,
  suggestedNotes,
  counts,
  saved,
  occurrences,
  answered,
  facts,
  problems,
  elsewhere,
  onListOpen,
  like,
  inPageState,
  including,
  onIncludingChange,
  draft,
  onDraftChange,
  titleDrafts,
  onTitleDraftChange,
  onSaved,
  onAnswered,
  onShowProblem,
  came,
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
  /** Other page states are still being read, and can hold more elements. */
  counting: boolean;
  /** How many page states have elements that are not among ``elements``, because
   *  Axcess has no copy of them to show. */
  uncounted: number;
  /** Issue notes built from the scan (``suggestIssueNotes``); "" when none. */
  suggestedNotes: string;
  /** How many of ``elements`` have an answer, and how many there are. */
  counts: { checked: number; total: number };
  /** The review as stored, or null when no one has saved one. */
  saved: StoredReview | null;
  /** The same, for each occurrence on the element. They can differ: a list can
   *  set the status of one of them. */
  occurrences: ReviewedOccurrence[];
  /** Whether an element has an answer. */
  answered: (element: ReviewElement) => boolean;
  /** What the scan recorded about the element. */
  facts: OccurrenceFacts | undefined;
  /** Every confirmed problem of the issue type, the likeliest for this element first. */
  problems: Problem[];
  /** Which of those on other pages are among them. */
  elsewhere: Elsewhere;
  /** The list of them opens. */
  onListOpen: () => void;
  /** The elements a "yes" can include as repeats; none once there is an answer. */
  like: ReviewElement[];
  /** Other page states hold elements too, so ``like`` is said to be this one's. */
  inPageState: boolean;
  /** Include them. Kept by the inspector, which outlines them. */
  including: boolean;
  onIncludingChange: (including: boolean) => void;
  /** This element's notes as typed, until they are stored, kept by the
   *  inspector while the page is open. */
  draft: Draft | undefined;
  onDraftChange: (key: string, draft: DraftChange) => void;
  /** Titles as typed, by the ID of their problem. */
  titleDrafts: Record<number, Draft | undefined>;
  onTitleDraftChange: (problem: number, draft: DraftChange) => void;
  /** What a save or an undo did, to show it at once. ``titled``: it saved a title. */
  onSaved: (saved: ReviewsSaved, titled: boolean) => void;
  /** An answer was given or taken back: what else shows answers is out of date. */
  onAnswered: () => void;
  /** Ring this problem's elements, or null for the ones of the answer. */
  onShowProblem: (problem: ShownProblem | null) => void;
  /** How many times the reader came here by pressing an outline. */
  came: number;
  /** An empty element at the top of the page (``useHeldInPlace``). */
  roomAbove: RefObject<HTMLElement | null>;
}) {
  const idBase = useId();
  const questionId = `${idBase}-question`;
  const howId = `${idBase}-how`;
  const notesId = `${idBase}-notes`;
  const notesHintId = `${idBase}-notes-hint`;
  const asked = useRef<HTMLDivElement>(null);
  const question = useRef<HTMLParagraphElement>(null);
  const firstAnswer = useRef<HTMLButtonElement>(null);

  const element = elements[index] ?? NO_ELEMENT;
  const many = elements.length > 1 || counting;
  const decision = saved?.decision ?? null;
  const storedNotes = saved?.notes ?? "";
  // A person who confirmed a problem with an empty box meant it to be empty,
  // so no suggestion fills it again.
  const suggestion = !storedNotes && decision !== "report" ? suggestedNotes : "";
  const suggesting = draft === undefined && suggestion !== "";
  const notes = draft?.text ?? (storedNotes || suggestion);
  // The problem that the element is, or repeats.
  const problem = problemOf(saved, problems);
  // The answer just pressed, filled in at once; ``saved`` follows in a moment.
  const [pressing, setPressing] = useState<Pressed | null>(null);
  const pressed = pressing?.at === element.key ? pressing : null;
  const answer = pressed ? pressed.answer : decision;
  const repeats = pressed ? pressed.of : decision === "repeat" ? problem : null;
  const names = problemNames(problems);
  const named: Named = (id, other, itself = false) => {
    const found = problems.find(({ ids }) => ids.includes(id));
    return (found && (itself ? problemName(found) : names.get(found.id))) ?? other;
  };

  // Others that a "yes" includes. What it offered stays in place while the
  // pressed answer shows.
  const included = including ? like : [];
  const offering = (): Offer | null => {
    if (like.length === 0) return null;
    const alike = new Set(like.map(({ key }) => key));
    return {
      text: `If yes, include ${like.length.toLocaleString()} more ${likeness(facts, element.imageIds.length > 0)}${
        inPageState ? " in this page state" : ""
      }`,
      which: elementsNumbered(elements.flatMap(({ key }, place) => (alike.has(key) ? [place + 1] : []))),
    };
  };
  const offer = pressed ? pressed.offer : offering();

  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [notesSaved, setNotesSaved] = useState<{ at: string; text: string } | null>(null);
  // The problem whose title is being changed, by its ID.
  const [editing, setEditing] = useState<number | null>(null);
  // What a screen reader hears about the element just opened: whether it is
  // checked, and what a "yes" would include. With its number, so that two in a
  // row that are alike are both said. It goes once the answer is another one.
  const [opened, setOpened] = useState<{ answer: ReviewDecision | null; text: string } | null>(null);
  const onScreen = useRef(element.key);
  useEffect(() => {
    if (onScreen.current === element.key) return;
    onScreen.current = element.key;
    // What was said goes when the reader steps away from where it was said.
    setOutcome((last) => (last && last.at !== element.key ? null : last));
    setNotesSaved(null);
    setTitleSaid("");
    setEditing(null);
    const offered = offer ? ` ${offer.text}: ${offer.which}, ${including ? "ticked" : "not ticked"}.` : "";
    setOpened({
      answer: decision,
      text:
        decision === null
          ? `Element ${index + 1}, not checked yet.${offered}`
          : problem
            ? "" // Said by the line that shows it.
            : `Element ${index + 1}, checked: ${REVIEW_SAVED_AS[decision]}.`,
    });
    // Only for a new element: the rest is as it was when that one opened.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [element.key]);

  // One answer at a time, and none right after another (see the comment above).
  const saving = useRef(false);
  const quietUntil = useRef(0);
  // The next step on the way to the next element, until a moment after it opened.
  const moving = useRef<number>(undefined);
  const free = () => !saving.current && !waiting && Date.now() >= quietUntil.current;
  const ready = () => free() && moving.current === undefined;
  const settle = () => {
    quietUntil.current = Date.now() + DOUBLE_PRESS_MS;
  };
  const soon = (wait: number, then?: () => void) => {
    moving.current = window.setTimeout(() => {
      moving.current = undefined;
      then?.();
    }, wait);
  };
  const stay = () => {
    window.clearTimeout(moving.current);
    moving.current = undefined;
    setPressing(null);
    setLooking(false);
  };
  /** For a press that is about the answer just given: whether it counts. Then
   *  the reader stays with what it changes. */
  const here = () => {
    if (!free()) return false;
    stay();
    return true;
  };
  // The next page state takes a moment to open, and so does reading the others
  // to find one that has more to check. The answers wait for it, and the line
  // above them says so when that is long.
  const [looking, setLooking] = useState(false);
  const coming = waiting || looking;
  const [opening, setOpening] = useState(false);
  useEffect(() => {
    if (!coming) return;
    const timer = window.setTimeout(() => setOpening(true), SLOW_MS);
    return () => {
      window.clearTimeout(timer);
      setOpening(false);
    };
  }, [coming]);
  const waited = useRef(waiting);
  useEffect(() => {
    if (waited.current && !waiting) settle();
    waited.current = waiting;
  }, [waiting]);

  // The reader pressed an outline in the saved page: on to the question about
  // it, brought into view only when it, or an answer, is out of it.
  const cameBefore = useRef(came);
  useEffect(() => {
    if (cameBefore.current === came) return;
    cameBefore.current = came;
    settle();
    question.current?.focus({ preventScroll: true });
    asked.current?.scrollIntoView({ block: "nearest", behavior: "instant" });
  }, [came]);

  // The pressed answer stays where it was on screen (see above).
  const holdInPlace = useHeldInPlace(roomAbove, coming);

  // Saves go one after another, so older notes never land on newer ones.
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  // How many are on their way: what is stored is about to change.
  const pending = useRef(0);
  const inTurn = async <Saved extends ReviewsSaved>(save: () => Promise<Saved>, titled = false) => {
    const sent = queue.current.then(save);
    queue.current = sent.catch(() => undefined);
    pending.current += 1;
    try {
      const saved = await sent;
      onSaved(saved, titled);
      return saved;
    } finally {
      pending.current -= 1;
    }
  };
  const put = (review: OccurrenceReviewRequest, onPage = pageId) =>
    inTurn(() => api.saveOccurrenceReview(scanId, onPage, review), review.title !== undefined);

  /** Run one press: say when its save is slow, and why when it fails. */
  async function run(failed: string, work: () => Promise<void>) {
    if (!ready()) return;
    saving.current = true;
    const slow = window.setTimeout(
      () =>
        setOutcome((last) => ({
          ...last,
          at: onScreen.current,
          text: () => "Saving…",
          error: false,
          counted: false,
        })),
      SLOW_MS,
    );
    try {
      await work().finally(() => {
        window.clearTimeout(slow);
        // Also after a failure, which can have stored some of it.
        onAnswered();
      });
    } catch (error) {
      setPressing(null);
      // What the last press can still take back is kept.
      setOutcome((last) => ({
        ...last,
        at: onScreen.current,
        text: () => `${failed} ${failureMessage(error)} Try again.`,
        error: true,
        counted: false,
      }));
    } finally {
      saving.current = false;
    }
  }

  // What the last render had, for a save or a timer that ends after it.
  const latest = useRef({ elements, onGo, element, draft, storedNotes, answered, problems, came, counting });
  useLayoutEffect(() => {
    latest.current = { elements, onGo, element, draft, storedNotes, answered, problems, came, counting };
  });
  const placeOf = (one: ReviewElement) => latest.current.elements.findIndex(({ key }) => key === one.key);
  const go = (one: ReviewElement) => {
    const place = placeOf(one);
    if (place >= 0) latest.current.onGo(place);
  };
  /** The next element with no answer after this one, or else the first. */
  const nextToCheck = () => {
    const now = latest.current;
    const after = placeOf(element) + 1;
    return [...now.elements.slice(after), ...now.elements.slice(0, after)].find(
      (one) => one.key !== element.key && !now.answered(one),
    );
  };

  // The problem that the element is, if it is one.
  const own = occurrences.flatMap(({ review }) => (review?.decision === "report" ? (review.id ?? []) : []));
  /** What became of its repeats, when it is not a problem any more. */
  const itsRepeats = (moved: MovedRepeats[], withIt = false) => {
    const all = counted(moved.reduce((total, { elements: count }) => total + count, 0), "repeat");
    return (now: Named) => {
      if (moved.length === 0) return "";
      if (withIt) return ` Its ${all} went with it.`;
      const went = moved.map(({ repeat_of: to, elements: count }) =>
        to !== null ? `went to ${now(to, "another problem")}` : count === 1 ? "is back to check" : "are back to check",
      );
      if (went.length === 1) return ` Its ${all} ${went[0]}.`;
      return ` Of its ${all}, ${listed(went.map((where, i) => `${moved[i].elements.toLocaleString()} ${where}`))}.`;
    };
  };

  const decide = (value: ReviewDecision, button: HTMLElement, of: Problem | null = null) => {
    const text = value !== "report" && suggesting ? null : notes;
    const others = value === "not_a_problem" ? [] : included;
    const typedBefore = typed.current;
    const since = Date.now();
    return run("Axcess could not save your answer.", async () => {
      // From the press on: the counts can take a second line.
      holdInPlace(button);
      setPressing({ at: element.key, answer: value, of, offer });
      const includes = occurrenceIds(others);
      const review = await put({
        ...occurrenceIds([element]),
        decision: value,
        notes: text,
        repeat_of: of?.ids ?? null,
        repeat_a11y_finding_ids: includes.a11y_finding_ids,
        repeat_page_image_ids: includes.page_image_ids,
      });
      // Not what the reader typed meanwhile, which is still to be saved.
      onDraftChange(element.key, (was) => (was?.text === draft?.text ? undefined : was));
      // One that got an answer somewhere else by now has kept it.
      const changed = new Set(review.changed.map((change) => occurrenceById(change).key));
      const count = 1 + others.filter((one) => occurrencesOf(one).some(({ key }) => changed.has(key))).length;
      const what = !many ? "" : count === 1 ? `element ${index + 1} ` : `${counted(count, "element")} `;
      const moved = itsRepeats(review.moved, value === "repeat");
      setOutcome({
        at: element.key,
        text: (now) =>
          (value === "not_a_problem"
            ? `Saved ${what}as ${REVIEW_SAVED_AS[value]}.`
            : value === "report"
              ? `Saved ${what}as ${now(review.id, `“${facts?.words ?? ""}”`, true)}.`
              : `Saved ${what}as ${count === 1 ? "a repeat" : "repeats"} of ${of ? now(of.id, problemName(of)) : ""}.`) +
          moved(now) +
          takenOut(text, review.notes),
        counted: true,
        about: value === "report" ? review.id : (of?.id ?? null),
        undo: {
          element,
          changed: review.changed,
          notes: draft === undefined && text !== null && typed.current === typedBefore,
          emptied: draft?.text.trim() === "",
        },
      });
      const onward = () => {
        const now = latest.current;
        // Not when the reader went somewhere else, or wrote more, in the
        // meantime. Once they left the page, ``asked`` is empty.
        const still = asked.current && onScreen.current === element.key && !now.draft && now.came === came;
        const to = still ? nextToCheck() : undefined;
        const shows = since + ANSWER_SHOWS_MS - Date.now();
        if (to && shows > 0) return soon(shows, onward);
        if (still && !to && now.counting) {
          setLooking(true);
          return soon(DOUBLE_PRESS_MS, onward);
        }
        stay();
        if (!to) return;
        holdInPlace(button);
        setOutcome((last) => last && { ...last, at: to.key });
        go(to);
        soon(DOUBLE_PRESS_MS);
      };
      // By then the elements that this answered have been drawn as answered.
      soon(DOUBLE_PRESS_MS, onward);
    });
  };

  // The same answer again changes nothing, so then there is nothing to undo.
  const undo = outcome?.undo?.changed.some(answerChanged) ? outcome.undo : undefined;
  const undoAnswer = ({ element: of, changed, notes: notesToo, emptied }: Undo) => {
    if (!here()) return;
    return run("Axcess could not undo your answer.", async () => {
      const back = changed.map(({ review_id, answer_id, status_change_id, before, after }) => ({
        review_id,
        answer_id,
        status_change_id,
        decision: before.decision,
        repeat_of: before.repeat_of,
        notes: notesToo && before.notes !== after.notes ? before.notes : null,
      }));
      const undone = await inTurn(() => api.undoOccurrenceReview(scanId, back));
      if (emptied) onDraftChange(of.key, (was) => was ?? { text: "" });
      setOutcome({
        at: of.key,
        text: () =>
          undone.kept.length === 0
            ? "Answer undone."
            : undone.changed.length > 0
              ? "Answer undone, except where there is a newer answer or status."
              : "Not undone: there is a newer answer or status.",
        counted: true,
      });
      go(of);
      firstAnswer.current?.focus();
      settle();
    });
  };

  const clearAnswer = () => {
    if (!here()) return;
    return run("Axcess could not clear your answer.", async () => {
      const { changed, moved: went } = await put({ ...occurrenceIds([element]), decision: null });
      const moved = itsRepeats(went);
      setOutcome({
        at: element.key,
        text: (now) => `Answer cleared.${moved(now)}`,
        counted: true,
        undo: { element, changed, notes: false, emptied: false },
      });
      firstAnswer.current?.focus();
      settle();
    });
  };

  // Notes save by themselves (see the comment above).
  const notesWait = useSavesItself(element.key);
  // Counts the changes, so an answer on its way can tell that there was one.
  const typed = useRef(0);
  const saveNotes = async (one: ReviewElement, text: string, leaving: boolean) => {
    notesWait.stop();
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
      const review = await put({ ...occurrenceIds([one]), notes: text });
      // An answer pressed right after says it for both.
      if (!saving.current) {
        setNotesSaved({ at: key, text: `Saved.${leaving ? takenOut(text, review.notes) : ""}` });
      }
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
    if (changed) notesWait.later((leaving) => void saveNotes(element, text, leaving));
    else notesWait.stop();
  };

  // The title of a confirmed problem, which saves by itself the same way.
  const [titleSaid, setTitleSaid] = useState("");
  const titleWaits = useSavesItself(editing);
  const titled = problems.find(({ ids }) => ids.includes(outcome?.about ?? -1)) ?? problem;
  const beingTitled = problems.find(({ id }) => id === editing);
  const saveTitle = async (of: Problem, text: string, leaving: boolean) => {
    titleWaits.stop();
    // The element's own words are the page's. They are not stored as a person's.
    const line = text.split(/\s+/).filter(Boolean).join(" ");
    const title = line === of.words ? "" : line;
    const finish = () =>
      onTitleDraftChange(of.id, (was) => (was?.text !== text ? was : leaving ? undefined : { text }));
    const now = latest.current.problems.find(({ id }) => id === of.id) ?? of;
    if (title === now.title && !pending.current) return finish();
    try {
      const review = await put({ ...occurrenceIds([of]), title }, of.pageId);
      finish();
      if (leaving) setTitleSaid(`Title saved.${takenOut(title, review.title)}`);
    } catch (error) {
      onTitleDraftChange(of.id, (was) => was && { ...was, failure: failureMessage(error) });
    }
  };
  const typeTitle = (of: Problem, text: string) => {
    onTitleDraftChange(of.id, { text });
    titleWaits.later((leaving) => void saveTitle(of, text, leaving));
  };
  const renameButton = useRef<HTMLButtonElement>(null);
  const backToRename = useRef(false);
  const closeTitle = (back: boolean) => {
    const text = beingTitled && titleDrafts[beingTitled.id]?.text;
    if (beingTitled && text !== undefined) void saveTitle(beingTitled, text, true);
    backToRename.current = back;
    setEditing(null);
  };
  useEffect(() => {
    if (editing !== null || !backToRename.current) return;
    backToRename.current = false;
    renameButton.current?.focus({ preventScroll: true });
  }, [editing]);
  const titleFailed = (of: Problem | undefined) => {
    const failure = of && titleDrafts[of.id]?.failure;
    return failure && `Axcess could not save the title ${problemName(of)}. ${failure}`;
  };
  const unsaved = problems.find((one) => one !== beingTitled && titleFailed(one));

  // The saved page rings the elements of the problem pointed at in the list, or
  // of the one whose title is being changed.
  const [pointed, setPointed] = useState<number | null>(null);
  const shown = pointed ?? editing;
  const joining = pointed !== null;
  useEffect(() => {
    onShowProblem(shown === null ? null : { id: shown, joining });
    return () => onShowProblem(null);
  }, [shown, joining, onShowProblem]);

  const itself = problem && named(problem.id, "", decision === "report");
  const status = outcome
    ? outcome.text(named)
    : !problem
      ? ""
      : decision === "repeat"
        ? problem.repeats === 1
          ? "Its only repeat."
          : `One of its ${counted(problem.repeats, "repeat")}.`
        : `${itself}${problem.repeats > 0 ? ` and ${counted(problem.repeats, "repeat")}` : ""}.`;
  // Said by that line, so the drop-down's button does not say it too.
  const saidOfWhat = pressed !== null || (!beingTitled && repeats !== null && repeats.ids.includes(outcome?.about ?? -1));
  const more = counting || uncounted > 0;
  const countsText = reviewCountText(counts.checked, counts.total, more);
  const isIncluded = new Set(included.map(({ key }) => key));
  const leaves =
    counting || elements.some((one) => one.key !== element.key && !isIncluded.has(one.key) && !answered(one));
  const how = opening
    ? waiting
      ? "Opening the next element…"
      : "Looking for the next element to check…"
    : leaves
      ? "Choose an answer to save it and move to the next element to check."
      : included.length > 0
        ? "Choose an answer to save it. “No” moves to the next element to check."
        : "Choose an answer to save it.";
  const left = MAX_NOTES - notes.length;
  const notesFailed = draft?.failure && `Axcess could not save your notes. ${draft.failure}`;
  const notesSaid = notesSaved?.at === element.key ? notesSaved.text : null;

  return (
    <div className="min-w-0 text-sm text-fg [container-type:inline-size]">
      {/* The question, then the notes: side by side where there is room for
          both (the section's own width, not the window's, which does not say
          how much of it the sidebar takes), so the saved page stays high on
          the screen. */}
      <div className="grid gap-x-8 gap-y-5 [@container(min-width:52rem)]:grid-cols-[30rem_minmax(0,1fr)]">
        {/* As tall as it gets with a long title, whatever it holds, so the saved
            page below does not jump with every answer: a title has up to 60
            letters, and takes a second line in the drop-down's button, or after
            "Saved 3 elements as". One of the two says it, never both. */}
        <div className={cn("min-w-0", many && "min-h-[18.25rem]")}>
          <div ref={asked} role="group" aria-labelledby={questionId} aria-describedby={howId}>
            <div className="flex flex-wrap items-center justify-between gap-x-4">
              <p ref={question} id={questionId} tabIndex={-1} className={HEADING}>
                Is this a real problem?
              </p>
              {/* Not a control, and it must not look like one (see above). */}
              <span className="inline-flex items-center gap-1.5 font-semibold">
                {counts.checked === counts.total && !more && (
                  <Check className="h-4 w-4 shrink-0" strokeWidth={2.5} aria-hidden />
                )}
                {countsText}
              </span>
            </div>
            <div id={howId}>
              <p>{how}</p>
              {uncounted > 0 && !counting && (
                <p>
                  Axcess cannot show {counted(uncounted, "page state")}, so {uncounted === 1 ? "its" : "their"}{" "}
                  elements are not counted.
                </p>
              )}
            </div>
            {/* A target of at least 44px, so it takes the room around its two
                lines. They keep their room when there is nothing to include. */}
            {many && (
              <div className="-ml-2 -mt-1.5 min-h-[3.75rem]">
                {offer && (
                  <Checkbox
                    checked={including}
                    onChange={onIncludingChange}
                    label={offer.text}
                    hint={offer.which.replace("element", "Element")}
                  />
                )}
              </div>
            )}
            <div className={cn("flex flex-wrap gap-2", !many && "mt-2")}>
              {ANSWERS.map(([value, Unpressed]) => {
                const chosen = answer === value;
                const Icon = chosen ? Check : Unpressed;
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
            <div className="mt-2">
              <ProblemMenu
                problems={problems}
                itself={problems.find(({ ids }) => ids.some((id) => own.includes(id))) ?? null}
                names={names}
                chosen={repeats}
                named={!saidOfWhat}
                answered={answer === "repeat"}
                about={element.key}
                disabled={opening}
                elsewhere={elsewhere}
                ready={ready}
                onOpen={onListOpen}
                onChoose={(of, button) => void decide("repeat", button, of)}
                onShow={setPointed}
              />
            </div>
          </div>
          {/* What the last press did, or what the element was answered as, and
              under it what can be done about that, on a line of its own: in one
              line, a long title sent the buttons to a second one. "Undo answer"
              is first, so it does not depend on the others. The negative margins
              let each 44px target (SC 2.5.5 Target Size (Enhanced), Level AAA)
              use the space around its line, and the gap keeps two of them apart
              when they wrap. The title's field takes the place of both lines, and
              is as tall. */}
          <div className="mt-3">
            <StatusMessage
              className={cn(
                "[overflow-wrap:anywhere]",
                beingTitled ? "sr-only" : "min-h-[1.25rem]",
                outcome?.error ? "font-semibold text-sev-critical" : "text-fg",
              )}
            >
              {!beingTitled && status && (
                <>
                  {!outcome && (
                    <span className="sr-only">
                      Element {index + 1}, checked: {decision === "repeat" && `a repeat of ${itself}. `}
                    </span>
                  )}
                  {status}
                  {outcome?.counted && !outcome.error && countsText && (
                    <span className="sr-only"> {countsText}.</span>
                  )}
                </>
              )}
            </StatusMessage>
            {beingTitled ? (
              <ProblemTitle
                key={beingTitled.id}
                text={titleDrafts[beingTitled.id]?.text ?? (beingTitled.title || beingTitled.words)}
                words={beingTitled.words}
                failure={titleDrafts[beingTitled.id]?.failure}
                onType={(text) => typeTitle(beingTitled, text)}
                onDone={closeTitle}
              />
            ) : (
              <div className="mt-2 flex min-h-[1.75rem] flex-wrap items-center gap-x-4 gap-y-4">
                {undo ? (
                  <Button {...ONE_PRESS} variant="ghost" className={TEXT_BUTTON} onClick={() => void undoAnswer(undo)}>
                    Undo answer
                  </Button>
                ) : (
                  decision && (
                    <Button {...ONE_PRESS} variant="ghost" className={TEXT_BUTTON} onClick={() => void clearAnswer()}>
                      Clear answer
                    </Button>
                  )
                )}
                {titled && (
                  <Button
                    {...ONE_PRESS}
                    ref={renameButton}
                    variant="ghost"
                    className={TEXT_BUTTON}
                    onClick={() => {
                      if (!here()) return;
                      setTitleSaid("");
                      setEditing(titled.id);
                    }}
                  >
                    Change title
                  </Button>
                )}
              </div>
            )}
          </div>
          {unsaved && (
            <div className="mt-2">
              <p className="font-semibold text-sev-critical">{titleFailed(unsaved)}</p>
              <Button
                type="button"
                className="mt-2"
                onClick={() => void saveTitle(unsaved, titleDrafts[unsaved.id]?.text ?? "", true)}
              >
                Save title again
              </Button>
            </div>
          )}
          {/* For a screen reader only. The line above says the rest, and the one
              over the answers says to all others what they wait for. */}
          <StatusMessage className="sr-only">
            {opening ? how : opened?.answer === decision && opened.text}
          </StatusMessage>
          {/* Also why the title in its field was not saved. The line under the field
              shows that, but a description that changes is not read out (SC 4.1.3
              Status Messages, Level AA). In the same words once the field is closed,
              so it is heard once. */}
          <StatusMessage className="sr-only">
            {titleFailed(beingTitled) || titleFailed(unsaved) || titleSaid}
          </StatusMessage>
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

/**
 * For what a person types and never has to save: it waits here for a pause,
 * or for them to leave what it is about (``of`` changes, or the page goes).
 */
function useSavesItself(of: string | number | null) {
  const waiting = useRef<{ timer: number; save: (leaving: boolean) => void }>(undefined);
  useEffect(() => () => waiting.current?.save(true), [of]);
  const stop = () => {
    window.clearTimeout(waiting.current?.timer);
    waiting.current = undefined;
  };
  const later = (save: (leaving: boolean) => void) => {
    stop();
    waiting.current = { timer: window.setTimeout(() => save(false), TYPING_PAUSE_MS), save };
  };
  return { later, stop };
}

function failureMessage(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : "The Axcess server did not respond. Check that it is still running.";
}

/** Said when the server took something out of the text it was sent. */
function takenOut(sent: string | null, stored: string): string {
  return sent !== null && stored !== sent.trim()
    ? " An email address, phone number or sign-in token was taken out."
    : "";
}
