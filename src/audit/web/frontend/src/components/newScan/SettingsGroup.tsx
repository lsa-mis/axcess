import type { ReactNode } from "react";
import { cn } from "../../lib/cn";

/**
 * One named group of settings: a real fieldset with a legend you can see.
 *
 * The advanced list used to sit under one sr-only "Options" legend, so a
 * screen reader heard fourteen unrelated switches as one list and a sighted
 * reader saw no structure at all. The legend here is the group's name, the
 * description is wired as the fieldset's own description, and `note` is
 * where a mode explains what it has pinned (the login form's fixed settings)
 * instead of rendering disabled controls for them.
 *
 * `card` draws the fieldset as a card with the legend sitting on its top
 * border, which is the fieldset's own layout, not a painted imitation.
 * `plain` is for a group that already sits inside a disclosure: the
 * disclosure's button shows the same name, so the legend is kept for a
 * screen reader only.
 *
 * `section` is a part of a `plain` group with a name of its own (the
 * Checks group's Standard, Checks on each web page and Documents, the
 * developer's request, 2026-12-18): its legend holds a level 3 heading
 * under the disclosure's level 2 one, with `icon` in a small tinted
 * square before the words.
 * - Why both a fieldset and a heading: a screen-reader user who tabs into
 *   a switch hears the legend ("Documents, group"), which a heading alone
 *   is not read with, and one who moves by headings can jump from section
 *   to section, which a legend alone does not allow. The GOV.UK Design
 *   System puts a heading inside a legend the same way
 *   (https://design-system.service.gov.uk/components/fieldset/), and HTML
 *   allows heading content in a legend. SC 1.3.1 Info and Relationships
 *   (Level A), techniques H71 (fieldset and legend) and H42 (headings);
 *   SC 2.4.6 Headings and Labels (Level AA).
 * - Why headings at all: thirteen settings in one ruled run had no mark
 *   where one kind stopped and the next began. Microsoft's settings
 *   guidelines say "Group related settings under section headers"
 *   (https://learn.microsoft.com/en-us/windows/apps/design/app-settings/guidelines-for-app-settings),
 *   and Android's say to group settings "in smaller relevant groups" with
 *   "headings between groups", keeping a separate screen for "15 or more
 *   settings" (https://developer.android.com/design/ui/mobile/guides/patterns/settings).
 *   W3C COGA "Making Content Usable" (https://www.w3.org/TR/coga-usable/,
 *   paraphrased): group related content in small chunks.
 * - The look: the heading's words are 16px, one step over the 14px field
 *   names under it, so the order of importance shows without a bigger
 *   jump; the icon square (28px, the accent at 10% behind the accent
 *   icon) gives each section a mark the eye can find while scrolling, as
 *   the header icon of a Windows settings card does (SettingsCard's
 *   HeaderIcon, in the Microsoft guidelines above). The icon is decoration (`aria-hidden`): the words
 *   name the section. Rejected: small uppercase labels like Coverage's
 *   principle headings, because some screen readers spell short
 *   uppercase words letter by letter (see Inspector's MissingChip), and a
 *   tinted panel around each section, a box inside the disclosure's box
 *   of the kind the developer keeps off cards elsewhere (no outlines on
 *   cards).
 */
export default function SettingsGroup({
  id,
  legend,
  description,
  note,
  children,
  variant = "card",
  icon,
  className,
}: {
  id: string;
  legend: string;
  description?: string;
  note?: ReactNode;
  children: ReactNode;
  variant?: "card" | "plain" | "section";
  /** A `section`'s icon, drawn decorative beside its heading. */
  icon?: ReactNode;
  className?: string;
}) {
  const descriptionId = `${id}-description`;
  const card = variant === "card";
  const section = variant === "section";
  return (
    <fieldset
      id={id}
      aria-describedby={description ? descriptionId : undefined}
      className={cn(
        "m-0 min-w-0",
        card ? "rounded-xs border border-border bg-surface px-4 pb-4 pt-1 sm:px-5" : "border-0 p-0",
        className,
      )}
    >
      {section ? (
        <legend className="p-0">
          <h3 className="m-0 flex items-center gap-3 text-base font-semibold leading-snug text-fg">
            {icon && (
              <span
                aria-hidden
                className="flex h-7 w-7 shrink-0 items-center justify-center rounded-2xs bg-umich-blue/10 text-umich-blue"
              >
                {icon}
              </span>
            )}
            {legend}
          </h3>
        </legend>
      ) : (
        <legend className={card ? "-ml-1 px-1 text-sm font-semibold text-fg" : "sr-only"}>{legend}</legend>
      )}
      {description && (
        <p id={descriptionId} className={cn("text-xs text-fg-muted", card && "mt-1")}>
          {description}
        </p>
      )}
      {note && (
        <p
          role="note"
          className="mt-3 rounded-xs bg-surface-muted px-3 py-2 text-xs leading-relaxed text-fg"
        >
          {note}
        </p>
      )}
      <div className={cn("flex flex-col gap-4", (card || section || description || note) && "mt-3")}>{children}</div>
    </fieldset>
  );
}

/**
 * Switch rows stacked in one column with a rule between each, the way the
 * cards list their settings. The negative margin lines each switch up
 * with the group's text while its row keeps the padding for its hover.
 */
export function SwitchList({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div className={cn("-mx-2 flex flex-col divide-y divide-border border-t border-border", className)}>
      {children}
    </div>
  );
}
