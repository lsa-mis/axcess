import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { ChevronDown } from "lucide-react";
import { cn } from "../lib/cn";

/**
 * The one segmented switcher: a row of chips on a recessed track, the current
 * one filled UMich Blue.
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
 * `mode` picks the semantics, never the styling:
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
};

/** Recessed track. Chips wrap rather than scroll: a scroll container here
 *  would clip the chips' own focus ring against the track's border. */
const TRACK =
  "flex flex-wrap items-center gap-1 rounded-xs border border-border bg-surface-muted p-1";

const CHIP =
  "inline-flex min-h-target items-center justify-center whitespace-nowrap rounded-2xs px-3.5 py-1.5 text-sm font-semibold no-underline transition-colors";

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
  attached = false,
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
   * `nav` mode — the row heads a content area. The active chip's fill
   * slides between chips instead of jumping, and a rail under the track
   * carries a small pointer beneath the active chip, so the content below
   * reads as belonging to that tab. Motion is 250 ms and off under
   * reduced motion; the state is still the fill, the pointer and
   * `aria-current`, never the movement.
   */
  attached?: boolean;
  className?: string;
}) {
  if (mode === "nav") {
    return (
      <NavTabs
        label={label}
        items={items}
        value={value}
        replace={replace}
        attached={attached}
        className={className}
      />
    );
  }

  return (
    <div role="group" aria-label={label} className={cn(TRACK, className)}>
      {items.map((item) => {
        const active = item.key === value;
        return mode === "drawer" ? (
          // eslint-disable-next-line react/forbid-elements -- Keep: the Tabs component's own drawer button
          <button
            key={item.key}
            type="button"
            aria-expanded={active}
            aria-controls={item.controls}
            onClick={() => onChange?.(active ? "" : item.key)}
            className={cn(chipClass(active), "gap-1.5")}
          >
            {item.label}
            <ChevronDown
              aria-hidden
              className={cn(
                "h-4 w-4 shrink-0 transition-transform duration-200 motion-reduce:transition-none",
                active && "rotate-180",
              )}
            />
          </button>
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

const fillTransform = (s: Slot) => `translate(${s.left}px, ${s.top}px)`;
const pointerTransform = (s: Slot) => `translateX(${s.left + s.width / 2}px) translateX(-50%) rotate(45deg)`;

/** Slide the fill and the pointer from the previous slot to the current one. */
function slideFrom(fill: HTMLElement | null, pointer: HTMLElement | null, from: Slot, to: Slot) {
  if (typeof fill?.animate !== "function") return;
  if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
  const timing: KeyframeAnimationOptions = { duration: 300, easing: "cubic-bezier(0.2, 0, 0, 1)" };
  fill.animate(
    [
      { transform: fillTransform(from), width: `${from.width}px`, height: `${from.height}px` },
      { transform: fillTransform(to), width: `${to.width}px`, height: `${to.height}px` },
    ],
    timing,
  );
  pointer?.animate([{ transform: pointerTransform(from) }, { transform: pointerTransform(to) }], timing);
}

function NavTabs({
  label,
  items,
  value,
  replace,
  attached = false,
  className,
}: {
  label: string;
  items: TabItem[];
  value: string;
  replace: boolean;
  attached: boolean;
  className?: string;
}) {
  const trackRef = useRef<HTMLUListElement>(null);
  const chipRefs = useRef<Record<string, HTMLAnchorElement | null>>({});
  const fillRef = useRef<HTMLLIElement>(null);
  const pointerRef = useRef<HTMLSpanElement>(null);
  // Where the active chip is, measured, so the fill and the pointer can sit
  // under it. Measured again on resize and whenever the labels wrap.
  //
  // Each report route mounts its own copy of this row, so a tab change
  // re-mounts it and React state cannot carry the old position across. The
  // module-level `lastSlot` (keyed by the row's label) remembers where the
  // previous copy left the fill, and the slide from there to the new chip is
  // a Web Animations API animation on the two elements: it starts from the
  // old position in the same frame the new one is committed, and no later
  // re-render can cancel it. Off under reduced motion.
  // Start from the remembered slot so the fill and pointer exist on the
  // first render and can be animated in the layout effect below.
  const [slot, setSlot] = useState<Slot | null>(() => (attached ? lastSlot.get(label) ?? null : null));
  useLayoutEffect(() => {
    if (!attached) return;
    const measure = () => {
      const track = trackRef.current;
      const chip = chipRefs.current[value];
      if (!track || !chip) {
        setSlot(null);
        return;
      }
      const t = track.getBoundingClientRect();
      const c = chip.getBoundingClientRect();
      const next = { left: c.left - t.left, top: c.top - t.top, width: c.width, height: c.height };
      const from = lastSlot.get(label);
      lastSlot.set(label, next);
      setSlot(next);
      if (
        from &&
        (from.left !== next.left || from.top !== next.top || from.width !== next.width || from.height !== next.height)
      ) {
        slideFrom(fillRef.current, pointerRef.current, from, next);
      }
    };
    measure();
    const observer = new ResizeObserver(measure);
    if (trackRef.current) observer.observe(trackRef.current);
    return () => observer.disconnect();
  }, [attached, value, items, label]);

  return (
    <nav aria-label={label} className={className}>
      <ul ref={trackRef} className={cn(TRACK, attached && "relative")}>
        {attached && slot && (
          // The sliding fill. Chips above it keep their own colours, so the
          // one it sits under reads as filled; the transition is the only
          // thing this element adds.
          <li
            ref={fillRef}
            aria-hidden
            className="pointer-events-none absolute left-0 top-0 rounded-2xs bg-umich-blue"
            style={{ width: slot.width, height: slot.height, transform: fillTransform(slot) }}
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
                  attached && active && "bg-transparent hover:bg-transparent",
                )}
              >
                {item.label}
              </Link>
            </li>
          );
        })}
      </ul>
      {attached && (
        // The rail: a hairline the content hangs from, with a pointer under
        // the active chip. It says "everything below is this tab's".
        <div aria-hidden className="relative mt-3 h-px bg-border-strong">
          {slot && (
            <span
              ref={pointerRef}
              className="absolute -top-[6px] h-3 w-3 border-2 border-border-strong bg-surface"
              style={{ transform: pointerTransform(slot) }}
            />
          )}
        </div>
      )}
    </nav>
  );
}
