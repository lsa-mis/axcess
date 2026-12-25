import { useEffect, useId, useState, type ReactNode } from "react";
import { Check, ChevronDown, Repeat2 } from "lucide-react";
import { useFloatingList } from "../hooks/useFloatingList";
import { cn } from "../lib/cn";
import { ONE_PRESS } from "../lib/onePress";
import { listedAtOnce, problemName, type Elsewhere, type Problem } from "../lib/repeatGroups";
import { REVIEW_ANSWER_HELP, REVIEW_ANSWER_LABEL, REVIEW_REPEAT_OF } from "../lib/terms";
import BreakableUrl from "./BreakableUrl";
import { Button } from "./ui";

/**
 * "Yes, but a repeat of…": the answer in Manual review that also says which
 * confirmed problem the element is the same as. It opens a list of the
 * problems confirmed so far, and pressing one saves the answer.
 *
 * Why (keep these when you change it):
 *
 * - **One drop-down, not a list of buttons beside the answers** (the
 *   developer's request, 2026-12-23). One issue type can hold several
 *   problems, and the first version showed each as a button of its own, which
 *   pushed the saved page down with every problem confirmed.
 * - **A button that shows a list of buttons, not a ``<select>``.** Choosing
 *   saves and moves on, and a select changes its value with every arrow key
 *   and when Tab leaves it, so a keyboard user would save by looking. SC 3.2.2
 *   On Input (Level A): "Changing the setting of any user interface component
 *   does not automatically cause a change of context unless the user has been
 *   advised of the behavior before using the component." Here nothing is
 *   chosen until an item is pressed. It is the WAI-ARIA APG disclosure
 *   pattern (https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/), with
 *   LinkMenu's keys and closing (``useFloatingList``). LinkMenu itself holds
 *   links, which go somewhere; these are answers.
 * - **It starts with "Yes"**, as every answer does (``REVIEW_ANSWER_LABEL``).
 *   Once chosen it is filled in and has a check mark, like the other answers,
 *   and its name says of what: "Yes, but a repeat of “Partners”". Not in the
 *   moment after the press (``named``): the line under it says so then, and a
 *   screen reader would read the new name out over that. A long title goes on
 *   to a second line and is never cut off (SC 1.4.10 Reflow, Level AA).
 * - **It is there before there is anything to choose**, and says what to do
 *   first. A button that appeared with the first confirmed problem would move
 *   what is under it, and the developer had once not found an action that was
 *   not there yet (2026-11-30).
 * - **The likeliest come first**: the problems of the same kind as this
 *   element, then the others, then those on other pages under a heading of
 *   their own, each with its page's address. Not the page's title: many sites
 *   give their pages the same one, so it would not say which page.
 * - **To a screen reader each one is the whole answer**: "Yes, but a repeat of
 *   “Partners”". "Partners" alone does not say that a press saves an answer
 *   (AGENTS.md, "Interface language", rule 8; WCAG technique C7). On screen the
 *   button beside the list says it, once for all of them.
 * - **At most 500, the latest**, and the one chosen. The server never sends more,
 *   but a page can have more of its own. A line says when some are left out.
 * - **"Aa" shows the two colors** when the problem is their contrast, because
 *   color is what tells such problems apart. It is hidden from a screen
 *   reader and never the only sign: the name says it in words, and two with
 *   the same name say which element they are (SC 1.4.1 Use of Color, Level A).
 *   It is drawn by the style sheet, not written in the page, since it is a
 *   picture of text that is hard to read, not text to be read (SC 1.4.3
 *   Contrast (Minimum), Level AA, has an exception for decoration).
 * - **Pointing at one, or moving to it by keyboard, outlines its elements in
 *   the saved page** (``onShow``), so a person sees what they would add to.
 *   Not on a touch screen, where a finger that points also presses.
 * - **The open list can change**, when another window has confirmed a problem
 *   or taken one back: the inspector asks each time it opens. If that fails, the
 *   ones from before stay, and a line says that they may not be the latest. When
 *   the one with the focus goes, the focus moves to the first that is left, or
 *   else to the button. A browser would leave it on the page itself, where the
 *   arrow keys do nothing (SC 2.4.3 Focus Order, Level A).
 */
export default function ProblemMenu({
  problems,
  itself,
  names,
  chosen,
  named,
  answered,
  about,
  disabled,
  elsewhere,
  ready,
  onOpen,
  onChoose,
  onShow,
}: {
  /** The confirmed problems, the likeliest for this element first. */
  problems: Problem[];
  /** The one that this element is. It cannot repeat itself. */
  itself: Problem | null;
  /** What to call each one (``problemNames``). */
  names: Map<number, string>;
  /** The one it repeats. */
  chosen: Problem | null;
  /** Say which one on the button too. */
  named: boolean;
  /** This is the element's answer. With nothing ``chosen``, nobody said of what. */
  answered: boolean;
  /** The element the reader is on. The list closes when it changes. */
  about: string;
  disabled: boolean;
  /** Which problems on other pages are here: the list says when some are not. */
  elsewhere: Elsewhere;
  /** Whether a press counts yet (ElementReview). */
  ready: () => boolean;
  onOpen: () => void;
  onChoose: (problem: Problem, button: HTMLElement) => void;
  /** The problem pointed at, or null. */
  onShow: (id: number | null) => void;
}) {
  const id = useId();
  const { open, setOpen, container, button, panel, style, onButtonKey, onItemKey } = useFloatingList({
    items: "button",
    hang: "left",
    tallest: 264,
    topLayer: true,
  });
  useEffect(() => setOpen(false), [about, setOpen]);

  // Where the pointer is counts first, then where the keyboard is.
  const [pointed, setPointed] = useState<number | null>(null);
  const [focused, setFocused] = useState<number | null>(null);
  const shown = open ? (pointed ?? focused) : null;
  useEffect(() => onShow(shown), [shown, onShow]);
  useEffect(() => {
    if (open) return;
    setPointed(null);
    setFocused(null);
  }, [open]);

  const all = problems.filter((problem) => problem !== itself);
  const choices = listedAtOnce(all, chosen);
  const focusLost = open && focused !== null && !choices.some((problem) => problem.id === focused);
  useEffect(() => {
    if (!focusLost) return;
    setFocused(null);
    (panel.current?.querySelector("button") ?? button.current)?.focus();
  }, [focusLost, panel, button]);
  const here = choices.filter((problem) => problem.page === null);
  const others = choices.filter((problem) => problem.page !== null);
  const none =
    choices.length === 0 &&
    (itself ? "This is the only confirmed problem so far." : "Confirm a problem first. Then you can choose it here.");
  const waiting = elsewhere === "loading" && "Looking for problems confirmed on other pages…";
  const failed =
    elsewhere === "failed" &&
    "Axcess could not load the latest problems confirmed on other pages. To try again, close this list and open it again.";
  // Which ones, not how many: a person who misses one can tell if it is that.
  const older = (elsewhere === "some" || choices.length < all.length) && "Some older problems are not listed.";

  const list = (key: string, heading: string | null, some: Problem[]) =>
    some.length > 0 && (
      <>
        {heading && (
          <p id={`${id}-${key}`} className="px-2.5 pb-1 pt-2 text-xs font-semibold text-fg-muted">
            {heading}
          </p>
        )}
        <ul aria-labelledby={heading ? `${id}-${key}` : undefined}>
          {some.map((problem) => (
            <li key={problem.id}>
              <Button
                {...ONE_PRESS}
                variant="ghost"
                aria-current={problem === chosen ? "true" : undefined}
                className="w-full justify-start gap-2.5 px-2.5 text-left"
                onKeyDown={(event) => {
                  ONE_PRESS.onKeyDown(event);
                  onItemKey(event);
                }}
                onPointerEnter={(event) => event.pointerType !== "touch" && setPointed(problem.id)}
                onPointerLeave={() => setPointed(null)}
                onFocus={() => setFocused(problem.id)}
                onBlur={() => setFocused(null)}
                onClick={() => {
                  if (!button.current) return;
                  setOpen(false);
                  button.current.focus({ preventScroll: true });
                  onChoose(problem, button.current);
                }}
              >
                <Check className={cn("h-4 w-4 shrink-0", problem !== chosen && "invisible")} aria-hidden />
                {problem.colors && (
                  <span
                    aria-hidden
                    style={{ color: problem.colors[0], backgroundColor: problem.colors[1] }}
                    className="flex h-6 w-8 shrink-0 items-center justify-center rounded-2xs border border-border text-xs font-normal leading-none [forced-color-adjust:none] before:content-['Aa']"
                  />
                )}
                <span className="min-w-0 [overflow-wrap:anywhere]">
                  <span className="sr-only">{REVIEW_REPEAT_OF} </span>
                  {names.get(problem.id)}
                  {problem.page && (
                    <>
                      <span className="sr-only">, on </span>
                      <span className="block text-xs font-normal text-fg-muted">
                        <BreakableUrl text={problem.page} />
                      </span>
                    </>
                  )}
                </span>
              </Button>
            </li>
          ))}
        </ul>
      </>
    );
  const say = (text: ReactNode) => text && <p className="p-2 text-sm">{text}</p>;

  const Icon = answered ? Check : Repeat2;
  return (
    <div ref={container} className="w-fit max-w-full">
      <Button
        {...ONE_PRESS}
        ref={button}
        variant={answered ? "primary" : "secondary"}
        aria-current={answered ? "true" : undefined}
        aria-expanded={open}
        aria-controls={id}
        // aria-disabled, not disabled: a disabled button drops focus.
        aria-disabled={disabled || undefined}
        title={REVIEW_ANSWER_HELP.repeat}
        className={cn("max-w-full text-left transition-none", !answered && "border-fg-subtle")}
        onKeyDown={(event) => {
          ONE_PRESS.onKeyDown(event);
          if (!open && (event.key !== "ArrowDown" || !ready())) return;
          if (!open) onOpen();
          onButtonKey(event);
        }}
        onClick={() => {
          if (!open) {
            if (!ready()) return;
            onOpen();
          }
          setOpen(!open);
        }}
      >
        <Icon className="h-4 w-4 shrink-0" aria-hidden />
        <span className="min-w-0 [overflow-wrap:anywhere]">
          {chosen && named
            ? `${REVIEW_REPEAT_OF} ${names.get(chosen.id) ?? problemName(chosen)}`
            : answered && !chosen
              ? REVIEW_ANSWER_LABEL.repeat
              : `${REVIEW_REPEAT_OF}…`}
        </span>
        <ChevronDown
          className={cn("h-4 w-4 shrink-0 motion-safe:transition-transform", open && "rotate-180")}
          aria-hidden
        />
      </Button>
      <div
        ref={panel}
        id={id}
        popover="manual"
        style={style}
        className="ax-pop m-0 w-max min-w-[min(17.5rem,calc(100vw-1rem))] max-w-[min(27.5rem,calc(100vw-1rem))] overflow-y-auto rounded-xs border border-edge bg-surface-raised p-2 text-left text-fg shadow-raised [inset:auto]"
      >
        {list("here", others.length > 0 ? "On this page" : null, here)}
        {list("others", "On other pages", others)}
        {say(waiting || failed || none)}
        {say(older)}
      </div>
    </div>
  );
}
