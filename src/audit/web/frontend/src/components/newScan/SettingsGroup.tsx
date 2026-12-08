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
