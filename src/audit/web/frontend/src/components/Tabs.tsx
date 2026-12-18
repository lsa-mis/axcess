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
 *   Drawn as a toolbar (the developer asked for a better-looking row after
 *   research, 2026-12-18): borderless buttons (`Button`, ghost), 4px apart,
 *   each an icon, its words and the arrow, in the quiet text colour; a light
 *   fill shows under the pointer, and the open one is filled navy like the
 *   chosen view in "Page view | HTML view". Spacing: 6px between icon, words
 *   and arrow, 10px at each side, so 24px from one button's arrow to the
 *   next one's icon, four times the space inside a button, which keeps each
 *   one a unit (NN/g, "Proximity Principle in Visual Design",
 *   https://www.nngroup.com/articles/gestalt-proximity/, paraphrased). The
 *   developer chose it (2026-12-18) from three drawn spacings: 8px inside
 *   and 12px at each side made the row 1,028px wide, so at 1366px its last
 *   button went to a second line; this is 986px and fits there. 12px
 *   between buttons looked airier and wrapped at 1366px too. At 1280px the
 *   row wraps whatever the spacing, as the grey row before it did.
 *   6px between icon and words is Fluent 2's medium button. This is how
 *   design systems draw a row of related buttons:
 *   - Atlassian: subtle buttons "are best used in spaces where it's already
 *     clear items can be interacted with", such as toolbars and groups of
 *     buttons side by side (paraphrased;
 *     https://atlassian.design/components/button/examples).
 *   - GitHub Primer, ActionBar: buttons default to the invisible variant (no
 *     border or background until hovered), keep 8px from the edge of a
 *     bordered box, and all have the same kind of content, here an icon and
 *     words (https://primer.style/product/components/action-bar/guidelines/,
 *     paraphrased).
 *   - Microsoft Fluent 2: a toolbar's buttons are subtle by default, and many
 *     minor actions use subtle or transparent buttons "to avoid a busy
 *     layout" (https://fluent2.microsoft.design/components/web/react/core/button/usage).
 *   - Apple: macOS toolbar items have no bezel
 *     (https://developer.apple.com/design/human-interface-guidelines/toolbars,
 *     paraphrased).
 *   What keeps them recognisable as buttons, since NN/g found weak
 *   signifiers cost readers time and certainty ("Flat UI Elements Attract
 *   Less Attention and Cause Uncertainty",
 *   https://www.nngroup.com/articles/flat-ui-less-attention-cause-uncertainty/,
 *   paraphrased): they sit together in a row of their own, each has an icon
 *   and an arrow, and the fill on hover. The icons are the ones the app
 *   already uses for the same subjects (a light bulb for a rule's guidance,
 *   the scanning eye for what the scan recorded, sparkles for AI, the
 *   clipboard for manual checks, "i" for information), so one picture keeps
 *   one meaning (SC 3.2.4 Consistent Identification, Level AA); they are
 *   hidden from screen readers, which hear the words. WCAG does not ask a
 *   button for a visible edge when its words identify it (Understanding SC
 *   1.4.11 Non-text Contrast: it "does not require that controls have a
 *   visual boundary indicating the hit area"), though the same page
 *   encourages one for readers with cognitive disabilities: that is the cost
 *   of this design, told to the developer. The transparent border becomes a
 *   real outline in Windows High Contrast. Each button stays a full target
 *   tall (SC 2.5.5 Target Size (Enhanced), Level AAA).
 *   Rejected:
 *   - The quiet grey buttons with a hairline, 8px apart (2026-12-17 to
 *     2026-12-18): five grey blocks under the grey "Page view | HTML view"
 *     track read as heavy, and the developer found the row ugly.
 *   - Underlined tabs, as VS Code's panel draws Problems, Output and
 *     Terminal: a tab row says one is always chosen, here none may be, and
 *     the developer removed the line under the report tabs.
 *   - Pills (Material and Wise chips): the developer found pills too round
 *     (2026-12-16).
 *   - One shared track, as until 2026-12-17: it read as one switch with five
 *     choices (NN/g, "The Principle of Common Region",
 *     https://www.nngroup.com/articles/common-region/, paraphrased: a box
 *     groups what is in it).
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
      className={cn(mode === "drawer" ? "flex flex-wrap items-center gap-1" : TRACK, className)}
    >
      {items.map((item) => {
        const active = item.key === value;
        return mode === "drawer" ? (
          <Button
            key={item.key}
            type="button"
            variant="ghost"
            aria-expanded={active}
            aria-controls={item.controls}
            onClick={() => onChange?.(active ? "" : item.key)}
            className={cn(
              "gap-1.5 whitespace-nowrap px-2.5 text-fg-muted hover:text-fg",
              active && cn("border-umich-blue", CHIP_ACTIVE, "hover:text-fg-inverse"),
            )}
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
