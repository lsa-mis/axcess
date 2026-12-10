import { useLayoutEffect, useRef, useState } from "react";
import type { KeyboardEvent, ReactNode, Ref, RefObject } from "react";
import type { CheckCriterion } from "../../api/types";

/** A square's narrowest width and the gap between squares, in rem. */
const SQUARE_MIN_REM = 5.25;
const GAP_REM = 0.5;

/**
 * How many squares fit across `box`, by the rule CSS `repeat(auto-fill,
 * minmax(5.25rem, 1fr))` uses, so the rows are the ones the eye sees at
 * every width and text size.
 */
function useColumns(box: RefObject<HTMLDivElement | null>): number {
  const [columns, setColumns] = useState(4);
  useLayoutEffect(() => {
    const element = box.current;
    if (!element) return;
    const measure = () => {
      const rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
      const across = Math.floor(
        (element.clientWidth + GAP_REM * rem) / ((SQUARE_MIN_REM + GAP_REM) * rem),
      );
      setColumns(Math.max(1, across));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [box]);
  return columns;
}

/**
 * One principle's criterion squares, as one Tab stop: Tab reaches one
 * square, and the arrow keys move between them (Left and Right in reading
 * order, Up and Down within a column, Home and End along a row, Ctrl+Home
 * and Ctrl+End to the first and last). Return or Space chooses the square,
 * as before. Tab comes back to the square last reached; at first it is the
 * chosen square, or the first.
 *
 * Why: each of the 49 squares was a Tab stop, so a keyboard user pressed
 * Tab 49 times to pass the map, and a screen reader read every square on
 * the way (heard with Orca, round 4). The developer chose (2026-12-10) one
 * Tab stop with the arrow keys, the WAI-ARIA Authoring Practices grid
 * pattern, layout grid (https://www.w3.org/WAI/ARIA/apg/patterns/grid/):
 * role="grid" with rows of cells, and a roving tabindex. In a grid a screen
 * reader passes the arrow keys to the page (Orca switches to focus mode);
 * plain buttons with a roving tabindex would not get them in browse mode.
 * One grid for each principle, not one for the whole map: a grid holds only
 * rows, and each principle's heading sits between its squares; the grid
 * takes the heading as its name. So the map is 4 Tab stops, not 1.
 * Rejected: a radio group, which Orca reads in browse mode, where the arrow
 * keys do not reach the page (heard in round 4 on Settings), and which
 * would choose a criterion at every arrow press.
 *
 * The rows are real rows (role="row"), so Up and Down mean the row above
 * and below on screen: the number of squares across is measured from the
 * width (useColumns), and each row is laid out with that many columns. A
 * new component: the app had no grid, and the shared Table is for data
 * tables, not a group of buttons.
 *
 * SC 2.1.1 Keyboard (Level A); SC 2.4.3 Focus Order (Level A); SC 4.1.2
 * Name, Role, Value (Level A).
 */
export function CriterionGrid({
  criteria,
  labelledBy,
  selectedSc,
  renderSquare,
}: {
  criteria: CheckCriterion[];
  /** The id of the principle's heading, the grid's name. */
  labelledBy: string;
  /** The chosen criterion, on this grid or another. */
  selectedSc: string;
  /** One square: its button, given its tabindex and a ref for focus. */
  renderSquare: (
    criterion: CheckCriterion,
    tabIndex: number,
    ref: Ref<HTMLButtonElement>,
  ) => ReactNode;
}) {
  const box = useRef<HTMLDivElement>(null);
  const columns = useColumns(box);
  const buttons = useRef(new Map<string, HTMLButtonElement>());
  const [reached, setReached] = useState<string | null>(null);
  const has = (sc: string | null) => sc !== null && criteria.some((c) => c.sc === sc);
  const stop = has(reached) ? reached : has(selectedSc) ? selectedSc : (criteria[0]?.sc ?? null);

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const sc = (event.target as HTMLElement).closest("[data-sc]")?.getAttribute("data-sc") ?? null;
    const at = criteria.findIndex((c) => c.sc === sc);
    if (at < 0) return;
    const last = criteria.length - 1;
    const rowStart = at - (at % columns);
    let next: number;
    switch (event.key) {
      case "ArrowRight":
        next = Math.min(at + 1, last);
        break;
      case "ArrowLeft":
        next = Math.max(at - 1, 0);
        break;
      case "ArrowDown":
        // The row below may be shorter: then its last square.
        next = rowStart + columns <= last ? Math.min(at + columns, last) : at;
        break;
      case "ArrowUp":
        next = at - columns >= 0 ? at - columns : at;
        break;
      case "Home":
        next = event.ctrlKey ? 0 : rowStart;
        break;
      case "End":
        next = event.ctrlKey ? last : Math.min(rowStart + columns - 1, last);
        break;
      default:
        return;
    }
    event.preventDefault();
    const target = criteria[next].sc;
    setReached(target);
    buttons.current.get(target)?.focus();
  };

  const rows: CheckCriterion[][] = [];
  for (let i = 0; i < criteria.length; i += columns) rows.push(criteria.slice(i, i + columns));

  return (
    // eslint-disable-next-line jsx-a11y/interactive-supports-focus -- Keep: a roving tabindex grid; focus goes to one square inside it, not the grid (APG grid pattern)
    <div
      ref={box}
      role="grid"
      aria-labelledby={labelledBy}
      className="flex flex-col gap-2"
      onKeyDown={onKeyDown}
      onFocus={(event) => {
        const sc = (event.target as HTMLElement).closest("[data-sc]")?.getAttribute("data-sc");
        if (sc) setReached(sc);
      }}
    >
      {rows.map((row) => (
        <div
          key={row[0].sc}
          role="row"
          className="grid gap-2"
          style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}
        >
          {row.map((c) => (
            <div key={c.sc} role="gridcell" className="flex">
              {renderSquare(c, c.sc === stop ? 0 : -1, (element) => {
                if (element) buttons.current.set(c.sc, element);
                else buttons.current.delete(c.sc);
              })}
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}
