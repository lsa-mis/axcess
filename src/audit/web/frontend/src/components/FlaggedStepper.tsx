import { useEffect, useState } from "react";
import { ChevronDown, ChevronUp } from "lucide-react";
import { Button, StatusMessage } from "./ui";
import { cn } from "../lib/cn";

/**
 * Every control for finding the flagged elements of one page, in one group:
 * the count saying where the reader is, and "Previous element" and "Next
 * element" through them in page order. One control for both views of a
 * page, the saved copy (Inspector) and its page code (DomSource), so they
 * cannot drift apart. One element gets "Scroll to element" in place of
 * Previous and Next.
 *
 * The buttons move the highlight and keep focus on the button, so the
 * reader can press again and again; a screen reader hears each element in
 * the status.
 *
 * Getting keyboard focus onto the element itself, in the saved copy, is not
 * a button here. Keyboard focus coming into the copy from the app (Tab or
 * Shift+Tab) goes straight on to the element the reader is on (the
 * Inspector's ``onFrameLoad``), where a screen reader reads it in its place
 * on the page, and Escape goes back. This replaced a "Go to element" button
 * and a line explaining it, which the developer removed on 2026-11-14 to
 * make the toolbar shorter.
 * - Moving focus on the way in was chosen by the developer over the other
 *   option offered, making the element the copy's first Tab stop
 *   (tabindex="1"), which was built first and reverted. Moving focus lets
 *   Tab go on from the element in the page's own order, which suits a
 *   reader checking the order around it; the first-stop version sent Tab
 *   from the element back to the top of the copy.
 * - Risk accepted with that choice: focus arriving at the page's first
 *   stop is moved on, and WCAG counts a change of focus as a change of
 *   context, which SC 3.2.1 On Focus (Level A) says receiving focus must
 *   not cause. This screen is the auditor's own viewer, not the audited
 *   page, and the move is said in the frame's name before it happens, but
 *   that is a reading of the criterion, not an exception in it.
 * - Kept narrow so it surprises no one else: a click or tap in the copy is
 *   never moved; focus coming back after switching apps is not moved;
 *   nothing moves when the element cannot take focus.
 * - Lost with the button, and accepted: a screen reader reading with the
 *   arrow keys moves no focus, so it meets the copy from its top, as it did
 *   before without the button; and no visible line says where focus goes.
 *   The frame's name says it, for the screen reader users it matters most
 *   to; a sighted keyboard user sees the focus ring inside the numbered box.
 * - Also rejected: Next moving focus into the copy. Every step would take
 *   two keys (Next, then Escape back), and focus would leave the toolbar
 *   each time.
 *
 * The buttons say what they do in their own words, verb or place and
 * object: "Previous element", "Next element", "Scroll to element" (repo rule:
 * Interface language rule 8). Those words are the whole
 * accessible name, with no aria-label: the first version showed "Previous"
 * and named it "Previous flagged element" in an aria-label, which the rule
 * forbids and which a sighted reader never saw. The group's name, "Flagged
 * elements", says which elements. Arrows stay beside Previous and Next, not
 * instead of words: the box does move up or down the page, but chevrons
 * alone read as "scroll" or "collapse", and a voice control user can only
 * say what they see. Each button is a full target tall (SC 2.5.5 Target
 * Size (Enhanced), Level AAA), and the group wraps on a narrow screen rather
 * than squeezing them.
 *
 * Laid out as a count and separate buttons, not one framed pill. The first
 * version framed the count and two borderless (ghost) buttons in one box,
 * so the three read as a single control, and the disabled "Previous" looked
 * like grey text rather than a button. Each button has its own edge (the
 * secondary button, as elsewhere) and space around it (W3C COGA: make
 * controls look like controls), and the count stands outside them as plain
 * text, the status it is.
 *
 * The count is a status, so a screen reader hears where the reader is after
 * each step without moving. With ``detail`` it also hears what the element
 * is ("Flagged element 2 of 5: Heading level 5, “Status messages”"), as
 * screen-reader-only text: on screen the facts table under the toolbar
 * already shows it (SC 4.1.3 Status Messages, Level AA).
 *
 * "Element", not "occurrence": the steps are flagged elements, and one
 * element can hold several occurrences (the inspector's "Occurrences: 3 on
 * this element"), so a count of elements is not a count of occurrences. An
 * occurrence is one place a problem appears and a grouped rule is a "issue type" (docs/plain-language.md, "Why "occurrence" and "issue type"").
 *
 * One stepper for the whole page, across its page states (2026-12-17, the
 * developer's choice): ``count`` and ``index`` are the page's, not the page
 * state's, and Next on the last element of one page state goes on to the
 * first of the next one. The caller changes the page state; the Page state
 * list beside the stepper then shows the new one. Until then the stepper
 * stopped at the end of each page state, and a reader had to open the list,
 * choose the next state and start again, when in most reports' lists the
 * issue shows only after a click. Testing tools step the same way: axe
 * DevTools goes through every place of one issue with two arrows
 * (https://docs.deque.com/devtools-for-web/4/en/devtools-scanning/).
 * - The list and the stepper both change the page state, which the repo's
 *   "One control, one job" rule warns about. The developer was told and chose
 *   both: the stepper is for going through everything, the list for going
 *   straight to one page state and for seeing which there are.
 * - The page state changes only when the reader presses a button, never on
 *   focus (SC 3.2.5 Change on Request, Level AAA), and the status says the new
 *   one to a screen reader with the element (``detail``; SC 4.1.3 Status
 *   Messages, Level AA). Focus stays on the button, so the caller keeps this
 *   component on screen while the next page state loads (SC 2.4.3 Focus
 *   Order, Level A).
 * - ``busy`` is true while that happens, or while the other page states are
 *   still being counted: a screen reader waits for the final text rather than
 *   reading each step of it (aria-busy).
 * - ``more`` says other page states may hold elements not counted yet, so one
 *   element so far still gets Previous and Next. "Scroll to element" would be
 *   replaced under the reader a moment later, and their focus lost with it.
 *
 * ``noun`` names the steps when they are not flagged elements: opened from
 * the Documents tab, the inspector marks the links to one document, which
 * flag nothing ("Link to this document 1 of 2"). Same control, other words,
 * rather than a second stepper (SC 3.2.4 Consistent Identification, Level
 * AA). The buttons keep "element", which is still what they move between.
 */
export default function FlaggedStepper({
  count,
  index,
  onGo,
  detail,
  busy = false,
  more = false,
  className,
  noun = { one: "Flagged element", many: "Flagged elements", count: "flagged element" },
}: {
  /** What the steps are: "Flagged element 2 of 5", the group "Flagged elements", "1 flagged element". */
  noun?: { one: string; many: string; count: string };
  /** How many flagged elements the page has, in all its page states. */
  count: number;
  /** Which one the reader is on, from 0. */
  index: number;
  /** Show element ``next`` (0-based). */
  onGo: (next: number) => void;
  /** What the current element is, heard after the count; not shown. */
  detail?: string;
  /** The next page state is loading, or others are still being counted. */
  busy?: boolean;
  /** Other page states may hold more elements, not counted yet. */
  more?: boolean;
  className?: string;
}) {
  const many = count > 1 || more;
  // "Scroll to element", for a page with one flagged element, scrolls the
  // copy (or the page code) back to it and keeps focus on the button. The
  // copy opens at the element, so it is the way back after scrolling away.
  // Named for what it does (2026-12-17, the developer's choice): it was
  // "Show element", which sounded like it took the reader to the element,
  // but focus stays here, so a screen reader user pressed it and heard only
  // the count again. Keyboard focus reaches the element by Tab into the
  // copy, as the component comment says. Rejected: removing the button,
  // which would leave no quick way back after scrolling, worst in HTML view,
  // where page code can run to 40,000 lines; and keeping the old name. The
  // name says the button's purpose (SC 2.4.6 Headings and Labels, Level AA)
  // in its visible words alone, with no aria-label (SC 2.5.3 Label in Name,
  // Level A; Interface language rule 8).
  //
  // How many times it has been pressed for this one element.
  // Previous and Next change the count, so a screen reader hears each step;
  // this button changed nothing a screen reader could hear, and Orca
  // said nothing at all when it was pressed (checked in Orca 50 with
  // Firefox, 2026-12-02). So once pressed, the count says what Previous
  // and Next would ("Flagged element 1 of 1"), the same words for the same
  // job (SC 3.2.4 Consistent Identification, Level AA). A press after the
  // first empties the text for a moment and puts it back, so it is heard
  // again every time (SC 4.1.3 Status Messages, Level AA): unchanged text
  // is not announced, and replacing the whole element (a new React key)
  // reached Orca only as a new child of the status, which it skips (see
  // StatusMessage; checked with AT-SPI events, 2026-12-02). Focus stays on the
  // button, as above. Rejected: moving focus to the element on this button, which
  // would undo the recorded "keep focus on the button" decision.
  const [shown, setShown] = useState(0);
  const [blank, setBlank] = useState(false);
  useEffect(() => setShown(0), [count, noun.one]);
  useEffect(() => {
    if (!blank) return;
    const timer = window.setTimeout(() => setBlank(false), 60);
    return () => window.clearTimeout(timer);
  }, [blank]);
  return (
    <span
      role="group"
      aria-label={noun.many}
      className={cn("inline-flex flex-wrap items-center gap-x-3 gap-y-2", className)}
    >
      <StatusMessage
        as="span"
        aria-atomic="true"
        aria-busy={busy || undefined}
        className="text-2xs font-semibold text-fg-muted"
      >
        {blank ? "" : many || shown > 0 ? `${noun.one} ${index + 1} of ${count}` : `1 ${noun.count}`}
        {detail && !blank && <span className="sr-only">: {detail}</span>}
      </StatusMessage>
      <span className="inline-flex flex-wrap items-center gap-2">
        {many ? (
          <>
            {/* At either end the button is `busy` (aria-disabled), not
                `disabled`, as the tables' Previous and Next page are
                (TablePagination). Disabled, it dropped focus the moment the
                reader reached the first element: Orca said "Flagged element
                1 of 6: Heading level 1, “Image gallery”" and focus was on
                nothing, so the next Return did nothing (heard 2026-12-09).
                It looks as it did. SC 2.4.3 Focus Order (Level A). */}
            <Button
              type="button"
              variant="secondary"
              size="sm"
              className="min-h-target"
              busy={index === 0}
              onClick={() => onGo(index - 1)}
            >
              <ChevronUp className="h-4 w-4" aria-hidden />
              Previous element
            </Button>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              className="min-h-target"
              busy={index === count - 1}
              onClick={() => onGo(index + 1)}
            >
              Next element
              <ChevronDown className="h-4 w-4" aria-hidden />
            </Button>
          </>
        ) : (
          <Button
            type="button"
            variant="secondary"
            size="sm"
            className="min-h-target"
            onClick={() => {
              if (shown > 0) setBlank(true);
              setShown((n) => n + 1);
              onGo(0);
            }}
          >
            Scroll to element
          </Button>
        )}
      </span>
    </span>
  );
}
