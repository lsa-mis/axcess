import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { ChevronDown } from "lucide-react";
import { cn } from "../lib/cn";
import { Button } from "./ui";

/**
 * The one segmented switcher: a row of chips on a recessed track, the current
 * one filled UMich Blue (`segments` and `segment`, styles.css). A `drawer`
 * row is the exception: buttons side by side, with no track (below).
 *
 * Three of these rows used to exist as three unrelated implementations — the
 * report's underline tabs, the inspector's white-chip tablist, and the
 * tracker's navy-chip button group — so the same control looked like three
 * different controls depending on which page you were on.
 *
 * **One keyboard model: Tab moves, Enter/Space activates.** Every chip here is
 * separately Tab-reachable, whichever mode it is in. The inspector's row used
 * to be a real ARIA `tablist`, which meant arrow keys moved between its chips
 * and Tab skipped past the row entirely — correct for that pattern, but once
 * all three rows looked identical, two of them answered the arrow keys and one
 * did not. Identical controls that take different keys are worse than either
 * convention on its own (WCAG 3.2.4, Consistent Identification), so the
 * tablist went and its two views became links like the rest.
 *
 * Losing `tablist` cost nothing: it buys arrow-key roving and a tab/panel
 * relationship, and the inspector's views are better off as URLs anyway —
 * they can be linked to and bookmarked, which a `useState` tab never could.
 * If a future row genuinely needs the APG tab pattern, give it its own
 * component and its own look; do not add a third keyboard model to this one.
 *
 * `mode` picks the semantics, and the styling follows from them: one track
 * where one chip is always chosen (`nav`, `filter`), separate buttons where
 * each opens something of its own (`drawer`):
 *
 * - `nav` — each chip is a URL, so they are real links marked with
 *   `aria-current="page"`.
 * - `filter` — toggle buttons that narrow a list in place. No panel per chip,
 *   so these are `aria-pressed`, not tabs.
 * - `drawer` — each chip opens its own panel (a drawer) under the row, and
 *   at most one is open: pressing a closed chip opens its drawer and closes
 *   the other, pressing the open one closes it (`onChange("")`). Each chip
 *   is a disclosure button, `aria-expanded` with `aria-controls` naming its
 *   panel (WAI-ARIA APG Disclosure pattern,
 *   https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/). Not the APG tab
 *   pattern: a tab row always has one tab chosen, and here every drawer can
 *   be closed; and the arrow-key model would be the second keyboard model
 *   this comment rules out. The parent draws the panels, after the row, and
 *   keeps each one in the page while it is closed (`hidden`), so what a
 *   reader typed in it is still there when they come back.
 *   A drawer chip also carries a small arrow that points down while closed
 *   and up while open, the usual sign of a section that opens (it is
 *   hidden from screen readers, which hear "collapsed" or "expanded"):
 *   without it an open drawer's chip looks the same as a pressed filter.
 *   First used for the page inspector's Analysis bar (2026-12-15).
 *
 *   Drawn as the app's own quiet buttons (`Button`, secondary), 8px apart,
 *   with nothing around the row (2026-12-17), in the look of Search in the
 *   sidebar (`btn-raised`, styles.css): white with the soft shadow and a
 *   hairline edge, a step lighter than the card in dark. Inside a card a
 *   quiet button is otherwise a light blue-grey tint; the developer asked
 *   for these to copy Search's colour and shadow instead (2026-12-18). It
 *   is also the look of Next element and Hide highlights in the View bar
 *   just above, so one kind of button looks the same on the screen (SC 3.2.4
 *   Consistent Identification, Level AA).
 *   Each has an icon before its words (the developer's request, 2026-12-18,
 *   after asking whether icons help people understand). They help some
 *   readers, not by explaining (the words do that): W3C COGA, "Making
 *   Content Usable", pattern 4.2.7 "Use Icons that Help the User", says
 *   "Add familiar icons, images, and symbols to important content such as
 *   controls and section headings", because people with language, learning
 *   or reading difficulties "may rely on symbols to understand content";
 *   each icon should "convey a single meaning", and the same pattern warns
 *   against "Cluttered, dense pages full of icons"
 *   (https://www.w3.org/TR/coga-usable/). NN/g found few icons universal
 *   and most ambiguous, so the words stay ("Icon Usability",
 *   https://www.nngroup.com/articles/icon-usability/, paraphrased). The
 *   icons are the ones the app already uses for the same subjects (a light
 *   bulb for a rule's guidance, the scanning eye for what the scan
 *   recorded, sparkles for AI, the clipboard for manual checks, "i" for
 *   information), so one picture keeps one meaning (SC 3.2.4), and they
 *   are hidden from screen readers, which hear the words. Spacing: 6px
 *   between icon, words and arrow and 10px at each side, the spacing the
 *   developer chose for the icon row on 2026-12-18, so the five fit on one
 *   line in a 1366px window.
 *   Until 2026-12-17 they were chips
 *   on the same grey track as "Page view | HTML view" just above, so two
 *   rows that work differently looked the same: on a track one is always
 *   chosen, and here none may be.
 *   A shared box also says its parts are one choice (NN/g, "The Principle
 *   of Common Region", https://www.nngroup.com/articles/common-region/,
 *   paraphrased: a box groups what is in it, and space alone is enough when
 *   it already groups). GoFundMe Pro's donation form draws the two apart on
 *   one card: "Give once | Monthly" is one track, the amounts under it are
 *   separate buttons with space between. Wise's do too: its SegmentedControl
 *   is one filled track, its Chips and Buttons stand apart. The developer
 *   asked for a white gap between the buttons as wide as the one around
 *   them, and then whether the white frame should go: this is both, since
 *   the gap is the card itself.
 *   Rejected:
 *   - The tint a quiet button has inside a card (2026-12-17 to 2026-12-18):
 *     the developer asked for Search's look.
 *   - Two other drawn options (2026-12-18): an edge with no fill, which
 *     looks like the Page state box (in this app a box you type or choose
 *     in has an edge, a button a fill); and white buttons on a light grey
 *     strip, a second grey bar under the View bar.
 *   - A toolbar of borderless buttons (`Button`, ghost), with a fill only
 *     under the pointer, as Atlassian's subtle, GitHub Primer's ActionBar and
 *     Fluent 2's toolbar buttons are drawn. Built on 2026-12-18 and taken
 *     back the same day: reviewers on the developer's team found it did not
 *     look enough like buttons for most people to tell, and chose buttons
 *     with a shape. Its icons came back later that day, on these buttons.
 *     NN/g found the same of flat controls: weak signs that a thing can be
 *     pressed cost readers time and certainty ("Flat UI Elements Attract
 *     Less Attention and Cause Uncertainty",
 *     https://www.nngroup.com/articles/flat-ui-less-attention-cause-uncertainty/,
 *     paraphrased), and Understanding SC 1.4.11 Non-text Contrast encourages
 *     a visible edge for readers with cognitive disabilities, though it does
 *     not require one.
 *   - White lines between the chips with the track kept, which still read as
 *     one switch with five choices.
 *
 * The active chip is never signalled by colour alone: it also gains a filled
 * shape and the matching ARIA state.
 */
type Mode = "nav" | "filter" | "drawer";

export type TabItem = {
  /** Identity of the chip, and the value reported to `onChange`. */
  key: string;
  label: ReactNode;
  /** `nav` mode only — the route this chip navigates to. */
  to?: string;
  /** `drawer` mode only — the id of the panel this chip opens. */
  controls?: string;
  /** `drawer` mode only — an icon before the words, hidden from screen
   *  readers (pass it with `aria-hidden`). Give every chip one or none. */
  icon?: ReactNode;
};

/** Recessed track. Chips wrap rather than scroll: a scroll container here
 *  would clip the chips' own focus ring against the track's edge. */
const TRACK = "segments";

const CHIP = "segment whitespace-nowrap no-underline";

const CHIP_ACTIVE = "bg-umich-blue text-fg-inverse hover:bg-umich-blue-600";
const CHIP_IDLE = "text-fg-muted hover:bg-surface hover:text-fg";

const chipClass = (active: boolean) =>
  cn(CHIP, active ? CHIP_ACTIVE : CHIP_IDLE);

export default function Tabs({
  mode,
  label,
  items,
  value,
  onChange,
  controls,
  replace = false,
  slides = false,
  className,
}: {
  mode: Mode;
  /** Names the row for assistive tech; never rendered. */
  label: string;
  items: TabItem[];
  /** `key` of the active chip; in `drawer` mode "" when every drawer is closed. */
  value: string;
  /** Required for `filter` and `drawer`; ignored in `nav`. In `drawer`
   *  mode it gets "" when the open drawer's chip is pressed again. */
  onChange?: (key: string) => void;
  /** `filter` mode — the region these chips narrow. */
  controls?: string;
  /** `nav` mode — swap the history entry instead of pushing one. For a row
   *  that switches views of the page you are already on, so that Back still
   *  leaves the page rather than stepping through every chip you tried. */
  replace?: boolean;
  /**
   * `nav` mode — the active chip's fill slides from the last chip to this
   * one instead of jumping, so a reader sees which view they came from.
   * Motion is 300 ms and off under reduced motion; the state is the fill and
   * `aria-current`, never the movement. Until December 2026 a line with a
   * small diamond under the chosen chip also ran below the row, to tie it to
   * the content. The developer dropped it (2026-12-15): the fill already
   * says which view is open, and the line was one more shape to read past.
   */
  slides?: boolean;
  className?: string;
}) {
  if (mode === "nav") {
    return (
      <NavTabs
        label={label}
        items={items}
        value={value}
        replace={replace}
        slides={slides}
        className={className}
      />
    );
  }

  return (
    <div
      role="group"
      aria-label={label}
      className={cn(mode === "drawer" ? "flex flex-wrap items-center gap-2" : TRACK, className)}
    >
      {items.map((item) => {
        const active = item.key === value;
        return mode === "drawer" ? (
          <Button
            key={item.key}
            type="button"
            aria-expanded={active}
            aria-controls={item.controls}
            onClick={() => onChange?.(active ? "" : item.key)}
            className={cn("btn-raised gap-1.5 whitespace-nowrap px-2.5", active && cn("border-umich-blue", CHIP_ACTIVE))}
          >
            {item.icon}
            {item.label}
            <ChevronDown
              aria-hidden
              className={cn(
                "h-4 w-4 shrink-0 transition-transform duration-200 motion-reduce:transition-none",
                active && "rotate-180",
              )}
            />
          </Button>
        ) : (
          // eslint-disable-next-line react/forbid-elements -- Keep: the Tabs component's own tab button
          <button
            key={item.key}
            type="button"
            aria-pressed={active}
            aria-controls={controls}
            onClick={() => onChange?.(item.key)}
            className={chipClass(active)}
          >
            {item.label}
          </button>
        );
      })}
    </div>
  );
}

/**
 * Where the active chip is in its row: across and down. The fill used only
 * `left` and `width` and stretched from the row's top to its bottom, so when
 * the chips wrapped onto two lines (320 px) it covered a chip on each line,
 * and the other chip's dark text sat on the dark fill (round 4 of the screen
 * reader pass, 2026-12-09; SC 1.4.3 Contrast (Minimum), Level AA).
 */
type Slot = { left: number; top: number; width: number; height: number };
/** The last measured active slot per row, so a re-mounted row can slide from it. */
const lastSlot = new Map<string, Slot>();

const slotStyle = (s: Slot) => ({
  transform: `translate(${s.left}px, ${s.top}px)`,
  width: `${s.width}px`,
  height: `${s.height}px`,
});

/** Slide the fill from the previous slot to the current one. */
function slideFrom(fill: HTMLElement | null, from: Slot, to: Slot) {
  if (typeof fill?.animate !== "function") return;
  if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
  fill.animate([slotStyle(from), slotStyle(to)], { duration: 300, easing: "cubic-bezier(0.2, 0, 0, 1)" });
}

function NavTabs({
  label,
  items,
  value,
  replace,
  slides,
  className,
}: {
  label: string;
  items: TabItem[];
  value: string;
  replace: boolean;
  slides: boolean;
  className?: string;
}) {
  const trackRef = useRef<HTMLUListElement>(null);
  const chipRefs = useRef<Record<string, HTMLAnchorElement | null>>({});
  const fillRef = useRef<HTMLLIElement>(null);
  // Where the active chip is, measured, so the fill can sit under it.
  // Measured again on resize and whenever the labels wrap, in both
  // directions: a fill as tall as the track covered every line of a row that
  // wraps at 320px, not only the chosen chip.
  //
  // Each report route mounts its own copy of this row, so a tab change
  // re-mounts it and React state cannot carry the old position across. The
  // module-level `lastSlot` (keyed by the row's label) remembers where the
  // previous copy left the fill, and the slide from there to the new chip is
  // a Web Animations API animation on the fill: it starts from the
  // old position in the same frame the new one is committed, and no later
  // re-render can cancel it. Off under reduced motion.
  // Start from the remembered slot so the fill exists on the first render
  // and can be animated in the layout effect below.
  const [slot, setSlot] = useState<Slot | null>(() => (slides ? lastSlot.get(label) ?? null : null));
  useLayoutEffect(() => {
    if (!slides) return;
    const measure = () => {
      const track = trackRef.current;
      const chip = chipRefs.current[value];
      if (!track || !chip) {
        setSlot(null);
        return;
      }
      const t = track.getBoundingClientRect();
      const c = chip.getBoundingClientRect();
      // From inside the track's 1px border, where an absolute child starts.
      const next = {
        left: c.left - t.left - track.clientLeft,
        top: c.top - t.top - track.clientTop,
        width: c.width,
        height: c.height,
      };
      const from = lastSlot.get(label);
      lastSlot.set(label, next);
      setSlot(next);
      if (
        from &&
        (from.left !== next.left || from.top !== next.top || from.width !== next.width || from.height !== next.height)
      ) {
        slideFrom(fillRef.current, from, next);
      }
    };
    measure();
    const observer = new ResizeObserver(measure);
    if (trackRef.current) observer.observe(trackRef.current);
    // Each chip as well: a reader's own wider text spacing widens the words
    // and can leave the track as it is, and the fill then stopped short of
    // the last letter, white on pale grey (SC 1.4.12 Text Spacing, Level AA).
    for (const chip of Object.values(chipRefs.current)) if (chip) observer.observe(chip);
    return () => observer.disconnect();
  }, [slides, value, items, label]);

  return (
    <nav aria-label={label} className={className}>
      <ul ref={trackRef} className={cn(TRACK, slides && "relative")}>
        {slides && slot && (
          // The sliding fill. Chips above it keep their own colours, so the
          // one it sits under reads as filled; the transition is the only
          // thing this element adds.
          <li
            ref={fillRef}
            aria-hidden
            className="pointer-events-none absolute left-0 top-0 rounded-2xs bg-umich-blue"
            style={slotStyle(slot)}
          />
        )}
        {items.map((item) => {
          const active = item.key === value;
          return (
            <li key={item.key} className="relative">
              <Link
                ref={(element) => {
                  chipRefs.current[item.key] = element;
                }}
                to={item.to ?? "#"}
                replace={replace}
                aria-current={active ? "page" : undefined}
                className={cn(
                  chipClass(active),
                  // With the sliding fill behind, the active chip's own fill
                  // is transparent so the two never double up mid-slide.
                  slides && active && "bg-transparent hover:bg-transparent",
                )}
              >
                {item.label}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
