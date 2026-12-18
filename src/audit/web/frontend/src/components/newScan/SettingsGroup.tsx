import type { ReactNode } from "react";
import { cn } from "../../lib/cn";

/**
 * The inside of one settings section: its description, `note` (where a mode
 * explains what it has pinned, instead of rendering disabled controls), and
 * its controls.
 *
 * The section's name is its Disclosure's (ScanForm): the button, and the
 * region it opens. This was also a fieldset with the same name as a hidden
 * legend, so Orca said "Pages to scan, region, Pages to scan, panel" on the
 * way in (heard 2026-12-08; tidied at the developer's request). The region
 * gives the group its name (SC 1.3.1 Info and Relationships, Level A), and the
 * sets of choices inside keep their own fieldsets.
 */
export default function SettingsGroup({
  id,
  description,
  note,
  children,
}: {
  id: string;
  description?: string;
  note?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div id={id} className="min-w-0">
      {description && <p className="text-xs text-fg-muted">{description}</p>}
      {note && (
        <p
          role="note"
          className="mt-3 rounded-xs bg-surface-muted px-3 py-2 text-xs leading-relaxed text-fg"
        >
          {note}
        </p>
      )}
      <div className={cn("flex flex-col gap-4", (description || note) && "mt-3")}>{children}</div>
    </div>
  );
}

/**
 * One named part of a settings section, under a heading of its own (the
 * Checks section's Standard, Checks on each web page and Documents, the
 * developer's request, 2026-12-18): a level 3 heading under the
 * Disclosure's level 2 one, with `icon` in a small tinted square before the
 * words, then the part's controls.
 * - A heading, not a fieldset with a legend. This branch made the settings
 *   section a plain box for the same reason: a container named like the
 *   heading or button beside it is read twice ("Pages to scan, region, Pages
 *   to scan, panel", heard with Orca, 2026-12-08), and a fieldset whose
 *   legend holds the heading would be read as "Standard, panel" and then
 *   "Standard, heading level 3". The heading gives the structure (SC 1.3.1
 *   Info and Relationships, Level A, technique H42; SC 2.4.6 Headings and
 *   Labels, Level AA), and a screen-reader user can jump from part to part
 *   by heading. What is lost: tabbing into a switch does not say the part's
 *   name, so each switch's own name says what it checks, as before. On
 *   ui-overhaul, before it was merged here, the part was a fieldset with the
 *   heading in its legend; changed in the merge, not yet heard with Orca.
 * - Why parts at all: thirteen settings in one ruled run had no mark where
 *   one kind stopped and the next began. Microsoft's settings guidelines
 *   say "Group related settings under section headers"
 *   (https://learn.microsoft.com/en-us/windows/apps/design/app-settings/guidelines-for-app-settings),
 *   and Android's say to group settings "in smaller relevant groups" with
 *   "headings between groups", keeping a separate screen for "15 or more
 *   settings" (https://developer.android.com/design/ui/mobile/guides/patterns/settings).
 *   W3C COGA "Making Content Usable" (https://www.w3.org/TR/coga-usable/,
 *   paraphrased): group related content in small chunks.
 * - The look: the heading's words are 16px, one step over the 14px field
 *   names under it, so the order of importance shows without a bigger
 *   jump; the icon square (28px, the accent at 10% behind the accent icon)
 *   gives each part a mark the eye can find while scrolling, as the header
 *   icon of a Windows settings card does (SettingsCard's HeaderIcon, in the
 *   Microsoft guidelines above). The icon is decoration (`aria-hidden`): the
 *   words name the part. Rejected: small uppercase labels like Coverage's
 *   principle headings, because some screen readers spell short uppercase
 *   words letter by letter (see Inspector's MissingChip), and a tinted panel
 *   around each part, a box inside the disclosure's box of the kind the
 *   developer keeps off cards elsewhere (no outlines on cards).
 */
export function SettingsSection({
  id,
  title,
  icon,
  children,
}: {
  id: string;
  title: string;
  /** Drawn decorative beside the heading. */
  icon?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div id={id} className="min-w-0">
      <h3 className="m-0 flex items-center gap-3 text-base font-semibold leading-snug text-fg">
        {icon && (
          <span
            aria-hidden
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-2xs bg-umich-blue/10 text-umich-blue"
          >
            {icon}
          </span>
        )}
        {title}
      </h3>
      <div className="mt-3 flex flex-col gap-4">{children}</div>
    </div>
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
