import type { ComponentPropsWithoutRef, ReactNode } from "react";
import { parseServerTime } from "../lib/serverTime";
import { createElement, forwardRef, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { useBriefMessage } from "../hooks/useBriefMessage";
import { Check, ChevronDown, ChevronRight, ScanEye } from "lucide-react";
import { Link } from "react-router";
import { cn } from "../lib/cn";
import type { Severity, FindingStatus, ReviewDecision, ScanStatus } from "../api/types";
import {
  OPENS_NEW_WINDOW,
  REVIEW_DECISION_HELP,
  REVIEW_DECISION_LABEL,
  scanStatusLabel,
  STATUS_HELP,
  STATUS_LABEL,
} from "../lib/terms";

/** Severity chip, pairs color + text, so the signal isn't color-only. */
export function SeverityChip({ value }: { value: Severity }) {
  return <span className={cn("sev-chip", `sev-chip--${value}`)}>{value}</span>;
}

/** The neutral chip that workflow states share: one look for every state a
 * person sets, so none of them reads as more urgent than another. */
const WORKFLOW_CHIP =
  "inline-flex items-center rounded-xs border border-edge bg-fg/[0.07] px-2.5 py-0.5 text-2xs font-medium text-fg-muted";

/** Status chip that uses neutral surfaces, we DON'T color-code status,
 * because status is intentionally user-workflow, not severity. */
export function StatusChip({ value }: { value: FindingStatus }) {
  return (
    <span title={STATUS_HELP[value]} className={WORKFLOW_CHIP}>
      {STATUS_LABEL[value] ?? value.replace(/_/g, " ")}
    </span>
  );
}

/**
 * What a person decided about an element in the page inspector, as a chip.
 * The same neutral chip as StatusChip, for the same reason: it is a
 * person's workflow decision, not a severity, so its three values look
 * alike and differ by their words alone (the words carry the meaning, never
 * colour, SC 1.4.1 Use of Color, Level A).
 */
export function ReviewDecisionChip({ value }: { value: ReviewDecision | null }) {
  const key = value ?? "none";
  return (
    <span title={REVIEW_DECISION_HELP[key] || undefined} className={WORKFLOW_CHIP}>
      {REVIEW_DECISION_LABEL[key]}
    </span>
  );
}

/**
 * How far a person has got checking a page's occurrences in the page
 * inspector: "Not checked yet", "3 of 19 checked" or "All checked". The
 * same neutral chip as StatusChip and ReviewDecisionChip: it is a person's
 * progress, not a severity, so it is not colour-coded. "All checked" adds a
 * check mark, so a finished page stands out by shape, not only by words,
 * and in forced colors too (the icon is drawn in the text colour). The
 * words say the count, so "partly checked" says how much is left.
 */
export function CheckedChip({ checked, total }: { checked: number; total: number }) {
  const done = total > 0 && checked >= total;
  return (
    // Its words may wrap, as the Status column's chips beside it do, so the
    // pages table still fits a 1280 px screen.
    <span className={cn(WORKFLOW_CHIP, "gap-1")}>
      {done && <Check className="h-3 w-3 shrink-0" aria-hidden />}
      {checked <= 0 ? "Not checked yet" : done ? "All checked" : `${checked} of ${total} checked`}
    </span>
  );
}

/**
 * A report's number as a small tinted tag, "Report #6", the form
 * docs/plain-language.md uses for a numbered report. The word says what is
 * numbered; a bare "#6" did not. The tint is translucent so the tag still
 * shows on a hovered row or link; the transparent border draws in forced
 * colors.
 */
export function ScanTag({ id, className }: { id: number; className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center whitespace-nowrap rounded-2xs border border-edge bg-fg/[0.08] px-2 font-sans text-2xs font-semibold tabular-nums",
        className,
      )}
    >
      Report #{id}
    </span>
  );
}

/**
 * The look of an area the AI writes in: a box tinted blue, so AI-written
 * content is never mistaken for what the scan found. The area's heading and
 * its sparkle icon say it as well as the tint, so colour is not the only cue
 * (SC 1.4.1 Use of Color, Level A).
 *
 * Shared, so every AI area is identified the same way (SC 3.2.4 Consistent
 * Identification, Level AA): the AI suggestion panel (FixSuggestion.tsx,
 * where these classes were written) and the Images tab's "Suggested alt
 * text" card (SuggestAllAltText.tsx). Put it on a native <section> named
 * by its heading, as both do.
 */
export const AI_PANEL = "rounded-xs border border-edge bg-umich-blue/[0.08] p-4";

/**
 * The shared surface: white on the tinted page, with a wide
 * faint shadow in layers (in dark mode a lighter surface with a thin light
 * along its top, and no shadow). The tone and the shadow say where it ends;
 * the grey outline it had was one more shape to look past. `border-edge` is
 * a hairline at 7% that keeps the corner crisp, and turns into a real outline
 * for readers who need one, in the contrast settings and Windows High
 * Contrast (styles.css, "Depth without lines"). `bg-clip-padding` keeps the
 * white from showing through the hairline. A box inside a card uses the
 * `ax-panel` class, which tints itself.
 *
 * `as` is for a card with a name of its own (`aria-label`, `aria-labelledby`):
 * `article` for one of a list, `section` for a part of the page. A plain `div`
 * cannot have a name (ARIA 1.2 forbids it on the generic role, and screen
 * readers often leave it out), so an occurrence that a link moved focus to was
 * not said (SC 4.1.2 Name, Role, Value, Level A). Rejected: `role="group"`,
 * when HTML has the element.
 */
export function Card({
  as: Tag = "div",
  children,
  className,
  ...rest
}: {
  as?: "div" | "article" | "section";
  children: ReactNode;
  className?: string;
  /** React 19 passes a ref as a prop; it reaches the card's element. */
  ref?: React.Ref<HTMLDivElement>;
} & React.HTMLAttributes<HTMLDivElement>) {
  // `data-card` lets a part that fills the card's edge (a table's bar, its
  // scrolling rows) round its own corners to match (see CARD_EDGE in
  // table/Table.tsx). The card does not clip its content to its corners: that
  // would also cut off the focus ring of anything at its edge (SC 2.4.7).
  return (
    <Tag
      data-card=""
      className={cn(
        // The fill stops at the edge (`bg-clip-padding`): under a clear edge it
        // showed as a thin white line round a table's grey heading row.
        "rounded-xs border border-edge bg-surface bg-clip-padding shadow-card",
        className,
      )}
      {...rest}
    >
      {children}
    </Tag>
  );
}

/** Compact metric readout with strong numeric hierarchy.
 *
 * Deliberately chrome-free: no card fill, border, shadow or accent rule. Four
 * of these sit in a row, so a box around each one draws four rectangles the
 * reader has to look past to reach the numbers -- the chrome competes with the
 * data it frames. Spacing and type hierarchy do the grouping instead. */
export function StatCard({
  label,
  value,
  hint,
  tone = "default",
}: {
  label: string;
  value: number | string;
  hint?: string;
  tone?: "default" | "critical" | "major" | "minor" | "info";
}) {
  return (
    <div className="px-1 py-2">
      <div className="text-xs font-semibold text-fg-subtle">
        {label}
      </div>
      <div
        className={cn(
          "big-number mt-2",
          tone === "critical" && "text-sev-critical",
          tone === "major" && "text-sev-major",
          tone === "minor" && "text-sev-minor",
          tone === "info" && "text-fg",
        )}
      >
        {value}
      </div>
      {hint && <div className="mt-2 text-xs text-fg-muted">{hint}</div>}
    </div>
  );
}

/**
 * A small "?" button that opens a short explanation beside the words it
 * explains, and closes it again (a toggletip).
 *
 * Why it exists (the developer's request, 2026-11-16): the explanations of
 * "How sure" on Issues and of the Images tab were always-visible paragraphs,
 * and the developer wanted them out of the way, one press from the words
 * they explain. No existing component fitted: ``Disclosure`` is a full-width
 * section with a heading, too heavy beside one word, and the ``title`` hover
 * hints reach only a mouse.
 *
 * Opened by a press, not by hover. A hover-only tip never reaches keyboard
 * or touch users, and a tip that appears on hover must also be dismissable,
 * hoverable and persistent (SC 1.4.13 Content on Hover or Focus, Level AA).
 * This one stays open until the reader closes it: Escape, a second press,
 * or a press anywhere else.
 *
 * Built on the native HTML ``popover`` attribute and a ``popovertarget``
 * button (https://html.spec.whatwg.org/multipage/popover.html), native
 * HTML before ARIA (https://www.w3.org/TR/using-aria/#rule1): the browser
 * gives Escape and click-outside closing, and draws the panel in the top
 * layer, so a scrolling table region cannot cut it off. ``aria-expanded`` is
 * set as well, as the WAI-ARIA disclosure pattern does
 * (https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/), so every screen
 * reader hears "collapsed" or "expanded", not only those that already map
 * ``popovertarget`` to it. The panel follows the button in the page code,
 * so a screen reader reads it next. Focus stays on the button: there is
 * nothing to press inside.
 *
 * The button draws the Material Icons "help" symbol (a "?" in a circle;
 * https://fonts.google.com/icons, Apache License 2.0, inlined as SVG so no
 * icon package is added): outlined while closed, filled while open, so the
 * state shows in shape, not only colour (SC 1.4.1 Use of Color, Level A).
 * The developer asked for it over the first hand-drawn "?" (2026-11-16).
 * The icon is hidden from screen readers, and the button's name is its
 * screen-reader-only text, the whole question ("What does How sure
 * mean?"): words in the button, not an ``aria-label`` (AGENTS.md,
 * Interface language rule 8; WCAG technique C7). The icon is drawn in
 * ``currentColor``, so it follows forced colours and keeps the link
 * colour's contrast (SC 1.4.11 Non-text Contrast, Level AA).
 *
 * The target is 44px square (SC 2.5.5 Target Size (Enhanced), Level AAA),
 * with the icon centred in it. ``equivalent`` narrows it to 28px wide (still
 * 44px tall) so the icon sits close to the words it explains with even space
 * on both sides. It takes the id of a 44px control on the same page that
 * shows the same explanation: that is SC 2.5.5's "Equivalent" exception, and
 * the id goes on the button as ``data-target-equivalent`` so the target-size
 * test (tests/ui/test_wcag_aaa.py) checks that control instead. The How sure
 * header uses it: "What the labels mean" under the table says the same.
 *
 * The panel opens under the button, or over it when there is no room
 * below, and stays 16px inside the window, so at 320px it fits without
 * sideways scrolling (SC 1.4.10 Reflow, Level AA).
 */
export function HelpTip({
  question,
  equivalent,
  small = false,
  children,
  className,
}: {
  /** The button's name without its "?": "What does “How sure” mean". */
  question: string;
  /**
   * The id of a 44px control on the same page that shows the same
   * explanation. Given, the button is 28px wide instead of 44px (SC 2.5.5's
   * "Equivalent" exception; above).
   */
  equivalent?: string;
  /**
   * An 18px icon in a 24px-wide target (still 44px tall), for a table
   * header, where the 22px icon outweighed the 14px label beside it (the
   * developer's suggestion, 2026-11-16). Only with ``equivalent``: 24px is
   * SC 2.5.8 Target Size (Minimum)'s floor, and the 44px of SC 2.5.5 is
   * met by the equivalent control.
   */
  small?: boolean;
  children: ReactNode;
  className?: string;
}) {
  const id = useId();
  const button = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const el = panel.current;
    if (!el) return;
    const onToggle = (event: Event) => {
      const opening = (event as ToggleEvent).newState === "open";
      if (!opening) el.style.visibility = "hidden";
      setOpen(opening);
    };
    el.addEventListener("toggle", onToggle);
    return () => el.removeEventListener("toggle", onToggle);
  }, []);

  // A layout effect, so the panel is placed before the browser paints it.
  useLayoutEffect(() => {
    const el = panel.current;
    const anchor = button.current;
    if (!open || !el || !anchor) return;
    const margin = 16;
    const place = () => {
      const at = anchor.getBoundingClientRect();
      const width = el.offsetWidth;
      const height = el.offsetHeight;
      const left = Math.min(
        Math.max(margin, at.left + at.width / 2 - width / 2),
        window.innerWidth - width - margin,
      );
      const below = at.bottom + 4;
      const above = at.top - height - 4;
      const top = below + height > window.innerHeight - margin && above >= margin ? above : below;
      el.style.left = `${Math.max(margin, left)}px`;
      el.style.top = `${top}px`;
      el.style.visibility = "";
    };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open]);

  return (
    <>
      <button
        ref={button}
        type="button"
        popoverTarget={id}
        aria-expanded={open}
        data-target-equivalent={equivalent}
        className={cn(
          "group inline-flex min-h-target shrink-0 items-center justify-center rounded-xs align-middle focus-visible:outline-none focus-visible:shadow-focus",
          // Quiet at rest (umich-blue-soft, 7:1 on every surface it sits on;
          // styles.css), full strength on hover and while open, so the icon
          // never competes with the words it explains but answers a pointer.
          open ? "text-umich-blue" : "text-umich-blue-soft hover:text-umich-blue",
          equivalent ? (small ? "w-6" : "w-7") : "min-w-target",
          className,
        )}
      >
        {/* The whole question, "?" included: a screen reader reads it as
            the button's name. */}
        <span className="sr-only">{question}?</span>
        <svg
          aria-hidden
          viewBox="0 0 24 24"
          className={cn("shrink-0", equivalent && small ? "h-[1.125rem] w-[1.125rem]" : "h-[1.375rem] w-[1.375rem]")}
          fill="currentColor"
        >
          <path d={open ? HELP_FILLED : HELP_OUTLINED} />
        </svg>
      </button>
      <div
        ref={panel}
        id={id}
        popover="auto"
        // Hidden until placed, so it never shows a frame in the middle of the
        // window first (the browser's default spot for a popover).
        style={{ visibility: "hidden" }}
        className="m-0 w-[min(26rem,calc(100vw-2rem))] max-h-[min(70vh,36rem)] overflow-y-auto ax-pop rounded-xs border border-edge bg-surface-raised p-4 text-left text-sm font-normal normal-case leading-relaxed tracking-normal whitespace-normal text-fg shadow-raised [inset:auto]"
      >
        {children}
      </div>
    </>
  );
}

// Material Icons "help" and "help_outline" (Apache License 2.0).
const HELP_OUTLINED =
  "M11 18h2v-2h-2v2zm1-16C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm0 18c-4.41 0-8-3.59-8-8s3.59-8 8-8 8 3.59 8 8-3.59 8-8 8zm0-14c-2.21 0-4 1.79-4 4h2c0-1.1.9-2 2-2s2 .9 2 2c0 2-3 1.75-3 5h2c0-2.25 3-2.5 3-5 0-2.21-1.79-4-4-4z";
const HELP_FILLED =
  "M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 17h-2v-2h2v2zm2.07-7.75l-.9.92C13.45 12.9 13 13.5 13 15h-2v-.5c0-1.1.45-2.1 1.17-2.83l1.24-1.26c.37-.36.59-.86.59-1.41 0-1.1-.9-2-2-2s-2 .9-2 2H8c0-2.21 1.79-4 4-4s4 1.79 4 4c0 .88-.36 1.68-.93 2.25z";

/** Page header, breadcrumb + title + trailing actions. */
export function PageHeader({
  title,
  subtitle,
  crumbs,
  actions,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  crumbs?: { label: string; to?: string }[];
  actions?: ReactNode;
}) {
  return (
    <header className="mb-5">
      {crumbs && (
        // The trail is the page's orientation line, so it stays quiet until
        // you reach for it: ancestors are muted and only underline on hover,
        // and the current page is the one weighted item. Underlining every
        // crumb by default made the row compete with the <h1> beneath it.
        <nav
          aria-label="Breadcrumb"
          className="mb-1 text-xs font-medium text-fg-subtle"
        >
          {/* Each link is 44px tall, as in the top bar's trail (SC 2.5.5
              Target Size (Enhanced), Level AAA); they were the height of their
              words, 21px. The space under the trail is smaller by as much. */}
          <ol className="-mt-2.5 flex flex-wrap items-center gap-x-1.5">
            {crumbs.map((c, i) => (
              <li key={i} className="flex items-center gap-1.5">
                {c.to ? (
                  // Must be a Router <Link>, not a raw <a href>: the SPA is
                  // mounted under basename="/app", and a raw anchor would
                  // navigate to ``/scans`` (legacy Jinja UI) instead of the
                  // SPA's ``/app/scans`` route. Same goes for any internal
                  // breadcrumb target, always Link, never <a>.
                  <Link
                    className="inline-flex min-h-target min-w-target items-center rounded-2xs text-fg-muted no-underline hover:text-fg hover:underline hover:underline-offset-2"
                    to={c.to}
                  >
                    {c.label}
                  </Link>
                ) : (
                  <span
                    aria-current="page"
                    className="font-semibold text-fg"
                  >
                    {c.label}
                  </span>
                )}
                {i < crumbs.length - 1 && (
                  <ChevronRight
                    className="h-3.5 w-3.5 shrink-0 text-border-strong"
                    aria-hidden
                  />
                )}
              </li>
            ))}
          </ol>
        </nav>
      )}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="page-title">{title}</h1>
          {subtitle && (
            <p className="mt-2 max-w-measure text-sm leading-6 text-fg-muted">
              {subtitle}
            </p>
          )}
        </div>
        {actions && (
          <div className="flex flex-wrap items-center gap-2">{actions}</div>
        )}
      </div>
    </header>
  );
}

/**
 * Empty-state block, used when lists come back empty.
 *
 * `level` is the title's heading level: 2 inside a page that has its own
 * title, 1 when the empty state is the whole page (Not found), so every
 * page still has one level 1 heading (SC 1.3.1 Info and Relationships,
 * Level A, and SC 2.4.6 Headings and Labels, Level AA; axe
 * page-has-heading-one; October 2026 AAA audit).
 */
export function EmptyState({
  title,
  message,
  action,
  level = 2,
}: {
  title: string;
  message?: ReactNode;
  action?: ReactNode;
  level?: 1 | 2;
}) {
  const Heading = level === 1 ? "h1" : "h2";
  return (
    <Card className="flex flex-col items-center justify-center gap-2 px-6 py-12 text-center">
      <Heading className="section-title">{title}</Heading>
      {message && <p className="max-w-md text-sm text-fg-muted">{message}</p>}
      {action && <div className="mt-2">{action}</div>}
    </Card>
  );
}

/**
 * Shared chrome for ``Button`` and ``LinkButton`` so a primary <button>
 * and a primary <Link>-styled-as-button look identical.
 *
 * **Words.** Each one says what it does in its own text: a verb and an
 * object ("Cancel sign-in", "Filter issues") or the place it goes. Never a
 * bare "Cancel", "Done", "Read more" or "Download". The words are real text,
 * visible or screen-reader-only inside the control (WCAG technique C7), not
 * an `aria-label`: no ARIA is better than bad ARIA (W3C "Using ARIA", rule 1,
 * https://www.w3.org/TR/using-aria/#rule1). SC 2.4.4 Link Purpose (In
 * Context) and SC 2.4.6 Headings and Labels, both Level AA;
 * docs/plain-language.md rule 8. `tests/ui/test_control_text_purpose.py`
 * checks every screen. Keeping this in
 * one place is the single source of truth for action affordances, if a
 * designer changes "primary" to a different blue, both elements update.
 *
 * **Sizing.** Three sizes, all of which clear the WCAG 2.2 SC 2.5.5
 * (AAA, 44×44) floor. The `size` prop is therefore *visual emphasis*,
 * not a way to drop below the floor:
 *
 * - `lg`, primary page-level CTA. Use when there is exactly one
 *   "the thing the user came here to do" on a route ("Start crawl",
 *   "Start a new scan", "Save"). Larger type, more padding, stands out
 *   in the visual hierarchy.
 * - `md`, every other action. The default. Buttons in cards, table
 *   row actions, modal confirms, secondary affordances. Still 44×44.
 * - `sm`, *only* dense table cells where a 44px button would crowd
 *   the row layout. Pairs with `min-h-target` on the parent `<td>` so
 *   the *click target* is still 44×44 even though the chip is shorter.
 *   Use sparingly; if you reach for `sm`, double-check the layout
 *   actually needs it.
 *
 * **Why a baseline of `md` = 44px.** The Phase 1 baseline scan flagged
 * `py-1.5 text-sm` row buttons as ~30px tall, a SC 2.5.5 fail. The
 * earlier Phase 2 fix only addressed the checkbox; this sweep finishes
 * the job for the entire button surface.
 */
type Variant = "primary" | "secondary" | "danger" | "ghost";
type Size = "sm" | "md" | "lg";

const BUTTON_BASE =
  "inline-flex items-center justify-center gap-2 rounded-xs font-semibold transition-[background-color,border-color,box-shadow,transform] duration-150 ease-[var(--ease)] no-underline disabled:cursor-not-allowed disabled:opacity-60 motion-safe:active:scale-[0.97]";

const SIZE_CLASSES: Record<Size, string> = {
  // `sm` is sub-44px on its own, callers must wrap in a min-h-target cell
  // when used in tables. Documented above; not the default.
  sm: "px-3 py-1 text-xs",
  // `md` is the baseline, 44×44 hit target via min-h-target.
  md: "min-h-target px-5 py-2.5 text-sm",
  // `lg` is the primary-CTA size, 52px tall, larger type for visual weight.
  lg: "min-h-[52px] px-7 py-3 text-base",
};

/*
 * The main button is solid: navy in light mode, maize in dark
 * (--c-action, styles.css; the developer's choice, 2026-12-15),
 * so one thing on the screen is loud. It is flat: one colour, no gradient and
 * no shadow, like the pager's current page. It had a light down its face and a
 * shadow of its own colour for a day; the developer found that too much
 * (2026-12-16), and the fill alone already stands out 15:1 from a white card.
 * The others are a quiet fill that fits where they are
 * (`btn-quiet`). A button has a field's corners again (the developer found
 * pills too round, 2026-12-16), so shape does not tell the two apart. The
 * outline does: a field has one at 3:1 or more, a button has a fill and no
 * outline, and its words say what it does. `border-edge` is a
 * hairline that turns into a real outline in the contrast settings and
 * Windows High Contrast. A press shrinks the button by 3%, only for readers
 * who have not asked for less motion (SC 2.3.3 Animation from Interactions,
 * Level AAA).
 */
const VARIANT_CLASSES: Record<Variant, string> = {
  primary:
    "border border-action bg-action text-action-fg hover:border-action-hover hover:bg-action-hover",
  secondary: "btn-quiet border border-edge text-fg",
  danger:
    "border border-sev-critical bg-sev-critical text-fg-inverse shadow-sm hover:brightness-110",
  ghost:
    "border border-transparent bg-transparent text-fg hover:bg-surface-muted",
};

/**
 * Flat button variants.
 *
 * ``busy``: the button's own request is under way, or it has just come to
 * the end of what it steps through (FlaggedStepper). It looks and says that
 * it is not available, and a press does nothing, but it keeps focus. Use it, not
 * ``disabled``, while an answer is awaited: a browser takes focus away from a
 * disabled button, so when the answer was "no", the reader was left on
 * nothing, at the top of the page. With Orca (heard 2026-12-08), a report that
 * could not be deleted gave only "Reports · Axcess, document web", without the
 * error. ``disabled`` is for what cannot be done at all. SC 2.4.3 Focus Order
 * (Level A); WAI-ARIA APG, "Focusability of disabled controls"
 * (https://www.w3.org/WAI/ARIA/apg/practices/keyboard-interface/). Several
 * screens still do the same by hand, with ``aria-disabled`` and a check in
 * ``onClick``: prefer this.
 */
type ButtonProps = React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: Variant;
  size?: Size;
  busy?: boolean;
};
// forwardRef so callers that must move focus back to the trigger, a
// disclosure closing on Escape, for one, can hold the element itself
// instead of re-querying the DOM for it.
/**
 * A button's own classes, for a stand-in that must take exactly a button's
 * width without being one: the Reports table's hidden sizing rows
 * (routes/Scans.tsx, ``SizerRows``). Every real control uses ``Button``.
 */
export function buttonClasses(variant: Variant = "secondary", size: Size = "md"): string {
  return cn(BUTTON_BASE, SIZE_CLASSES[size], VARIANT_CLASSES[variant]);
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  function Button({ variant = "secondary", size = "md", busy = false, className, onClick, ...rest }, ref) {
    return (
      <button
        ref={ref}
        className={cn(buttonClasses(variant, size), busy && "cursor-not-allowed opacity-60", className)}
        {...(busy && { "aria-disabled": true })}
        // Also stops a busy submit button, and Enter in its form.
        onClick={busy ? (event) => event.preventDefault() : onClick}
        {...rest}
      />
    );
  },
);

/**
 * Internal styled link that LOOKS like a button. Always renders a Router
 * ``<Link>`` so the SPA basename is honored and the click is intercepted
 *, never a raw ``<a href>`` (which under ``basename="/app"`` would
 * silently navigate to the legacy Jinja UI).
 *
 * Use this anywhere a styled "go to another SPA route" affordance is
 * needed; reach for plain ``<Link>`` only when you need link styling
 * (an inline body link), and for ``<a target="_blank">`` only when the
 * destination is genuinely external.
 */
type LinkButtonProps = ComponentPropsWithoutRef<typeof Link> & {
  variant?: Variant;
  size?: Size;
};
export function LinkButton({
  variant = "secondary",
  size = "md",
  className,
  ...rest
}: LinkButtonProps) {
  return (
    <Link
      data-button
      className={cn(
        BUTTON_BASE,
        SIZE_CLASSES[size],
        VARIANT_CLASSES[variant],
        className,
      )}
      {...rest}
    />
  );
}

/**
 * Button-styled <a> that escapes the React-Router basename trap.
 *
 * The SPA is mounted at ``basename="/app"``, which means
 * ``<Link to="/api/scans/.../export/csv">`` rewrites to
 * ``/app/api/scans/.../export/csv``, a path React Router doesn't
 * recognize, so the user sees a 404 page instead of the file. Even
 * ``reloadDocument`` doesn't help because the URL prefix has already
 * been applied by the time the browser navigates.
 *
 * For *server* paths that aren't part of the SPA's route tree
 * (everything under ``/api/*`` and the legacy ``/scans/*`` Jinja
 * routes), use this component, not :func:`LinkButton`. The plain
 * ``<a>`` makes a real browser request to the absolute URL, which
 * hits FastAPI's export route directly and triggers the download.
 */
type DownloadLinkProps = ComponentPropsWithoutRef<"a"> & {
  variant?: Variant;
  size?: Size;
};
export function DownloadLink({
  variant = "secondary",
  size = "md",
  className,
  download = true,
  children,
  ...rest
}: DownloadLinkProps) {
  return (
    <a
      data-button
      className={cn(
        BUTTON_BASE,
        SIZE_CLASSES[size],
        VARIANT_CLASSES[variant],
        className,
      )}
      // `download` defaults to true because every current call site is
      // an export endpoint that returns Content-Disposition:
      // attachment. Pass ``download={false}`` if you need a styled link
      // that opens the response in the tab instead of downloading.
      {...(download ? { download: "" } : {})}
      {...rest}
    >
      {children}
    </a>
  );
}

/**
 * Button-styled <a> to a genuinely external destination.
 *
 * Distinct from :func:`DownloadLink` (same-origin server paths) and
 * :func:`LinkButton` (SPA routes): this one always opens a new tab and
 * always carries ``rel="noopener noreferrer"``, so the destination can
 * never reach back into this window. In the packaged desktop app the
 * Electron shell intercepts these and hands the URL to the system
 * browser, which is why the href must be http(s).
 *
 * Pass ``aria-label`` whenever the visible text is hidden at small
 * widths, and include ``OPENS_NEW_WINDOW`` from lib/terms in it ("opens in
 * a new tab", or "opens in your web browser" in the desktop app), the new window is a
 * change of context the user should hear about before they activate it
 * (WCAG 3.2.5).
 */
type ExternalLinkButtonProps = ComponentPropsWithoutRef<"a"> & {
  variant?: Variant;
  size?: Size;
};
export function ExternalLinkButton({
  variant = "secondary",
  size = "md",
  className,
  children,
  ...rest
}: ExternalLinkButtonProps) {
  return (
    <a
      data-button
      className={cn(
        BUTTON_BASE,
        SIZE_CLASSES[size],
        VARIANT_CLASSES[variant],
        className,
      )}
      target="_blank"
      rel="noopener noreferrer"
      {...rest}
    >
      {children}
    </a>
  );
}

/**
 * Collapsible section with a caret, a heading-level toggle, and an
 * expanded-state background.
 *
 * We use a controlled ``useState`` toggle rather than the browser-native
 * ``<details>`` element for the same reason ``GroupedFindings`` does:
 * the surrounding components are already React, and mixing imperative
 * DOM state with React state is a footgun. Native ``<details>`` also
 * gives no way to style the open state of the summary row or to swap the
 * marker for our own caret, which is exactly the affordance users told
 * us was missing, nothing on the row said "this can be clicked" or
 * "this is now open".
 *
 * **The panel is always mounted and hidden with the ``hidden``
 * attribute, never conditionally rendered.** ``aria-controls`` must point
 * at an element that exists, or axe fails ``aria-valid-attr-value`` on
 * every page that ships a closed disclosure.
 */
export function Disclosure({
  id,
  title,
  headingLevel = 2,
  defaultOpen = false,
  open: controlledOpen,
  onOpenChange,
  icon,
  meta,
  metaInline = false,
  className,
  children,
}: {
  id: string;
  title: string;
  /** 4 for a disclosure inside a level 3 section (Coverage's criterion panel). */
  headingLevel?: 2 | 3 | 4;
  defaultOpen?: boolean;
  /**
   * Controlled mode, for a parent that must open the panel itself (a form
   * whose error alert links to a field inside it). Omit both to let the
   * disclosure keep its own state.
   */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  icon?: ReactNode;
  /**
   * A short status shown at the right end of the header row ("3 of 4 on").
   * It sits beside the button, not inside it, so the button's accessible
   * name stays the title alone; give it its own text for a screen reader.
   */
  meta?: ReactNode;
  /**
   * Show ``meta`` right after the title, inside the button, instead of at
   * the row's far end. For a count that says how much the title holds
   * ("Scan evidence 9 occurrences"): at the far end of a wide row it sat
   * apart from the words it counts and was missed (the developer's
   * request, 2026-11-27; NN/g, "Proximity Principle in Visual Design",
   * https://www.nngroup.com/articles/gestalt-proximity/, paraphrased:
   * people read things far apart as unrelated). Inside the button it is
   * part of the button's name, so a screen reader hears the count with
   * the title; give it plain words, no symbols.
   */
  metaInline?: boolean;
  className?: string;
  children: ReactNode;
}) {
  const [uncontrolledOpen, setUncontrolledOpen] = useState(defaultOpen);
  const open = controlledOpen ?? uncontrolledOpen;
  const setOpen = (update: (value: boolean) => boolean) => {
    const next = update(open);
    if (controlledOpen === undefined) setUncontrolledOpen(next);
    onOpenChange?.(next);
  };
  const buttonId = `${id}-button`;
  const panelId = `${id}-panel`;

  return (
    <div className={cn("ax-panel", className)}>
      {/* The header's fill takes the box's own corners (inherit), so it
          follows them whatever they are: rounded on its own, square as a
          middle row of a stack (ReportNote), rounded on one side as a
          stack's first or last row. All four while closed; only the top two
          while open, where it meets the content under it. */}
      {/* The row wraps: when the title on one line and the meta do not both
          fit, the meta drops to a line of its own, level with the title's
          words. It could not wrap or shrink until December 2026, so at 320px
          on Coverage the meta ("On in a new scan", "All criteria it has rules
          for") was drawn over the title and ran out of the card (SC 1.4.10
          Reflow, Level AA). The title asks for its own width first (`flex-auto`,
          not `flex-1`, which asks for none and so never wraps). Rejected:
          hiding the meta on a phone, which drops a fact. */}
      <div
        className={cn(
          "flex flex-wrap items-center",
          open ? "rounded-t-[inherit] bg-surface-subtle" : "rounded-[inherit] hover:bg-surface-subtle",
        )}
      >
      {createElement(
        `h${headingLevel}`,
        { className: "m-0 min-w-0 max-w-full flex-auto" },
        <button
          type="button"
          id={buttonId}
          aria-expanded={open}
          aria-controls={panelId}
          onClick={() => setOpen((v) => !v)}
          className="flex min-h-target w-full items-center gap-2 rounded-xs px-5 py-3 text-left text-sm font-semibold text-fg"
        >
          {/* One caret, rotated when open: the turn is the only motion and
              the state is also in aria-expanded and the panel itself. */}
          <ChevronRight
            className={cn(
              "h-4 w-4 shrink-0 text-fg-subtle transition-transform duration-200 motion-reduce:transition-none",
              open && "rotate-90",
            )}
            aria-hidden
          />
          {icon}
          {/* The title must be this button's only text node: the UI tests
              address it both by exact text and by accessible name. An
              inline meta is a second span after it. */}
          <span>{title}</span>
          {/* The space keeps the title and count apart in the button's
              name ("Scan evidence 9 occurrences"); the gap does it on screen. */}
          {meta && metaInline && (
            <>
              {" "}
              <span className="text-xs font-semibold text-fg-subtle">{meta}</span>
            </>
          )}
        </button>,
      )}
      {/* 44px in from the left: where the title's words start, after the
          button's padding and caret. */}
      {meta && !metaInline && (
        <div className="min-w-0 max-w-full pb-3 pl-11 pr-3 text-xs font-semibold text-fg-subtle sm:py-1 sm:pr-4">
          {meta}
        </div>
      )}
      </div>
      <div
        id={panelId}
        role="region"
        aria-labelledby={buttonId}
        hidden={!open}
        className="px-5 py-4"
      >
        {children}
      </div>
    </div>
  );
}

/**
 * The header of a card that holds one group (a rule, a kind of image): press
 * it to show or hide the group's table. `children` names the group, with its
 * chips; `facts` is how much it holds, at the far end while there is room.
 *
 * Everything in it wraps, and the caret keeps its place in front of the first
 * line. The two screens that use it had a copy each whose chips and names could
 * not wrap, so at 320px the WCAG number and the end of a rule's name were cut
 * off by the card (SC 1.4.10 Reflow, Level AA); one component fixes both. The
 * focus ring sits inside the button (`focus-inset`), because these cards clip
 * what is outside them, a ring included (SC 2.4.7 Focus Visible, Level AA).
 *
 * The button is in a heading, as on Issues (Disclosure) and in the WAI-ARIA
 * APG accordion pattern: someone who moves by heading found the page's title
 * and none of its groups (heard with Orca, 2026-12-08). SC 1.3.1 Info and
 * Relationships (Level A).
 *
 * `Disclosure` was considered: its button holds a plain title and its panel is
 * always in the page, which here is a table of occurrences for every rule.
 */
export function GroupToggle({
  open,
  onToggle,
  facts,
  children,
}: {
  open: boolean;
  onToggle: () => void;
  facts: ReactNode;
  children: ReactNode;
}) {
  return (
    <h2>
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        className="focus-inset flex min-h-target w-full items-start gap-3 rounded-[7px] px-4 py-3 text-left hover:bg-surface-muted"
      >
        <ChevronRight
          className={cn(
            "mt-1 h-4 w-4 shrink-0 text-fg-subtle transition-transform duration-200 motion-reduce:transition-none",
            open && "rotate-90",
          )}
          aria-hidden
        />
        <span className="flex min-w-0 flex-1 flex-wrap items-center justify-between gap-x-3 gap-y-1.5">
          <span className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1.5">{children}</span>
          <span className="text-sm text-fg-muted">{facts}</span>
        </span>
      </button>
    </h2>
  );
}

/**
 * Alt-attribute pill (missing / empty / authored), Siteimprove-style tag.
 *
 * Authored alt text is cut to one line by default, for a list whose rows have
 * a fixed height (the Images page). `wrap` shows all of it instead, over as
 * many lines as it needs. Use it wherever the row can grow: the alt text is
 * the evidence being judged, and cut text is shown whole only in a tooltip on
 * mouse hover, which keyboard and touch users never see (SC 1.4.13 Content on
 * Hover or Focus, Level AA, paraphrased: hover content must also be reachable
 * by focus). In a table, unwrapped text also widens its column to the whole
 * sentence, squeezing the other columns and scrolling the table sideways.
 */
export function AltTag({ value, wrap = false }: { value: string | null; wrap?: boolean }) {
  if (value === null) {
    return (
      <span className="inline-flex items-center rounded-xs border border-edge bg-sev-critical-bg px-2.5 py-0.5 text-2xs font-semibold text-sev-critical">
        No alt text
      </span>
    );
  }
  if (value === "") {
    return (
      <span className="inline-flex items-center rounded-xs border border-edge bg-fg/[0.07] px-2.5 py-0.5 font-mono text-2xs text-fg-muted">
        alt=&quot;&quot;
      </span>
    );
  }
  return (
    <span
      className={cn("block max-w-full text-xs text-fg", wrap ? "break-words" : "truncate")}
      title={wrap ? undefined : value}
    >
      &ldquo;{value}&rdquo;
    </span>
  );
}

/**
 * Color-coded scan status. Unlike findings (where status is workflow and we
 * stay neutral), scan status is operational state, running scans want a
 * "live" pulse, failures want red, interrupted wants amber. This is the
 * only place in the SPA we color-code status.
 *
 * Color is paired with text and an aria-label so screen readers and
 * deuteranopes get the same signal.
 */
const SCAN_STATUS_CLASS: Record<ScanStatus, string> = {
  // The words are plain text: blue words on the blue tint were 6.4:1 over a
  // highlighted row in the dark theme (SC 1.4.6, Level AAA, asks 7:1).
  running: "bg-umich-blue/10 text-fg animate-pulse",
  completed: "bg-fg/[0.07] text-fg-muted",
  failed: "bg-sev-critical-bg text-sev-critical",
  interrupted: "bg-sev-major-bg text-sev-major",
};
export function ScanStatusBadge({
  value,
  canContinue,
  waiting,
}: {
  value: ScanStatus;
  canContinue?: boolean;
  /** Running, but waiting for its site to answer (`waiting_for_connection`). */
  waiting?: boolean;
}) {
  // "Not finished" keeps the interrupted amber: it is the same state seen
  // from the reader's side, one that Continue scan can carry on.
  // "Waiting for connection" takes the amber too, without the running
  // pulse: the pulse says pages are moving, and none are until the site
  // answers. Rejected: keeping the blue pulse, which reads as progress
  // while the scan is held. The words, not the colour, tell it from
  // "Stopped" (SC 1.4.1 Use of Color, Level A).
  const held = value === "running" && waiting;
  const label = scanStatusLabel(value, canContinue, waiting);
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-xs border border-edge px-2.5 py-0.5 text-2xs font-semibold",
        held ? SCAN_STATUS_CLASS.interrupted : SCAN_STATUS_CLASS[value],
      )}
    >
      {/* Real text, not an `aria-label`: a plain span cannot have a name, and
          screen readers differ on whether they say one (SC 4.1.2). */}
      <span className="sr-only">Scan status: </span>
      {label}
    </span>
  );
}

/**
 * Accessible checkbox, promoted out of NewScan for reuse.
 *
 * **Why a custom component over a styled native input.**
 * The audit baseline scan flagged the New-Scan form's native checkboxes
 * as 13×13 px, failing WCAG 2.2 SC 2.5.8 (AA, 24×24) and the AAA
 * SC 2.5.5 (44×44). This component keeps the *visual* control at 22 px
 * (recognisable as a checkbox; respects platform conventions) but makes
 * the *whole label row* a 44 px hit target by wrapping the input in a
 * tall `<label>` with sufficient padding. Click-the-label semantics are
 * native browser behavior, so screen-reader and keyboard users get the
 * same affordance as pointer users.
 *
 * **Variants.**
 * - `tone="warning"`: when checked, renders a soft amber surface to
 *   reinforce that the option has a real consequence (used for
 *   "Ignore robots.txt"). Color is reinforcement, never the only signal,
 *   the label text and the optional `hint` carry the actual meaning.
 *
 * **Focus.** Uses the global `focus-visible:` outline (solid UMich Blue,
 * 3 px). Don't add a per-component ring, single source of truth keeps
 * focus consistent across every interactive element.
 */
export function Checkbox({
  checked,
  onChange,
  label,
  hint,
  tone = "neutral",
  id,
  name,
  disabled = false,
  describedBy,
  error,
}: {
  checked: boolean;
  onChange: (v: boolean) => void;
  label: string;
  hint?: ReactNode;
  tone?: "neutral" | "warning";
  id?: string;
  name?: string;
  disabled?: boolean;
  /**
   * Id of an element that explains the consequence of ticking this box,
   * for the authorization checkbox, the note describing what the visible
   * browser does during sign-in. Joined with the `hint`'s own id: both are
   * descriptions, read on request, never part of the name.
   */
  describedBy?: string;
  /** A problem with this choice, shown under the row and announced. */
  error?: string;
}) {
  const showWarning = tone === "warning" && checked;
  // The hint sits inside the label, so a press on it ticks the box, and a
  // label's whole text is the accessible name, which made every row's name a
  // paragraph. `aria-labelledby` names the box by the label's own words, and
  // the hint is only its description, the same relationship `describedBy`
  // always had. (An earlier version of this comment said so, but the code did
  // not: Orca read all of "I will sign in with a test account…", 60 words, as
  // the name; heard 2026-12-08.) SC 4.1.2 Name, Role, Value (Level A).
  const generatedId = useId();
  const inputId = id ?? generatedId;
  const labelId = `${inputId}-label`;
  const hintId = `${inputId}-hint`;
  const errorId = `${inputId}-error`;
  const description = [hint ? hintId : null, error ? errorId : null, describedBy]
    .filter(Boolean)
    .join(" ");
  return (
    <div className="min-w-0">
    <label
      htmlFor={inputId}
      className={cn(
        // Full-row hit target: SC 2.5.5 AAA (44×44).
        "group flex min-h-target items-start gap-3 rounded-xs border border-transparent px-2 py-2 text-sm",
        disabled
          ? "cursor-not-allowed opacity-60"
          : "cursor-pointer hover:bg-surface-muted",
        showWarning && "border-sev-major/60 bg-sev-major-bg/40",
      )}
    >
      <input
        type="checkbox"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
        id={inputId}
        name={name}
        disabled={disabled}
        aria-labelledby={labelId}
        aria-invalid={error ? true : undefined}
        aria-describedby={description || undefined}
        // 22×22 visual control. Padding on the parent label provides the
        // 44×44 hit zone. Border-strong gives 3:1 or more against every
        // surface for the unchecked state, SC 1.4.11 (Level AA).
        className={cn(
          "mt-0.5 h-[22px] w-[22px] shrink-0 rounded-2xs",
          disabled ? "cursor-not-allowed" : "cursor-pointer",
          "border-2 border-border-strong bg-surface",
          "checked:border-umich-blue checked:bg-umich-blue",
          "focus:outline-none",
          // Focus ring is the global one; we just need to suppress the
          // double-ring that Tailwind's default `focus:ring` would draw.
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-umich-blue focus-visible:ring-offset-2",
        )}
      />
      <span className="flex flex-col gap-0.5 text-fg">
        <span id={labelId} className="leading-snug">{label}</span>
        {hint && (
          <span id={hintId} className="text-xs text-fg-muted">
            {hint}
          </span>
        )}
      </span>
    </label>
    {error && (
      <p id={errorId} role="alert" className="ml-[42px] mt-0.5 text-xs font-semibold text-sev-major">
        {error}
      </p>
    )}
    </div>
  );
}

/**
 * PageLink, standardized rendering for "open this page's in-app inspector."
 * Used everywhere a page URL surfaces.
 *
 * Visual contract:
 *   • Primary affordance: page title (or URL when title is missing) is the
 *     link, and it opens the IN-APP page/DOM inspector, it no longer sends
 *     the reviewer to the live site in a new tab. The inspector re-renders
 *     the page and (when ``selector``/``issue`` is supplied) outlines the
 *     flagged element, and it shows the loaded DOM.
 *   • Secondary affordances (small, muted): "open live page ↗" for the rare
 *     case the reviewer wants the real site, and "stored evidence" for the
 *     in-app /pages/{id} view (findings + image thumbnails).
 *   • ``origin`` / ``context`` / ``backTo`` travel to the inspector so the
 *     reviewer always knows which view they came from and how to return.
 *
 * Centralizing this is what makes the link-sweep durable, every route that
 * shows a page URL uses <PageLink> and inherits the contract.
 */
/** One option in a {@link Select}. */
export type SelectOption = {
  value: string;
  label: string;
  disabled?: boolean;
  /**
   * Shown before the label, in the list and in the closed box while chosen,
   * such as a status chip. It is read as part of the option's name, so its
   * meaning must be in its words, never in its color alone.
   */
  badge?: ReactNode;
  /**
   * A second, quieter line under the label, in the open list only: what helps
   * a reader choose but would make the closed box long ("4 occurrences. Click
   * “Menu”."). It is read as part of the option's name, after the label.
   */
  detail?: string;
};

/** How long a pause ends a type-to-find run, matching platform selects. */
const TYPEAHEAD_RESET_MS = 500;

/**
 * The app's dropdown for choosing a value.
 *
 * Built as the WAI-ARIA APG *select-only combobox*, drawn like the Export
 * panel so every dropdown in the app reads as one family.
 *
 * This replaced a native `<select>`. The native control was kept for as long
 * as it could be, because the platform gets keyboard, typeahead, and focus
 * right for free and custom listboxes are a routine source of the defects
 * this tool exists to find. It could not stay: its open list is drawn by the
 * OS, so it can neither match Export nor carry a status chip on an option
 * (the inspector marks page states whose element is gone). Everything the
 * native control did is therefore owned here and pinned by browser tests:
 *
 * - Focus never leaves the trigger; the highlighted option is conveyed with
 *   `aria-activedescendant`, and the trigger's text is the chosen value.
 * - Closed: Down, Up, Enter, and Space open the list on the chosen option;
 *   Home and End open it on the first or last; typing opens it on a match.
 * - Open: Up and Down move, Home, End, Page Up, and Page Down jump, Enter and
 *   Space choose, Escape closes without choosing, and Tab chooses the
 *   highlighted option and moves on, as the APG pattern specifies. Typing
 *   jumps to the next option starting with what was typed.
 * - Pointer: clicking an option chooses it; clicking away or focus leaving
 *   the trigger closes the list.
 *
 * `label` is always rendered and always associated. Pass `hideLabel` for a
 * control whose meaning is already obvious from its surroundings; the name
 * stays available to a screen reader rather than being dropped. The trigger
 * is named by `aria-labelledby` pointing at the label, as the APG example
 * does, as well as by the label's `for`: a `<label>` naming a button that
 * carries `role="combobox"` is not read the same way by every browser and
 * checker, and Siteimprove Alfa found the Inspector's page-state picker
 * unnamed (SC 4.1.2 Name, Role, Value, Level A; October 2026 AAA audit).
 *
 * `stacked` puts the label above rather than beside it, for a filter bar of
 * several controls where inline captions would eat the width the values need.
 * `stacked="when-narrow"` puts it beside the box when both fit on one line,
 * and above it when they do not (the row wraps). It follows the width the
 * control has, not the window's: a control in a narrow column of a wide
 * window wraps too, which a screen-width breakpoint would get wrong. The
 * label is the same element in the same place in the reading order either
 * way; only where it is drawn changes (SC 1.4.10 Reflow, Level AA). Used on
 * Compare reports (routes/CompareReports.tsx), whose panels can be anything
 * from about 300 to 1000 pixels wide, and for the status lists, whose longest
 * option does not fit beside its label on a phone.
 *
 * `hint` sits between the label and the control and is wired to
 * `aria-describedby`, so the explanation a sighted user reads before choosing
 * is announced to everyone else as part of the same control.
 *
 * `data-value` on the trigger and on each option carries the raw value, so
 * tests and tooling can pick an option without depending on its wording.
 *
 * `busy` is `Button`'s: the choice is being saved, so the box cannot be
 * opened, but it keeps focus. With `disabled`, a status saved from a table row
 * left the reader on nothing (heard with Orca, 2026-12-08). SC 2.4.3 Focus
 * Order (Level A).
 *
 * An option's `detail` is its second line, in the open list only (2026-12-17,
 * for the page inspector's Page state list): the box stays as short as the
 * label, and the list still says everything a reader needs to choose (SC
 * 2.4.6 Headings and Labels, Level AA). It is in the option's own text, so a
 * screen reader hears it with the label. A list with details stops at 34rem
 * and wraps, so one long line does not make it as wide as the window.
 */
export function Select({
  label,
  hideLabel = false,
  stacked = false,
  hint,
  value,
  onChange,
  options,
  id,
  className,
  disabled = false,
  busy = false,
  "aria-describedby": extraDescribedBy,
}: {
  label: string;
  hideLabel?: boolean;
  stacked?: boolean | "when-narrow";
  hint?: ReactNode;
  value: string;
  onChange: (value: string) => void;
  options: SelectOption[];
  id?: string;
  className?: string;
  disabled?: boolean;
  busy?: boolean;
  "aria-describedby"?: string;
}) {
  const generated = useId();
  const triggerId = id ?? generated;
  const hintId = `${triggerId}-hint`;
  const listId = `${triggerId}-list`;
  const labelId = `${triggerId}-label`;
  const optionId = (index: number) => `${triggerId}-option-${index}`;
  const describedBy = [hint ? hintId : null, extraDescribedBy].filter(Boolean).join(" ");

  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const typeahead = useRef({ text: "", at: 0 });

  const selectedIndex = options.findIndex((option) => option.value === value);
  const selected = selectedIndex >= 0 ? options[selectedIndex] : undefined;
  const enabled = (index: number) =>
    index >= 0 && index < options.length && !options[index].disabled;
  /** The nearest enabled option ``distance`` steps from ``from``, clamped. */
  const move = (from: number, distance: number) => {
    const direction = distance < 0 ? -1 : 1;
    let target = from;
    let remaining = Math.abs(distance);
    for (let i = from + direction; i >= 0 && i < options.length && remaining > 0; i += direction) {
      if (enabled(i)) {
        target = i;
        remaining -= 1;
      }
    }
    return target;
  };
  const first = () => move(-1, 1);
  const last = () => move(options.length, -1);

  const openAt = (index: number) => {
    if (busy) return;
    setActive(enabled(index) ? index : first());
    setOpen(true);
  };
  const choose = (index: number) => {
    setOpen(false);
    if (enabled(index) && options[index].value !== value) onChange(options[index].value);
  };

  /** The next option whose label starts with what has been typed. */
  const findTyped = (key: string, from: number) => {
    const now = Date.now();
    const run = typeahead.current;
    run.text = now - run.at > TYPEAHEAD_RESET_MS ? key : run.text + key;
    run.at = now;
    // Repeating one letter cycles through the options that start with it.
    const repeated = [...run.text].every((char) => char === run.text[0]);
    const needle = (repeated ? run.text[0] : run.text).toLowerCase();
    const start = repeated || run.text.length === 1 ? from + 1 : from;
    for (let offset = 0; offset < options.length; offset += 1) {
      const index = (start + offset + options.length) % options.length;
      if (enabled(index) && options[index].label.toLowerCase().startsWith(needle)) return index;
    }
    return -1;
  };

  useEffect(() => {
    if (!open || active < 0) return;
    document.getElementById(`${triggerId}-option-${active}`)?.scrollIntoView({ block: "nearest" });
  }, [open, active, triggerId]);

  const onKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>) => {
    const { key } = event;
    const printable = key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey;
    // Any other key ends a type-to-find run, so "n", Home, "i" finds "i".
    if (!printable && !["Shift", "Control", "Alt", "Meta"].includes(key)) {
      typeahead.current = { text: "", at: 0 };
    }
    if (!open) {
      if (["ArrowDown", "ArrowUp", "Enter", " "].includes(key)) {
        event.preventDefault();
        openAt(selectedIndex);
      } else if (key === "Home") {
        event.preventDefault();
        openAt(first());
      } else if (key === "End") {
        event.preventDefault();
        openAt(last());
      } else if (printable) {
        const match = findTyped(key, selectedIndex);
        if (match >= 0) openAt(match);
      }
      return;
    }
    // A space inside a type-to-find run is part of the text, not a choice.
    const typing = Date.now() - typeahead.current.at <= TYPEAHEAD_RESET_MS;
    if (key === "ArrowDown") {
      event.preventDefault();
      setActive(move(active, 1));
    } else if (key === "ArrowUp") {
      event.preventDefault();
      if (event.altKey) choose(active);
      else setActive(move(active, -1));
    } else if (key === "Home") {
      event.preventDefault();
      setActive(first());
    } else if (key === "End") {
      event.preventDefault();
      setActive(last());
    } else if (key === "PageDown") {
      event.preventDefault();
      setActive(move(active, 10));
    } else if (key === "PageUp") {
      event.preventDefault();
      setActive(move(active, -10));
    } else if (key === "Enter" || (key === " " && !typing)) {
      event.preventDefault();
      choose(active);
    } else if (key === "Escape") {
      // Handled here, so a page-level Escape handler does not also fire.
      event.preventDefault();
      event.stopPropagation();
      setOpen(false);
    } else if (key === "Tab") {
      choose(active);
    } else if (printable) {
      const match = findTyped(key, active);
      if (match >= 0) setActive(match);
    }
  };

  return (
    <div
      className={cn(
        "min-w-0",
        stacked === "when-narrow"
          ? "inline-flex flex-wrap items-center gap-x-2 gap-y-1"
          : stacked
            ? "flex flex-col gap-1"
            : "inline-flex items-center gap-2",
        className,
      )}
    >
      <label
        id={labelId}
        htmlFor={triggerId}
        className={cn(
          "shrink-0 font-semibold text-fg",
          stacked === true ? "text-xs text-fg-subtle" : "text-sm",
          hideLabel && "sr-only",
        )}
      >
        {label}
      </label>
      {hint && (
        <p id={hintId} className="text-xs text-fg-muted">
          {hint}
        </p>
      )}
      <div className="relative min-w-0">
        <button
          id={triggerId}
          type="button"
          role="combobox"
          aria-haspopup="listbox"
          aria-expanded={open}
          aria-controls={listId}
          aria-activedescendant={open && active >= 0 ? optionId(active) : undefined}
          aria-labelledby={labelId}
          aria-describedby={describedBy || undefined}
          data-value={value}
          disabled={disabled}
          aria-disabled={busy || undefined}
          onClick={() => (open ? setOpen(false) : openAt(selectedIndex))}
          onKeyDown={onKeyDown}
          // Clicks in the list keep focus here (see its onMouseDown), so a
          // blur means focus really went elsewhere.
          onBlur={() => setOpen(false)}
          className="min-h-target w-full rounded-xs border border-border-strong bg-surface py-2.5 pl-3 pr-9 text-left text-sm font-semibold text-fg transition-colors hover:border-umich-blue hover:bg-surface-muted disabled:cursor-not-allowed disabled:opacity-60 aria-disabled:cursor-not-allowed aria-disabled:opacity-60"
        >
          {/* Every option is laid out invisibly in the same cell, so the box
              is as wide as its longest option, as a native select is, and
              does not change width with each choice. Clipped: in a narrow card
              the longest one ("Not a problem (false positive)") is wider than
              the box, and unseen as it is, it made the whole page scroll
              sideways at 320px (SC 1.4.10 Reflow, Level AA). The one column may
              be narrower than its words: there, the chosen option takes a
              second line. It ended in dots, or ran behind the arrow, so with
              wider text spacing the Compare reports lists showed "Report #4,
              December 1…" (SC 1.4.12 Text Spacing, Level AA). */}
          <span className="grid grid-cols-[minmax(0,1fr)] overflow-hidden">
            {options.map((option) => (
              <span
                key={option.value}
                aria-hidden
                className="invisible col-start-1 row-start-1 flex items-center gap-2 whitespace-nowrap"
              >
                {option.badge}
                {option.label}
              </span>
            ))}
            <span className="col-start-1 row-start-1 flex min-w-0 items-center gap-2">
              {selected?.badge}
              <span className="min-w-0">{selected?.label ?? ""}</span>
            </span>
          </span>
        </button>
        <ChevronDown
          className="pointer-events-none absolute right-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-muted"
          aria-hidden
        />
        {/* The Export panel's surface. Not focusable: focus stays on the
            trigger, and mousedown is cancelled so clicking an option or the
            scrollbar does not blur it. */}
        <ul
          id={listId}
          role="listbox"
          aria-labelledby={labelId}
          hidden={!open}
          onMouseDown={(event) => event.preventDefault()}
          className={cn(
            "absolute left-0 z-30 mt-1.5 max-h-80 w-max min-w-full ax-pop overflow-auto rounded-xs border border-edge bg-surface-raised p-2 shadow-raised",
            options.some((option) => option.detail)
              ? "max-w-[min(34rem,calc(100vw-4rem))]"
              : "max-w-[calc(100vw-2rem)]",
          )}
        >
          {options.map((option, index) => (
            // Keyboard selection lives on the trigger, which keeps focus and
            // points here with aria-activedescendant; options are never focused.
            // eslint-disable-next-line jsx-a11y/click-events-have-key-events
            <li
              key={option.value}
              id={optionId(index)}
              role="option"
              aria-selected={index === selectedIndex}
              aria-disabled={option.disabled || undefined}
              data-value={option.value}
              onClick={() => enabled(index) && choose(index)}
              onMouseMove={() => enabled(index) && index !== active && setActive(index)}
              className={cn(
                "flex min-h-target cursor-pointer items-center gap-2 rounded-2xs px-3 py-2 text-sm text-fg",
                index === active && "bg-surface-muted outline outline-2 -outline-offset-2 outline-umich-blue",
                index === selectedIndex && "font-semibold",
                option.disabled && "cursor-not-allowed opacity-60",
              )}
            >
              <Check
                className={cn(
                  "h-3.5 w-3.5 shrink-0",
                  index === selectedIndex ? "text-umich-blue" : "invisible",
                )}
                aria-hidden
              />
              {option.badge}
              {option.detail ? (
                <span className="min-w-0">
                  {option.label}
                  <span className="sr-only">. </span>
                  <span className="block text-xs font-normal text-fg-muted">{option.detail}</span>
                </span>
              ) : (
                <span>{option.label}</span>
              )}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

/**
 * Add the "you came from here" pair to an in-app path.
 *
 * ``origin``/``back`` are what the topbar breadcrumb turns into a parent crumb
 * (see ReportCrumb), and that crumb is the only way back in the desktop app,
 * which has no browser back button. Existing query and hash are preserved, and
 * an off-app target is returned untouched: `back` is only honoured for
 * absolute in-app paths, so there is nothing to gain by decorating one.
 */
export function withReturnTrail(to: string, origin?: string, backTo?: string): string {
  if (!origin || !backTo || !to.startsWith("/") || to.startsWith("//")) return to;
  const [beforeHash, ...hashParts] = to.split("#");
  const hash = hashParts.length ? `#${hashParts.join("#")}` : "";
  const [path, query = ""] = beforeHash.split("?");
  const params = new URLSearchParams(query);
  params.set("origin", origin);
  params.set("back", backTo);
  return `${path}?${params.toString()}${hash}`;
}

/**
 * Path to a page's stored evidence, carrying the view it was opened from.
 *
 * ``origin``/``back`` are what the topbar breadcrumb reads to draw the parent
 * crumb (see ReportCrumb). Without them the trail on Page evidence stops at
 * ``Reports › site › Page evidence``, and in the desktop app — which has no
 * browser back button — there is then no way back to Issues at all. So every
 * link into stored evidence carries its origin, the same contract the
 * inspector links already follow.
 */
export function pageEvidencePath({
  scanId,
  pageId,
  origin,
  backTo,
  hash,
}: {
  scanId: number;
  pageId: number;
  origin?: string;
  backTo?: string;
  /** Fragment to append, e.g. ``"#finding-12"``; query comes first. */
  hash?: string;
}): string {
  const params = new URLSearchParams();
  if (origin) params.set("origin", origin);
  if (backTo) params.set("back", backTo);
  const qs = params.toString();
  return `/scans/${scanId}/pages/${pageId}${qs ? `?${qs}` : ""}${hash ?? ""}`;
}

export function PageLink({
  pageId,
  scanId,
  pageUrl,
  pageTitle,
  showUrlBelow = true,
  selector = null,
  occurrenceId = null,
  snippet = null,
  issue = null,
  image = null,
  origin,
  context,
  contextTo,
  backTo,
  actions = true,
  linkId,
}: {
  pageId: number;
  /** Report scope required for the in-app inspector route. */
  scanId?: number;
  pageUrl: string;
  pageTitle?: string | null;
  /** Show the raw URL as a microcopy line below the title. */
  showUrlBelow?: boolean;
  /** Target selector to outline on the inspected page (when known directly). */
  selector?: string | null;
  /** The occurrence's ID, where a view lists occurrences (see below). */
  occurrenceId?: number | null;
  /** Exact element markup (html_snippet), the most reliable locator. */
  snippet?: string | null;
  /** Issue key to resolve the selector for (used when ``selector`` is absent). */
  issue?: string | null;
  /** An image's content hash: the inspector outlines every place it appears. */
  image?: string | null;
  /** Label of the view this link lives in (orientation breadcrumb). */
  origin?: string;
  /** Short context label (rule/issue/finding) shown on the inspector. */
  context?: string;
  /** In-app path the context label links to (issue detail, finding, …). */
  contextTo?: string;
  /** In-app path the inspector's "Back" link returns to. */
  backTo?: string;
  /**
   * Show "Open live page · Page details" under the address. A table with an
   * Actions column turns this off and puts PageActionLinks there instead.
   */
  actions?: boolean;
  /**
   * An id for the page's own link, so a table whose rows are named by the
   * page can take the row's name from it (`aria-labelledby` on the row
   * header) without the address and the other links in the cell.
   */
  linkId?: string;
}) {
  const display = pageTitle?.trim() || pageUrl;
  // Screen-reader-only context, so each link names where it goes by itself:
  // one view lists many occurrences, and the same words ("Open live page",
  // a page title) led to different pages or elements (SC 2.4.9 Link Purpose
  // (Link Only), Level AAA; WCAG technique C7; October 2026 AAA audit). A
  // view of occurrences gives the occurrence's ID, which is unique and is
  // the name the page's evidence uses for it ("Occurrence 1234"). The word
  // was "issue" from 2026-10-26 to 2026-10-28 (docs/plain-language.md, "Why
  // "occurrence" and "issue type"").
  //
  // It named the element by the last two steps of its element locator (CSS
  // selector) too, until the developer removed locators from every screen
  // (2026-11-10): the element's code says what it is, and a locator such as
  // "div:nth-of-type(4) > div > header" told a reader nothing. The ID alone
  // keeps each link unique.

  // Build the inspector URL with whatever orientation/selector context the
  // caller can offer. The params are kept sparse so the route stays legible.
  const inspectTo = (() => {
    if (scanId == null) return null;
    const params = new URLSearchParams();
    if (selector) params.set("selector", selector);
    // The snippet (exact element markup) is the reliable locator; the DB caps
    // it at 4000 chars, so mirror that, no point truncating below the source.
    if (snippet) params.set("snippet", snippet.slice(0, 4000));
    if (issue) params.set("issue", issue);
    if (image) params.set("image", image);
    if (origin) params.set("origin", origin);
    if (context) params.set("context", context);
    if (contextTo) params.set("contextTo", contextTo);
    if (backTo) params.set("back", backTo);
    const qs = params.toString();
    return `/scans/${scanId}/pages/${pageId}/inspect${qs ? `?${qs}` : ""}`;
  })();

  return (
    <div className="min-w-0">
      {inspectTo ? (
        <Link
          id={linkId}
          to={inspectTo}
          className="inline-flex min-h-target items-start gap-1 break-words py-2.5 text-umich-blue underline underline-offset-2"
        >
          {/* Icon and text both start at the top, so the icon sits beside the
              first line whether the title fits on one line or wraps.
              Rejected: centring them (items-center), which drops the icon
              into the gap between lines on a title that wraps; and centring
              the text with the icon at the top, which left the icon above a
              one-line title. The 10 px above and below (py-2.5) make a
              one-line title the full 44 px target (SC 2.5.5 Target Size
              (Enhanced), Level AAA) while keeping the text beside the icon;
              min-h-target holds it at 44 px where the line is shorter. */}
          <ScanEye className="mt-0.5 h-5 w-5 shrink-0 text-fg-subtle" aria-hidden />
          <span className="break-words">{display}</span>
          <span className="sr-only">
            , opens in the page inspector
            {occurrenceId != null ? `, occurrence ${occurrenceId}` : ""}
          </span>
        </Link>
      ) : (
        // Without a scan scope there is no in-app inspector to link to; keep
        // the external affordance as the fallback.
        <a
          href={pageUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex min-h-target items-center gap-1 break-words text-umich-blue underline underline-offset-2"
        >
          <span className="break-words">{display}</span>
          <span aria-hidden className="text-2xs">
            ↗
          </span>
          <span className="sr-only">{OPENS_NEW_WINDOW}</span>
        </a>
      )}
      {showUrlBelow && pageTitle && (
        <div className="break-all text-2xs text-fg-subtle" title={pageUrl}>
          {pageUrl}
        </div>
      )}
      {actions && (
        <PageActionLinks
          pageId={pageId}
          scanId={scanId}
          pageUrl={pageUrl}
          display={display}
          origin={origin}
          backTo={backTo}
          className="mt-1"
        />
      )}
    </div>
  );
}

/**
 * A page's two links, "Open live page ↗" and "Page details", with words for a
 * screen reader that name the page. PageLink shows them under the address;
 * a table with an Actions column shows them there, side by side, as `look`
 * "actions" (Image details, routes/FindingDetail.tsx).
 *
 * `look` "quiet", under the address: small and muted, separated by a dot,
 * secondary to the address above them. `look` "actions", in an Actions
 * column: the report link style the Reports table uses for its row actions
 * (routes/Scans.tsx, "Actions"), so the same kind of column looks and reads
 * the same on both screens (SC 3.2.4 Consistent Identification, Level AA;
 * W3C COGA, "Making Content Usable": the same pattern for the same kind of
 * thing). One component for both, so the links' words and targets stay one.
 */
export function PageActionLinks({
  pageId,
  scanId,
  pageUrl,
  display,
  origin,
  backTo,
  look = "quiet",
  className,
}: {
  pageId: number;
  scanId?: number;
  pageUrl: string;
  /** The page as the screen-reader-only words name it: its title, else its address. */
  display: string;
  origin?: string;
  backTo?: string;
  look?: "quiet" | "actions";
  className?: string;
}) {
  const link =
    look === "actions"
      ? "report-link inline-flex min-h-target items-center whitespace-nowrap px-1 font-semibold"
      : "inline-flex min-h-target items-center underline underline-offset-2 hover:text-fg";
  return (
    <div
      className={cn(
        "flex items-center",
        // In an Actions column the two stay on one line, as Reports' do: the
        // column takes their width rather than stacking them.
        look === "actions" ? "gap-2 text-sm" : "flex-wrap gap-x-2 gap-y-0.5 text-2xs text-fg-muted",
        className,
      )}
    >
      <a href={pageUrl} target="_blank" rel="noopener noreferrer" className={link}>
        {/* The arrow shows that the link leaves Axcess. A screen reader gets
            the words after it instead: the arrow stood in the middle of the
            link's name, "Open live page ↗ of Product 1" (heard with Orca,
            2026-12-08). */}
        Open live page
        <span aria-hidden className="whitespace-pre"> ↗</span>
        <span className="sr-only"> of {display} ({OPENS_NEW_WINDOW})</span>
      </a>
      {scanId != null && (
        <>
          {look === "quiet" && (
            <span aria-hidden className="text-fg-subtle">
              ·
            </span>
          )}
          <Link to={pageEvidencePath({ scanId, pageId, origin, backTo })} className={link}>
            Page details
            <span className="sr-only"> for {display}</span>
          </Link>
        </>
      )}
    </div>
  );
}

/**
 * Render an ISO-8601 timestamp as a short, human-friendly relative string
 * (``"2h ago"``, ``"3d ago"``). Returns ``"n/a"`` for null/empty input so
 * callers don't have to guard.
 *
 * We round down, "59 minutes" reads as "59m ago", not "1h ago", because
 * scan timing matters for the user ("did this finish recently?") and
 * over-rounding hides recency. Pass ``exactTime`` (lib/serverTime) as the
 * ``title`` of the wrapping element so hovering reveals the exact moment;
 * this helper only formats, it doesn't render.
 */
export function relativeTime(iso: string | null): string {
  if (!iso) return "Not recorded";
  const ts = parseServerTime(iso);
  if (Number.isNaN(ts)) return "Not recorded";
  const ago = (count: number, unit: string) => `${count} ${unit}${count === 1 ? "" : "s"} ago`;
  const seconds = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (seconds < 5) return "just now";
  if (seconds < 60) return ago(seconds, "second");
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return ago(minutes, "minute");
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return ago(hours, "hour");
  const days = Math.floor(hours / 24);
  if (days < 30) return ago(days, "day");
  const months = Math.floor(days / 30);
  if (months < 12) return ago(months, "month");
  const years = Math.floor(days / 365);
  return ago(years, "year");
}

/**
 * One occurrence's element code (HTML), shown where the element locator
 * (CSS selector) used to be.
 *
 * The developer removed locators from every screen (2026-11-10): a locator
 * such as "div:nth-of-type(4) > div > header" says nothing to a reader, and
 * the code beside it already said what the element is. The locator is still
 * stored, because the page inspector uses it to find and outline the
 * element, and still exported (CSV, JSON, Excel) for developers. Considered:
 * a readable label beside the locator ("Button 'Menu' in the site header");
 * set aside for removing the locator outright.
 *
 * The code is shown, not behind a "Show element code" disclosure as it was:
 * with the locator gone, it is the only thing in the cell that says which
 * element this is. It wraps rather than scrolls, so no part of it needs a
 * scroll area that a keyboard cannot reach (SC 2.1.1 Keyboard, Level A) or
 * sideways scrolling at 320 px (SC 1.4.10 Reflow, Level AA). A check that
 * saved no code says so in words, so an empty cell is never read as missing
 * data (SC 1.3.1 Info and Relationships, Level A, in spirit).
 */
export function ElementCode({ snippet, className }: { snippet: string | null | undefined; className?: string }) {
  if (!snippet?.trim()) {
    return <p className={cn("text-xs text-fg-muted", className)}>No element code was saved for this occurrence.</p>;
  }
  return (
    <pre
      className={cn(
        "whitespace-pre-wrap break-all rounded-xs border border-edge bg-surface-muted p-3 font-mono text-2xs leading-relaxed text-fg",
        className,
      )}
    >
      {snippet}
    </pre>
  );
}

type StatusMessageProps = ComponentPropsWithoutRef<"p"> & {
  /** The element the message is: a paragraph unless it sits inside a line
   * of text (span) or holds blocks (div). */
  as?: "p" | "span" | "div";
  /** Classes for the inner element, in place of the default ("block" in
   * a div, "inline-block" in a paragraph or span), when the
   * message lays out its own parts (an icon beside text: "flex
   * items-center gap-2"). Give it a block-level display (flex, grid,
   * block), or Orca cannot hear it (see below). */
  innerClassName?: string;
};

/**
 * A status message: text that changes and that a screen reader reads out
 * without moving focus (role="status", a polite live region; SC 4.1.3
 * Status Messages, Level AA; WCAG technique ARIA22). Use it for every
 * status message instead of writing role="status" (`make lint` checks).
 *
 * The message sits in an inline block inside the status, never straight
 * in it. Firefox gives role="status" the Linux "status bar" role, and Orca
 * (checked with Orca 50, 2026-12-02) skips text added straight into a
 * status bar as browser noise before it checks for a live region, so
 * every status message in the app was silent in Orca with Firefox. Text
 * in a child block or inline block reaches Orca as a live region update
 * (checked with AT-SPI events; a plain inline span does not, because it
 * has no accessible object of its own). Inline block in a paragraph or
 * span, so a message inside a line of text stays on that line; block in a
 * div, which holds blocks. Other screen readers read it the same either
 * way.
 *
 * The inner element also carries role="paragraph". Chromium gives a plain
 * span or div no accessible object even as a block, so its text still
 * reached Orca as text in the status bar, and every status message was
 * silent in Orca with Chromium (Orca 50 log of a developer's session,
 * 2026-12-02: "Sorted by…", "Flagged element 1 of 2" and others went to
 * the status bar; text in a <p> inside a status was spoken). With the
 * role, Chromium reports the text on a paragraph inside the live region
 * (checked with AT-SPI events, also when the status is visually hidden).
 * Not a native <p>: a status that is itself a <p> or <span> cannot hold
 * one. Orca does not say "paragraph", so nothing extra is heard.
 *
 * The inner element is always there, even with no message, so the first
 * message is a change to its text, which is what gets announced: adding
 * the inner element with the text would reach Orca as a new child of the
 * status bar and be skipped. A message that hides itself when empty uses
 * `has-[>:empty]:sr-only`, not `empty:sr-only`, since the status itself
 * is never empty.
 *
 * The status says aria-atomic="true", so a message is read whole. WAI-ARIA
 * gives role="status" that value already, but Orca with Chromium did not
 * use it: when New scan's line changed from "Checking the address…" to
 * "Will scan localhost:8794/ and every page under it.", whose words are in
 * a <strong> and a <span>, Orca said "Will scan" and nothing more (heard in
 * step 8, the task by ear, 2026-12-10). A plain page did the same, and with
 * aria-atomic said the whole line. A message is one thing to say, so the
 * whole of it is read. WAI-ARIA 1.2, role "status"
 * (https://www.w3.org/TR/wai-aria-1.2/#status) and aria-atomic; SC 4.1.3
 * Status Messages (Level AA).
 *
 * New rather than extended: no shared status component existed. Loading
 * is a whole waiting screen with a spinner (it now uses this one), and
 * StatusChip is an occurrence's workflow label, not a live message.
 *
 * Rejected: a fix inside each screen (73 places), and dropping the role
 * for aria-live alone, which would lose the status semantics other screen
 * readers and the WCAG technique rely on.
 */
export const StatusMessage = forwardRef<HTMLElement, StatusMessageProps>(function StatusMessage(
  { as = "p", innerClassName, children, ...rest },
  ref,
) {
  const inner = createElement(
    as === "div" ? "div" : "span",
    { role: "paragraph", className: innerClassName ?? (as === "div" ? "block" : "inline-block") },
    children,
  );
  return createElement(as, { "aria-atomic": true, ...rest, ref, role: "status" }, inner);
});

/**
 * Says `text` when it changes, to a screen reader only, and is empty before
 * and after (`useBriefMessage` says why it does not stay).
 *
 * For a fact the page already shows another way, whose *change* a screen
 * reader would miss: a table's new order, which the sorted header shows and
 * `aria-sort` gives. Nothing is said on arrival: "Sorted by Scanned, newest
 * first." was spoken on every visit to Reports, over the page's own name,
 * before anyone had sorted anything (heard with Orca, 2026-12-08). A variant
 * of StatusMessage rather than a prop on it: StatusMessage shows what it is
 * given, and this one must not.
 */
export function ChangeMessage({ text }: { text: string }) {
  const [message, say] = useBriefMessage();
  const last = useRef(text);
  useEffect(() => {
    if (text === last.current) return;
    last.current = text;
    say(text);
  }, [text, say]);
  return <StatusMessage className="sr-only">{message}</StatusMessage>;
}
