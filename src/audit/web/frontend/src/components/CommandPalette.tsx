import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { Check, CornerDownLeft, Search } from "lucide-react";
import { api } from "../api/client";
import { siteLabel } from "./ReportCrumb";
import { cn } from "../lib/cn";
import { CHECK_LABEL, CHECK_METHOD_LABEL, scanStatusLabel } from "../lib/terms";
import { ALL_SETTINGS } from "../lib/settingsCatalog";
import type { Preferences } from "../lib/preferences";
import { useBriefMessage } from "../hooks/useBriefMessage";
import { useModalDialog } from "../hooks/useModalDialog";
import { setPreference, usePreferences } from "../hooks/usePreferences";
import { StatusMessage } from "./ui";

type Item = {
  id: string;
  group: string;
  label: string;
  sublabel?: string;
} & (
  | { to: string; setting?: undefined }
  /** A choice for one setting: Enter applies it here, and Search stays open. */
  | { to?: undefined; setting: { key: keyof Preferences; value: string; current: boolean; name: string; option: string } }
);

/**
 * How many settings a query may list the choices of. A short query such as
 * "t" matches most of them, and a list of sixty choices is not a result; the
 * Settings page, which the same query also finds, has them all.
 */
const MAX_SETTINGS = 4;
/** How long typing must pause before the number of results is said. */
const COUNT_DELAY_MS = 700;
/** WCAG criteria shown for one query. */
const MAX_CRITERIA = 6;

/**
 * Every place the sidebar links to, plus the New scan action. Keep in step
 * with NAV and FOOT_PLACES in AppShell: a page missing here cannot be found
 * by search at all.
 *
 * ``terms`` are what a reader might type instead of the page name. For
 * Settings they are its setting labels (from lib/settingsCatalog, which the
 * lazy Settings route shares, so the entry bundle does not pull the route
 * in), so "dark" or "font" finds the page that holds them.
 */
const PLACES: ReadonlyArray<{ id: string; label: string; to: string; terms?: readonly string[] }> = [
  { id: "nav-reports", label: "Reports", to: "/scans" },
  { id: "nav-new", label: "New scan", to: "/scans/new" },
  {
    id: "nav-coverage",
    label: "Coverage: What Axcess checks",
    to: "/coverage",
    terms: [
      "WCAG criteria",
      "How Axcess tests a page",
      "Share of real problems Axcess finds",
      "Most common website problems",
      "Rule check (axe) rules",
      "APG",
      "Understanding WCAG",
      "WCAG version",
    ],
  },
  {
    id: "nav-coverage-found",
    label: "Coverage: What Axcess found",
    to: "/coverage/found",
    terms: ["Which check found each occurrence", "Estimated share of all issues", "Criteria that failed a manual review"],
  },
  {
    id: "nav-about",
    label: "About Axcess",
    to: "/about",
    terms: ["Help", "Version", "Documentation", "Privacy and data", "FAQ", "Download desktop builds"],
  },
  {
    id: "nav-settings",
    label: "Settings",
    to: "/settings",
    terms: ["Preferences", "Dark mode", ...ALL_SETTINGS.map((row) => row.label)],
  },
];

/**
 * Cmd/Ctrl+K command palette, search everything across the app.
 *
 * Every place (Reports, New scan, About, Settings), every report (by site
 * URL), and, when you're inside a report, every issue type in it. A query that
 * names a setting ("dark", "text size", "motion") also lists that setting's
 * choices, so it can be changed right here: Enter applies the choice, Search
 * stays open, and a status message says what changed. Fully keyboard
 * driven: type to filter, ↑/↓ to move, ↵ to open, Esc to close.
 *
 * Built as the WAI-ARIA APG combobox with a list of results
 * (https://www.w3.org/WAI/ARIA/apg/patterns/combobox/): focus stays in the
 * search box, and `aria-activedescendant` names the result the arrow keys
 * have reached, so a screen reader says each one and the next letter typed
 * still goes in the box. It used to be a plain text box above a list that
 * nothing tied to it. With Orca (heard 2026-12-08), one press of Down left
 * the box for the list behind it, and typing "localhost" then put "lo" in the
 * box and ran the other letters as Orca's own commands ("No more large
 * objects. No more combo boxes."). The results are not Tab stops for the same
 * reason: the list is one control, and Tab leaves it. SC 4.1.2 Name, Role,
 * Value and SC 2.1.1 Keyboard (both Level A).
 *
 * The box points at a result only once an arrow key has gone into the list,
 * and stops at the next letter. Pointing at the first result all the time was
 * tried: each letter replaces the results, Orca was left on a result that no
 * longer existed, and it lost letters again ("localhost" became "tloc"). Which
 * result Enter opens is said with the number of results instead, and shown as
 * the marked row.
 *
 * A native modal <dialog> (`useModalDialog`), as the shortcuts list and the
 * image viewer: the page behind is out of reach, Escape closes it wherever
 * focus is in it, and focus goes back to the button that opened it (SC 2.4.3
 * Focus Order, Level A). The <dialog> fills the window and draws nothing, so
 * the dimmed area stays a real button, "Close search", for touch and for
 * people who do not know Escape. The <dialog> is always there and only its
 * content comes and goes: a dialog taken out of the page while open does not
 * give focus back.
 */
export default function CommandPalette({
  open,
  onClose,
  scanId,
}: {
  open: boolean;
  onClose: () => void;
  scanId?: number | null;
}) {
  const ref = useModalDialog(open, close);
  // The dialog closes at once, not when React next draws, so a result that
  // opens another page can move focus itself (`act` below).
  function close() {
    ref.current?.close();
    onClose();
  }
  return (
    <dialog
      ref={ref}
      aria-label="Search everything"
      onClose={onClose}
      className="fixed inset-0 m-0 h-full max-h-none w-full max-w-none items-start justify-center bg-transparent p-4 pt-[12vh] text-fg backdrop:bg-transparent open:flex"
    >
      {open && <SearchPanel onClose={close} scanId={scanId} />}
    </dialog>
  );
}

/** What Search holds while it is open. Mounted afresh each time (see below). */
function SearchPanel({ onClose, scanId }: { onClose: () => void; scanId?: number | null }) {
  const navigate = useNavigate();
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  // Whether the arrow keys (or the pointer) have gone into the results since
  // the last letter typed. Only then does the box point at a result: see the
  // comment on this component.
  const [inResults, setInResults] = useState(false);
  const [message, setMessage] = useState("");
  const prefs = usePreferences();
  const [count, sayCount] = useBriefMessage();
  const listId = useId();
  const optionId = (index: number) => `${listId}-option-${index}`;
  const listRef = useRef<HTMLDivElement>(null);

  const scansQuery = useQuery({
    queryKey: ["scans"],
    queryFn: () => api.listScans(),
  });
  // WCAG criteria, so typing "contrast" or "1.4.3" opens that criterion on
  // Coverage. Both versions are searched: 2.1 (the version scans use) and the
  // criteria only 2.2 has, such as 2.5.8, each opening the map that holds it.
  // Only fetched while Search is open.
  const criteria21Query = useQuery({
    queryKey: ["coverage-checks", "2.1"],
    queryFn: () => api.getCoverageChecks("2.1"),
    staleTime: Infinity,
  });
  const criteria22Query = useQuery({
    queryKey: ["coverage-checks", "2.2"],
    queryFn: () => api.getCoverageChecks("2.2"),
    staleTime: Infinity,
  });
  const issuesQuery = useQuery({
    queryKey: ["issues", scanId],
    queryFn: () => api.listIssues(scanId as number),
    enabled: !!scanId,
  });

  // Fresh state is the mount's: this panel is mounted only while Search is
  // open, so each opening starts empty. Resetting in an effect after opening
  // (as this used to) ran late on a slow machine, after the first keys were
  // typed, and left the list and the selection out of step; Enter then chose
  // nothing (seen in CI, reproduced with the CPU slowed 8x). Nothing here
  // moves focus either: showModal() puts it in the search box, the first
  // control in the dialog, as it opens.

  const act = (item: Item | undefined) => {
    if (!item) return;
    if (item.setting) {
      // Applied at once, as on the Settings page. The list keeps its place,
      // so the next choice is one arrow key away.
      const { key, value, name, option } = item.setting;
      setPreference(key, value as Preferences[typeof key]);
      setMessage(`${name} is now ${option}.`);
      return;
    }
    // Closing gives focus back to the control that opened Search, which the
    // next page is about to remove. Orca then described what was left of it,
    // "invalid grayed, Not in a document", before the new page (heard
    // 2026-12-08). So focus goes to the main area now, where AppShell puts it
    // for every new page. SC 2.4.3 Focus Order (Level A).
    onClose();
    document.getElementById("main")?.focus({ preventScroll: true });
    navigate(item.to);
  };

  const items = useMemo<Item[]>(() => {
    const q = query.trim().toLowerCase();
    const out: Item[] = [];

    for (const place of PLACES) {
      const item = { id: place.id, group: "Go to", label: place.label, to: place.to };
      if (!q || place.label.toLowerCase().includes(q)) {
        out.push(item);
        continue;
      }
      // Matched on a term, not the name: say which, so "dark" landing on
      // "Settings" is not a mystery.
      const hits = (place.terms ?? []).filter((term) => term.toLowerCase().includes(q));
      if (hits.length) out.push({ ...item, sublabel: hits.slice(0, 3).join(", ") });
    }

    for (const s of scansQuery.data ?? []) {
      const label = siteLabel(s.seed_url);
      if (!q || label.toLowerCase().includes(q) || `#${s.id}`.includes(q) || `report #${s.id}`.includes(q) || `scan ${s.id}`.includes(q) || String(s.id).includes(q)) {
        out.push({
          id: `scan-${s.id}`,
          group: "Reports",
          label,
          sublabel: `Report #${s.id} · ${scanStatusLabel(s.status, s.can_continue, s.waiting_for_connection)}`,
          to: `/scans/${s.id}`,
        });
      }
    }

    // A setting's choices, when the query names the setting, its section or
    // one of its choices. Only for a real query: with nothing typed the list
    // is places and reports, as before.
    if (q) {
      const matched = ALL_SETTINGS.filter((row) =>
        `${row.section} ${row.label} ${row.options.map((option) => option.label).join(" ")}`
          .toLowerCase()
          .includes(q),
      );
      for (const row of matched.slice(0, MAX_SETTINGS)) {
        for (const option of row.options) {
          const current = prefs[row.key] === option.value;
          out.push({
            id: `setting-${row.key}-${option.value}`,
            group: "Change a setting",
            label: `${row.label}: ${option.label}`,
            sublabel: current ? "Current setting" : row.section,
            setting: { key: row.key, value: option.value, current, name: row.label, option: option.label },
          });
        }
      }
    }

    // Criteria only for a real query, at most MAX_CRITERIA, so an empty
    // Search still opens on places and reports.
    if (q) {
      // A 2.1 criterion opens on 2.1; one only in 2.2 opens on 2.2.
      const in21 = new Set((criteria21Query.data?.criteria ?? []).map((c) => c.sc));
      const both = [
        ...(criteria21Query.data?.criteria ?? []).map((c) => ({ c, version: "2.1", only22: false })),
        ...(criteria22Query.data?.criteria ?? [])
          .filter((c) => !in21.has(c.sc))
          .map((c) => ({ c, version: "2.2", only22: true })),
      ];
      const criteria = both.filter(({ c }) => `${c.sc} ${c.name}`.toLowerCase().includes(q));
      for (const { c, version, only22 } of criteria.slice(0, MAX_CRITERIA)) {
        out.push({
          id: `criterion-${version}-${c.sc}`,
          group: "WCAG criteria",
          label: `${c.sc} ${c.name}`,
          sublabel: `${only22 ? "WCAG 2.2 only. " : ""}How Axcess checks it: ${CHECK_METHOD_LABEL[c.method]}`,
          to: `/coverage?version=${version}&criterion=${c.sc}`,
        });
      }
    }

    if (scanId) {
      for (const i of issuesQuery.data?.rows ?? []) {
        const hay = `${i.title} ${i.issue_key} ${i.wcag_sc ?? ""} ${i.wcag_name ?? ""}`.toLowerCase();
        if (!q || hay.includes(q)) {
          out.push({
            id: `issue-${scanId}-${i.issue_key}`,
            group: "Issue types",
            label: i.title,
            sublabel: `${i.issue_key} · ${CHECK_LABEL[i.pipeline] ?? i.pipeline}`,
            to: i.detail_url,
          });
        }
      }
    }
    return out;
  }, [query, scansQuery.data, criteria21Query.data, criteria22Query.data, issuesQuery.data, scanId, prefs]);

  const onKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActive((a) => Math.min(a + 1, items.length - 1));
      setInResults(true);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive((a) => Math.max(a - 1, 0));
      setInResults(true);
    } else if (event.key === "Enter") {
      event.preventDefault();
      act(items[Math.min(active, items.length - 1)]);
    }
  };

  const firstLabel = items[0]?.label;
  // How many results there are, and which one Enter opens, once the typing pauses, as the list shows it.
  // After each letter would talk over the reader's own typing. SC 4.1.3
  // Status Messages (Level AA).
  useEffect(() => {
    if (!query.trim()) return;
    const timer = window.setTimeout(
      () =>
        sayCount(
          items.length === 0
            ? `Nothing matches “${query}”.`
            : items.length === 1
              ? `1 result: ${firstLabel}`
              : `${items.length} results. First: ${firstLabel}`,
        ),
      COUNT_DELAY_MS,
    );
    return () => window.clearTimeout(timer);
  }, [query, items.length, firstLabel, sayCount]);

  useEffect(() => {
    // By option, not by child: the options sit inside their groups.
    const el = listRef.current?.querySelectorAll<HTMLElement>('[role="option"]')[active];
    el?.scrollIntoView({ block: "nearest" });
  }, [active]);

  // Consecutive results of one kind, in list order; `index` is the
  // result's place in the whole list, which the arrow keys move through.
  const groups: { name: string; items: { item: Item; index: number }[] }[] = [];
  items.forEach((item, index) => {
    const last = groups[groups.length - 1];
    if (last && last.name === item.group) last.items.push({ item, index });
    else groups.push({ name: item.group, items: [{ item, index }] });
  });

  return (
    <>
      <div className="ax-pop relative z-10 w-full max-w-xl overflow-hidden rounded-xl border border-edge bg-surface-raised shadow-raised">
        <div className="flex items-center gap-2 border-b border-border px-3 py-2.5">
          <Search className="h-4 w-4 shrink-0 text-fg-subtle" aria-hidden />
          <input
            type="text"
            role="combobox"
            aria-expanded={items.length > 0}
            aria-controls={items.length > 0 ? listId : undefined}
            aria-autocomplete="list"
            aria-activedescendant={inResults && items.length > 0 ? optionId(Math.min(active, items.length - 1)) : undefined}
            autoComplete="off"
            value={query}
            // The selection moves back to the first result in the same update
            // as the text, never an effect later, so Enter always acts on a
            // result in the list being shown.
            onChange={(event) => {
              setQuery(event.target.value);
              setActive(0);
              setInResults(false);
              setMessage("");
            }}
            onKeyDown={onKeyDown}
            placeholder="Search reports, issue types, and settings…"
            aria-label="Search"
            className="min-w-0 flex-1 bg-transparent text-base text-fg outline-none placeholder:text-fg-subtle"
          />
          <kbd className="hidden shrink-0 rounded-2xs border border-edge bg-surface-muted px-1.5 py-0.5 text-2xs text-fg-subtle sm:inline">
            <span aria-hidden>esc</span>
            <span className="sr-only">Escape closes Search. </span>
          </kbd>
        </div>

        {/* Says what a setting result changed; Search stays open after it. */}
        <StatusMessage className={cn("text-sm font-semibold text-fg", message ? "border-b border-border bg-ok-bg px-4 py-2" : "sr-only")}>
          {message}
        </StatusMessage>
        <StatusMessage className="sr-only">{count}</StatusMessage>

        {/* A listbox of groups, one per kind of result, each named by its
            heading. The options are the group's only other children, so the
            structure is the one a listbox allows (the headings used to sit
            among the options as list items of their own). */}
        {items.length === 0 ? (
          <p className="px-4 py-8 text-center text-sm text-fg-muted">
            Nothing matches “{query}”. Try a site name, a report number, an issue type, or a setting.
          </p>
        ) : (
          <div ref={listRef} id={listId} role="listbox" aria-label="Results" className="max-h-[50vh] overflow-y-auto py-1">
            {groups.map((group, groupIndex) => (
              <div key={group.name} role="group" aria-labelledby={`palette-group-${groupIndex}`}>
                <div id={`palette-group-${groupIndex}`} className="px-4 pb-1 pt-3 text-2xs font-semibold text-fg-subtle">
                  {group.name}
                </div>
                {group.items.map(({ item, index }) => (
                  // eslint-disable-next-line react/forbid-elements -- Keep: an option in the palette's listbox (role=option)
                  <button
                    key={item.id}
                    id={optionId(index)}
                    type="button"
                    role="option"
                    aria-selected={index === active}
                    tabIndex={-1}
                    // A press chooses the result and leaves focus in the box,
                    // where the arrow keys work.
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => act(item)}
                    // On a real mouse movement only. onMouseEnter also fired when
                    // the list moved under a still pointer (opening, filtering),
                    // so the pointer took the selection away from the keyboard
                    // (WAI-ARIA APG Listbox: the keyboard owns the selection).
                    onMouseMove={() => index !== active && setActive(index)}
                    className={cn(
                      "block w-full px-4 py-2 text-left",
                      index === active ? "bg-umich-blue/10" : "hover:bg-surface-muted",
                    )}
                  >
                    <span className="flex items-center gap-2 text-sm font-medium text-fg">
                      {item.label}
                      {/* The current choice: a tick and the words below, not colour alone. */}
                      {item.setting?.current && <Check className="h-4 w-4 shrink-0 text-ok" strokeWidth={3} aria-hidden />}
                    </span>
                    {item.sublabel && (
                      <span className="block text-2xs text-fg-muted">{item.sublabel}</span>
                    )}
                  </button>
                ))}
              </div>
            ))}
          </div>
        )}

        <div className="flex items-center gap-3 border-t border-border px-3 py-2 text-2xs text-fg-subtle">
          <span className="inline-flex items-center gap-1">
            <kbd className="rounded-2xs border border-edge bg-surface-muted px-1 py-0.5">
              <span aria-hidden>↑↓</span>
              <span className="sr-only">Up and Down arrows</span>
            </kbd>{" "}
            move<span className="sr-only">. </span>
          </span>
          <span className="inline-flex items-center gap-1">
            <kbd className="rounded-2xs border border-edge bg-surface-muted px-1 py-0.5">
              <span aria-hidden>↵</span>
              <span className="sr-only">Enter</span>
            </kbd>{" "}
            open or change<span className="sr-only">. </span>
          </span>
          <span className="ml-auto inline-flex items-center gap-1">
            <CornerDownLeft className="h-3 w-3" aria-hidden />{" "}
            <span>
              {/* A speech engine says nothing for ⌘ (eSpeak NG: "K or Control plus K"). */}
              <span aria-hidden>⌘K</span>
              <span className="sr-only"> Command+K</span> or Ctrl+K opens search anytime
            </span>
          </span>
        </div>
      </div>
      {/* The dimmed area is a real <button>, so a press outside closes Search
          and a keyboard or screen reader user has the same way out. After the
          panel in the code, so the search box is the first thing reached. */}
      {/* eslint-disable-next-line react/forbid-elements -- Keep: the dialog backdrop, a full-screen close target */}
      <button
        type="button"
        aria-label="Close search"
        onClick={onClose}
        className="absolute inset-0 h-full w-full cursor-default bg-scrim backdrop-blur-[3px]"
      />
    </>
  );
}
